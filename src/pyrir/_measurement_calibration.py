"""明示選択した校正を音響測定へつなぐ。原IR・原録音は変更しない。

取得前は観測可能な要求設定を照合し、実取得後は報告された時刻条件も含む
既存の適合性検査を使う。差分は主ピーク指標の差で、空気伝搬時間ではない。
"""

from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

import numpy as np

from pyrir._loopback_context import (
    LoopbackSetup,
    configuration_for_request,
    validate_recording_context,
)
from pyrir._storage_io import _open_member
from pyrir._storage_validation import validate_objects
from pyrir._sweep_average import check_average_binding
from pyrir.acquisition import AcquisitionConfig
from pyrir.audio_devices import AudioInventory, AudioSelection, _transport
from pyrir.calibration import (
    DELAY_PATH_POLICY,
    LEGACY_PATH_POLICY,
    AcquisitionContext,
    LoopbackCalibration,
    _array_digest,
    _require_legacy_gains,
    check_calibration_compatibility,
)
from pyrir.calibration_policy import (
    BOUNDED_METHOD_VERSION,
    BoundedCalibrationAssessment,
    _assessment_notices,
    check_bounded_compatibility,
)
from pyrir.config import DelayConfig, InverseConfig, IRWindowConfig, MeasurementConfig
from pyrir.correction import CorrectionError, DelayCorrection, apply_delay_correction
from pyrir.delay import PeakDelayEstimate, estimate_peak_delay
from pyrir.inverse import ImpulseResponse, InverseDesign
from pyrir.loopback import _assessment_summary, _bundle_warnings, _calibration_summary
from pyrir.storage import (
    LoadedBundle,
    OperationFailure,
    Recording,
    StorageError,
    StorageResourceError,
    StoredExcitation,
    _uuid,
    load_bundle,
    save_derived_bundle,
)
from pyrir.windowing import prepare_impulse_response

_MANIFEST_LIMIT = 16 * 2**20
_NEW_METADATA_RESERVE = 2**20


def _json(value) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _snapshot(value):
    return json.loads(_json(value))


def _reference(calibration):
    return next(t for t in calibration.trials if t.trial_id == calibration.reference_trial_id)


def _graph_digest(bundle, record_ids, array_ids):
    """import後に変わる直前出自2項目を除き、全旧recordと配列bitを結び付ける。"""
    digest = hashlib.sha256()
    records = {r["id"]: r for r in bundle.manifest["records"]}
    for identifier in record_ids:
        record = deepcopy(records[identifier])
        record["provenance"].pop("source_bundle_id")
        record["provenance"].pop("source_record_id")
        digest.update(_json(record).encode())
    for identifier in array_ids:
        array = bundle.arrays[identifier]
        digest.update(_json([identifier, array.dtype.str, array.shape]).encode())
        digest.update(memoryview(array).cast("B"))
    return digest.hexdigest()


def _selection_summary(source, calibration, record_id, block_id, graph, assessment=None):
    summary = {
        "source_bundle_id": source.bundle_id,
        "record_id": record_id,
        "continue_block_id": block_id,
        "calibration": _calibration_summary(calibration),
        "reference_context": _snapshot(asdict(calibration.context)),
        "analysis_signature": _snapshot(asdict(calibration.analysis_signature)),
        "reference_delay_config": asdict(_reference(calibration).estimate.config),
        "source_array_bytes": sum(source.arrays[key].nbytes for key in graph["array_ids"]),
        "source_graph": deepcopy(graph),
    }
    if assessment is not None:
        summary["calibration_record_id"] = next(
            key for key, value in source.records.items() if value is calibration
        )
        summary["assessment"] = _assessment_summary(assessment)
    return summary


@dataclass(frozen=True, slots=True, init=False)
class MeasurementCalibration:
    """factoryで読込検査した選択。直接構築せずload_measurement_calibrationを使う。"""

    source: LoadedBundle = field(repr=False)
    calibration: LoopbackCalibration
    assessment: BoundedCalibrationAssessment | None
    record_id: str
    continue_block_id: str
    _summary: str = field(repr=False)
    _manifest: str = field(repr=False)

    def __init__(self, *args, **kwargs) -> None:
        raise TypeError("use load_measurement_calibration to select a saved calibration")

    def to_dict(self) -> dict:
        return json.loads(self._summary)


