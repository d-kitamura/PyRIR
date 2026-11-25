"""保存形式 v1 の、許可した数値型だけを扱う参照グラフ変換。

JSON 内のクラス名から Python オブジェクトを実行・import しない。型とフィールド
対応はこのモジュールの静的な表だけで決め、同じ record ID は一度だけ復元する。
ここで構造・型を検査し、軽量な数値関係は _storage_validation で別に照合する。
"""

from __future__ import annotations

import math
import re
import types
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Literal, get_args, get_origin, get_type_hints
from uuid import UUID

import numpy as np

from pyrir._inverse_validation import (
    DirectEvaluation,
    ErrorMetrics,
    GridEvaluation,
    PairEvaluation,
)
from pyrir._storage_models import AnalysisRun, OperationFailure, Recording, StoredExcitation
from pyrir.analysis import FrequencyResponse
from pyrir.calibration import (
    DELAY_PATH_POLICY,
    LEGACY_PATH_POLICY,
    AcquisitionContext,
    AnalysisSignature,
    CalibrationCompatibility,
    LoopbackCalibration,
    LoopbackTrial,
    TrialExclusion,
)
from pyrir.calibration_policy import BOUNDED_METHOD_VERSION, BoundedCalibrationAssessment
from pyrir.config import (
    CalibrationConfig,
    DelayConfig,
    InverseConfig,
    IRWindowConfig,
    MeasurementConfig,
    SampleCounts,
    SpectrumConfig,
)
from pyrir.correction import CorrectedFrequencyResponse, DelayCorrection
from pyrir.delay import PeakCandidate, PeakDelayEstimate
from pyrir.inverse import DesignAttempt, ImpulseResponse, InverseDesign
from pyrir.windowing import IRView

_ID = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_NONFINITE = {"nan": math.nan, "positive_infinity": math.inf, "negative_infinity": -math.inf}
_INLINE_TYPES = (
    MeasurementConfig,
    SampleCounts,
    InverseConfig,
    DelayConfig,
    CalibrationConfig,
    IRWindowConfig,
    SpectrumConfig,
    ErrorMetrics,
    GridEvaluation,
    DirectEvaluation,
    PairEvaluation,
    DesignAttempt,
    PeakCandidate,
    AcquisitionContext,
    AnalysisSignature,
    TrialExclusion,
    CalibrationCompatibility,
)
_DIAGNOSTIC_TYPES = (ErrorMetrics, GridEvaluation, DirectEvaluation, PairEvaluation, DesignAttempt)


@dataclass(frozen=True)
class _Schema:
    cls: type
    kind: str
    # Python 属性 -> (保存フィールド, role, 許容 dtype)
    arrays: dict[str, tuple[str, str, tuple[str, ...]]]
    # Python 属性 -> (保存フィールド, 参照先 kind, 複数参照か)
    references: dict[str, tuple[str, str, bool]]


_SCHEMAS = (
    _Schema(
        InverseDesign,
        "inverse_design",
        {
            "excitation": ("excitation_array_id", "excitation", ("<f8",)),
            "coefficients": ("coefficients_array_id", "inverse", ("<f8",)),
            "effective_kernel": ("effective_kernel_array_id", "kernel", ("<f8",)),
        },
        {},
    ),
    _Schema(
        ImpulseResponse,
        "impulse_response",
        {
            "samples": ("samples_array_id", "ir", ("<f8",)),
        },
        {"design": ("design_id", "inverse_design", False)},
    ),
    _Schema(
        IRView,
        "ir_view",
        {
            "samples": ("samples_array_id", "ir", ("<f8",)),
            "window_weights": ("window_weights_array_id", "window", ("<f8",)),
            "times_s": ("times_s_array_id", "time", ("<f8",)),
        },
        {"source": ("source_id", "impulse_response", False)},
    ),
    _Schema(
        FrequencyResponse,
        "frequency_response",
        {
            "frequencies_hz": ("frequencies_hz_array_id", "frequency", ("<f8",)),
            "values": ("values_array_id", "response", ("<c16",)),
            "magnitude_db": ("magnitude_db_array_id", "magnitude_db", ("<f8",)),
            "phase_rad": ("phase_rad_array_id", "phase", ("<f8",)),
            "phase_defined": ("phase_defined_array_id", "mask", ("|b1",)),
            "passband_mask": ("passband_mask_array_id", "mask", ("|b1",)),
        },
        {"view": ("view_id", "ir_view", False)},
    ),
    _Schema(
        PeakDelayEstimate,
        "peak_delay_estimate",
        {},
        {
            "source": ("source_id", "impulse_response", False),
        },
    ),
    _Schema(
        LoopbackTrial,
        "loopback_trial",
        {},
        {
            "estimate": ("estimate_id", "peak_delay_estimate", False),
        },
    ),
    _Schema(
        LoopbackCalibration,
        "loopback_calibration",
        {},
        {
            "trials": ("trial_ids", "loopback_trial", True),
        },
    ),
    _Schema(
        BoundedCalibrationAssessment,
        "bounded_calibration_assessment",
        {},
        {"calibration": ("calibration_id", "loopback_calibration", False)},
    ),
    _Schema(
        DelayCorrection,
        "delay_correction",
        {
            "times_s": ("times_s_array_id", "time", ("<f8",)),
        },
        {
            "view": ("view_id", "ir_view", False),
            "estimate": ("estimate_id", "peak_delay_estimate", False),
            "calibration": ("calibration_id", "loopback_calibration", False),
            "assessment": ("assessment_id", "bounded_calibration_assessment", False),
        },
    ),
    _Schema(
        CorrectedFrequencyResponse,
        "corrected_frequency_response",
        {
            "values": ("values_array_id", "response", ("<c16",)),
            "phase_rad": ("phase_rad_array_id", "phase", ("<f8",)),
        },
        {
            "response": ("response_id", "frequency_response", False),
            "correction": ("correction_id", "delay_correction", False),
        },
    ),
)
_BY_CLASS = {schema.cls: schema for schema in _SCHEMAS}
_BY_KIND = {schema.kind: schema for schema in _SCHEMAS}
_COMMON = {"id", "kind", "provenance"}
_SPECIAL_KEYS = {
    "excitation": {"output_array_id", "measurement_config", "sample_counts", "source"},
    "recording": {
        "samples_array_id",
        "acquired_samples_array_id",
        "excitation_id",
        "sample_rate_hz",
        "acquisition",
        "quality",
    },
    "operation_failure": {
        "operation",
        "error_type",
        "message",
        "input_ids",
        "requested_settings",
        "diagnostics",
    },
    "analysis_run": {
        "operation",
        "input_ids",
        "output_ids",
        "failure_id",
        "settings",
        "comparisons",
        "method_version",
    },
}
_SPECIAL_ARRAYS = {
    "excitation": {"output_array_id": ("excitation", ("<f4",))},
    "recording": {
        "samples_array_id": ("recording", ("<f4", "<f8")),
        "acquired_samples_array_id": ("recording", ("<f4", "<f8")),
    },
}
_SPECIAL_REFS = {
    "excitation": {},
    "recording": {"excitation_id": ("excitation", False, True)},
    "operation_failure": {"input_ids": (None, True, False)},
    "analysis_run": {
        "input_ids": (None, True, False),
        "output_ids": (None, True, False),
        "failure_id": ("operation_failure", False, True),
    },
    "inverse_design": {"excitation_id": ("excitation", False, False)},
    "impulse_response": {"recording_id": ("recording", False, False)},
}
_HINTS = {cls: get_type_hints(cls) for cls in (*_INLINE_TYPES, *_BY_CLASS)}


