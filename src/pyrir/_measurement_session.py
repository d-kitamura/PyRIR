"""音響測定の進行索引と、既存の数値正本との照合。

索引は正本配列を置換しない。失敗途中の未保存・未計算を許容する一方、
completedには対応する原録音・結果の保存と条件の整合を要求する。
"""

from __future__ import annotations

import json
import math
import os
from copy import deepcopy
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import numpy as np

from pyrir._acquisition_models import CALLBACK_COLUMNS, REPETITIONS_FLAG, CallbackRecord
from pyrir._loopback_context import LoopbackSetup
from pyrir._measurement_calibration import validate_measurement_delay
from pyrir._storage_io import _directory_chain, _open_member
from pyrir._sweep_average import check_average_binding, synchronous_average
from pyrir.acquisition import AcquisitionConfig
from pyrir.audio_devices import AudioSelection
from pyrir.calibration import DELAY_PATH_POLICY, LEGACY_PATH_POLICY, OPTIONAL_GAIN_KEYS
from pyrir.config import DelayConfig, InverseConfig, MeasurementConfig
from pyrir.correction import DelayCorrection
from pyrir.inverse import ImpulseResponse, InverseDesign
from pyrir.levels import signal_levels
from pyrir.loopback import (
    _bundle_warnings,
    _capture_fingerprint,
    _finite_json,
    _keys,
    _unique_pairs,
)
from pyrir.quality import QUALITY_WARNING_CODES, validate_quality_report
from pyrir.storage import (
    OperationFailure,
    Recording,
    StorageError,
    StorageResourceError,
    StoredExcitation,
    _provenance,
    _timestamp,
    _uuid,
    load_bundle,
)

FORMAT = "pyrir-measurement-session"
SCHEMA_VERSION = "1.4.0"
AVERAGED_SCHEMA_VERSION = "1.5.0"
_CURRENT_SCHEMAS = (SCHEMA_VERSION, AVERAGED_SCHEMA_VERSION)
_CALIBRATION_SCHEMA_VERSIONS = ("1.2.0", "1.3.0", *_CURRENT_SCHEMAS)
_QUALITY_SCHEMA_VERSIONS = ("1.1.0", *_CALIBRATION_SCHEMA_VERSIONS)
_SUPPORTED_SCHEMA_VERSIONS = ("1.0.0", *_QUALITY_SCHEMA_VERSIONS)
SETUP_FLAG = "pyrir_measurement_setup_v1"
_INDEX_LIMIT = 16 * 2**20
_SETUP_LIMIT = 64 * 2**10
_LEVEL_KEYS = set(signal_levels(None))


def retained_array_bytes(
    excitation: StoredExcitation,
    design: InverseDesign | None,
    repetitions: int,
    calibration_bytes: int | None = None,
) -> int:
    """取得前の予算検査と保存後の照合で、同じ長さと保持対象を使う。"""
    n = excitation.samples.size
    # 原録音の保持とコピーだけが反復数に比例する。平均波形とIRは1周期分。
    retained = 16 * n * repetitions
    if design is not None:
        ir_length = n + design.coefficients.size - 1
        retained += (
            16 * n
            + 8 * ir_length
            + sum(
                array.nbytes
                for array in (
                    excitation.samples,
                    design.excitation,
                    design.coefficients,
                    design.effective_kernel,
                )
            )
        )
        if calibration_bytes is not None:
            # 選択校正の親配列と全長viewの値・窓・元秒軸・補正秒軸。
            retained += calibration_bytes + 32 * ir_length
    return retained