def load_measurement_calibration(
    bundle_path: str | Path, record_id: str, *, continue_block_id: str
) -> MeasurementCalibration:
    """校正recordと同一ブロック継続の明示宣言を読み込む。録再は開始しない。"""
    if type(record_id) is not str or not record_id:
        raise ValueError("calibration record_id must be a nonempty string")
    if type(continue_block_id) is not str or not continue_block_id.strip():
        raise ValueError("continue_block_id must be explicitly supplied")
    source = load_bundle(bundle_path)
    selected = source.records.get(record_id)
    assessment = selected if type(selected) is BoundedCalibrationAssessment else None
    calibration = assessment.calibration if assessment is not None else selected
    if type(calibration) is not LoopbackCalibration:
        raise ValueError("selected record is not a loopback calibration or bounded assessment")
    if assessment is not None:
        # load_bundleが全試行から候補を検証済み。ここでは明示選択の種別だけを制限する。
        if assessment.status != "representative_candidate":
            raise ValueError("selected assessment is not a representative candidate")
    if (assessment is None and not calibration.can_reference) or calibration.context is None:
        raise ValueError(f"selected calibration cannot be referenced: {calibration.status}")
    if calibration.context.block_id != continue_block_id:
        raise ValueError("continue_block_id differs from the selected calibration block")
    graph = {
        "roots": list(source.manifest["roots"]),
        "record_ids": sorted(source.records),
        "array_ids": sorted(source.arrays),
    }
    graph["sha256"] = _graph_digest(source, graph["record_ids"], graph["array_ids"])
    summary = _selection_summary(
        source, calibration, record_id, continue_block_id, graph, assessment
    )
    validate_measurement_selection(summary)
    instance = object.__new__(MeasurementCalibration)
    for key, value in {
        "source": source,
        "calibration": calibration,
        "assessment": assessment,
        "record_id": record_id,
        "continue_block_id": continue_block_id,
        "_summary": _json(summary),
        "_manifest": _json(source.manifest),
    }.items():
        object.__setattr__(instance, key, value)
    return instance


def _check_selection(selection):
    # LoadedBundleのmanifest・配列は外部参照を持つため、選択時のsnapshotへ
    # 再照合する。校正1件だけでなく失敗試行等を含む元graph全体を移入する。
    if type(selection) is not MeasurementCalibration:
        raise TypeError("calibration_selection must be loaded by load_measurement_calibration")
    source, calibration, assessment = selection.source, selection.calibration, selection.assessment
    selected = calibration if assessment is None else assessment
    if source.records.get(selection.record_id) is not selected:
        raise ValueError("selected calibration object changed")
    if assessment is None:
        if not calibration.can_reference:
            raise ValueError("selected calibration object changed")
    else:
        if (
            assessment.calibration is not calibration
            or assessment.status != "representative_candidate"
        ):
            raise ValueError("selected assessment object changed")
    summary = selection.to_dict()
    graph = summary["source_graph"]
    if (
        _json(source.manifest) != selection._manifest
        or _graph_digest(source, graph["record_ids"], graph["array_ids"]) != graph["sha256"]
    ):
        raise ValueError("loaded calibration source changed after selection")
    validate_objects(source.records)
    if _json(
        _selection_summary(
            source, calibration, selection.record_id, selection.continue_block_id, graph, assessment
        )
    ) != _json(summary):
        raise ValueError("selected calibration metadata changed")


@dataclass(frozen=True, slots=True)
class PreparedMeasurementCalibration:
    selection: MeasurementCalibration
    design: InverseDesign
    setup: LoopbackSetup
    retained_bytes: int
    manifest_estimate: int

    @property
    def selection_summary(self) -> dict:
        return self.selection.to_dict()


def _same_bits(a, b):
    return (
        a.shape == b.shape
        and np.asarray(a, dtype="<f8").tobytes() == np.asarray(b, dtype="<f8").tobytes()
    )


