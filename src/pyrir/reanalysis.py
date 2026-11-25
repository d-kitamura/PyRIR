"""保存した数値結果の明示的な再解析。録再や励振の再生成は行わない。

対象recordの親を同じ順序で再計算し、保存時の設定を既定として引き継ぐ。
既存qを再適用する場合と、保存した実励振からqを設計し直す場合を区別する。
新しい結果と操作記録は元bundleを保持した別の保存先へ書き出す。
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pyrir._reanalysis_comparison import compare_results
from pyrir.analysis import FrequencyResponse, frequency_response
from pyrir.calibration import (
    DELAY_PATH_POLICY,
    LoopbackCalibration,
    LoopbackTrial,
    summarize_loopback,
)
from pyrir.calibration_policy import (
    BOUNDED_METHOD_VERSION,
    BoundedCalibrationAssessment,
    assess_existing_loopback,
)
from pyrir.config import DelayConfig, InverseConfig, IRWindowConfig, SpectrumConfig
from pyrir.correction import (
    CorrectedFrequencyResponse,
    DelayCorrection,
    apply_delay_correction,
    correct_frequency_response,
)
from pyrir.delay import PeakDelayEstimate, estimate_peak_delay
from pyrir.inverse import (
    ImpulseResponse,
    InverseDesign,
    design_inverse,
    estimate_impulse_response,
)
from pyrir.storage import (
    AnalysisRun,
    LoadedBundle,
    OperationFailure,
    Recording,
    RecordMetadata,
    SaveResult,
    _current_producer,
    save_derived_bundle,
)
from pyrir.windowing import IRView, prepare_impulse_response

_SUPPORTED = (
    InverseDesign,
    ImpulseResponse,
    IRView,
    FrequencyResponse,
    PeakDelayEstimate,
    LoopbackTrial,
    LoopbackCalibration,
    BoundedCalibrationAssessment,
    DelayCorrection,
    CorrectedFrequencyResponse,
)
_CONFIGS = {
    InverseDesign: ("inverse_config", InverseConfig),
    IRView: ("window_config", IRWindowConfig),
    FrequencyResponse: ("spectrum_config", SpectrumConfig),
    PeakDelayEstimate: ("delay_config", DelayConfig),
}


@dataclass(frozen=True, slots=True)
class ReanalysisResult:
    """完了した派生結果または失敗と、取得情報を失わず保存するための参照。"""

    source: LoadedBundle
    run: AnalysisRun
    metadata: tuple[RecordMetadata, ...]
    recording_sources: tuple[tuple[ImpulseResponse, Recording], ...]

    def save(
        self,
        destination: str | Path,
        *,
        wav: bool = True,
        ir_wav_format: str = "full",
        notes: str | None = None,
    ) -> SaveResult:
        """元データを含めて新規保存する。数値失敗も保存できるが成功へ変えない。"""
        # 利用者が明示選択した最終結果だけを追加rootとする。これにより
        # IRViewを選んだ場合はそのWAVも書けるが、全中間窓を自動出力しない。
        roots = (self.run,)
        if self.run.status == "success":
            roots += (self.run.outputs[-1],)
        return save_derived_bundle(
            destination,
            self.source,
            roots,
            wav=wav,
            ir_wav_format=ir_wav_format,
            notes=notes,
            metadata=self.metadata,
            recording_sources=self.recording_sources,
        )


def _parents(value: object) -> tuple[object, ...]:
    # 補正の親校正は再計算しない。再集計は校正record自体を選ぶ別操作である。
    match value:
        case InverseDesign():
            return ()
        case ImpulseResponse():
            return (value.design,)
        case IRView() | PeakDelayEstimate():
            return (value.source,)
        case FrequencyResponse():
            return (value.view,)
        case LoopbackTrial():
            return (value.estimate,)
        case LoopbackCalibration():
            return value.trials
        case BoundedCalibrationAssessment():
            return (value.calibration,)
        case DelayCorrection():
            return (value.view, value.estimate)
        case CorrectedFrequencyResponse():
            return (value.response, value.correction)
    raise ValueError(f"unsupported reanalysis target: {type(value).__name__}")


def _ordered_nodes(target: object) -> list[object]:
    result, seen = [], set()

    def visit(value: object) -> None:
        if id(value) in seen:
            return
        seen.add(id(value))
        for parent in _parents(value):
            visit(parent)
        result.append(value)

    visit(target)
    return result


def _merge_config(saved: object, override: object, expected: type) -> object:
    if override is None:
        return saved
    if type(override) is dict:
        try:
            return replace(saved, **override)
        except TypeError as exc:
            raise ValueError(f"invalid {expected.__name__} override: {exc}") from exc
    if type(override) is not expected:
        raise ValueError(f"expected {expected.__name__} or partial dictionary")
    return override


def _input_fingerprints(bundle: LoadedBundle) -> dict:
    """計算前の正本payloadを記録。再計算誤差と保存ビットの照合を混ぜない。"""
    fingerprints = {}
    for key, array in bundle.arrays.items():
        digest = hashlib.sha256()
        for start in range(0, array.size, 65536):
            digest.update(array[start : start + 65536].tobytes())
        fingerprints[key] = {
            "dtype": array.dtype.str,
            "shape": list(array.shape),
            "payload_sha256": digest.hexdigest(),
        }
    return fingerprints


class _UnresolvedPeak(RuntimeError):
    """数値関数が返す未確定結果も保持し、操作全体を成功とは表示しない。"""


class _Replay:
    def __init__(self, bundle, nodes, configs, inverse_mode, selected_calibration, settings):
        self.bundle = bundle
        self.nodes = nodes
        self.configs = configs
        self.inverse_mode = inverse_mode
        self.selected_calibration = selected_calibration
        self.settings = settings
        self.ids = {id(value): key for key, value in bundle.records.items()}
        self.raw = {record["id"]: record for record in bundle.manifest["records"]}
        self.memo: dict[int, object] = {}
        self.outputs: list[object] = []
        self.metadata: list[RecordMetadata] = []
        self.recording_sources: list[tuple[ImpulseResponse, Recording]] = []
        self.comparisons: dict[str, Any] = {}
        self.stage = "prepare"

    def provenance(self, original: object) -> dict:
        return {
            "origin": "computed",
            "processed_at": self.settings["processed_at"],
            "software": self.settings["software"],
            "source_bundle_id": self.bundle.bundle_id,
            "source_record_id": self.ids[id(original)],
        }

    def get(self, original):
        return self.memo[id(original)]

    def compute(self, original):
        record = self.raw[self.ids[id(original)]]
        config = self.configs.get(id(original))
        match original:
            case InverseDesign():
                if self.inverse_mode == "reuse_inverse":
                    return original
                # 保存された実出力float32を使う。理想式から再生成しない。
                excitation = self.bundle.records[record["excitation_id"]]
                return design_inverse(
                    excitation.samples,
                    original.measurement_config,
                    config,
                    recording_samples=original.planned_recording_samples,
                )
            case ImpulseResponse():
                recording = self.bundle.records[record["recording_id"]]
                result = estimate_impulse_response(recording.samples, self.get(original.design))
                self.recording_sources.append((result, recording))
                return result
            case IRView():
                return prepare_impulse_response(self.get(original.source), config)
            case FrequencyResponse():
                return frequency_response(self.get(original.view), config)
            case PeakDelayEstimate():
                return estimate_peak_delay(self.get(original.source), config)
            case LoopbackTrial():
                return replace(original, estimate=self.get(original.estimate))
            case LoopbackCalibration():
                version = 1 + max(
                    value.version
                    for value in self.bundle.records.values()
                    if isinstance(value, LoopbackCalibration)
                    and value.calibration_id == original.calibration_id
                )
                return summarize_loopback(
                    (self.get(trial) for trial in original.trials),
                    calibration_id=original.calibration_id,
                    version=version,
                    config=original.config,
                )
            case BoundedCalibrationAssessment():
                # 親校正が全試行を再解析して一度だけ版を増やす。この段階は
                # 同じ新親を判定するだけで、群の再集計・再度の版増加はしない。
                return assess_existing_loopback(self.get(original.calibration))
            case DelayCorrection():
                calibration, assessment = original.calibration, original.assessment
                if isinstance(self.selected_calibration, BoundedCalibrationAssessment):
                    assessment = self.selected_calibration
                    calibration = assessment.calibration
                elif self.selected_calibration is not None:
                    # 裸の校正への明示変更に、元の代表候補を暗黙に持ち越さない。
                    calibration, assessment = self.selected_calibration, None
                return apply_delay_correction(
                    self.get(original.view),
                    self.get(original.estimate),
                    calibration,
                    original.context,
                    assessment=assessment,
                )
            case CorrectedFrequencyResponse():
                return correct_frequency_response(
                    self.get(original.response),
                    self.get(original.correction),
                )
        raise ValueError("unsupported reanalysis target")

    def run(self):
        for original in self.nodes:
            record_id = self.ids[id(original)]
            self.stage = f"{record_id}:{type(original).__name__}"
            result = self.compute(original)
            self.memo[id(original)] = result
            # 再利用したqは親として参照され、計算したと偽るmetadataを付けない。
            if result is not original:
                self.outputs.append(result)
                self.metadata.append(RecordMetadata(result, self.provenance(original)))
            self.comparisons[record_id] = compare_results(original, result)
            self.settings["completed_steps"].append(self.stage)
            if (
                isinstance(result, PeakDelayEstimate)
                and result.status != "success"
                and isinstance(self.nodes[-1], (PeakDelayEstimate, LoopbackTrial))
            ):
                raise _UnresolvedPeak(f"peak delay is {result.status}: {result.reason}")
        # q再利用そのものを対象にした場合にも明示的な出力参照を残す。
        target = self.get(self.nodes[-1])
        if not self.outputs or self.outputs[-1] is not target:
            self.outputs.append(target)


def reanalyze(
    bundle: LoadedBundle,
    record_id: str,
    *,
    inverse_mode: str = "reuse_inverse",
    inverse_config: InverseConfig | dict | None = None,
    window_config: IRWindowConfig | dict | None = None,
    spectrum_config: SpectrumConfig | dict | None = None,
    delay_config: DelayConfig | dict | None = None,
    calibration_record_id: str | None = None,
) -> ReanalysisResult:
    """保存recordを再解析する。部分dictは保存設定へ上書きし、未指定値は継承。

    対象と無関係な設定・不正な設定は計算前にValueErrorで拒否する。
    計算中の数値・資源・校正不適合の失敗はrun.failureへ残す。
    校正またはD044判定recordの再解析は全試行を再計算し、校正版を一度増やす。
    補正recordの再解析は選択した校正・D044判定をそのまま照合し、校正の
    再集計・判定の取り直し・別校正への代替を暗黙に行わない。
    calibration_record_idは保存済み校正またはD044判定を明示選択できる。
    """
    if not isinstance(bundle, LoadedBundle):
        raise TypeError("bundle must be a LoadedBundle")
    if not isinstance(record_id, str) or record_id not in bundle.records:
        raise ValueError(f"unknown record ID: {record_id!r}")
    if inverse_mode not in ("reuse_inverse", "redesign_inverse"):
        raise ValueError("inverse_mode must be reuse_inverse or redesign_inverse")
    if inverse_config is not None and inverse_mode != "redesign_inverse":
        raise ValueError("inverse_config requires explicit redesign_inverse")
    target = bundle.records[record_id]
    if type(target) not in _SUPPORTED:
        raise ValueError(f"unsupported reanalysis target: {type(target).__name__}")
    nodes = _ordered_nodes(target)
    overrides = {
        "inverse_config": inverse_config,
        "window_config": window_config,
        "spectrum_config": spectrum_config,
        "delay_config": delay_config,
    }
    for kind, (name, _) in _CONFIGS.items():
        if overrides[name] is not None and not any(type(node) is kind for node in nodes):
            raise ValueError(f"{name} does not apply to this target")
    calibration = None
    if calibration_record_id is not None:
        if not isinstance(calibration_record_id, str):
            raise ValueError("calibration_record_id must be a record ID")
        calibration = bundle.records.get(calibration_record_id)
        if not isinstance(calibration, (LoopbackCalibration, BoundedCalibrationAssessment)):
            raise ValueError(
                "calibration_record_id must select a saved LoopbackCalibration "
                "or BoundedCalibrationAssessment"
            )
        if not any(isinstance(node, DelayCorrection) for node in nodes):
            raise ValueError("calibration selection requires a correction target")
    configs, config_snapshot = {}, {}
    ids = {id(value): key for key, value in bundle.records.items()}
    for node in nodes:
        if type(node) in _CONFIGS:
            name, config_type = _CONFIGS[type(node)]
            saved = node.inverse_config if isinstance(node, InverseDesign) else node.config
            config = _merge_config(saved, overrides[name], config_type)
            configs[id(node)] = config
            config_snapshot[ids[id(node)]] = {"kind": name, "value": asdict(config)}
    settings = {
        "target_record_id": record_id,
        "inverse_mode": inverse_mode,
        "calibration_record_id": calibration_record_id,
        "processed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "software": _current_producer(),
        "source_bundle_id": bundle.bundle_id,
        "source_bundle_producer": bundle.manifest["producer"],
        "source_processing_software": {
            record["id"]: record["provenance"]["software"]
            for record in bundle.manifest["records"]
            if record["id"] in config_snapshot
        },
        "input_arrays": _input_fingerprints(bundle),
        "effective_configs": config_snapshot,
        "planned_steps": [f"{ids[id(node)]}:{type(node).__name__}" for node in nodes],
        "completed_steps": [],
        "method_versions": {
            "reanalysis": "offline-reanalysis-v1",
            "inverse": "finite-regularized-fir-v1",
            "inverse_acceptance": "inverse-acceptance-v1",
        },
    }
    if any(isinstance(node, (LoopbackCalibration, DelayCorrection)) for node in nodes):
        # 元の記録はそのまま保持し、今回の再集計・補正に適用した経路規則を残す。
        settings["method_versions"]["delay_path"] = DELAY_PATH_POLICY
    if isinstance(calibration, BoundedCalibrationAssessment) or any(
        isinstance(node, BoundedCalibrationAssessment)
        or isinstance(node, DelayCorrection)
        and node.assessment is not None
        for node in nodes
    ):
        settings["method_versions"]["bounded_calibration"] = BOUNDED_METHOD_VERSION
    replay = _Replay(bundle, nodes, configs, inverse_mode, calibration, settings)
    inputs = (target,) if calibration is None else (target, calibration)
    failure = None
    try:
        replay.run()
    except (ValueError, RuntimeError, MemoryError, ArithmeticError) as exc:
        failure = OperationFailure.from_exception(
            replay.stage,
            exc,
            inputs=inputs,
            requested_settings=settings,
        )
    run = AnalysisRun(
        operation=inverse_mode,
        inputs=inputs,
        outputs=tuple(replay.outputs),
        failure=failure,
        settings=settings,
        comparisons=replay.comparisons,
    )
    replay.metadata.append(RecordMetadata(run, replay.provenance(target)))
    if failure is not None:
        replay.metadata.append(RecordMetadata(failure, replay.provenance(target)))
    return ReanalysisResult(bundle, run, tuple(replay.metadata), tuple(replay.recording_sources))
