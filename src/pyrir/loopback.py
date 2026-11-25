"""事前ループバックの録再・原保存・IR解析を接続する。

各回の原録音を先に独立した正本へ保存する。途中で停止したセッションは
成功に変えず、未実施回数・部分録音・失敗段階を残す。session.json は進行の
索引であり、数値正本は trial-NNN と result の既存JSON＋NPY bundleである。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections import Counter
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pyrir._loopback_context import LoopbackSetup, build_loopback_context
from pyrir._storage_io import _directory_chain, _open_member
from pyrir.acquisition import AcquisitionConfig, AcquisitionControl, _validate_request, acquire
from pyrir.audio_devices import AudioInventory, AudioSelection
from pyrir.calibration import (
    DELAY_PATH_POLICY,
    LEGACY_PATH_POLICY,
    OPTIONAL_GAIN_KEYS,
    LoopbackCalibration,
    LoopbackTrial,
    summarize_loopback,
)
from pyrir.calibration_policy import (
    INITIAL_TRIALS,
    MAXIMUM_TRIALS,
    BoundedCalibrationAssessment,
    assess_bounded_loopback,
)
from pyrir.config import CalibrationConfig, DelayConfig, InverseConfig, MeasurementConfig
from pyrir.delay import PeakDelayEstimate, estimate_peak_delay
from pyrir.inverse import InverseDesign, design_inverse, estimate_impulse_response
from pyrir.storage import (
    OperationFailure,
    Recording,
    RecordMetadata,
    StorageError,
    StorageResourceError,
    StoredExcitation,
    _destination,
    _provenance,
    _timestamp,
    _uuid,
    load_bundle,
    save_bundle,
)

_SESSION_LIMIT = 16 * 2**20
_FORMAT = "pyrir-loopback-session"
_VERSION = "1.2.0"
_LEGACY_VERSIONS = ("1.0.0", "1.1.0")


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _failure(stage: str, error: BaseException, inputs=()) -> OperationFailure:
    if isinstance(error, Exception):
        result = OperationFailure.from_exception(stage, error, inputs=tuple(inputs))
    else:
        result = OperationFailure(
            stage, type(error).__name__, str(error) or "cancelled", tuple(inputs)
        )
    if getattr(error, "staging_path", None) is not None:
        result = replace(
            result, diagnostics={**result.diagnostics, "staging_path": str(error.staging_path)}
        )
    return result


def _calibration_summary(calibration: LoopbackCalibration | None) -> dict | None:
    if calibration is None:
        return None
    return {
        "calibration_id": calibration.calibration_id,
        "version": calibration.version,
        "status": calibration.status,
        "provisional": calibration.provisional,
        "median_samples": calibration.median_samples,
        "delay_s": calibration.delay_s,
        "range_samples": calibration.range_samples,
        "mad_samples": calibration.mad_samples,
        "sample_std_samples": calibration.sample_std_samples,
        "included_trial_ids": list(calibration.included_trial_ids),
        "exclusions": [
            {"trial_id": item.trial_id, "reasons": list(item.reasons)}
            for item in calibration.exclusions
        ],
        "reasons": list(calibration.reasons),
        "notices": list(calibration.notices),
    }


def _bundle_warnings(bundle) -> list[dict]:
    # artifact IDは各bundle内の識別子なので、索引では保存元も添える。
    return [
        dict(asdict(item), bundle_path=bundle.path.name, bundle_id=bundle.bundle_id)
        for item in bundle.warnings
    ]


def _assessment_summary(assessment: BoundedCalibrationAssessment | None) -> dict | None:
    """長い原配列へ触れず、判定の全スカラー・ID・通知だけを索引へ写す。"""
    if assessment is None:
        return None
    result = {}
    for field in fields(assessment):
        if field.name == "calibration":
            continue
        value = getattr(assessment, field.name)
        result[field.name] = list(value) if isinstance(value, tuple) else value
    return result


@dataclass(frozen=True, slots=True)
class LoopbackAttempt:
    """開始を試みた1回。推定未生成の失敗も録音・段階・理由を保持する。"""

    index: int
    trial_id: str
    status: str
    stage: str
    recording: Recording | None = None
    trial: LoopbackTrial | None = None
    failure: OperationFailure | None = None
    raw_bundle_path: Path | None = None
    raw_bundle_id: str | None = None
    raw_record_id: str | None = None

    def to_dict(self) -> dict:
        context = None if self.recording is None else self.recording.acquisition["context"]
        return {
            "index": self.index,
            "trial_id": self.trial_id,
            "status": self.status,
            "stage": self.stage,
            "stream_id": None if context is None else context.stream_id,
            "acquisition_status": None
            if self.recording is None
            else self.recording.acquisition["status"],
            "captured_samples": 0
            if self.recording is None or self.recording.samples is None
            else self.recording.samples.size,
            "raw_bundle": None
            if self.raw_bundle_path is None
            else {
                "path": self.raw_bundle_path.name,
                "bundle_id": self.raw_bundle_id,
                "record_id": self.raw_record_id,
            },
            "estimate_status": None if self.trial is None else self.trial.estimate.status,
            "lag_samples": None if self.trial is None else self.trial.estimate.lag_samples,
            "failure": None
            if self.failure is None
            else {
                "operation": self.failure.operation,
                "error_type": self.failure.error_type,
                "message": self.failure.message,
            },
        }


@dataclass(frozen=True, slots=True)
class LoopbackRunResult:
    path: Path
    status: str
    calibration: LoopbackCalibration | None
    calibration_bundle_path: Path | None
    calibration_record_id: str | None
    block_id: str
    planned_trials: int
    attempts: tuple[LoopbackAttempt, ...]
    reasons: tuple[str, ...]
    warnings: tuple[dict, ...]
    bounded: bool = False
    assessment: BoundedCalibrationAssessment | None = None
    assessment_record_id: str | None = None
    initial_bundle: dict | None = None

    def to_dict(self) -> dict:
        calibration = self.calibration
        result = {
            "path": str(self.path),
            "status": self.status,
            "block_id": self.block_id,
            "planned_trials": self.planned_trials,
            "attempted_trials": len(self.attempts),
            "analyzed_trials": sum(attempt.trial is not None for attempt in self.attempts),
            "not_run_trials": self.planned_trials - len(self.attempts),
            "included_trials": 0 if calibration is None else calibration.valid_count,
            "attempts": [attempt.to_dict() for attempt in self.attempts],
            "calibration": _calibration_summary(calibration),
            "calibration_bundle_path": None
            if self.calibration_bundle_path is None
            else str(self.calibration_bundle_path),
            "calibration_record_id": self.calibration_record_id,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
        }
        # 従来経路のJSON構造は変更せず、明示した上限付き経路だけへ加える。
        if self.bounded:
            result["bounded"] = {
                "initial_bundle": deepcopy(self.initial_bundle),
                "assessment_record_id": self.assessment_record_id,
                "assessment": _assessment_summary(self.assessment),
            }
        return result


def _atomic_index(path: Path, document: dict) -> None:
    """自分が予約したsession内の索引だけを更新し、既存の数値正本は触らない。"""
    payload = (json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode(
        "utf-8"
    )
    if len(payload) > _SESSION_LIMIT:
        raise StorageResourceError("loopback session index exceeds 16 MiB")
    _directory_chain(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path, prefix=".session-", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path / "session.json")
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _manifest_roots(path: Path) -> list[str]:
    # save_bundleが完成させた直後の正本からIDだけ読む。数値再解析は行わない。
    with _open_member(path, "manifest.json") as stream:
        return json.load(stream)["roots"]


def run_loopback(
    destination,
    excitation: StoredExcitation,
    inventory: AudioInventory,
    selection: AudioSelection,
    *,
    setup: LoopbackSetup,
    calibration_config: CalibrationConfig | None = None,
    acquisition_config: AcquisitionConfig | None = None,
    inverse_config: InverseConfig | None = None,
    delay_config: DelayConfig | None = None,
    enable_asio: bool = False,
    wav: bool = True,
    control: AcquisitionControl | None = None,
    progress: Callable[[dict], None] | None = None,
    excitation_provenance: dict | None = None,
    bounded: bool = False,
) -> LoopbackRunResult:
    """既定5回を独立openで取得し、全試行の原保存後に暫定校正を作る。

    この呼出しは実際に音を出す。各回の原録音を保存してからIR解析する。
    中断・無効取得・clip候補・解析例外・保存失敗後は次の取得を開始しない。
    全予定回の推定が揃う前に停止した場合、校正を偽造せず進行索引と失敗を
    保存する。既定経路は有効な外れ値を除かず、予定回数だけを取得する。

    bounded=TrueはD044の固定上限付き取得を明示選択する。初回5回が全て
    適格かつ範囲超過の場合に限り、その判定と原本を保存してから同じ実x/qで
    固定5回を一度だけ追加する。全体の不安定性を保持し、自動補正は行わない。

    新規フォルダーを予約した後の運用エラーは結果と索引へ記録する。ただし
    索引自体のI/O失敗や2回目の割込みは例外となり、既存の原保存を残す。
    各演算の予算はプロセス全体RSSや実ディスク空き容量の保証ではない。
    """
    calibration_config = CalibrationConfig() if calibration_config is None else calibration_config
    acquisition_config = AcquisitionConfig() if acquisition_config is None else acquisition_config
    inverse_config = InverseConfig() if inverse_config is None else inverse_config
    delay_config = DelayConfig() if delay_config is None else delay_config
    control = AcquisitionControl() if control is None else control
    for item, cls, name in (
        (setup, LoopbackSetup, "setup"),
        (calibration_config, CalibrationConfig, "calibration_config"),
        (inverse_config, InverseConfig, "inverse_config"),
        (delay_config, DelayConfig, "delay_config"),
    ):
        if type(item) is not cls:
            raise TypeError(f"{name} must be {cls.__name__}")
    if progress is not None and not callable(progress):
        raise TypeError("progress must be callable or None")
    if type(bounded) is not bool:
        raise TypeError("bounded must be bool")
    if bounded and calibration_config.repetitions != INITIAL_TRIALS:
        raise ValueError("bounded loopback requires exactly 5 initial repetitions")
    if excitation_provenance is not None and type(excitation_provenance) is not dict:
        raise TypeError("excitation_provenance must be a dictionary or None")
    provenance = deepcopy(excitation_provenance)
    if provenance is not None:
        # 不正な来歴のために録音後初めて保存不能となる事態を避ける。
        _provenance(provenance)
    _validate_request(excitation, inventory, selection, acquisition_config, control, enable_asio)
    path = _destination(destination, wav, "full")
    _directory_chain(path.parent)
    # 呼出し側がreadonlyを解除しても、設計と各回へ渡す実励振の対応を保つ。
    excitation = StoredExcitation(
        excitation.samples,
        excitation.measurement_config,
        excitation.source,
        excitation.sample_counts,
    )
    block_id, calibration_id = str(uuid4()), str(uuid4())
    attempts: list[LoopbackAttempt] = []
    roots: list[object] = [excitation]
    bindings = []
    metadata = [] if provenance is None else [RecordMetadata(excitation, provenance)]
    warnings: list[dict] = []
    reasons: list[str] = []
    calibration = None
    result_bundle = None
    result_bundle_id = None
    calibration_record_id = None
    assessment = None
    assessment_record_id = None
    initial_bundle = None
    planned_trials = calibration_config.repetitions
    status, phase = "running", "preflight"
    retained_bytes = None
    created_at = _now()
    path.mkdir()  # 他のsessionとの競合は存在確認後も拒否する。

    def checkpoint():
        nonlocal phase
        result = LoopbackRunResult(
            path,
            status,
            calibration,
            result_bundle,
            calibration_record_id,
            block_id,
            planned_trials,
            tuple(attempts),
            tuple(reasons),
            tuple(warnings),
            bounded,
            assessment,
            assessment_record_id,
            initial_bundle,
        )
        document = result.to_dict()
        document.pop("path")
        document.pop("calibration_bundle_path")
        document.update(
            format=_FORMAT,
            schema_version=_VERSION,
            created_at=created_at,
            updated_at=_now(),
            setup=setup.to_dict(),
            settings={
                "bounded": bounded,
                "measurement": asdict(excitation.measurement_config),
                "calibration": asdict(calibration_config),
                "acquisition": asdict(acquisition_config),
                "inverse": asdict(inverse_config),
                "delay": asdict(delay_config),
                "selection": selection.to_dict(),
                "wav": wav,
            },
            phase=phase,
            planned_retained_array_bytes=retained_bytes,
            result_bundle=None
            if result_bundle is None
            else {
                "path": "result",
                "bundle_id": result_bundle_id,
                "calibration_record_id": calibration_record_id,
            },
        )
        try:
            _atomic_index(path, document)
        except (OSError, StorageResourceError):
            # 追加開始前の索引保存が失敗した場合も次のstreamを開かず、保存エラーとして返す。
            phase = "save_index"
            raise
        return result

    def notify(stage, index=None):
        if progress is not None:
            progress(
                {
                    "phase": stage,
                    "trial": index,
                    "planned_trials": planned_trials,
                    "path": str(path),
                }
            )

    checkpoint()
    try:
        if control.cancel_requested or control.stop_requested:
            raise KeyboardInterrupt("cancelled before inverse design")
        phase = "design_inverse"
        checkpoint()
        notify(phase)
        design = design_inverse(
            excitation.samples,
            excitation.measurement_config,
            inverse_config,
            recording_samples=excitation.samples.size,
        )
        roots.append(design)
        # 最終正本に全回を保持するため、1回のFFT予算に加えて累積配列を
        # 保守的に見積もる。callback領域・Pythonオブジェクト・RSS全体は別。
        # raw y / raw x / 解析y / 解析に付随する取得y / 全長z を含める。
        per_trial_bytes = 32 * excitation.samples.size + 8 * (
            excitation.samples.size + design.coefficients.size - 1
        )
        # 追加決定後に資源不足が初めて分かることを避け、上限10回を先に見積もる。
        budget_trials = MAXIMUM_TRIALS if bounded else planned_trials
        retained_bytes = budget_trials * per_trial_bytes + sum(
            array.nbytes
            for array in (
                excitation.samples,
                design.excitation,
                design.coefficients,
                design.effective_kernel,
            )
        )
        if retained_bytes > inverse_config.memory_budget_bytes:
            raise StorageResourceError(
                "planned loopback retained arrays exceed inverse memory budget"
            )
        index = 0
        while index < planned_trials:
            index += 1
            if control.cancel_requested or control.stop_requested:
                raise KeyboardInterrupt("cancelled between loopback trials")
            phase = "acquire"
            # callbackへの通知が失敗した場合も、まだ開始していない回を開始済みにしない。
            notify(phase, index)
            if control.cancel_requested or control.stop_requested:
                raise KeyboardInterrupt("cancelled before loopback acquisition")
            attempt = LoopbackAttempt(index, f"trial-{index:03d}", "acquiring", phase)
            attempts.append(attempt)
            checkpoint()
            captured = acquire(
                excitation,
                inventory,
                selection,
                config=acquisition_config,
                control=control,
                enable_asio=enable_asio,
            )
            raw = captured.to_recording()
            roots.append(raw)
            if provenance is not None:
                metadata.append(RecordMetadata(raw.excitation, provenance))
            attempts[-1] = replace(attempt, recording=raw)
            # context生成中の例外でも取得済み列を最終の失敗正本へ保持する。
            context = build_loopback_context(captured, setup, block_id=block_id)
            acquisition = dict(raw.acquisition, context=context)
            raw = replace(raw, acquisition=acquisition)
            roots[-1] = raw
            attempt = replace(attempt, recording=raw, stage="save_raw")
            attempts[-1] = attempt
            phase = "save_raw"
            # 通知や解析で失敗しても取得済みデータを失わないよう、保存を先に行う。
            saved = save_bundle(
                path / attempt.trial_id,
                (raw,),
                wav=wav,
                metadata=()
                if provenance is None
                else (RecordMetadata(raw.excitation, provenance),),
            )
            warnings.extend(_bundle_warnings(saved))
            attempt = replace(
                attempt,
                raw_bundle_path=saved.path,
                raw_bundle_id=saved.bundle_id,
                raw_record_id=saved.root_ids[0],
                status="raw_saved",
            )
            attempts[-1] = attempt
            checkpoint()
            phase = "validate_acquisition"
            attempt = replace(attempt, stage=phase)
            attempts[-1] = attempt
            if captured.status != "valid":
                if captured.outcome == "cancelled":
                    raise KeyboardInterrupt("; ".join(captured.reasons) or "acquisition cancelled")
                raise ValueError("invalid acquisition: " + ("; ".join(raw.acquisition["reasons"])))
            if captured.quality:
                raise ValueError("input_clipping_candidate: stop and inspect the saved recording")
            if bounded and (
                raw.excitation.measurement_config != excitation.measurement_config
                or raw.excitation.samples.dtype != excitation.samples.dtype
                or raw.excitation.samples.shape != excitation.samples.shape
                or memoryview(raw.excitation.samples).cast("B")
                != memoryview(excitation.samples).cast("B")
            ):
                # 取得層が返した実出力列を原保存した後で照合する。異なるxに同じqを
                # 適用してから候補判定することも、変更した実xを捨てることもしない。
                raise ValueError("acquired excitation differs from the bounded block excitation")
            phase = "analyze"
            attempt = replace(attempt, stage=phase)
            attempts[-1] = attempt
            checkpoint()
            notify(phase, index)
            if control.cancel_requested or control.stop_requested:
                raise KeyboardInterrupt("cancelled before loopback analysis")
            response = estimate_impulse_response(raw.samples, design)
            analyzed_recording = Recording(
                samples=response.recording,
                acquired_samples=raw.samples,
                sample_rate_hz=raw.sample_rate_hz,
                excitation=raw.excitation,
                acquisition=raw.acquisition,
                quality=raw.quality,
            )
            bindings.append((response, analyzed_recording))
            roots.append(response)
            estimate = estimate_peak_delay(response, delay_config)
            roots.append(estimate)
            trial = LoopbackTrial(
                trial_id=attempt.trial_id,
                estimate=estimate,
                context=context,
                acquisition_status=captured.status,
                rejection_reasons=captured.reasons,
            )
            if bounded:
                # 追加群が途中で停止して最終校正を作れなくても、生成済みの試行IDと
                # context・推定の対応を正本へ残す。完成時は同じ参照が共有される。
                roots.append(trial)
            attempt = replace(attempt, status="analyzed", trial=trial)
            attempts[-1] = attempt
            checkpoint()
            if estimate.status != "success" and index < planned_trials:
                raise ValueError(f"peak delay unresolved: {estimate.reason}")
            if bounded and INITIAL_TRIALS < index < MAXIMUM_TRIALS:
                phase = "validate_trials"
                # 追加群の途中でも構成変更・重複stream・不適格試行を検知して停止する。
                # ここでは代表候補を早期採用せず、純粋な範囲超過だけなら10回まで続ける。
                partial = summarize_loopback(
                    (item.trial for item in attempts),
                    calibration_id=calibration_id,
                    version=2,
                    config=CalibrationConfig(repetitions=MAXIMUM_TRIALS),
                )
                if partial.exclusions or partial.reasons not in (
                    (),
                    ("stability_range_exceeded",),
                ):
                    detail = [*partial.reasons]
                    detail.extend(
                        f"{item.trial_id}: {', '.join(item.reasons)}" for item in partial.exclusions
                    )
                    raise ValueError("bounded trial eligibility changed: " + "; ".join(detail))
            if bounded and index == INITIAL_TRIALS:
                phase = "assess_initial"
                checkpoint()
                notify(phase, index)
                if control.cancel_requested or control.stop_requested:
                    raise KeyboardInterrupt("cancelled before initial bounded assessment")
                initial = assess_bounded_loopback(
                    (item.trial for item in attempts), calibration_id=calibration_id, version=1
                )
                if initial.status == "additional_trials_required":
                    # 最終判定がまだない状態でも初回判断を失わない。保存例外のinputsにも
                    # この判定を含めるため、先に集約正本のroot候補へ保持する。
                    roots.insert(0, initial)
                    phase = "save_initial"
                    checkpoint()
                    notify(phase, index)
                    if control.cancel_requested or control.stop_requested:
                        raise KeyboardInterrupt("cancelled before initial bounded checkpoint")
                    saved_initial = save_bundle(
                        path / "initial",
                        tuple(roots),
                        wav=wav,
                        recording_sources=tuple(bindings),
                        metadata=tuple(metadata),
                        notes="Initial five bounded loopback trials; retained before additional acquisition.",
                    )
                    warnings.extend(_bundle_warnings(saved_initial))
                    initial_bundle = {
                        "path": "initial",
                        "bundle_id": saved_initial.bundle_id,
                        "assessment_record_id": saved_initial.root_ids[0],
                    }
                    planned_trials = MAXIMUM_TRIALS
                    phase = "additional_trials"
                    checkpoint()  # 第6回の通知・取得より先に追加理由と上限を永続化する。
                    notify(phase, index)
                else:
                    assessment = initial
        phase = "summarize"
        if control.cancel_requested or control.stop_requested:
            raise KeyboardInterrupt("cancelled before calibration summary")
        if bounded:
            if assessment is None:
                assessment = assess_bounded_loopback(
                    (attempt.trial for attempt in attempts),
                    calibration_id=calibration_id,
                    version=2,
                )
            calibration = assessment.calibration
            roots[0:0] = [calibration, assessment]
        else:
            calibration = summarize_loopback(
                (attempt.trial for attempt in attempts),
                calibration_id=calibration_id,
                version=1,
                config=calibration_config,
            )
            roots.insert(0, calibration)
    except (Exception, KeyboardInterrupt) as error:
        status = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
        control.cancel()
        if bounded:
            # 初回5回の判定が生成できても、取消／追加途中失敗を完成校正へ昇格しない。
            calibration = None
            assessment = None
        failure = _failure(phase, error, inputs=tuple(roots))
        roots.append(failure)
        reasons.append(f"{phase}: {type(error).__name__}: {str(error) or 'cancelled'}")
        if attempts and attempts[-1].status != "analyzed":
            attempts[-1] = replace(attempts[-1], status=status, stage=phase, failure=failure)
        elif attempts and phase in ("analyze", "validate_trials"):
            attempts[-1] = replace(attempts[-1], status=status, stage=phase, failure=failure)
    phase = "save_result"
    checkpoint()
    try:
        saved = save_bundle(
            path / "result",
            tuple(roots),
            wav=wav,
            recording_sources=tuple(bindings),
            metadata=tuple(metadata),
            notes="P4.4 pre-only loopback session; original captures are also kept in trial checkpoints.",
        )
        result_bundle, result_bundle_id = saved.path, saved.bundle_id
        if calibration is not None:
            calibration_record_id = saved.root_ids[0]
            if bounded:
                assessment_record_id = saved.root_ids[1]
            status = "completed"
        warnings.extend(_bundle_warnings(saved))
    except (Exception, KeyboardInterrupt) as error:
        status = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
        reasons.append(f"save_result: {type(error).__name__}: {str(error) or 'cancelled'}")
        if getattr(error, "staging_path", None) is not None:
            reasons.append(f"staging_path: {error.staging_path}")
    phase = "finished"
    return checkpoint()


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise StorageError(f"duplicate session key: {key}")
        result[key] = value
    return result


def _keys(value: object, expected: set[str], label: str) -> dict:
    if type(value) is not dict or set(value) != expected:
        raise StorageError(f"invalid {label} fields")
    return value


def _finite_json(value: object, depth=0) -> None:
    if depth > 32:
        raise StorageError("session JSON nesting exceeds 32")
    if type(value) is dict:
        for item in value.values():
            _finite_json(item, depth + 1)
    elif type(value) is list:
        for item in value:
            _finite_json(item, depth + 1)
    elif type(value) is float and not math.isfinite(value):
        raise StorageError("session JSON contains a nonfinite value")


def _check_raw_settings(raw: Recording, document: dict) -> None:
    settings, setup = document["settings"], document["setup"]
    if (
        raw.excitation is None
        or asdict(raw.excitation.measurement_config) != settings["measurement"]
    ):
        raise StorageError("raw measurement settings mismatch")
    try:
        diagnostic = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
        if (
            diagnostic["selection"] != settings["selection"]
            or diagnostic["config"] != settings["acquisition"]
        ):
            raise StorageError("raw acquisition settings mismatch")
        context = raw.acquisition["context"]
        configuration, signal_path = dict(context.configuration), dict(context.path)
        for name in ("driver", "driver_version", "connection_id"):
            if configuration[name] != setup[name]:
                raise StorageError("raw setup declaration mismatch")
        # 校正間の適合判定とは独立に、この取得で実際に申告したゲインも照合する。
        for name in ("input_mode", "dsp", *OPTIONAL_GAIN_KEYS):
            if signal_path.get(name) != setup.get(name):
                raise StorageError("raw loopback path mismatch")
        if json.loads(configuration["buffer"])["driver_setting_declared"] != setup["driver_buffer"]:
            raise StorageError("raw driver buffer declaration mismatch")
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        if isinstance(error, StorageError):
            raise
        raise StorageError(f"invalid raw acquisition diagnostic: {error}") from error


def _capture_fingerprint(recording: Recording, *, acquired: bool = False) -> str:
    """原保存と集約保存の内容を照合する。異なる取得を値で統合はしない。"""
    digest = hashlib.sha256()
    header = {
        "sample_rate_hz": recording.sample_rate_hz,
        "acquisition": recording.acquisition,
        "quality": recording.quality,
        "measurement": None
        if recording.excitation is None
        else asdict(recording.excitation.measurement_config),
    }
    digest.update(json.dumps(header, sort_keys=True, default=asdict, allow_nan=False).encode())
    for array in (
        recording.acquired_samples if acquired else recording.samples,
        None if recording.excitation is None else recording.excitation.samples,
    ):
        if array is None:
            digest.update(b"null")
        else:
            digest.update(str((array.dtype.str, array.shape)).encode())
            digest.update(memoryview(array))
    return digest.hexdigest()


def _session_structure(document: dict) -> bool:
    """旧版は版番号、新版は明示設定から取得方式を検査し、その方式を返す。"""
    legacy = document["schema_version"] in _LEGACY_VERSIONS
    settings = _keys(
        document.get("settings"),
        {"measurement", "calibration", "acquisition", "inverse", "delay", "selection", "wav"}
        | (set() if legacy else {"bounded"}),
        "settings",
    )
    bounded = document["schema_version"] == "1.1.0" if legacy else settings["bounded"]
    if type(bounded) is not bool:
        raise StorageError("invalid bounded protocol setting")
    _keys(
        document,
        {
            "format",
            "schema_version",
            "status",
            "block_id",
            "planned_trials",
            "attempted_trials",
            "analyzed_trials",
            "not_run_trials",
            "included_trials",
            "attempts",
            "calibration",
            "calibration_record_id",
            "reasons",
            "warnings",
            "created_at",
            "updated_at",
            "setup",
            "settings",
            "phase",
            "result_bundle",
            "planned_retained_array_bytes",
        }
        | ({"bounded"} if bounded else set()),
        "session",
    )
    _uuid(document["block_id"], "session.block_id")
    for name in ("created_at", "updated_at"):
        _timestamp(document[name], name)
    for name in (
        "planned_trials",
        "attempted_trials",
        "analyzed_trials",
        "not_run_trials",
        "included_trials",
    ):
        if type(document[name]) is not int or document[name] < 0:
            raise StorageError(f"invalid {name}")
    count, attempts = document["planned_trials"], document["attempts"]
    if count < 1 or type(attempts) is not list or len(attempts) > count:
        raise StorageError("invalid loopback session counts")
    if document["attempted_trials"] != len(attempts) or document["not_run_trials"] != count - len(
        attempts
    ):
        raise StorageError("inconsistent loopback session counts")
    if document["status"] not in ("running", "completed", "failed", "cancelled"):
        raise StorageError("invalid loopback session status")
    if type(document["reasons"]) is not list or any(
        type(v) is not str for v in document["reasons"]
    ):
        raise StorageError("invalid loopback session reasons")
    if type(document["warnings"]) is not list or any(
        type(v) is not dict for v in document["warnings"]
    ):
        raise StorageError("invalid loopback session warnings")
    if type(document["phase"]) is not str or not document["phase"]:
        raise StorageError("invalid loopback session phase")
    retained = document["planned_retained_array_bytes"]
    if retained is not None and (type(retained) is not int or retained < 1):
        raise StorageError("invalid planned retained array budget")
    try:
        LoopbackSetup.from_dict(document["setup"], require_gains=legacy)
        for name, cls in (
            ("measurement", MeasurementConfig),
            ("calibration", CalibrationConfig),
            ("acquisition", AcquisitionConfig),
            ("inverse", InverseConfig),
            ("delay", DelayConfig),
            ("selection", AudioSelection),
        ):
            _keys(settings[name], {item.name for item in fields(cls)}, f"settings.{name}")
            cls(**settings[name])
    except (ValueError, TypeError) as error:
        raise StorageError(f"invalid loopback settings: {error}") from error
    requested_count = INITIAL_TRIALS if bounded else count
    if (
        type(settings["wav"]) is not bool
        or settings["calibration"]["repetitions"] != requested_count
    ):
        raise StorageError("inconsistent loopback settings")
    analyzed = 0
    for index, attempt in enumerate(attempts, 1):
        _keys(
            attempt,
            {
                "index",
                "trial_id",
                "status",
                "stage",
                "stream_id",
                "acquisition_status",
                "captured_samples",
                "raw_bundle",
                "estimate_status",
                "lag_samples",
                "failure",
            },
            "attempt",
        )
        if (
            type(attempt["index"]) is not int
            or attempt["index"] != index
            or attempt["trial_id"] != f"trial-{index:03d}"
        ):
            raise StorageError("invalid loopback attempt sequence")
        if attempt["status"] not in ("acquiring", "raw_saved", "analyzed", "failed", "cancelled"):
            raise StorageError("invalid loopback attempt status")
        if attempt["acquisition_status"] not in (None, "valid", "invalid"):
            raise StorageError("invalid acquisition status")
        if type(attempt["captured_samples"]) is not int or attempt["captured_samples"] < 0:
            raise StorageError("invalid captured sample count")
        if attempt["estimate_status"] is not None:
            if type(attempt["estimate_status"]) is not str or not attempt["estimate_status"]:
                raise StorageError("invalid estimate status")
            analyzed += 1
        lag = attempt["lag_samples"]
        if lag is not None and (type(lag) not in (int, float) or not math.isfinite(lag)):
            raise StorageError("invalid estimated lag")
        if (attempt["estimate_status"] == "success") != (lag is not None):
            raise StorageError("inconsistent estimated lag/status")
        if attempt["status"] == "analyzed" and attempt["estimate_status"] is None:
            raise StorageError("analyzed trial has no estimate")
        reference = attempt["raw_bundle"]
        if reference is not None:
            _keys(reference, {"path", "bundle_id", "record_id"}, "raw reference")
            if reference["path"] != attempt["trial_id"] or type(reference["record_id"]) is not str:
                raise StorageError("invalid raw bundle reference")
            _uuid(reference["bundle_id"], "raw.bundle_id")
        elif attempt["status"] in ("raw_saved", "analyzed"):
            raise StorageError("completed raw checkpoint reference is missing")
    if analyzed != document["analyzed_trials"]:
        raise StorageError("inconsistent analyzed trial count")
    reference = document["result_bundle"]
    if reference is not None:
        _keys(reference, {"path", "bundle_id", "calibration_record_id"}, "result reference")
        if reference["path"] != "result":
            raise StorageError("invalid result bundle reference")
        _uuid(reference["bundle_id"], "result.bundle_id")
        if reference["calibration_record_id"] != document["calibration_record_id"]:
            raise StorageError("inconsistent calibration reference")
    elif document["calibration_record_id"] is not None:
        raise StorageError("calibration record lacks result bundle")
    record_id = document["calibration_record_id"]
    if record_id is not None and type(record_id) is not str:
        raise StorageError("invalid calibration record ID")
    calibration = document["calibration"]
    if calibration is None:
        if record_id is not None or document["included_trials"] != 0:
            raise StorageError("calibration count/reference without calibration")
    elif type(calibration) is not dict or analyzed != count:
        raise StorageError("calibration requires all planned estimates")
    elif (
        type(calibration.get("included_trial_ids")) is not list
        or len(calibration["included_trial_ids"]) != document["included_trials"]
    ):
        raise StorageError("inconsistent included trial count")
    if document["status"] == "completed" and (
        reference is None
        or record_id is None
        or analyzed != count
        or calibration is None
        or any(attempt["status"] != "analyzed" for attempt in attempts)
        or document["reasons"]
    ):
        raise StorageError("completed session requires all planned trials and saved calibration")
    if bounded:
        from pyrir._loopback_bounded_reader import validate_bounded_structure

        validate_bounded_structure(document)
    return bounded


def load_loopback_session(path) -> dict:
    """進行索引と参照する子正本を検査する。途中状態を完了に変更しない。"""
    path = Path(os.path.abspath(os.fspath(path)))
    _directory_chain(path)
    with _open_member(path, "session.json") as stream:
        payload = stream.read(_SESSION_LIMIT + 1)
    if len(payload) > _SESSION_LIMIT:
        raise StorageResourceError("loopback session index exceeds 16 MiB")
    try:
        document = json.loads(
            payload,
            object_pairs_hook=_unique_pairs,
            parse_constant=lambda value: (_ for _ in ()).throw(
                StorageError(f"nonfinite session value: {value}")
            ),
        )
    except (ValueError, UnicodeError, RecursionError) as error:
        raise StorageError(f"invalid session JSON: {error}") from error
    if (
        type(document) is not dict
        or document.get("format") != _FORMAT
        or document.get("schema_version") not in (*_LEGACY_VERSIONS, _VERSION)
    ):
        raise StorageError("unsupported loopback session format/version")
    _finite_json(document)
    bounded = _session_structure(document)
    path_policy = (
        DELAY_PATH_POLICY if document["schema_version"] == _VERSION else LEGACY_PATH_POLICY
    )
    attempts = document["attempts"]
    warnings = []
    raw_contexts = {}
    raw_fingerprints = Counter()
    raw_by_trial = {}
    for attempt in attempts:
        reference = attempt["raw_bundle"]
        if reference is None:
            continue
        bundle = load_bundle(path / reference["path"])
        if bundle.bundle_id != reference["bundle_id"]:
            raise StorageError("referenced loopback bundle ID mismatch")
        raw = bundle.records.get(reference["record_id"])
        if not isinstance(raw, Recording) or reference["record_id"] not in bundle.manifest["roots"]:
            raise StorageError("referenced raw recording is missing")
        context = raw.acquisition["context"]
        if context is None or context.block_id != document["block_id"]:
            raise StorageError("raw recording block mismatch")
        _check_raw_settings(raw, document)
        if (
            context.stream_id != attempt["stream_id"]
            or raw.acquisition["status"] != attempt["acquisition_status"]
            or (0 if raw.samples is None else raw.samples.size) != attempt["captured_samples"]
        ):
            raise StorageError("raw recording summary mismatch")
        raw_contexts[attempt["trial_id"]] = context
        fingerprint = _capture_fingerprint(raw)
        raw_fingerprints[fingerprint] += 1
        raw_by_trial[attempt["trial_id"]] = fingerprint
        warnings.extend(_bundle_warnings(bundle))
    reference = document["result_bundle"]
    final_bundle = None
    if reference is not None:
        bundle = load_bundle(path / "result")
        final_bundle = bundle
        if bundle.bundle_id != reference["bundle_id"]:
            raise StorageError("referenced loopback bundle ID mismatch")
        if not bounded and any(
            isinstance(value, BoundedCalibrationAssessment) for value in bundle.records.values()
        ):
            raise StorageError("ordinary session cannot discard bounded assessment history")
        for value in bundle.records.values():
            if (
                isinstance(value, InverseDesign)
                and asdict(value.inverse_config) != document["settings"]["inverse"]
            ):
                raise StorageError("saved inverse settings mismatch")
            if (
                isinstance(value, PeakDelayEstimate)
                and asdict(value.config) != document["settings"]["delay"]
            ):
                raise StorageError("saved delay settings mismatch")
        final_fingerprints = Counter(
            _capture_fingerprint(value) for value in bundle.roots if isinstance(value, Recording)
        )
        if raw_fingerprints - final_fingerprints:
            raise StorageError("result bundle does not retain original raw checkpoints")
        record_id = reference["calibration_record_id"]
        calibration = bundle.records.get(record_id)
        if record_id is not None and (
            not isinstance(calibration, LoopbackCalibration)
            or record_id not in bundle.manifest["roots"]
        ):
            raise StorageError("referenced calibration is missing")
        if record_id is not None:
            if calibration.path_policy_version != path_policy:
                raise StorageError("calibration path policy differs from session version")
            if (
                _calibration_summary(calibration) != document["calibration"]
                or calibration.valid_count != document["included_trials"]
            ):
                raise StorageError("calibration summary mismatch")
            if (
                (not bounded and asdict(calibration.config) != document["settings"]["calibration"])
                or calibration.config.repetitions != document["planned_trials"]
                or len(calibration.trials) != len(attempts)
            ):
                raise StorageError("calibration trial count mismatch")
            for trial, attempt in zip(calibration.trials, attempts, strict=True):
                if (
                    trial.trial_id != attempt["trial_id"]
                    or trial.context != raw_contexts.get(trial.trial_id)
                    or trial.estimate.status != attempt["estimate_status"]
                    or trial.estimate.lag_samples != attempt["lag_samples"]
                    or trial.acquisition_status != attempt["acquisition_status"]
                ):
                    raise StorageError("calibration trial summary mismatch")
        warnings.extend(_bundle_warnings(bundle))
    if bounded:
        from pyrir._loopback_bounded_reader import verify_bounded_checkpoints

        warnings.extend(
            verify_bounded_checkpoints(path, document, raw_by_trial, final_bundle, path_policy)
        )
    document["bundle_warnings"] = warnings
    document["calibration_verified"] = (
        reference is not None and document["calibration_record_id"] is not None
    )
    return document