def prepare_measurement_calibration(
    selection: MeasurementCalibration,
    excitation: StoredExcitation,
    inventory: AudioInventory,
    audio_selection: AudioSelection,
    acquisition_config: AcquisitionConfig,
    inverse_config: InverseConfig,
    setup: LoopbackSetup,
) -> PreparedMeasurementCalibration:
    """音出し前に要求構成・実xを照合し、保存した実qをそのまま再使用する。"""
    _check_selection(selection)
    for value, kind, name in (
        (excitation, StoredExcitation, "excitation"),
        (inventory, AudioInventory, "inventory"),
        (audio_selection, AudioSelection, "audio_selection"),
        (acquisition_config, AcquisitionConfig, "acquisition_config"),
        (inverse_config, InverseConfig, "inverse_config"),
        (setup, LoopbackSetup, "setup"),
    ):
        if type(value) is not kind:
            raise TypeError(f"{name} must be {kind.__name__}")
    calibration = selection.calibration
    design = _reference(calibration).estimate.source.design
    if excitation.measurement_config != design.measurement_config or not _same_bits(
        design.excitation, excitation.samples
    ):
        raise ValueError("actual excitation or measurement configuration differs from calibration")
    if inverse_config.regularization_alpha != design.inverse_config.regularization_alpha:
        raise ValueError("inverse regularization differs from calibration")
    if (
        excitation.sample_counts != excitation.measurement_config.sample_counts()
        or excitation.sample_counts.total_samples != excitation.samples.size
    ):
        raise ValueError("excitation sample counts are inconsistent")
    transport = replace(
        _transport(inventory, audio_selection),
        blocksize=acquisition_config.blocksize,
        requested_latency=acquisition_config.latency,
    )
    current = configuration_for_request(
        inventory, audio_selection, acquisition_config, setup, transport
    )
    reference = dict(calibration.context.configuration)
    if (
        reference.get("context_method") != "loopback-acquisition-context-v1"
        or "reported_timing" not in reference
    ):
        raise ValueError("calibration context cannot establish the acquisition request")
    reference.pop("reported_timing")
    if current != reference:
        differences = sorted(
            k for k in current.keys() | reference.keys() if current.get(k) != reference.get(k)
        )
        raise ValueError(
            "calibration acquisition configuration mismatch: " + ", ".join(differences)
        )
    retained = selection.to_dict()["source_array_bytes"]
    if 2 * retained > inverse_config.memory_budget_bytes:
        raise StorageResourceError("selected calibration source exceeds the analysis memory budget")
    # qを再設計しなくても、保存するInverseDesignには過去の設計試行と
    # 実効カーネル計算の見積りが残る。予算だけを下げてその履歴を不正な
    # 状態にしないよう、既存storage validatorと同じ下限を音出し前に検査する。
    kernel_workspace = 64 * design.kernel_fft_length + 32 * (
        design.excitation.size + design.coefficients.size + design.effective_kernel.size
    )
    history_workspace = max(
        kernel_workspace, *(attempt.estimated_workspace_bytes for attempt in design.attempts)
    )
    if history_workspace > inverse_config.memory_budget_bytes:
        raise StorageResourceError(
            f"selected inverse design history requires a memory budget of at least "
            f"{history_workspace} bytes; supplied {inverse_config.memory_budget_bytes} bytes"
        )
    # 既知の元manifestと要求設定に固定余裕を加える。callback診断等の最終量は
    # 保存時の既存16 MiB検査で確認し、余裕を超えたときに原録音を捨てない。
    manifest_estimate = (
        len(selection._manifest.encode())
        + len(_json({"configuration": current, "setup": setup.to_dict()}).encode())
        + _NEW_METADATA_RESERVE
    )
    if manifest_estimate > _MANIFEST_LIMIT:
        raise StorageResourceError(
            "selected calibration and known metadata exceed the 16 MiB child manifest budget"
        )
    design = replace(design, inverse_config=inverse_config)
    return PreparedMeasurementCalibration(selection, design, setup, retained, manifest_estimate)


@dataclass(frozen=True, slots=True)
class MeasurementDelayOutcome:
    summary: dict
    failure: OperationFailure | None


def _estimate_summary(estimate):
    if estimate is None:
        return None
    return {
        "status": estimate.status,
        "reason": estimate.reason,
        "lag_samples": estimate.lag_samples,
        "delay_s": estimate.delay_s,
        "config": asdict(estimate.config),
        "search_start_lag_samples": estimate.search_start_lag_samples,
        "search_stop_lag_samples": estimate.search_stop_lag_samples,
    }


def _failure_summary(failure):
    return (
        None
        if failure is None
        else {
            "operation": failure.operation,
            "error_type": failure.error_type,
            "message": failure.message,
        }
    )


def _delay_summary(
    bundle_id, ids, calibration, estimate, correction, compatibility, failure, assessment=None
):
    summary = {
        "status": "applied" if correction is not None else "unavailable",
        "bundle": {"path": "delay-analysis", "bundle_id": bundle_id},
        "record_ids": ids,
        "estimate": _estimate_summary(estimate),
        "reference": _calibration_summary(calibration),
        "compatibility": None if compatibility is None else asdict(compatibility),
        "residual_delay_samples": None if correction is None else correction.residual_delay_samples,
        "residual_delay_s": None if correction is None else correction.residual_delay_s,
        "failure": _failure_summary(failure),
    }
    if assessment is not None:
        # 全試行のstrict統計をreferenceに残し、選択した代表基準を別項目にする。
        # unavailable時は選択値の記録であって適用成功を示さず、残差はNoneのまま。
        summary.update(
            assessment=_assessment_summary(assessment),
            reference_delay_samples=assessment.representative_samples,
            reference_delay_s=assessment.representative_delay_s,
        )
    return summary


