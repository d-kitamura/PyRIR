"""事前ループバックの全試行を保持する、オフラインの暫定校正。

取得条件は呼出し側が宣言した不変スナップショットであり、実機の状態を
このモジュールが取得・検証したものではない。無効試行は理由とともに残し、
有効な外れ値は除かない。事前群が安定でも各音響試行の開始対応は未確認。
"""

import hashlib
import math
import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

import numpy as np

from pyrir.config import CalibrationConfig, MeasurementConfig, _finite_real, _integer
from pyrir.delay import PeakDelayEstimate

REQUIRED_CONFIGURATION_KEYS = (
    "os",
    "driver",
    "driver_version",
    "audio_library",
    "audio_library_version",
    "host_api",
    "host_mode",
    "device",
    "input_channel",
    "output_channel",
    "buffer",
    "lifecycle",
    "clock",
    "conversion",
)
REQUIRED_PATH_KEYS = ("input_mode", "dsp")
OPTIONAL_GAIN_KEYS = ("input_gain", "output_gain")

# 校正の版番号（同じIDの再解析回数）とは独立した、経路の照合規則。
LEGACY_PATH_POLICY = "full-path-v1"
DELAY_PATH_POLICY = "gain-independent-v1"

_MINIMUM_STABLE_TRIALS = 5
_STABILITY_RANGE_SAMPLES = 0.1
_CLIPPING_CANDIDATE_FS = 10 ** (-0.1 / 20)
_ARRAY_CHUNK_SAMPLES = 8192
_INVERSE_METHOD_VERSION = "finite-regularized-fir-v1"

Snapshot = tuple[tuple[str, str], ...]