def _keys(value: object, expected: set[str], location: str) -> dict:
    if type(value) is not dict:
        raise ValueError(f"{location}: expected an object")
    if any(type(key) is not str for key in value):
        raise ValueError(f"{location}: object keys must be strings")
    if set(value) != expected:
        missing, extra = expected - set(value), set(value) - expected
        raise ValueError(
            f"{location}: missing keys {sorted(missing)}, unexpected keys {sorted(extra)}"
        )
    return value


def _text(value: object, location: str, *, nonempty: bool = False) -> str:
    if type(value) is not str or (nonempty and not value):
        raise ValueError(f"{location}: expected {'nonempty ' if nonempty else ''}string")
    return value


def _id(value: object, location: str, prefix: str | None = None) -> str:
    if type(value) is not str or not _ID.fullmatch(value):
        raise ValueError(f"{location}: invalid ID {value!r}")
    if prefix is not None and not value.startswith(prefix):
        raise ValueError(f"{location}: expected {prefix} ID")
    return value


def _timestamp(value: object, location: str) -> None:
    if value is None:
        return
    text = _text(value, location)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", text):
        raise ValueError(f"{location}: expected RFC3339 UTC timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(text[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError(f"{location}: invalid UTC timestamp") from exc
    if "T" not in text or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{location}: invalid UTC timestamp")


def _producer(value: object, location: str) -> None:
    expected = {
        "pyrir",
        "python",
        "numpy",
        "scipy",
        "platform",
        "implementation_revision",
        "dependency_lock_sha256",
    }
    _keys(value, expected, location)
    for name, item in value.items():
        if item is None and name in {"implementation_revision", "dependency_lock_sha256"}:
            continue
        _text(item, f"{location}.{name}", nonempty=True)


def validate_provenance(value: object, location: str = "provenance") -> None:
    """不明を保持する由来情報を検査する。保存時の環境で補完しない。"""
    _keys(
        value,
        {"origin", "processed_at", "software", "source_bundle_id", "source_record_id"},
        location,
    )
    if value["origin"] not in ("computed", "synthetic", "imported", "unknown"):
        raise ValueError(f"{location}.origin: unsupported value")
    _timestamp(value["processed_at"], f"{location}.processed_at")
    if value["software"] is not None:
        _producer(value["software"], f"{location}.software")
    bundle, record = value["source_bundle_id"], value["source_record_id"]
    if (bundle is None) != (record is None):
        raise ValueError(f"{location}: source bundle and record must both be present or null")
    if bundle is not None:
        _text(bundle, f"{location}.source_bundle_id")
        try:
            UUID(bundle)
        except ValueError as exc:
            raise ValueError(f"{location}: invalid source bundle UUID") from exc
        _id(record, f"{location}.source_record_id")


def _unknown_provenance() -> dict:
    return dict(
        origin="unknown",
        processed_at=None,
        software=None,
        source_bundle_id=None,
        source_record_id=None,
    )


def _scalar(value: object, expected: type, location: str, *, diagnostic: bool) -> object:
    if expected is float:
        if diagnostic and type(value) is dict:
            _keys(value, {"nonfinite"}, location)
            tag = value["nonfinite"]
            if type(tag) is not str or tag not in _NONFINITE:
                raise ValueError(f"{location}: invalid nonfinite tag")
            return _NONFINITE[tag]
        if type(value) not in (int, float):
            raise ValueError(f"{location}: expected a number, not bool or string")
        try:
            number = float(value)
        except OverflowError as exc:
            raise ValueError(f"{location}: number exceeds binary64") from exc
        if not math.isfinite(number):
            raise ValueError(f"{location}: nonfinite values require a diagnostic tag")
        return number
    if type(value) is not expected:
        raise ValueError(f"{location}: expected {expected.__name__}")
    return value


def _inline_decode(value: object, expected: object, location: str, *, diagnostic=False) -> object:
    origin, args = get_origin(expected), get_args(expected)
    if origin is types.UnionType:
        if value is None and type(None) in args:
            return None
        errors = []
        for candidate in args:
            if candidate is not type(None):
                try:
                    return _inline_decode(value, candidate, location, diagnostic=diagnostic)
                except (TypeError, ValueError) as exc:
                    errors.append(str(exc))
        raise ValueError(f"{location}: does not match declared nullable type: {errors}")
    if origin is Literal:
        if not any(type(value) is type(candidate) and value == candidate for candidate in args):
            raise ValueError(f"{location}: unsupported literal value")
        return value
    if origin is tuple:
        if type(value) is not list:
            raise ValueError(f"{location}: expected an ordered JSON array")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(
                _inline_decode(v, args[0], f"{location}[{i}]", diagnostic=diagnostic)
                for i, v in enumerate(value)
            )
        if len(value) != len(args):
            raise ValueError(f"{location}: wrong tuple length")
        return tuple(
            _inline_decode(v, t, f"{location}[{i}]", diagnostic=diagnostic)
            for i, (v, t) in enumerate(zip(value, args, strict=True))
        )
    if expected in _INLINE_TYPES:
        cls = expected
        _keys(value, {field.name for field in fields(cls)}, location)
        data = {}
        for field in fields(cls):
            item = value[field.name]
            if cls is AcquisitionContext and field.name in ("configuration", "path"):
                if type(item) is not dict or any(
                    type(k) is not str or type(v) is not str for k, v in item.items()
                ):
                    raise ValueError(f"{location}.{field.name}: expected string snapshot object")
                data[field.name] = tuple(item.items())
            else:
                data[field.name] = _inline_decode(
                    item,
                    _HINTS[cls][field.name],
                    f"{location}.{field.name}",
                    diagnostic=diagnostic or cls in _DIAGNOSTIC_TYPES,
                )
        try:
            return cls(**data)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{location}: {exc}") from exc
    if expected in (str, int, float, bool):
        return _scalar(value, expected, location, diagnostic=diagnostic)
    raise TypeError(f"unregistered inline annotation {expected!r} at {location}")


def _inline_encode(value: object, expected: object, location: str, *, diagnostic=False) -> object:
    """エンコード側でも同じ型規約を使い、bool と整数の混同を防ぐ。"""
    if type(value) in _INLINE_TYPES:
        cls = type(value)
        result = {}
        for field in fields(cls):
            item = getattr(value, field.name)
            if cls is AcquisitionContext and field.name in ("configuration", "path"):
                result[field.name] = dict(item)
            else:
                result[field.name] = _inline_encode(
                    item,
                    _HINTS[cls][field.name],
                    f"{location}.{field.name}",
                    diagnostic=diagnostic or cls in _DIAGNOSTIC_TYPES,
                )
    elif value is None:
        result = None
    elif isinstance(value, tuple):
        args = get_args(expected)
        repeated = len(args) == 2 and args[1] is Ellipsis
        result = [
            _inline_encode(
                item, args[0] if repeated else args[i], f"{location}[{i}]", diagnostic=diagnostic
            )
            for i, item in enumerate(value)
        ]
    elif isinstance(value, np.integer) and not isinstance(value, np.bool_):
        result = int(value)
    elif isinstance(value, np.floating):
        result = float(value)
    else:
        result = value
    if type(result) is float and not math.isfinite(result):
        if not diagnostic:
            raise ValueError(f"{location}: nonfinite number outside diagnostics")
        result = {
            "nonfinite": "nan"
            if math.isnan(result)
            else "positive_infinity"
            if result > 0
            else "negative_infinity"
        }
    _inline_decode(result, expected, location, diagnostic=diagnostic)
    return result


def encode_diagnostic(value: object) -> object:
    """既知の失敗診断と JSON 値を、非有限タグを用いて保存可能にする。"""
    if type(value) in _INLINE_TYPES:
        return _inline_encode(value, type(value), "diagnostics", diagnostic=True)
    if type(value) in (dict,):
        if any(type(key) is not str for key in value):
            raise ValueError("diagnostics: object keys must be strings")
        return {key: encode_diagnostic(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [encode_diagnostic(item) for item in value]
    if isinstance(value, np.integer) and not isinstance(value, np.bool_):
        value = int(value)
    elif isinstance(value, np.floating):
        value = float(value)
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        if math.isfinite(value):
            return value
        return {
            "nonfinite": "nan"
            if math.isnan(value)
            else "positive_infinity"
            if value > 0
            else "negative_infinity"
        }
    raise ValueError(f"diagnostics: unsupported value type {type(value).__name__}")


def _json_decode(value: object, location: str, *, diagnostic: bool) -> object:
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise ValueError(f"{location}: object keys must be strings")
        if diagnostic and "nonfinite" in value:
            return _scalar(value, float, location, diagnostic=True)
        return {
            key: _json_decode(item, f"{location}.{key}", diagnostic=diagnostic)
            for key, item in value.items()
        }
    if type(value) is list:
        return [
            _json_decode(item, f"{location}[{i}]", diagnostic=diagnostic)
            for i, item in enumerate(value)
        ]
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError(f"{location}: expected finite JSON value")


def _diagnostics_decode(value: object, location: str) -> dict:
    if type(value) is not dict:
        raise ValueError(f"{location}: expected diagnostics object")
    result = _json_decode(value, location, diagnostic=True)
    if "attempts" in value:
        result["attempts"] = _inline_decode(
            value["attempts"], tuple[DesignAttempt, ...], f"{location}.attempts", diagnostic=True
        )
    if "compatibility" in value and value["compatibility"] is not None:
        result["compatibility"] = _inline_decode(
            value["compatibility"], CalibrationCompatibility, f"{location}.compatibility"
        )
    if "attempts" in value:
        if value.get("method_version") != "finite-regularized-fir-v1":
            raise ValueError(f"{location}: unsupported inverse method_version")
        if value.get("acceptance_criteria_version") != "inverse-acceptance-v1":
            raise ValueError(f"{location}: unsupported inverse acceptance_criteria_version")
    return result


def _acquisition(value: object, location: str, *, encode: bool) -> dict:
    _keys(
        value,
        {
            "status",
            "completion",
            "expected_samples",
            "captured_at",
            "source_dtype",
            "encoding",
            "context",
            "reasons",
            "flags",
        },
        location,
    )
    result = dict(value)
    if result["status"] not in ("valid", "invalid", "unknown"):
        raise ValueError(f"{location}.status: unsupported acquisition status")
    if result["completion"] not in ("complete", "partial", "not_started", "unknown"):
        raise ValueError(f"{location}.completion: unsupported completion state")
    expected = _inline_decode(
        result["expected_samples"], int | None, f"{location}.expected_samples"
    )
    if expected is not None and expected < 0:
        raise ValueError(f"{location}.expected_samples: must be nonnegative")
    _timestamp(result["captured_at"], f"{location}.captured_at")
    for name in ("source_dtype", "encoding"):
        _inline_decode(result[name], str | None, f"{location}.{name}")
    if encode:
        result["context"] = _inline_encode(
            result["context"], AcquisitionContext | None, f"{location}.context"
        )
        if isinstance(result["reasons"], tuple):
            result["reasons"] = list(result["reasons"])
    else:
        result["context"] = _inline_decode(
            result["context"], AcquisitionContext | None, f"{location}.context"
        )
    result["reasons"] = list(
        _inline_decode(result["reasons"], tuple[str, ...], f"{location}.reasons")
    )
    if type(result["flags"]) is not dict or any(
        type(k) is not str or type(v) is not str for k, v in result["flags"].items()
    ):
        raise ValueError(f"{location}.flags: expected string snapshot object")
    result["flags"] = dict(result["flags"])
    return result


def _quality(value: object, location: str) -> tuple[dict, ...]:
    if type(value) not in (tuple, list):
        raise ValueError(f"{location}: expected quality list")
    result = []
    for i, item in enumerate(value):
        _keys(item, {"code", "severity", "origin", "message"}, f"{location}[{i}]")
        for key in item:
            _text(item[key], f"{location}[{i}].{key}", nonempty=True)
        if item["severity"] not in ("info", "warning", "error"):
            raise ValueError(f"{location}[{i}]: invalid severity")
        if item["origin"] not in ("caller", "software"):
            raise ValueError(f"{location}[{i}]: invalid origin")
        result.append(dict(item))
    return tuple(result)


def _schema_keys(record: dict) -> set[str]:
    kind = record["kind"]
    if kind in _SPECIAL_KEYS:
        return _COMMON | _SPECIAL_KEYS[kind]
    schema = _BY_KIND[kind]
    names = {field.name for field in fields(schema.cls)}
    for attr, (name, _, _) in schema.arrays.items():
        names.remove(attr)
        names.add(name)
    for attr, (name, _, _) in schema.references.items():
        names.remove(attr)
        names.add(name)
    if kind == "inverse_design":
        names |= {"excitation_id", "method_version", "acceptance_criteria_version"}
    elif kind == "impulse_response":
        names.remove("recording")
        names.add("recording_id")
    elif kind == "delay_correction" and "assessment_id" not in record:
        # 通常校正の旧grammarにはnullの新fieldも加えない。新fieldがある場合は
        # 必ず実在assessmentへの参照を要求し、曖昧な第三の状態を作らない。
        names.remove("assessment_id")
    if kind in ("loopback_calibration", "delay_correction") and "path_policy_version" not in record:
        # 旧記録の省略形は常に旧規則。派生bundleは旧記録と新規則の記録を併せ持てる。
        names.remove("path_policy_version")
    return _COMMON | names


def _record_scalars(record: dict) -> dict:
    """配列が不要な型・設定を先に検査する。設定不足を既定値で埋めない。"""
    identifier, kind = record["id"], record["kind"]
    if kind == "excitation":
        return {
            "measurement_config": _inline_decode(
                record["measurement_config"],
                MeasurementConfig,
                f"{identifier}.measurement_config",
            ),
            "sample_counts": _inline_decode(
                record["sample_counts"], SampleCounts, f"{identifier}.sample_counts"
            ),
            "source": _inline_decode(
                record["source"],
                Literal["provided", "recovered_from_design"],
                f"{identifier}.source",
            ),
        }
    if kind == "recording":
        sample_rate = _inline_decode(
            record["sample_rate_hz"], float, f"{identifier}.sample_rate_hz"
        )
        if sample_rate <= 0:
            raise ValueError(f"{identifier}.sample_rate_hz: must be positive")
        return {
            "sample_rate_hz": sample_rate,
            "acquisition": _acquisition(
                record["acquisition"], f"{identifier}.acquisition", encode=False
            ),
            "quality": _quality(record["quality"], f"{identifier}.quality"),
        }
    if kind == "operation_failure":
        result = {
            name: _text(record[name], f"{identifier}.{name}", nonempty=name != "message")
            for name in ("operation", "error_type", "message")
        }
        if type(record["requested_settings"]) is not dict:
            raise ValueError(f"{identifier}.requested_settings: expected an object")
        result["requested_settings"] = _json_decode(
            record["requested_settings"], f"{identifier}.requested_settings", diagnostic=False
        )
        result["diagnostics"] = _diagnostics_decode(
            record["diagnostics"], f"{identifier}.diagnostics"
        )
        return result
    if kind == "analysis_run":
        if record["method_version"] != "offline-reanalysis-v1":
            raise ValueError(f"{identifier}: unsupported analysis method version")
        operation = _inline_decode(
            record["operation"],
            Literal["reuse_inverse", "redesign_inverse"],
            f"{identifier}.operation",
        )
        if type(record["input_ids"]) is not list or not record["input_ids"]:
            raise ValueError(f"{identifier}: analysis inputs must be nonempty")
        if type(record["output_ids"]) is not list:
            raise ValueError(f"{identifier}: analysis outputs must be a list")
        if record["failure_id"] is None and not record["output_ids"]:
            raise ValueError(f"{identifier}: successful analysis must contain outputs")
        result = {"operation": operation, "method_version": record["method_version"]}
        for name in ("settings", "comparisons"):
            if type(record[name]) is not dict:
                raise ValueError(f"{identifier}.{name}: expected a JSON object")
            result[name] = _json_decode(record[name], f"{identifier}.{name}", diagnostic=False)
        return result
    schema = _BY_KIND[kind]
    if kind in ("loopback_calibration", "delay_correction"):
        if "path_policy_version" not in record:
            record = {**record, "path_policy_version": LEGACY_PATH_POLICY}
        elif record["path_policy_version"] != DELAY_PATH_POLICY:
            raise ValueError(f"{identifier}: unsupported path_policy_version")
    return {
        field.name: _inline_decode(
            record[field.name], _HINTS[schema.cls][field.name], f"{identifier}.{field.name}"
        )
        for field in fields(schema.cls)
        if field.name not in schema.arrays
        and field.name not in schema.references
        and not (kind == "impulse_response" and field.name == "recording")
    }


def _references(record: dict) -> list[tuple[str, str | None]]:
    kind = record["kind"]
    result = []
    schema = _BY_KIND.get(kind)
    specifications = dict(_SPECIAL_REFS.get(kind, {}))
    if schema is not None:
        specifications.update(
            {name: (target, many, False) for name, target, many in schema.references.values()}
        )
    for name, (target, many, nullable) in specifications.items():
        if kind == "delay_correction" and name == "assessment_id" and name not in record:
            continue
        value = record[name]
        if value is None and nullable:
            continue
        values = value if many else [value]
        if type(values) is not list:
            raise ValueError(f"{record['id']}.{name}: expected list of record IDs")
        for item in values:
            result.append((_id(item, f"{record['id']}.{name}"), target))
    return result


def _array_specs(record: dict) -> dict[str, tuple[str, tuple[str, ...]]]:
    result = dict(_SPECIAL_ARRAYS.get(record["kind"], {}))
    schema = _BY_KIND.get(record["kind"])
    if schema is not None:
        result.update({name: (role, dtypes) for name, role, dtypes in schema.arrays.values()})
    return result


def array_roles(records: list[dict]) -> dict[str, str]:
    """配列記述子の role を、参照している既知フィールドの役割と照合するための表。"""
    roles = {}
    for record in records:
        for name, (role, _) in _array_specs(record).items():
            identifier = record[name]
            if identifier is None and record["kind"] == "recording":
                continue
            _id(identifier, f"{record['id']}.{name}", "a_")
            if identifier in roles and roles[identifier] != role:
                raise ValueError(f"{record['id']}.{name}: conflicting array role")
            roles[identifier] = role
    return roles


def _topological(records: list[dict], roots: list[str]) -> tuple[dict[str, dict], list[str]]:
    if type(records) is not list or type(roots) is not list or not roots:
        raise ValueError("records must be a list and roots a nonempty list")
    by_id = {}
    for record in records:
        if type(record) is not dict:
            raise ValueError("record must be an object")
        identifier = _id(record.get("id"), "record.id")
        kind = _text(record.get("kind"), f"{identifier}.kind")
        if kind not in _BY_KIND and kind not in _SPECIAL_KEYS:
            raise ValueError(f"{identifier}: unsupported record kind {kind!r}")
        _keys(record, _schema_keys(record), identifier)
        validate_provenance(record["provenance"], f"{identifier}.provenance")
        if identifier in by_id:
            raise ValueError(f"duplicate record ID {identifier}")
        if kind == "inverse_design" and (
            record["method_version"] != "finite-regularized-fir-v1"
            or record["acceptance_criteria_version"] != "inverse-acceptance-v1"
        ):
            raise ValueError(f"{identifier}: unsupported inverse method/acceptance version")
        if kind == "peak_delay_estimate" and record["method_version"] != "finite-sinc-main-peak-v1":
            raise ValueError(f"{identifier}: unsupported delay method version")
        if (
            kind == "bounded_calibration_assessment"
            and record["method_version"] != BOUNDED_METHOD_VERSION
        ):
            raise ValueError(f"{identifier}: unsupported bounded assessment method version")
        _record_scalars(record)
        by_id[identifier] = record
    dependencies = {}
    for identifier, record in by_id.items():
        dependencies[identifier] = []
        for target, kind in _references(record):
            if target not in by_id:
                raise ValueError(f"{identifier}: missing referenced record {target}")
            if kind is not None and by_id[target]["kind"] != kind:
                raise ValueError(f"{identifier}: reference {target} must have kind {kind}")
            dependencies[identifier].append(target)
    # 明示スタックで巡回し、深い failure 入力履歴でも Python 再帰へ依存しない。
    states, order = {}, []
    for root in roots:
        _id(root, "roots")
        if root not in by_id:
            raise ValueError(f"roots: missing record {root}")
        stack = [(root, False)]
        while stack:
            identifier, finish = stack.pop()
            if finish:
                states[identifier] = 2
                order.append(identifier)
                continue
            state = states.get(identifier, 0)
            if state == 2:
                continue
            if state == 1:
                raise ValueError(f"{identifier}: cyclic record reference")
            states[identifier] = 1
            stack.append((identifier, True))
            stack.extend((parent, False) for parent in reversed(dependencies[identifier]))
    if set(states) != set(by_id):
        raise ValueError(
            f"unreferenced records outside roots closure: {sorted(set(by_id) - set(states))}"
        )
    return by_id, order


def validate_graph_structure(records: list[dict], roots: list[str]) -> dict[str, str]:
    """配列読込前に全キー・inline型/設定・参照閉包・版・由来を検査する。"""
    _topological(records, roots)
    return array_roles(records)


@dataclass(frozen=True)
class EncodedGraph:
    records: list[dict]
    arrays: dict[str, np.ndarray]
    roles: dict[str, str]
    roots: list[str]
    objects: dict[str, object]


def _same_sample_bits(
    actual: np.ndarray, expected: np.ndarray, *, promote_float32: bool = False
) -> bool:
    """全長の比較用bytesを作らず、符号付き零も含めて固定幅ごとに照合する。"""
    if (
        type(actual) is not np.ndarray
        or type(expected) is not np.ndarray
        or actual.ndim != 1
        or expected.ndim != 1
        or actual.shape != expected.shape
    ):
        return False
    if actual.dtype != expected.dtype and not (
        promote_float32 and actual.dtype == np.float32 and expected.dtype == np.float64
    ):
        return False
    # 最大64 Ki標本の昇格・bytesだけを一時確保する。record数では増えない。
    for start in range(0, actual.size, 65_536):
        section = slice(start, start + 65_536)
        left = np.asarray(actual[section], dtype=expected.dtype).tobytes()
        right = expected[section].tobytes()
        if left != right:
            return False
    return True


def _check_excitation_reference(design: InverseDesign, excitation: StoredExcitation) -> None:
    """保存専用の参照先を照合する。生成関数を使わず実出力の正確な昇格だけを見る。"""
    if excitation.measurement_config != design.measurement_config or not _same_sample_bits(
        excitation.samples, design.excitation, promote_float32=True
    ):
        raise ValueError("referenced excitation differs from inverse design samples/config")


def _check_recording_reference(source: ImpulseResponse, recording: Recording) -> None:
    """IR の配列と保存専用 Recording の関係は参照 ID が残る codec で照合する。"""
    if recording.samples is None or recording.samples.dtype != np.float64:
        raise ValueError("referenced Recording must hold the float64 analysis copy")
    if (
        not _same_sample_bits(recording.samples, source.recording)
        or recording.sample_rate_hz != source.sample_rate_hz
    ):
        raise ValueError("referenced Recording samples/rate differ from ImpulseResponse")
    if recording.excitation is not None:
        _check_excitation_reference(source.design, recording.excitation)


def encode_graph(
    roots: Sequence[object],
    *,
    recording_sources: Mapping[int, Recording] | None = None,
    retained: EncodedGraph | None = None,
) -> EncodedGraph:
    """選択結果から親の閉包を登録する。値が等しいだけの別測定は統合しない。

    retainedは読込済みの元グラフ。再解析の親を再符号化せず、元の取得情報・
    共有配列・IDを保つ。新しい閉包だけを追記し、同値の別測定は統合しない。
    """
    if isinstance(roots, (str, bytes)) or not isinstance(roots, Sequence) or not roots:
        raise ValueError("roots must be a nonempty sequence of supported result objects")
    records, arrays, roles, objects = [], {}, {}, {}
    object_ids, array_ids, active = {}, {}, set()
    if retained is not None:
        records = deepcopy(retained.records)
        arrays, roles, objects = dict(retained.arrays), dict(retained.roles), dict(retained.objects)
        object_ids = {id(obj): identifier for identifier, obj in objects.items()}
        array_ids = {(id(array), roles[key]): key for key, array in arrays.items()}
    bindings = {} if recording_sources is None else dict(recording_sources)
    if any(type(key) is not int or type(value) is not Recording for key, value in bindings.items()):
        raise ValueError("recording_sources must map ImpulseResponse identities to Recording")
    used_bindings = set()
    # 明示された取得境界が IR 内の同じ配列を持つ場合、その情報を優先する。
    recordings = {}
    for obj in roots:
        if type(obj) is Recording and obj.samples is not None:
            if id(obj.samples) in recordings and recordings[id(obj.samples)] is not obj:
                raise ValueError("multiple Recording metadata objects refer to the same array")
            recordings[id(obj.samples)] = obj
    recovered = {}

    def next_id(prefix: str, existing: Mapping) -> str:
        number = len(existing) + 1
        while (identifier := f"{prefix}_{number:06d}") in existing:
            number += 1
        return identifier

    def add_array(samples: np.ndarray, role: str, dtypes: tuple[str, ...]) -> str:
        if type(samples) is not np.ndarray or samples.ndim != 1:
            raise ValueError(f"{role}: expected a one-dimensional ndarray")
        canonical = samples.dtype.newbyteorder("<").str
        if canonical not in dtypes:
            raise ValueError(f"{role}: dtype {samples.dtype.str} not in {dtypes}")
        key = (id(samples), role)
        if key not in array_ids:
            identifier = next_id("a", arrays)
            array_ids[key] = identifier
            # 保存中に呼出し側の可変バッファが変わっても、同じ保存の値は一貫する。
            copied = np.array(samples, dtype=np.dtype(canonical), order="C", copy=True)
            copied.flags.writeable = False
            arrays[identifier], roles[identifier] = copied, role
        return array_ids[key]

    def excitation_for(design: InverseDesign) -> StoredExcitation:
        key = id(design)
        if key not in recovered:
            reference = design.excitation
            if type(reference) is not np.ndarray or reference.dtype != np.float64:
                raise ValueError("inverse_design.excitation must be float64")
            with np.errstate(over="ignore", invalid="ignore", under="ignore"):
                output = reference.astype(np.float32)
            finite = all(
                np.isfinite(output[start : start + 65_536]).all()
                for start in range(0, output.size, 65_536)
            )
            if not finite or not _same_sample_bits(output, reference, promote_float32=True):
                raise ValueError("inverse_design.excitation is not an exact float32 reference")
            recovered[key] = StoredExcitation(
                output, design.measurement_config, source="recovered_from_design"
            )
        return recovered[key]

    def visit(obj: object) -> str:
        key = id(obj)
        if key in active:
            raise ValueError("cyclic result-object reference")
        if key in object_ids:
            return object_ids[key]
        if len(active) > 128:
            raise ValueError("result graph depth exceeds encoder traversal limit")
        cls = type(obj)
        schema = _BY_CLASS.get(cls)
        kind = (
            schema.kind
            if schema
            else {
                StoredExcitation: "excitation",
                Recording: "recording",
                OperationFailure: "operation_failure",
                AnalysisRun: "analysis_run",
            }.get(cls)
        )
        if kind is None:
            raise TypeError(f"unsupported saved root/parent type {cls.__name__}")
        identifier = next_id("r", objects)
        object_ids[key] = identifier
        objects[identifier] = obj
        active.add(key)
        record = {"id": identifier, "kind": kind, "provenance": _unknown_provenance()}
        if cls is StoredExcitation:
            record.update(
                output_array_id=add_array(obj.samples, "excitation", ("<f4",)),
                measurement_config=_inline_encode(
                    obj.measurement_config, MeasurementConfig, f"{identifier}.measurement_config"
                ),
                sample_counts=_inline_encode(
                    obj.sample_counts, SampleCounts, f"{identifier}.sample_counts"
                ),
                source=obj.source,
            )
        elif cls is Recording:
            record.update(
                samples_array_id=None
                if obj.samples is None
                else add_array(obj.samples, "recording", ("<f4", "<f8")),
                acquired_samples_array_id=None
                if obj.acquired_samples is None
                else add_array(obj.acquired_samples, "recording", ("<f4", "<f8")),
                excitation_id=None if obj.excitation is None else visit(obj.excitation),
                sample_rate_hz=_inline_encode(
                    obj.sample_rate_hz, float, f"{identifier}.sample_rate_hz"
                ),
                acquisition=_acquisition(obj.acquisition, f"{identifier}.acquisition", encode=True),
                quality=list(_quality(obj.quality, f"{identifier}.quality")),
            )
        elif cls is OperationFailure:
            requested = encode_diagnostic(obj.requested_settings)
            _json_decode(requested, f"{identifier}.requested_settings", diagnostic=False)
            record.update(
                operation=obj.operation,
                error_type=obj.error_type,
                message=obj.message,
                input_ids=[visit(parent) for parent in obj.inputs],
                requested_settings=requested,
                diagnostics=encode_diagnostic(obj.diagnostics),
            )
        elif cls is AnalysisRun:
            record.update(
                operation=obj.operation,
                input_ids=[visit(parent) for parent in obj.inputs],
                output_ids=[visit(result) for result in obj.outputs],
                failure_id=None if obj.failure is None else visit(obj.failure),
                settings=_json_decode(obj.settings, f"{identifier}.settings", diagnostic=False),
                comparisons=_json_decode(
                    obj.comparisons, f"{identifier}.comparisons", diagnostic=False
                ),
                method_version=obj.method_version,
            )
        else:
            for field in fields(cls):
                attr, value = field.name, getattr(obj, field.name)
                if attr in schema.arrays:
                    name, role, dtypes = schema.arrays[attr]
                    record[name] = add_array(value, role, dtypes)
                elif attr in schema.references:
                    name, _, many = schema.references[attr]
                    if cls is DelayCorrection and attr == "assessment" and value is None:
                        continue
                    record[name] = [visit(parent) for parent in value] if many else visit(value)
                elif cls is ImpulseResponse and attr == "recording":
                    recording = bindings.get(id(obj), recordings.get(id(value)))
                    if id(obj) in bindings:
                        used_bindings.add(id(obj))
                        _check_recording_reference(obj, recording)
                    if recording is None:
                        recording = Recording(
                            value, obj.sample_rate_hz, excitation=excitation_for(obj.design)
                        )
                        recordings[id(value)] = recording
                    record["recording_id"] = visit(recording)
                elif attr == "path_policy_version" and value == LEGACY_PATH_POLICY:
                    # 旧recordの再保存時にも元のキー集合を保ち、参照元の指紋と一致させる。
                    continue
                else:
                    record[attr] = _inline_encode(value, _HINTS[cls][attr], f"{identifier}.{attr}")
            if cls is InverseDesign:
                record.update(
                    excitation_id=visit(excitation_for(obj)),
                    method_version="finite-regularized-fir-v1",
                    acceptance_criteria_version="inverse-acceptance-v1",
                )
        active.remove(key)
        records.append(record)
        return identifier

    root_ids = [] if retained is None else list(dict.fromkeys(retained.roots))
    for root in roots:
        identifier = visit(root)
        if retained is None or identifier not in root_ids:
            root_ids.append(identifier)
    if set(bindings) != used_bindings:
        raise ValueError("recording_sources contains an ImpulseResponse outside the roots closure")
    validate_graph_structure(records, root_ids)
    return EncodedGraph(records, arrays, roles, root_ids, objects)


def _restore_array_wrapper(cls: type, arguments: dict) -> object:
    """検査済みの所有配列を共有し、record 数に比例した再コピーを防ぐ。

    公開 constructor の防御的コピーは、可変な呼出し元配列を受け取るためのもの。
    読込境界では全スカラーと配列型を既に検査し、array ID ごとに読取専用の
    所有列を確保している。この二つの許可した容器だけ、同じ列をそのまま保持する。
    record 自体は毎回別に作り、値が同じだけの測定を一つに統合しない。
    """
    if cls not in (StoredExcitation, Recording):
        raise TypeError("unsupported array wrapper")
    if set(arguments) != {field.name for field in fields(cls)}:
        raise ValueError("incomplete decoded array wrapper")
    obj = object.__new__(cls)
    for name, value in arguments.items():
        object.__setattr__(obj, name, value)
    return obj


def decode_graph(
    records: list[dict], arrays: dict[str, np.ndarray], roots: list[str]
) -> dict[str, object]:
    """保存値を再計算せず、親から一度ずつ型付きオブジェクトを復元する。"""
    by_id, order = _topological(records, roots)
    roles = array_roles(records)
    if set(arrays) != set(roles):
        raise ValueError(
            f"array closure mismatch: missing {sorted(set(roles) - set(arrays))}, "
            f"unreferenced {sorted(set(arrays) - set(roles))}"
        )
    restored_arrays = {}
    for record in records:
        for name, (_, dtypes) in _array_specs(record).items():
            identifier = record[name]
            if identifier is None and record["kind"] == "recording":
                continue
            array = arrays[identifier]
            if type(array) is not np.ndarray or array.ndim != 1 or array.dtype.str not in dtypes:
                raise ValueError(f"{record['id']}.{name}: invalid array dtype/shape")
            if identifier not in restored_arrays:
                if array.flags.owndata and not array.flags.writeable and array.flags.c_contiguous:
                    restored_arrays[identifier] = array
                else:
                    owned = np.array(array, order="C", copy=True)
                    owned.flags.writeable = False
                    restored_arrays[identifier] = owned
    objects = {}
    for identifier in order:
        record = by_id[identifier]
        kind = record["kind"]
        schema = _BY_KIND.get(kind)
        try:
            arguments = _record_scalars(record)
            if kind == "excitation":
                arguments["samples"] = restored_arrays[record["output_array_id"]]
                obj = _restore_array_wrapper(StoredExcitation, arguments)
            elif kind == "recording":
                arguments.update(
                    samples=None
                    if record["samples_array_id"] is None
                    else restored_arrays[record["samples_array_id"]],
                    excitation=None
                    if record["excitation_id"] is None
                    else objects[record["excitation_id"]],
                    acquired_samples=None
                    if record["acquired_samples_array_id"] is None
                    else restored_arrays[record["acquired_samples_array_id"]],
                )
                obj = _restore_array_wrapper(Recording, arguments)
            elif kind == "operation_failure":
                arguments["inputs"] = tuple(objects[k] for k in record["input_ids"])
                obj = OperationFailure(**arguments)
            elif kind == "analysis_run":
                arguments.update(
                    inputs=tuple(objects[k] for k in record["input_ids"]),
                    outputs=tuple(objects[k] for k in record["output_ids"]),
                    failure=None if record["failure_id"] is None else objects[record["failure_id"]],
                )
                obj = AnalysisRun(**arguments)
            else:
                for field in fields(schema.cls):
                    name = field.name
                    if name in schema.arrays:
                        arguments[name] = restored_arrays[record[schema.arrays[name][0]]]
                    elif name in schema.references:
                        saved, _, many = schema.references[name]
                        if (
                            kind == "delay_correction"
                            and name == "assessment"
                            and saved not in record
                        ):
                            arguments[name] = None
                            continue
                        arguments[name] = (
                            tuple(objects[k] for k in record[saved])
                            if many
                            else objects[record[saved]]
                        )
                    elif kind == "impulse_response" and name == "recording":
                        arguments[name] = objects[record["recording_id"]].samples
                obj = schema.cls(**arguments)
                if kind == "inverse_design":
                    _check_excitation_reference(obj, objects[record["excitation_id"]])
                elif kind == "impulse_response":
                    _check_recording_reference(obj, objects[record["recording_id"]])
            objects[identifier] = obj
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{identifier} ({kind}): {exc}") from exc
    return objects