def save_measurement_delay(
    destination: str | Path,
    prepared: PreparedMeasurementCalibration,
    response: ImpulseResponse,
    recording: Recording,
    context: AcquisitionContext,
    delay_config: DelayConfig,
) -> MeasurementDelayOutcome:
    """原IR保存後に呼ぶ。推定・適用不成立も別childへ残し、原IRを捨てない。"""
    if type(prepared) is not PreparedMeasurementCalibration:
        raise TypeError("prepared must be PreparedMeasurementCalibration")
    _check_selection(prepared.selection)
    if (
        type(response) is not ImpulseResponse
        or type(recording) is not Recording
        or type(context) is not AcquisitionContext
        or type(delay_config) is not DelayConfig
    ):
        raise TypeError("invalid acoustic delay analysis inputs")
    if recording.acquisition["status"] != "valid" or recording.acquisition["context"] != context:
        raise ValueError("delay analysis requires the actual valid acoustic acquisition context")
    if not _same_bits(recording.samples, response.recording):
        raise ValueError("delay analysis recording differs from the original IR input")
    estimate = correction = compatibility = failure = None
    calibration = prepared.selection.calibration
    assessment = prepared.selection.assessment
    try:
        estimate = estimate_peak_delay(response, delay_config)
        compatibility = (
            check_calibration_compatibility(calibration, estimate, context)
            if assessment is None
            else check_bounded_compatibility(assessment, estimate, context)
        )
        if not compatibility.can_apply:
            raise CorrectionError(
                "calibration is incompatible: " + "; ".join(compatibility.reasons), compatibility
            )
        if assessment is None:
            correction = apply_delay_correction(
                prepare_impulse_response(response), estimate, calibration, context
            )
        else:
            correction = apply_delay_correction(
                prepare_impulse_response(response),
                estimate,
                calibration,
                context,
                assessment=assessment,
            )
    except (Exception, KeyboardInterrupt) as error:
        inputs = (response if estimate is None else estimate, calibration)
        if assessment is not None:
            inputs += (assessment,)
        if isinstance(error, KeyboardInterrupt):
            failure = OperationFailure(
                "measurement_delay",
                "KeyboardInterrupt",
                str(error) or "cancelled",
                inputs=inputs,
            )
        else:
            failure = OperationFailure.from_exception(
                "measurement_delay",
                error,
                inputs=inputs,
                requested_settings={"delay": asdict(delay_config)},
            )
    roots = tuple(item for item in (estimate, correction, failure) if item is not None)
    saved = save_derived_bundle(
        destination,
        prepared.selection.source,
        roots,
        wav=False,
        recording_sources=((response, recording),),
        notes="P5.3: selected electrical calibration and acoustic peak-delay difference; original samples retained.",
    )
    with _open_member(saved.path, "manifest.json") as stream:
        manifest = json.load(stream)
    added = [r for r in manifest["records"] if r["id"] not in prepared.selection.source.records]
    ids = {
        "calibration": prepared.selection.to_dict().get(
            "calibration_record_id", prepared.selection.record_id
        )
    }
    if assessment is not None:
        ids["assessment"] = prepared.selection.record_id
    for key, kind in (
        ("response", "impulse_response"),
        ("estimate", "peak_delay_estimate"),
        ("correction", "delay_correction"),
        ("failure", "operation_failure"),
    ):
        matches = [r["id"] for r in added if r["kind"] == kind]
        if len(matches) > 1:
            raise StorageError(f"unexpected multiple acoustic {kind} records")
        ids[key] = matches[0] if matches else None
    return MeasurementDelayOutcome(
        _snapshot(
            _delay_summary(
                saved.bundle_id,
                ids,
                calibration,
                estimate,
                correction,
                compatibility,
                failure,
                assessment,
            )
        ),
        failure,
    )


def _keys(value, keys, label):
    if type(value) is not dict or value.keys() != set(keys):
        raise StorageError(f"invalid {label} fields")


def _text_list(value, label, *, unique=False):
    if type(value) is not list or any(type(v) is not str or not v for v in value):
        raise StorageError(f"invalid {label}")
    if unique and len(value) != len(set(value)):
        raise StorageError(f"duplicate {label}")


def _finite(value, label, *, nonnegative=False, nullable=False):
    if nullable and value is None:
        return
    if type(value) is not float or not math.isfinite(value) or nonnegative and value < 0:
        raise StorageError(f"invalid {label}")