def _text(name: str, value: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if not value.strip():
        raise ValueError(f"{name} must not be empty")
    return value


def _snapshot(name: str, value: Snapshot, required: tuple[str, ...]) -> Snapshot:
    """意味の異なる記載を勝手に統合せず、キーの順序だけを正準化する。"""
    if not isinstance(value, tuple):
        raise TypeError(f"{name} must be a tuple of key/value tuples")
    entries = {}
    for pair in value:
        if not isinstance(pair, tuple) or len(pair) != 2:
            raise TypeError(f"{name} entries must be key/value tuples")
        key = _text(f"{name} key", pair[0])
        item = _text(f"{name} value", pair[1])
        if key in entries:
            raise ValueError(f"{name} contains a duplicate key: {key}")
        entries[key] = item
    missing = set(required) - entries.keys()
    if missing:
        raise ValueError(f"{name} is missing required keys: {', '.join(sorted(missing))}")
    return tuple(sorted(entries.items()))


def _validate_path_policy(version: str) -> None:
    if version not in (DELAY_PATH_POLICY, LEGACY_PATH_POLICY):
        raise ValueError(f"unsupported path_policy_version: {version}")


def _require_legacy_gains(path: Snapshot) -> None:
    """旧規則で作成した記録は、除外試行でも当時必須だったゲインを保持する。"""
    if not set(OPTIONAL_GAIN_KEYS).issubset(dict(path)):
        raise ValueError("legacy path requires input_gain and output_gain")


def _path_for_delay(path: Snapshot, version: str) -> Snapshot:
    """正本は全項目を残し、時間遅延の照合に用いる項目だけを取り出す。"""
    if version == LEGACY_PATH_POLICY:
        return path
    return tuple(pair for pair in path if pair[0] not in OPTIONAL_GAIN_KEYS)


@dataclass(frozen=True, slots=True, kw_only=True)
class AcquisitionContext:
    """一つの取得の識別と条件。各値は取得層／呼出し側による明示的な宣言。

    configurationはOS・ドライバ・機器・共通クロック・開始停止等を保持し、
    pathは入力モード・ゲイン・DSP等を保持する。実fsは原IRから取得する。
    ゲインは任意のメモで、未申告なら該当キーを省く。追加の経路条件は
    名前を推測して除外せず、時間遅延の照合に含める。
    電気接続から音響接続への予定した配線切替は、それだけでpath差としない。

    block_idは校正を取得した音響測定ブロック、stream_idは独立した開始を
    識別する。再接続等の後は新しいブロックと校正を作る。文字列の一致は
    実機がその状態で動いた証明ではなく、未確認項目を推測で埋めてはならない。
    restart_verifiedの既定Falseは実機再開始の未検証を明示する。
    """

    block_id: str
    stream_id: str
    configuration: Snapshot
    path: Snapshot
    restart_verified: bool = False

    def __post_init__(self) -> None:
        _text("block_id", self.block_id)
        _text("stream_id", self.stream_id)
        object.__setattr__(
            self,
            "configuration",
            _snapshot("configuration", self.configuration, REQUIRED_CONFIGURATION_KEYS),
        )
        object.__setattr__(self, "path", _snapshot("path", self.path, REQUIRED_PATH_KEYS))
        if not isinstance(self.restart_verified, bool):
            raise TypeError("restart_verified must be bool")


@dataclass(frozen=True, slots=True, kw_only=True)
class LoopbackTrial:
    """失敗した回も残す事前試行。取得の正常性は明示し、不明を成功にしない。

    acquisition_statusは呼出し側のvalid/invalid/unknownという宣言である。
    rejection_reasonsがあればvalidという宣言でも採用しない。録音にP1.3の
    −0.1 dBFS以上のクリッピング候補があれば、校正への採用から別途除く。
    デジタル上の非クリップはアナログ段の非飽和を保証しない。
    """

    trial_id: str
    estimate: PeakDelayEstimate
    context: AcquisitionContext
    acquisition_status: Literal["valid", "invalid", "unknown"]
    rejection_reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _text("trial_id", self.trial_id)
        if not isinstance(self.estimate, PeakDelayEstimate):
            raise TypeError("estimate must be a PeakDelayEstimate")
        if not isinstance(self.context, AcquisitionContext):
            raise TypeError("context must be an AcquisitionContext")
        if self.acquisition_status not in ("valid", "invalid", "unknown"):
            raise ValueError("acquisition_status must be valid, invalid, or unknown")
        if not isinstance(self.rejection_reasons, tuple):
            raise TypeError("rejection_reasons must be a tuple of strings")
        for reason in self.rejection_reasons:
            _text("rejection reason", reason)


@dataclass(frozen=True, slots=True)
class TrialExclusion:
    """数値を採用できない試行と理由。有効な外れ値を除く容器ではない。"""

    trial_id: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AnalysisSignature:
    """解析条件と実x/qの識別。作業予算・予定Nyは応答を変えないため除く。

    配列ハッシュはlittle-endian float64表現と長さから作る。これは配列の
    一致検査であり、実機の出力を再測定したものでも認証署名でもない。
    """

    measurement_config: MeasurementConfig
    regularization_alpha: float
    fft_length: int
    offset_samples: int
    excitation_sha256: str
    coefficients_sha256: str
    inverse_method_version: str
    delay_method_version: str


@dataclass(frozen=True, slots=True)
class LoopbackCalibration:
    """全試行と、適合した有効試行すべてから作った暫定の代表値。

    stable_provisionalでも音響取得時の対応は未確認。insufficient_countは
    5回未満の明示的な参考値で、反復安定性を確認したとは扱わない。
    unstable/incompatible/no_valid_trialsは通常の補正へ適用できない。
    保存形式・校正の永続ID管理はP3、実際の独立取得はP4の責務である。
    """

    calibration_id: str
    version: int
    config: CalibrationConfig
    trials: tuple[LoopbackTrial, ...]
    included_trial_ids: tuple[str, ...]
    exclusions: tuple[TrialExclusion, ...]
    reference_trial_id: str | None
    context: AcquisitionContext | None
    analysis_signature: AnalysisSignature | None
    sample_rate_hz: float | None
    median_samples: float | None
    delay_s: float | None
    minimum_samples: float | None
    maximum_samples: float | None
    range_samples: float | None
    mad_samples: float | None
    sample_std_samples: float | None
    status: str
    reasons: tuple[str, ...]
    notices: tuple[str, ...]
    path_policy_version: str = DELAY_PATH_POLICY

    @property
    def valid_count(self) -> int:
        return len(self.included_trial_ids)

    @property
    def provisional(self) -> bool:
        return True

    @property
    def stable(self) -> bool:
        return self.status == "stable_provisional"

    @property
    def can_reference(self) -> bool:
        return self.status in ("stable_provisional", "insufficient_count")


@dataclass(frozen=True, slots=True)
class CalibrationCompatibility:
    """明示選択した校正の適合性。経路差があれば参考差分としてのみ解釈する。"""

    can_apply: bool
    reasons: tuple[str, ...]
    path_difference: bool
    notices: tuple[str, ...]


def _array_chunks(samples: np.ndarray, name: str):
    """長い配列全体の比較用コピーを作らず、小さなブロックで読む。"""
    if type(samples) is not np.ndarray:
        raise TypeError(f"{name} must be a plain numpy.ndarray")
    if samples.ndim != 1 or not samples.size:
        raise ValueError(f"{name} must be nonempty and one-dimensional")
    if samples.dtype.kind != "f" or samples.dtype.itemsize not in (4, 8):
        raise TypeError(f"{name} must contain float32 or float64")
    for first in range(0, samples.size, _ARRAY_CHUNK_SAMPLES):
        chunk = np.asarray(samples[first : first + _ARRAY_CHUNK_SAMPLES], dtype="<f8")
        if not np.all(np.isfinite(chunk)):
            raise ValueError(f"{name} must contain only finite samples")
        yield chunk


def _array_digest(samples: np.ndarray, name: str) -> str:
    digest = hashlib.sha256()
    digest.update(str(samples.size).encode("ascii"))
    digest.update(b":float64-le:")
    for chunk in _array_chunks(samples, name):
        digest.update(chunk.tobytes(order="C"))
    return digest.hexdigest()


def _analysis_signature(estimate: PeakDelayEstimate) -> AnalysisSignature:
    design = estimate.source.design
    return AnalysisSignature(
        design.measurement_config,
        design.inverse_config.regularization_alpha,
        design.fft_length,
        design.offset_samples,
        _array_digest(design.excitation, "excitation"),
        _array_digest(design.coefficients, "coefficients"),
        _INVERSE_METHOD_VERSION,
        _text("delay method version", estimate.method_version),
    )


def _estimate_reasons(estimate: PeakDelayEstimate) -> tuple[str, ...]:
    if estimate.status != "success":
        return (f"delay_estimation_failed:{estimate.status}",)
    try:
        lag = _finite_real("lag_samples", estimate.lag_samples)
        delay = _finite_real("delay_s", estimate.delay_s)
        sample_rate = _finite_real("sample_rate_hz", estimate.source.sample_rate_hz)
    except (TypeError, ValueError):
        return ("invalid_delay_estimate",)
    if sample_rate <= 0 or not math.isfinite(lag / sample_rate) or delay != lag / sample_rate:
        return ("invalid_delay_estimate",)
    return ()


def _trial_reasons(trial: LoopbackTrial) -> tuple[str, ...]:
    reasons = list(trial.rejection_reasons)
    if trial.acquisition_status != "valid":
        reasons.append(f"acquisition_{trial.acquisition_status}")
    reasons.extend(_estimate_reasons(trial.estimate))
    try:
        peak = max(
            float(np.max(np.abs(chunk)))
            for chunk in _array_chunks(trial.estimate.source.recording, "recording")
        )
    except (TypeError, ValueError):
        reasons.append("invalid_recording")
    else:
        if peak >= _CLIPPING_CANDIDATE_FS:
            reasons.append("clipping_candidate")
    return tuple(dict.fromkeys(reasons))


def summarize_loopback(
    trials: Iterable[LoopbackTrial],
    *,
    calibration_id: str,
    version: int,
    config: CalibrationConfig | None = None,
    path_policy_version: str = DELAY_PATH_POLICY,
) -> LoopbackCalibration:
    """事前の全有効試行から中央値・全範囲・MAD・標本標準偏差を作る。

    適合した回の数値を外れ値として捨てたり、予定回数へ切り詰めたりしない。
    取得無効・不明・推定失敗・クリップ候補は理由付きで保持し、再取得した
    適合試行を集計できる。独立したstream IDの重複や有効試行間の構成・
    解析・電気側探索範囲の不一致はincompatibleとして代表値を返さない。

    5回以上かつ全範囲<=0.1標本で観測上の安定性を付記する。5回未満も
    明示的な暫定参考値を作れるが、標本標準偏差は1回ならNone。予定回数は
    履歴へ残し、5回という安定性評価の下限を設定値に合わせて変更しない。
    経路照合はゲインメモを除く。旧記録を検証するときだけ保存時の規則を渡す。
    """
    _text("calibration_id", calibration_id)
    _validate_path_policy(path_policy_version)
    version = _integer("version", version, minimum=1)
    if config is None:
        config = CalibrationConfig()
    if not isinstance(config, CalibrationConfig):
        raise TypeError("config must be a CalibrationConfig")
    retained = tuple(trials)
    if not all(isinstance(trial, LoopbackTrial) for trial in retained):
        raise TypeError("trials must contain only LoopbackTrial objects")
    identifiers = [trial.trial_id for trial in retained]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("trial_id values must be unique")

    exclusions = []
    eligible = []
    for trial in retained:
        if path_policy_version == LEGACY_PATH_POLICY:
            _require_legacy_gains(trial.context.path)
        reasons = _trial_reasons(trial)
        if reasons:
            exclusions.append(TrialExclusion(trial.trial_id, reasons))
        else:
            eligible.append(trial)

    reasons = []
    notices = ["provisional_pre_only", "acoustic_start_unverified", "caller_declared_context"]
    if len(eligible) < config.repetitions:
        notices.append("requested_count_not_reached")
    if any(not trial.context.restart_verified for trial in eligible):
        notices.append("restart_unverified")
    reference = eligible[0] if eligible else None
    signature = _analysis_signature(reference.estimate) if reference else None
    if reference:
        reference_path = _path_for_delay(reference.context.path, path_policy_version)
        stream_ids = [trial.context.stream_id for trial in eligible]
        if len(set(stream_ids)) != len(stream_ids):
            reasons.append("duplicate_stream_id")
        for trial in eligible[1:]:
            if trial.context.block_id != reference.context.block_id:
                reasons.append("block_mismatch")
            if trial.context.configuration != reference.context.configuration:
                reasons.append("configuration_mismatch")
            if _path_for_delay(trial.context.path, path_policy_version) != reference_path:
                reasons.append("loopback_path_mismatch")
            if _analysis_signature(trial.estimate) != signature:
                reasons.append("analysis_mismatch")
            if trial.estimate.config != reference.estimate.config:
                reasons.append("loopback_search_mismatch")

    sample_rate = reference.estimate.source.sample_rate_hz if reference else None
    median = delay = minimum = maximum = spread = mad = standard_deviation = None
    if not reference:
        status = "no_valid_trials"
        reasons.append("no_valid_trials")
    elif reasons:
        status = "incompatible"
    else:
        # statisticsは有限の全有効値を使う。MADへ正規分布の換算係数は掛けない。
        values = [trial.estimate.lag_samples for trial in eligible]
        median = float(statistics.median(values))
        minimum, maximum = min(values), max(values)
        spread = maximum - minimum
        mad = float(statistics.median(abs(value - median) for value in values))
        standard_deviation = float(statistics.stdev(values)) if len(values) > 1 else None
        delay = median / sample_rate
        numeric = (median, delay, minimum, maximum, spread, mad, standard_deviation)
        if any(value is not None and not math.isfinite(value) for value in numeric):
            raise ValueError("loopback statistics cannot be represented as finite floats")
        if len(values) < _MINIMUM_STABLE_TRIALS:
            status = "insufficient_count"
            notices.append("insufficient_valid_trials")
        elif spread <= _STABILITY_RANGE_SAMPLES:
            status = "stable_provisional"
        else:
            status = "unstable"
            reasons.append("stability_range_exceeded")

    return LoopbackCalibration(
        calibration_id=calibration_id,
        version=version,
        config=config,
        trials=retained,
        included_trial_ids=tuple(trial.trial_id for trial in eligible),
        exclusions=tuple(exclusions),
        reference_trial_id=reference.trial_id if reference else None,
        context=reference.context if reference else None,
        analysis_signature=signature,
        sample_rate_hz=sample_rate,
        median_samples=median,
        delay_s=delay,
        minimum_samples=minimum,
        maximum_samples=maximum,
        range_samples=spread,
        mad_samples=mad,
        sample_std_samples=standard_deviation,
        status=status,
        reasons=tuple(dict.fromkeys(reasons)),
        notices=tuple(notices),
        path_policy_version=path_policy_version,
    )


def check_calibration_compatibility(
    calibration: LoopbackCalibration,
    estimate: PeakDelayEstimate,
    context: AcquisitionContext,
    *,
    path_policy_version: str = DELAY_PATH_POLICY,
) -> CalibrationCompatibility:
    """明示選択した事前校正と音響側を照合する。自動選択・自動補正はしない。

    音響側の探索区間変更は許し、各区間の主ピークの差であることを残す。
    取得条件・ブロック・解析は一致を要求する。経路だけの違いは参考差分の
    注意として返し、その違いによる遅延まで除去できたとは扱わない。D042の
    仮定に基づき、入出力ゲインの申告とその有無は、この注意の対象から除く。
    旧校正を選んだ新規測定も現行規則を使う。旧診断の検証時は当時の規則を渡す。
    この関数は音響録音の取得状態を新しく認定しない。取得状態・警告は
    別の結果として保持し、数値的なピーク計算と実機の正常性を区別する。
    """
    return _check_calibration_compatibility(
        calibration, estimate, context, path_policy_version=path_policy_version
    )


def _check_calibration_compatibility(
    calibration: LoopbackCalibration,
    estimate: PeakDelayEstimate,
    context: AcquisitionContext,
    *,
    allow_unstable: bool = False,
    path_policy_version: str = DELAY_PATH_POLICY,
) -> CalibrationCompatibility:
    """通常校正と再検証済みD044候補で共有する条件照合。

    allow_unstableはcalibration_policyが候補の全条件を再検証した後だけ使用する。
    公開の厳格APIは既定Falseを維持し、構成等の不適合理由を文字列で削除しない。
    """
    if not isinstance(calibration, LoopbackCalibration):
        raise TypeError("calibration must be a LoopbackCalibration")
    if not isinstance(estimate, PeakDelayEstimate):
        raise TypeError("estimate must be a PeakDelayEstimate")
    if not isinstance(context, AcquisitionContext):
        raise TypeError("context must be an AcquisitionContext")
    _validate_path_policy(path_policy_version)
    if path_policy_version == LEGACY_PATH_POLICY:
        _require_legacy_gains(context.path)
        if calibration.context is not None:
            _require_legacy_gains(calibration.context.path)
    reasons = list(_estimate_reasons(estimate))
    notices = list(calibration.notices)
    if not calibration.can_reference and not (allow_unstable and calibration.status == "unstable"):
        reasons.append(f"calibration_{calibration.status}")
        reasons.extend(calibration.reasons)
    path_difference = False
    if calibration.context is None or calibration.analysis_signature is None:
        reasons.append("missing_calibration_reference")
    else:
        if context.block_id != calibration.context.block_id:
            reasons.append("block_mismatch")
        if context.configuration != calibration.context.configuration:
            reasons.append("configuration_mismatch")
        if _analysis_signature(estimate) != calibration.analysis_signature:
            reasons.append("analysis_mismatch")
        if any(context.stream_id == trial.context.stream_id for trial in calibration.trials):
            reasons.append("acoustic_stream_reuses_loopback")
        path_difference = _path_for_delay(context.path, path_policy_version) != _path_for_delay(
            calibration.context.path, path_policy_version
        )
        if path_difference:
            notices.append("path_difference_reference_only")
        reference = next(
            trial
            for trial in calibration.trials
            if trial.trial_id == calibration.reference_trial_id
        )
        if estimate.config != reference.estimate.config:
            notices.append("acoustic_search_differs")
    if not context.restart_verified:
        notices.append("restart_unverified")
    return CalibrationCompatibility(
        can_apply=not reasons,
        reasons=tuple(dict.fromkeys(reasons)),
        path_difference=path_difference,
        notices=tuple(dict.fromkeys(notices)),
    )