def setup_snapshot(
    setup: dict[str, str | None] | None, *, allow_null_gains: bool = True
) -> tuple[dict | None, str]:
    """任意のゲインを含む申告の原文を保持する。nullとキーの省略も書き換えない。"""
    if setup is not None:
        if type(setup) is not dict:
            raise TypeError("setup must be a string dictionary or None")
        for key, value in setup.items():
            if type(key) is not str:
                raise TypeError("setup keys must be strings")
            if allow_null_gains and key in OPTIONAL_GAIN_KEYS and value is None:
                continue
            if type(value) is not str:
                raise TypeError(f"setup value for {key!r} must be a string")
            if not key.strip() or not value.strip():
                raise ValueError("setup keys and values must not be empty")
    result = deepcopy(setup)
    text = json.dumps(
        result, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    if len(text.encode("utf-8")) > _SETUP_LIMIT:
        raise ValueError("setup JSON exceeds 64 KiB")
    return result, text


def _json(payload: bytes | str) -> object:
    try:
        value = json.loads(
            payload,
            object_pairs_hook=_unique_pairs,
            parse_constant=lambda item: (_ for _ in ()).throw(
                StorageError(f"nonfinite JSON value: {item}")
            ),
        )
    except (ValueError, UnicodeError, RecursionError) as error:
        raise StorageError(f"invalid measurement JSON: {error}") from error
    _finite_json(value)
    return value


def _level_structure(value: dict) -> None:
    _keys(value, _LEVEL_KEYS, "signal levels")
    state = value["state"]
    if state not in ("missing", "empty", "nonfinite", "zero", "finite"):
        raise StorageError("invalid signal level state")
    for key in ("sample_count", "finite_count", "nonfinite_count"):
        if type(value[key]) is not int or value[key] < 0:
            raise StorageError("invalid signal level sample count")
    if value["finite_count"] + value["nonfinite_count"] != value["sample_count"]:
        raise StorageError("inconsistent signal level sample counts")
    if type(value["rms_underflow"]) is not bool:
        raise StorageError("invalid rms_underflow flag")
    for key in ("peak_fs", "rms_fs", "peak_dbfs", "rms_dbfs"):
        if value[key] is not None and (
            type(value[key]) not in (int, float) or not math.isfinite(value[key])
        ):
            raise StorageError("invalid finite signal level")
    if state in ("missing", "empty", "nonfinite"):
        if (
            any(value[k] is not None for k in ("peak_fs", "rms_fs", "peak_dbfs", "rms_dbfs"))
            or value["rms_underflow"]
        ):
            raise StorageError("unavailable signal levels must remain null")
        if state in ("missing", "empty") and value["sample_count"] != 0:
            raise StorageError("missing/empty levels cannot contain samples")
        if state == "nonfinite" and value["nonfinite_count"] == 0:
            raise StorageError("nonfinite state requires nonfinite samples")
    elif value["sample_count"] == 0 or value["nonfinite_count"] != 0:
        raise StorageError("finite signal levels require nonempty finite samples")
    elif state == "zero":
        if (
            value["peak_fs"] != 0
            or value["rms_fs"] != 0
            or value["peak_dbfs"] is not None
            or value["rms_dbfs"] is not None
            or value["rms_underflow"]
        ):
            raise StorageError("zero levels must have zero linear values and null dB")
    elif (
        value["peak_fs"] is None
        or value["peak_fs"] <= 0
        or value["rms_fs"] is None
        or value["rms_fs"] < 0
        or value["peak_dbfs"] is None
        or value["rms_dbfs"] is None
    ):
        raise StorageError("invalid finite signal level values")


def _check_levels(stored: dict | None, samples, label: str, *, allow_uncomputed=False) -> None:
    if stored is None:
        if allow_uncomputed:
            return
        raise StorageError(f"missing {label} level summary")
    expected = signal_levels(samples)
    _level_structure(stored)
    for key in _LEVEL_KEYS:
        actual, wanted = stored[key], expected[key]
        if actual is None or wanted is None:
            equal = actual is wanted
        elif key == "rms_fs":
            # 配列bit保持とは別の、OS/NumPy reduction丸めの読込許容。
            equal = math.isclose(actual, wanted, rel_tol=1e-12, abs_tol=0)
        elif key in ("peak_dbfs", "rms_dbfs"):
            equal = math.isclose(actual, wanted, rel_tol=0, abs_tol=1e-10)
        else:
            equal = type(actual) is type(wanted) and actual == wanted
        if not equal:
            raise StorageError(f"{label} levels mismatch: {key}")


def _structure(document: dict) -> None:
    if (
        type(document) is not dict
        or document.get("schema_version") not in _SUPPORTED_SCHEMA_VERSIONS
    ):
        raise StorageError("unsupported measurement session format/version")
    has_quality = document["schema_version"] in _QUALITY_SCHEMA_VERSIONS
    has_calibration = document["schema_version"] in _CALIBRATION_SCHEMA_VERSIONS
    repeated = document["schema_version"] == AVERAGED_SCHEMA_VERSION
    _keys(
        document,
        {
            "format",
            "schema_version",
            "session_id",
            "created_at",
            "updated_at",
            "status",
            "mode",
            "phase",
            "setup",
            "settings",
            "excitation_provenance",
            "attempted",
            "acquisition_status",
            "outcome",
            "stream_id",
            "captured_samples",
            "response_computed",
            "levels",
            "quality",
            "reasons",
            "warnings",
            "raw_bundle",
            "result_bundle",
            "response_record_id",
            "failure",
            "planned_retained_array_bytes",
        }
        | ({"quality_diagnostics"} if has_quality else set())
        | ({"repetitions"} if repeated else set())
        | ({"calibration_selection", "delay_analysis"} if has_calibration else set()),
        "measurement session",
    )
    if document["format"] != FORMAT:
        raise StorageError("unsupported measurement session format/version")
    if repeated and (
        type(document["repetitions"]) is not int
        or document["repetitions"] < 2
        or document["mode"] != "measure"
    ):
        raise StorageError("invalid repetitions for an averaged measurement")
    _uuid(document["session_id"], "session_id")
    for key in ("created_at", "updated_at"):
        _timestamp(document[key], key)
    if document["status"] not in ("running", "completed", "failed", "cancelled") or document[
        "mode"
    ] not in ("measure", "level_check"):
        raise StorageError("invalid measurement session mode/status")
    if document["phase"] not in (
        "preflight",
        "design_inverse",
        "acquire",
        "save_raw",
        "level_summary",
        "quality_diagnostics",
        "calibration_context",
        "delay_analysis",
        "save_delay_analysis",
        "validate_acquisition",
        "analyze",
        "save_result",
        "finished",
    ) or (
        not has_quality
        and document["phase"] == "quality_diagnostics"
        or not has_calibration
        and document["phase"] in ("calibration_context", "delay_analysis", "save_delay_analysis")
    ):
        raise StorageError("invalid measurement session phase")
    for key in ("attempted", "response_computed"):
        if type(document[key]) is not bool:
            raise StorageError(f"invalid {key}")
    for key in ("captured_samples", "planned_retained_array_bytes"):
        if type(document[key]) is not int or document[key] < 0:
            raise StorageError(f"invalid {key}")
    if document["outcome"] not in (
        None,
        "completed",
        "failed",
        "cancelled",
        "stopped",
        "timed_out",
    ) or document["acquisition_status"] not in (None, "valid", "invalid"):
        raise StorageError("invalid acquisition outcome/status")
    stream = document["stream_id"]
    if stream is not None and (type(stream) is not str or not stream):
        raise StorageError("invalid stream_id")
    if not document["attempted"] and (
        stream is not None
        or document["outcome"] is not None
        or document["captured_samples"] != 0
        or document["acquisition_status"] is not None
    ):
        raise StorageError("acquisition values without an attempted acquisition")
    if (document["acquisition_status"] == "valid") != (document["outcome"] == "completed"):
        raise StorageError("inconsistent acquisition outcome/status")
    for key in ("quality", "warnings"):
        if type(document[key]) is not list or any(type(v) is not dict for v in document[key]):
            raise StorageError(f"invalid {key}")
    if has_quality:
        report = document["quality_diagnostics"]
        if report is not None and type(report) is not dict:
            raise StorageError("quality_diagnostics must be an object or null")
        if report is None and document["status"] == "completed":
            raise StorageError("completed session requires quality diagnostics")
    if has_calibration:
        selected, analysis = document["calibration_selection"], document["delay_analysis"]
        if selected is not None and type(selected) is not dict:
            raise StorageError("calibration_selection must be an object or null")
        if analysis is not None and type(analysis) is not dict:
            raise StorageError("delay_analysis must be an object or null")
        if selected is None and analysis is not None:
            raise StorageError("delay analysis requires an explicitly selected calibration")
        # 1.2は通常校正、1.3は代表候補を選んだ記録。1.4では選択記録で区別する。
        if document["schema_version"] not in _CURRENT_SCHEMAS and (
            (document["schema_version"] == "1.3.0")
            != (selected is not None and "assessment" in selected)
        ):
            raise StorageError("measurement schema differs from explicit assessment selection")
        if document["mode"] == "level_check" and selected is not None:
            raise StorageError("level_check must not select a calibration")
        if (
            selected is not None
            and document["status"] == "completed"
            and (analysis is None or analysis.get("status") != "applied")
        ):
            raise StorageError("completed selected measurement requires applied delay analysis")
    if type(document["reasons"]) is not list or any(
        type(v) is not str or not v for v in document["reasons"]
    ):
        raise StorageError("invalid failure reasons")
    failure = document["failure"]
    if failure is not None:
        _keys(failure, {"operation", "error_type", "message"}, "failure")
        if (
            any(type(v) is not str for v in failure.values())
            or not failure["operation"]
            or not failure["error_type"]
        ):
            raise StorageError("invalid failure summary")
    try:
        legacy_setup = document["schema_version"] not in _CURRENT_SCHEMAS
        setup_snapshot(document["setup"], allow_null_gains=not legacy_setup)
        if document["excitation_provenance"] is not None:
            _provenance(document["excitation_provenance"])
        settings = _keys(
            document["settings"],
            {"measurement", "acquisition", "inverse", "selection", "wav", "ir_wav_format"}
            | ({"delay"} if has_calibration else set()),
            "settings",
        )
        for key, cls in (
            ("measurement", MeasurementConfig),
            ("acquisition", AcquisitionConfig),
            ("selection", AudioSelection),
        ):
            _keys(settings[key], {field.name for field in fields(cls)}, f"settings.{key}")
            cls(**settings[key])
        if document["mode"] == "measure":
            _keys(
                settings["inverse"],
                {field.name for field in fields(InverseConfig)},
                "settings.inverse",
            )
            InverseConfig(**settings["inverse"])
        elif settings["inverse"] is not None or settings["ir_wav_format"] != "full":
            raise StorageError("level_check must not contain inverse/IR export settings")
        if has_calibration:
            if document["calibration_selection"] is None:
                if settings["delay"] is not None:
                    raise StorageError("delay settings require a selected calibration")
            else:
                # 最初のチェックポイントでも、その版で必須だった申告を検査する。
                LoopbackSetup.from_dict(document["setup"], require_gains=legacy_setup)
                _keys(
                    settings["delay"],
                    {field.name for field in fields(DelayConfig)},
                    "settings.delay",
                )
                DelayConfig(**settings["delay"])
    except (ValueError, TypeError) as error:
        raise StorageError(f"invalid measurement settings: {error}") from error
    if type(settings["wav"]) is not bool or settings["ir_wav_format"] not in ("full", "lag_zero"):
        raise StorageError("invalid WAV settings")
    if settings["measurement"]["sample_rate_hz"] != settings["selection"]["sample_rate_hz"]:
        raise StorageError("measurement/selection sample rates differ")
    _keys(document["levels"], {"input", "output"}, "levels")
    _level_structure(document["levels"]["output"])
    if document["levels"]["input"] is not None:
        _level_structure(document["levels"]["input"])
    elif document["status"] == "completed":
        raise StorageError("completed session requires input levels")
    for key, record_key, folder in (
        ("raw_bundle", "record_id", "raw"),
        ("result_bundle", "response_record_id", "result"),
    ):
        reference = document[key]
        if reference is None:
            continue
        _keys(reference, {"path", "bundle_id", record_key}, key)
        if reference["path"] != folder:
            raise StorageError("invalid measurement bundle relative path")
        _uuid(reference["bundle_id"], f"{key}.bundle_id")
        identifier = reference[record_key]
        if identifier is not None and (type(identifier) is not str or not identifier):
            raise StorageError("invalid referenced record ID")
        if key == "raw_bundle" and identifier is None:
            raise StorageError("raw recording reference is missing")
    identifier = document["response_record_id"]
    if identifier is not None and (type(identifier) is not str or not identifier):
        raise StorageError("invalid response_record_id")
    result = document["result_bundle"]
    if (
        result is None
        and identifier is not None
        or result is not None
        and result["response_record_id"] != identifier
    ):
        raise StorageError("inconsistent response/result reference")
    if identifier is not None and not document["response_computed"]:
        raise StorageError("response reference without a computed response")
    if document["mode"] == "level_check" and (
        identifier is not None or document["response_computed"]
    ):
        raise StorageError("level_check must not contain an impulse response")
    if document["status"] == "completed" and (
        document["phase"] != "finished"
        or not document["attempted"]
        or document["acquisition_status"] != "valid"
        or document["raw_bundle"] is None
        or result is None
        or failure is not None
        or document["reasons"]
        or document["mode"] == "measure"
        and (identifier is None or not document["response_computed"])
    ):
        raise StorageError("completed measurement requires valid acquisition and saved results")


def _object_record(bundle, value):
    identifier = next(key for key, obj in bundle.records.items() if obj is value)
    return next(record for record in bundle.manifest["records"] if record["id"] == identifier)


def _check_excitation(bundle, excitation: StoredExcitation, document: dict) -> None:
    if (
        asdict(excitation.measurement_config) != document["settings"]["measurement"]
        or excitation.sample_counts != excitation.measurement_config.sample_counts()
    ):
        raise StorageError("saved excitation settings mismatch")
    _check_levels(document["levels"]["output"], excitation.samples, "output")
    expected = document["excitation_provenance"]
    if expected is None:
        expected = {
            "origin": "unknown",
            "processed_at": None,
            "software": None,
            "source_bundle_id": None,
            "source_record_id": None,
        }
    if _object_record(bundle, excitation)["provenance"] != expected:
        raise StorageError("saved excitation provenance mismatch")


def _check_repeated_trace(diagnostic: dict, repetitions: int, period: int) -> None:
    """連続録再の全履歴を検査する。中断・失敗では部分列も正本として認める。"""
    rows = diagnostic["callbacks"]
    if (
        type(diagnostic["repetitions"]) is not int
        or diagnostic["repetitions"] != repetitions
        or type(diagnostic["period_samples"]) is not int
        or diagnostic["period_samples"] != period
        or diagnostic["callback_columns"] != list(CALLBACK_COLUMNS)
        or type(rows) is not list
        or len(rows) > diagnostic["config"]["max_callback_records"]
    ):
        raise StorageError("invalid repeated acquisition diagnostic")
    valid = diagnostic["status"] == "valid"
    offset = 0
    expected = period * repetitions
    for index, values in enumerate(rows):
        if type(values) is not list or len(values) != len(CALLBACK_COLUMNS):
            raise StorageError("invalid repeated callback record")
        row = CallbackRecord(*values)
        if (
            any(type(value) is not int for value in values[:7])
            or row.sequence != index
            or row.sample_offset != offset
            or row.frames <= 0
        ):
            raise StorageError("invalid callback sequence or frame count")
        # 最後のblockだけは予定列より長くてもよい。余った出力はゼロ。
        count = min(row.frames, expected - offset)
        if valid and (
            count <= 0
            or row.captured_offset != offset
            or row.submitted_offset != offset
            or row.captured_frames != count
            or row.submitted_frames != count
            or row.flags != []
        ):
            raise StorageError("discontinuous or flagged repeated acquisition")
        offset += row.frames
    if valid and (
        offset < expected
        or diagnostic["callback_frames"] != offset
        or diagnostic["submitted_samples"] != expected
        or diagnostic["outcome"] != "completed"
        or diagnostic["stream_started"] is not True
        or diagnostic["playback_completed"] is not True
        or diagnostic["finished_callback_received"] is not True
        or diagnostic["errors"] != []
        or diagnostic["reasons"] != []
    ):
        raise StorageError("incomplete repeated acquisition")


def _check_raw(bundle, raw: Recording, document: dict) -> None:
    if raw.excitation is None:
        raise StorageError("raw recording has no excitation")
    _check_excitation(bundle, raw.excitation, document)
    if (
        raw.acquired_samples is not None
        or raw.samples is not None
        and (raw.samples.dtype.kind != "f" or raw.samples.dtype.itemsize != 4)
    ):
        raise StorageError("raw acquisition must retain float32 source samples")
    acquisition = raw.acquisition
    if acquisition["context"] is not None and document.get("calibration_selection") is None:
        raise StorageError("unselected measurement must not imply a calibration context")
    if document.get("calibration_selection") is not None and acquisition["context"] is None:
        failure = document["failure"]
        if not (
            failure is not None
            and (
                document["status"] == "failed"
                or document["status"] == "cancelled"
                and failure["error_type"] == "KeyboardInterrupt"
            )
            and failure["operation"] == "calibration_context"
            and document["raw_bundle"] is None
            and document["delay_analysis"] is None
            and not document["response_computed"]
        ):
            raise StorageError("selected measurement requires its actual acquisition context")
    try:
        declared = _json(acquisition["flags"][SETUP_FLAG])
        diagnostic = _json(acquisition["flags"]["pyrir_acquisition_v1"])
        if declared != document["setup"]:
            raise StorageError("saved setup snapshot mismatch")
        repetitions = document.get("repetitions", 1)
        period = raw.excitation.samples.size
        if (
            diagnostic["format"] != "pyrir-acquisition"
            or diagnostic["schema_version"] != ("1.1.0" if repetitions > 1 else "1.0.0")
            or acquisition["flags"].get(REPETITIONS_FLAG)
            != (str(repetitions) if repetitions > 1 else None)
        ):
            raise StorageError("unsupported acquisition diagnostic")
        if (
            diagnostic["selection"] != document["settings"]["selection"]
            or diagnostic["config"] != document["settings"]["acquisition"]
        ):
            raise StorageError("saved acquisition settings mismatch")
        if repetitions > 1:
            _check_repeated_trace(diagnostic, repetitions, period)
        count = 0 if raw.samples is None else raw.samples.size
        if (
            diagnostic["expected_samples"] != period * repetitions
            or acquisition["expected_samples"] != period * repetitions
        ):
            raise StorageError("acquisition planned sample count mismatch")
        if (
            diagnostic["stream_id"] != document["stream_id"]
            or diagnostic["outcome"] != document["outcome"]
            or diagnostic["status"] != document["acquisition_status"]
            or acquisition["status"] != document["acquisition_status"]
            or diagnostic["captured_samples"] != count
            or document["captured_samples"] != count
        ):
            raise StorageError("saved raw recording summary mismatch")
    except (KeyError, TypeError) as error:
        raise StorageError(f"invalid raw acquisition snapshot: {error}") from error
    if list(raw.quality) != document["quality"]:
        raise StorageError("saved acquisition quality mismatch")
    for warning in raw.quality:
        if warning not in document["warnings"]:
            raise StorageError("acquisition quality warning missing from session")
    # clip通知を正本にないものへ追加しない。WAVや全ゼロの通知は別のcodeを持つ。
    expected_clip = [v for v in raw.quality if v.get("code") == "input_clipping_candidate"]
    actual_clip = [v for v in document["warnings"] if v.get("code") == "input_clipping_candidate"]
    if actual_clip != expected_clip:
        raise StorageError("clipping warning mismatch")
    _check_levels(
        document["levels"]["input"],
        raw.samples,
        "input",
        allow_uncomputed=document["status"] != "completed",
    )
    if document["schema_version"] in _QUALITY_SCHEMA_VERSIONS:
        report = document["quality_diagnostics"]
        if report is not None:
            try:
                validate_quality_report(report, raw)
            except (TypeError, ValueError) as error:
                raise StorageError(f"quality diagnostics mismatch: {error}") from error


def _read_bundle(path: Path, reference: dict):
    bundle = load_bundle(path / reference["path"])
    if bundle.bundle_id != reference["bundle_id"]:
        raise StorageError("measurement bundle ID mismatch")
    return bundle


def _check_wav(bundle, document: dict, response_id: str | None = None) -> None:
    enabled = document["settings"]["wav"]
    # どの正本も実励振を含むため、onでは少なくともその要求の成否が記録される。
    if enabled != bool(bundle.artifacts):
        raise StorageError("saved WAV request differs from session settings")
    if enabled and response_id is not None:
        artifacts = [item for item in bundle.artifacts if item["source_id"] == response_id]
        if (
            len(artifacts) != 1
            or artifacts[0]["parameters"]["requested_ir_wav_format"]
            != document["settings"]["ir_wav_format"]
        ):
            raise StorageError("saved IR WAV format differs from session settings")


def _promoted_bits_equal(analysis: np.ndarray, original: np.ndarray) -> bool:
    """float32→64の厳密な埋込みを照合する。符号付きゼロも保持する。"""
    return (
        analysis.shape == original.shape
        and np.asarray(analysis, dtype="<f8").tobytes()
        == np.asarray(original, dtype="<f8").tobytes()
    )


def _check_quality_warnings(document):
    """品質報告の通知だけを照合する。後日のWAV欠損通知とは混同しない。"""
    report = document["quality_diagnostics"]
    expected = [] if report is None else report["warnings"]
    actual = [
        item
        for item in document["warnings"]
        if type(item.get("code")) is str and item["code"] in QUALITY_WARNING_CODES
    ]
    if actual != expected:
        raise StorageError("session quality diagnostic warnings mismatch")


def load_measurement_session(path) -> dict:
    """全参照と新形式の品質診断を照合する。録再・IR再推定・校正認定は行わない。

    旧形式へ新しい診断・補正を後付けしない。品質診断は保存原録音から照合する。
    """
    return _inspect_measurement_session(path).document


@dataclass(frozen=True, slots=True)
class _InspectedMeasurement:
    """一度の読込検査で照合した正本。rawは表示用録音で、反復成功時は同期平均。"""

    document: dict
    raw: Recording | None
    response: ImpulseResponse | None
    manifests: dict
    correction: DelayCorrection | None


def _inspect_measurement_session(path) -> _InspectedMeasurement:
    """原録音・全長IR・遅延補正の参照関係を確認してオフライン表示にも渡す。"""
    path = Path(os.path.abspath(os.fspath(path)))
    _directory_chain(path)
    with _open_member(path, "session.json") as stream:
        payload = stream.read(_INDEX_LIMIT + 1)
    if len(payload) > _INDEX_LIMIT:
        raise StorageResourceError("measurement session index exceeds 16 MiB")
    document = _json(payload)
    _structure(document)
    repetitions = document.get("repetitions", 1)
    manifests = {}
    raw = None
    averaged = None
    response = None
    fingerprint = None
    warnings = []
    reference = document["raw_bundle"]
    if reference is not None:
        bundle = _read_bundle(path, reference)
        manifests[reference["path"]] = bundle.manifest
        raw = bundle.records.get(reference["record_id"])
        if type(raw) is not Recording or reference["record_id"] not in bundle.manifest["roots"]:
            raise StorageError("referenced raw recording is missing")
        _check_raw(bundle, raw, document)
        _check_wav(bundle, document)
        fingerprint = _capture_fingerprint(raw)
        warnings.extend(_bundle_warnings(bundle))
    reference = document["result_bundle"]
    if reference is not None:
        bundle = _read_bundle(path, reference)
        manifests[reference["path"]] = bundle.manifest
        originals = [obj for obj in bundle.roots if type(obj) is Recording]
        if len(originals) > 1 or raw is not None and len(originals) != 1:
            raise StorageError("result must retain exactly one original recording")
        if originals:
            _check_raw(bundle, originals[0], document)
            if fingerprint is not None and _capture_fingerprint(originals[0]) != fingerprint:
                raise StorageError("result does not retain original raw checkpoint")
            raw = originals[0]
        elif (
            document["acquisition_status"] is not None
            or document["captured_samples"]
            or document["stream_id"] is not None
        ):
            raise StorageError("recording summary without a saved recording")
        excitations = [obj for obj in bundle.roots if type(obj) is StoredExcitation]
        if len(excitations) != 1:
            raise StorageError("result must retain the original excitation")
        _check_excitation(bundle, excitations[0], document)
        if raw is not None and (
            raw.excitation.samples.dtype != excitations[0].samples.dtype
            or raw.excitation.samples.tobytes() != excitations[0].samples.tobytes()
        ):
            raise StorageError("raw excitation differs from planned excitation")
        responses = [obj for obj in bundle.records.values() if type(obj) is ImpulseResponse]
        designs = [obj for obj in bundle.records.values() if type(obj) is InverseDesign]
        if document["mode"] == "level_check" and (responses or designs):
            raise StorageError("level_check result contains inverse/IR analysis")
        for design in designs:
            if (
                asdict(design.inverse_config) != document["settings"]["inverse"]
                or asdict(design.measurement_config) != document["settings"]["measurement"]
            ):
                raise StorageError("saved inverse settings mismatch")
            # 同じMeasurementConfigでも実励振の値は同じとは限らない。
            # 保存qの設計元を、そのsessionで使用した実float32 xと照合する。
            if not _promoted_bits_equal(design.excitation, excitations[0].samples):
                raise StorageError("inverse design excitation differs from planned excitation")
        if len(designs) > 1:
            raise StorageError("single measurement must not contain multiple inverse designs")
        payload_bytes = None
        if designs and document.get("calibration_selection") is not None:
            payload_bytes = document["calibration_selection"].get("source_array_bytes")
            if type(payload_bytes) is not int or payload_bytes < 0:
                raise StorageError("invalid selected calibration array byte estimate")
        retained = retained_array_bytes(
            excitations[0], designs[0] if designs else None, repetitions, payload_bytes
        )
        if retained != document["planned_retained_array_bytes"]:
            raise StorageError("planned retained array estimate mismatch")
        identifier = reference["response_record_id"]
        response = None if identifier is None else bundle.records.get(identifier)
        if identifier is not None and (
            type(response) is not ImpulseResponse or identifier not in bundle.manifest["roots"]
        ):
            raise StorageError("referenced impulse response is missing")
        if (len(responses) == 1) != document["response_computed"] or len(responses) > 1:
            raise StorageError("computed response count mismatch")
        if document["response_computed"] and response is None:
            raise StorageError("computed response was not referenced")
        if response is not None:
            if (
                raw is None
                or raw.acquisition["status"] != "valid"
                or raw.samples is None
                or not np.isfinite(raw.samples).all()
            ):
                raise StorageError("normal IR requires a valid finite raw recording")
            record = _object_record(bundle, response)
            analyzed = bundle.records[record["recording_id"]]
            if analyzed.excitation is None:
                raise StorageError("IR recording has no excitation provenance")
            _check_excitation(bundle, analyzed.excitation, document)
            if (
                analyzed.excitation.samples.dtype != raw.excitation.samples.dtype
                or analyzed.excitation.samples.tobytes() != raw.excitation.samples.tobytes()
            ):
                raise StorageError("IR recording excitation differs from raw excitation")
            if repetitions > 1:
                # float32全長から同じ順序で平均を再計算し、保存したfloat64列と照合する。
                check_average_binding(synchronous_average(raw, repetitions), analyzed)
                averaged = analyzed
            elif (
                analyzed.acquired_samples is None
                or analyzed.acquired_samples.dtype != raw.samples.dtype
                or analyzed.acquired_samples.tobytes() != raw.samples.tobytes()
                or analyzed.acquisition != raw.acquisition
                or analyzed.quality != raw.quality
            ):
                raise StorageError("IR acquisition provenance differs from raw recording")
            # 単発の32→64は厳密な埋込み。反復の平均も含め、丸めの許容は設けない。
            if not _promoted_bits_equal(response.recording, (averaged or raw).samples):
                raise StorageError("IR input differs from raw recording")
        _check_wav(bundle, document, identifier)
        failures = [obj for obj in bundle.records.values() if type(obj) is OperationFailure]
        summary = document["failure"]
        if summary is not None and not any(
            {"operation": obj.operation, "error_type": obj.error_type, "message": obj.message}
            == summary
            for obj in failures
        ):
            raise StorageError("saved failure summary mismatch")
        if document["status"] == "completed" and failures:
            raise StorageError("completed session contains an operation failure")
        warnings.extend(_bundle_warnings(bundle))
    if document["schema_version"] in _QUALITY_SCHEMA_VERSIONS:
        if document["quality_diagnostics"] is not None and raw is None:
            raise StorageError("quality diagnostics require a saved original recording")
        _check_quality_warnings(document)
    correction = None
    if document["schema_version"] in _CALIBRATION_SCHEMA_VERSIONS:
        selected = document["calibration_selection"]
        if selected is not None:
            try:
                delay_warnings, correction = validate_measurement_delay(
                    path,
                    selected,
                    document["delay_analysis"],
                    raw,
                    response,
                    document["settings"],
                    averaged=averaged,
                    path_policy_version=(
                        DELAY_PATH_POLICY
                        if document["schema_version"] in _CURRENT_SCHEMAS
                        else LEGACY_PATH_POLICY
                    ),
                    allow_missing_context=raw is not None and raw.acquisition["context"] is None,
                )
                warnings.extend(delay_warnings)
            except (TypeError, ValueError) as error:
                raise StorageError(f"measurement delay analysis mismatch: {error}") from error
    document["result_verified"] = reference is not None
    document["bundle_warnings"] = warnings
    return _InspectedMeasurement(document, averaged or raw, response, manifests, correction)