def validate_measurement_selection(summary: dict, *, require_legacy_gains: bool = False) -> None:
    """未取得sessionでも選択情報を検査する。外部sourceは再読込しない。"""
    bounded = type(summary) is dict and "assessment" in summary
    _keys(
        summary,
        {
            "source_bundle_id",
            "record_id",
            "continue_block_id",
            "calibration",
            "reference_context",
            "analysis_signature",
            "reference_delay_config",
            "source_array_bytes",
            "source_graph",
        }
        | ({"assessment", "calibration_record_id"} if bounded else set()),
        "calibration selection",
    )
    _uuid(summary["source_bundle_id"], "selected source bundle ID")
    for key in ("record_id", "continue_block_id"):
        if type(summary[key]) is not str or not summary[key].strip():
            raise StorageError(f"invalid selected {key}")
    if type(summary["source_array_bytes"]) is not int or summary["source_array_bytes"] < 0:
        raise StorageError("invalid source array byte count")
    graph = summary["source_graph"]
    _keys(graph, {"roots", "record_ids", "array_ids", "sha256"}, "source graph")
    for key in ("roots", "record_ids", "array_ids"):
        _text_list(graph[key], "source graph IDs", unique=True)
    if (
        not set(graph["roots"]) <= set(graph["record_ids"])
        or summary["record_id"] not in graph["record_ids"]
    ):
        raise StorageError("selected record is absent from source graph")
    if (
        type(graph["sha256"]) is not str
        or len(graph["sha256"]) != 64
        or any(c not in "0123456789abcdef" for c in graph["sha256"])
    ):
        raise StorageError("invalid source graph digest")
    context = summary["reference_context"]
    _keys(context, {f.name for f in fields(AcquisitionContext)}, "selected context")
    for key in ("configuration", "path"):
        if type(context[key]) is not list or any(
            type(v) is not list or len(v) != 2 for v in context[key]
        ):
            raise StorageError("invalid selected context snapshot")
    if type(context["restart_verified"]) is not bool:
        raise StorageError("invalid selected restart verification")
    try:
        restored = AcquisitionContext(
            **dict(
                context,
                configuration=tuple(tuple(v) for v in context["configuration"]),
                path=tuple(tuple(v) for v in context["path"]),
            )
        )
        if require_legacy_gains:
            _require_legacy_gains(restored.path)
        _keys(
            summary["reference_delay_config"],
            {f.name for f in fields(DelayConfig)},
            "reference delay config",
        )
        delay_config = DelayConfig(**summary["reference_delay_config"])
        if _json(asdict(delay_config)) != _json(summary["reference_delay_config"]):
            raise StorageError("noncanonical reference delay settings")
    except (TypeError, ValueError, KeyError) as error:
        raise StorageError(f"invalid selected context/settings: {error}") from error
    if restored.block_id != summary["continue_block_id"]:
        raise StorageError("selected block and reference context disagree")
    if _json(asdict(restored)) != _json(context):
        raise StorageError("noncanonical selected acquisition context")
    reference_configuration = dict(restored.configuration)
    if (
        reference_configuration.get("context_method") != "loopback-acquisition-context-v1"
        or "reported_timing" not in reference_configuration
    ):
        raise StorageError("selected context cannot establish the acquisition request")
    signature = summary["analysis_signature"]
    _keys(
        signature,
        {
            "measurement_config",
            "regularization_alpha",
            "fft_length",
            "offset_samples",
            "excitation_sha256",
            "coefficients_sha256",
            "inverse_method_version",
            "delay_method_version",
        },
        "analysis signature",
    )
    _keys(
        signature["measurement_config"],
        {f.name for f in fields(MeasurementConfig)},
        "signature measurement config",
    )
    config = MeasurementConfig(**signature["measurement_config"])
    if _json(asdict(config)) != _json(signature["measurement_config"]):
        raise StorageError("noncanonical selected measurement settings")
    if type(signature["regularization_alpha"]) is not float:
        raise StorageError("noncanonical selected regularization")
    InverseConfig(regularization_alpha=signature["regularization_alpha"])
    for key in ("fft_length", "offset_samples"):
        if type(signature[key]) is not int or signature[key] < 0:
            raise StorageError("invalid analysis signature size")
    if signature["fft_length"] <= 0 or signature["offset_samples"] * 2 != signature["fft_length"]:
        raise StorageError("invalid inverse design offset")
    for key in ("excitation_sha256", "coefficients_sha256"):
        value = signature[key]
        if (
            type(value) is not str
            or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)
        ):
            raise StorageError("invalid analysis signature digest")
    if (
        signature["inverse_method_version"] != "finite-regularized-fir-v1"
        or signature["delay_method_version"] != "finite-sinc-main-peak-v1"
    ):
        raise StorageError("unsupported selected analysis method")
    calibration = summary["calibration"]
    _keys(
        calibration,
        {
            "calibration_id",
            "version",
            "status",
            "provisional",
            "median_samples",
            "delay_s",
            "range_samples",
            "mad_samples",
            "sample_std_samples",
            "included_trial_ids",
            "exclusions",
            "reasons",
            "notices",
        },
        "selected calibration",
    )
    if (
        type(calibration["calibration_id"]) is not str
        or not calibration["calibration_id"].strip()
        or type(calibration["version"]) is not int
        or calibration["version"] < 1
        or calibration["provisional"] is not True
    ):
        raise StorageError("invalid selected calibration identity")
    allowed_statuses = ("unstable",) if bounded else ("stable_provisional", "insufficient_count")
    if calibration["status"] not in allowed_statuses:
        raise StorageError("selected calibration is not referenceable")
    for key in ("median_samples", "delay_s"):
        _finite(calibration[key], "selected " + key)
    for key in ("range_samples", "mad_samples"):
        _finite(calibration[key], "selected " + key, nonnegative=True)
    _finite(
        calibration["sample_std_samples"], "selected sample_std", nonnegative=True, nullable=True
    )
    if calibration["delay_s"] != calibration["median_samples"] / config.sample_rate_hz:
        raise StorageError("selected delay units disagree")
    for key in ("included_trial_ids", "reasons", "notices"):
        _text_list(calibration[key], "selected " + key, unique=key == "included_trial_ids")
    expected_reasons = ["stability_range_exceeded"] if bounded else []
    if not calibration["included_trial_ids"] or calibration["reasons"] != expected_reasons:
        raise StorageError("invalid referenceable calibration trial summary")
    count = len(calibration["included_trial_ids"])
    if (
        (
            calibration["status"] == "stable_provisional"
            and (count < 5 or calibration["range_samples"] > 0.1)
        )
        or (calibration["status"] == "insufficient_count" and count >= 5)
        or (bounded and (count != 10 or calibration["range_samples"] <= 0.1))
        or (calibration["sample_std_samples"] is None) != (count == 1)
    ):
        raise StorageError("selected calibration count/statistics disagree with its status")
    if type(calibration["exclusions"]) is not list:
        raise StorageError("invalid selected exclusions")
    for exclusion in calibration["exclusions"]:
        _keys(exclusion, {"trial_id", "reasons"}, "selected exclusion")
        if type(exclusion["trial_id"]) is not str or not exclusion["trial_id"]:
            raise StorageError("invalid selected excluded trial ID")
        _text_list(exclusion["reasons"], "selected exclusion reasons")
    if bounded:
        _validate_selected_assessment(summary, config)
    _json(summary)


def _validate_selected_assessment(summary, config):
    """未取得段階の候補snapshotを検査。保存childでは全試行からの再検証も行う。"""
    assessment, calibration = summary["assessment"], summary["calibration"]
    _keys(
        assessment,
        {item.name for item in fields(BoundedCalibrationAssessment) if item.name != "calibration"},
        "selected assessment",
    )
    parent_id = summary["calibration_record_id"]
    if (
        type(parent_id) is not str
        or parent_id not in summary["source_graph"]["record_ids"]
        or parent_id == summary["record_id"]
    ):
        raise StorageError("invalid selected assessment parent record")
    if (
        assessment["method_version"] != BOUNDED_METHOD_VERSION
        or assessment["status"] != "representative_candidate"
        or assessment["reasons"] != []
        or type(assessment["additional_trials"]) is not int
        or assessment["additional_trials"] != 0
        or calibration["exclusions"]
    ):
        raise StorageError("selected assessment is not a representative candidate")
    for key in ("reasons", "notices", "representative_trial_ids", "nonrepresentative_trial_ids"):
        _text_list(assessment[key], "selected assessment " + key, unique=key.endswith("trial_ids"))
    if assessment["notices"] != list(
        _assessment_notices(tuple(calibration["notices"]), "representative_candidate")
    ):
        raise StorageError("selected assessment notices differ from the policy")
    for key in ("representative_samples", "representative_delay_s"):
        _finite(assessment[key], "selected assessment " + key)
    for key in ("initial_range_samples", "representative_range_samples"):
        _finite(assessment[key], "selected assessment " + key, nonnegative=True)
    if (
        assessment["initial_range_samples"] <= 0.1
        or assessment["representative_range_samples"] > 0.1
        or assessment["representative_delay_s"]
        != assessment["representative_samples"] / config.sample_rate_hz
    ):
        raise StorageError("selected assessment statistics/units are inconsistent")
    included = calibration["included_trial_ids"]
    main = assessment["representative_trial_ids"]
    other = assessment["nonrepresentative_trial_ids"]
    if (
        not 8 <= len(main) <= 9
        or set(main) & set(other)
        or set(main) | set(other) != set(included)
        or main != [identifier for identifier in included if identifier in main]
        or other != [identifier for identifier in included if identifier in other]
    ):
        raise StorageError("selected assessment trial partition is inconsistent")
    positions = [included.index(identifier) for identifier in other]
    if any(second == first + 1 for first, second in zip(positions, positions[1:], strict=False)):
        raise StorageError("selected assessment contains consecutive nonrepresentative trials")


def _same_design(a, b):
    for item in fields(InverseDesign):
        left, right = getattr(a, item.name), getattr(b, item.name)
        if isinstance(left, np.ndarray):
            if left.dtype != right.dtype or not _same_bits(left, right):
                return False
        elif left != right:
            return False
    return True


def _same_ir(a, b):
    return (
        type(a) is ImpulseResponse
        and a.fft_length == b.fft_length
        and a.estimated_workspace_bytes == b.estimated_workspace_bytes
        and _same_bits(a.samples, b.samples)
        and _same_bits(a.recording, b.recording)
        and _same_design(a.design, b.design)
    )


def _validate_current_signature(selection, settings, raw, response):
    """child未保存でも、取得前に一致したはずの設定と実x/qを結び付ける。"""
    signature = selection["analysis_signature"]
    if (
        _json(signature["measurement_config"]) != _json(settings["measurement"])
        or signature["regularization_alpha"] != settings["inverse"]["regularization_alpha"]
    ):
        raise StorageError("selected analysis settings differ from current request")
    if raw is not None and (
        raw.excitation is None
        or _array_digest(raw.excitation.samples, "actual excitation")
        != signature["excitation_sha256"]
    ):
        raise StorageError("selected excitation differs from current actual output")
    if response is not None:
        design = response.design
        if (
            design.fft_length != signature["fft_length"]
            or design.offset_samples != signature["offset_samples"]
            or _array_digest(design.coefficients, "actual coefficients")
            != signature["coefficients_sha256"]
        ):
            raise StorageError("selected inverse differs from current response")


def validate_measurement_delay(
    path: str | Path,
    selection_summary: dict,
    delay_summary: dict | None,
    raw: Recording | None,
    response: ImpulseResponse | None,
    settings: dict,
    *,
    averaged: Recording | None = None,
    allow_missing_context: bool = False,
    path_policy_version: str = DELAY_PATH_POLICY,
) -> tuple[list[dict], DelayCorrection | None]:
    """保存関係・原取得・要約を検査し、通知と検査済みの補正を返す。

    要約の遅延値から補正を作り直さず、保存時の照合規則・代表値の選択を保つ。
    FFTやsinc推定は再実行しない。
    """
    legacy_session = path_policy_version == LEGACY_PATH_POLICY
    validate_measurement_selection(selection_summary, require_legacy_gains=legacy_session)
    _validate_current_signature(selection_summary, settings, raw, response)
    if raw is not None and not allow_missing_context:
        try:
            setup = LoopbackSetup.from_dict(
                json.loads(raw.acquisition["flags"]["pyrir_measurement_setup_v1"]),
                require_gains=legacy_session,
            )
            validate_recording_context(raw, setup, block_id=selection_summary["continue_block_id"])
        except (KeyError, TypeError, ValueError) as error:
            raise StorageError(f"invalid acoustic context: {error}") from error
        current = dict(raw.acquisition["context"].configuration)
        reference = dict(selection_summary["reference_context"]["configuration"])
        # 録再時にはデバイス一覧を取り直す。機器の記述が同じでも OS や
        # ライブラリの版が事前照合に使った一覧と異なる場合がある。
        # 補正なしの記録ではこの実測側の差を残す。診断との一致は上で、
        # 保存された補正不成立の判定は下で改めて照合する。
        observed_fields = ["reported_timing"]
        if delay_summary is None or delay_summary.get("status") == "unavailable":
            observed_fields.extend(("os", "audio_library_version"))
        for key in observed_fields:
            current.pop(key)
            reference.pop(key)
        if current != reference:
            raise StorageError("acoustic request differs from selected calibration")
    if delay_summary is None:
        return [], None
    bounded = "assessment" in selection_summary
    _keys(
        delay_summary,
        {
            "status",
            "bundle",
            "record_ids",
            "estimate",
            "reference",
            "compatibility",
            "residual_delay_samples",
            "residual_delay_s",
            "failure",
        }
        | ({"assessment", "reference_delay_samples", "reference_delay_s"} if bounded else set()),
        "delay analysis",
    )
    _keys(delay_summary["bundle"], {"path", "bundle_id"}, "delay bundle")
    if delay_summary["bundle"]["path"] != "delay-analysis" or raw is None or response is None:
        raise StorageError("delay analysis requires original raw recording and IR")
    bundle = load_bundle(
        Path(path) / "delay-analysis",
        memory_budget_bytes=settings["inverse"]["memory_budget_bytes"],
    )
    if bundle.bundle_id != delay_summary["bundle"]["bundle_id"] or bundle.artifacts:
        raise StorageError("delay bundle ID/WAV policy mismatch")
    graph = selection_summary["source_graph"]
    if (
        not set(graph["record_ids"]) <= bundle.records.keys()
        or not set(graph["array_ids"]) <= bundle.arrays.keys()
    ):
        raise StorageError("delay bundle lost selected source graph")
    if (
        bundle.manifest["roots"][: len(graph["roots"])] != graph["roots"]
        or _graph_digest(bundle, graph["record_ids"], graph["array_ids"]) != graph["sha256"]
    ):
        raise StorageError("imported calibration source graph differs")
    manifests = {r["id"]: r for r in bundle.manifest["records"]}
    for identifier in graph["record_ids"]:
        provenance = manifests[identifier]["provenance"]
        if (
            provenance["source_bundle_id"] != selection_summary["source_bundle_id"]
            or provenance["source_record_id"] != identifier
        ):
            raise StorageError("imported source provenance differs")
    ids = delay_summary["record_ids"]
    _keys(
        ids,
        {"calibration", "response", "estimate", "correction", "failure"}
        | ({"assessment"} if bounded else set()),
        "delay record IDs",
    )
    if ids["calibration"] != selection_summary.get(
        "calibration_record_id", selection_summary["record_id"]
    ):
        raise StorageError("delay analysis selected another calibration")
    calibration = bundle.records.get(ids["calibration"])
    if type(calibration) is not LoopbackCalibration:
        raise StorageError("selected calibration is absent from child")
    if legacy_session and calibration.path_policy_version != LEGACY_PATH_POLICY:
        raise StorageError("legacy measurement cannot reference a later calibration policy")
    assessment = None
    if bounded:
        if ids["assessment"] != selection_summary["record_id"]:
            raise StorageError("delay analysis selected another assessment")
        assessment = bundle.records.get(ids["assessment"])
        if (
            type(assessment) is not BoundedCalibrationAssessment
            or assessment.calibration is not calibration
            or assessment.status != "representative_candidate"
        ):
            raise StorageError("selected assessment is absent or has another parent")
    derived_selection = _selection_summary(
        bundle,
        calibration,
        selection_summary["record_id"],
        selection_summary["continue_block_id"],
        graph,
        assessment,
    )
    derived_selection["source_bundle_id"] = selection_summary["source_bundle_id"]
    if _json(derived_selection) != _json(selection_summary):
        raise StorageError("selected calibration summary differs from imported reference")
    for key in ("response", "estimate", "correction", "failure"):
        identifier = ids[key]
        if identifier is not None and (
            type(identifier) is not str
            or identifier not in bundle.records
            or identifier in graph["record_ids"]
        ):
            raise StorageError("missing/non-acoustic delay record ID")
        if (
            key != "response"
            and identifier is not None
            and identifier not in bundle.manifest["roots"]
        ):
            raise StorageError("delay result record must be an explicit new root")
    child_ir = bundle.records.get(ids["response"])
    if not _same_ir(child_ir, response):
        raise StorageError("delay analysis original IR differs from normal result")
    child_raw = bundle.records[manifests[ids["response"]]["recording_id"]]
    if averaged is not None:
        # 実際の機器・設定の照合は全長原録音で行い、補正元のIRは検証済み平均に結ぶ。
        check_average_binding(averaged, child_raw)
    elif (
        child_raw.acquired_samples is None
        or child_raw.acquired_samples.dtype != raw.samples.dtype
        or child_raw.acquired_samples.tobytes() != raw.samples.tobytes()
        or child_raw.acquisition != raw.acquisition
        or child_raw.quality != raw.quality
    ):
        raise StorageError("delay analysis acoustic acquisition differs from raw checkpoint")
    estimate = None if ids["estimate"] is None else bundle.records.get(ids["estimate"])
    correction = None if ids["correction"] is None else bundle.records.get(ids["correction"])
    failure = None if ids["failure"] is None else bundle.records.get(ids["failure"])
    if estimate is not None and (
        type(estimate) is not PeakDelayEstimate
        or estimate.source is not child_ir
        or asdict(estimate.config) != settings["delay"]
    ):
        raise StorageError("acoustic delay estimate reference/settings differ")
    context = raw.acquisition["context"]
    compatibility = (
        None
        if estimate is None
        else (
            check_calibration_compatibility(
                calibration, estimate, context, path_policy_version=path_policy_version
            )
            if assessment is None
            else check_bounded_compatibility(
                assessment, estimate, context, path_policy_version=path_policy_version
            )
        )
    )
    if correction is not None and (
        type(correction) is not DelayCorrection
        or correction.estimate is not estimate
        or correction.calibration is not calibration
        or correction.assessment is not assessment
        or correction.context != context
        or correction.path_policy_version != path_policy_version
    ):
        raise StorageError("delay correction reference differs")
    if failure is not None and type(failure) is not OperationFailure:
        raise StorageError("delay failure reference differs")
    if (correction is None) == (failure is None):
        raise StorageError("delay analysis must retain exactly one correction or failure")
    if correction is not None and (
        correction.view.config != IRWindowConfig()
        or correction.view.source is not child_ir
        or correction.view.source_start_index != 0
        or correction.view.source_stop_index != child_ir.samples.size
        or not _same_bits(correction.samples, child_ir.samples)
    ):
        raise StorageError("P5.3 correction must retain the full unwindowed IR")
    if failure is not None:
        inputs = (child_ir, calibration) if estimate is None else (estimate, calibration)
        if assessment is not None:
            inputs += (assessment,)
        if (
            failure.operation != "measurement_delay"
            or len(failure.inputs) != len(inputs)
            or any(a is not b for a, b in zip(failure.inputs, inputs, strict=True))
        ):
            raise StorageError("delay failure inputs/operation mismatch")
    expected = _snapshot(
        _delay_summary(
            bundle.bundle_id,
            ids,
            calibration,
            estimate,
            correction,
            compatibility,
            failure,
            assessment,
        )
    )
    if _json(delay_summary) != _json(expected):
        raise StorageError("delay analysis summary differs from saved graph")
    return _bundle_warnings(bundle), correction
