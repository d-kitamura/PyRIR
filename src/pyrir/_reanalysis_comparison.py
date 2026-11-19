"""再解析前後の差を報告する。数値目標や実機精度の合否は判定しない。

配列の同じ添字だけを比較し、長さが違う結果を暗黙に補間・整列しない。
保存のビット保持、非有限値の分類、有限値の数値差を別々に記録する。
"""

import math
from dataclasses import asdict, fields

import numpy as np

from pyrir.analysis import FrequencyResponse
from pyrir.calibration import LoopbackCalibration, LoopbackTrial
from pyrir.calibration_policy import BoundedCalibrationAssessment
from pyrir.config import (
    CalibrationConfig,
    DelayConfig,
    InverseConfig,
    IRWindowConfig,
    MeasurementConfig,
    SpectrumConfig,
)
from pyrir.correction import CorrectedFrequencyResponse, DelayCorrection
from pyrir.delay import PeakDelayEstimate
from pyrir.inverse import ImpulseResponse, InverseDesign
from pyrir.windowing import IRView

_CHUNK = 65_536
_RESULT_TYPES = (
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
_CONFIG_TYPES = (
    MeasurementConfig,
    InverseConfig,
    IRWindowConfig,
    SpectrumConfig,
    DelayConfig,
    CalibrationConfig,
)
_CLASSES = ("finite", "nan", "+inf", "-inf")
_PARENT_FIELDS = {
    "source",
    "view",
    "design",
    "response",
    "correction",
    "estimate",
    "calibration",
    "assessment",
    "context",
}


def _classify(values: np.ndarray) -> np.ndarray:
    """複素数も実部・虚部を別々に分類し、NaNと無限大を同一視しない。"""
    result = np.zeros(values.shape, dtype=np.uint8)
    result[np.isnan(values)] = 1
    result[np.isposinf(values)] = 2
    result[np.isneginf(values)] = 3
    return result


def _components(values: np.ndarray) -> tuple[np.ndarray, ...]:
    return (values.real, values.imag) if values.dtype.kind == "c" else (values,)


def _array_summary(values: np.ndarray) -> dict:
    if values.dtype.kind == "b":
        counts = {"true": 0, "false": 0}
        for start in range(0, values.size, _CHUNK):
            chunk = values[start : start + _CHUNK]
            count = int(np.count_nonzero(chunk))
            counts["true"] += count
            counts["false"] += chunk.size - count
    else:
        names = ("real", "imaginary") if values.dtype.kind == "c" else ("real",)
        counts = {name: dict.fromkeys(_CLASSES, 0) for name in names}
        for start in range(0, values.size, _CHUNK):
            for name, component in zip(
                names, _components(values[start : start + _CHUNK]), strict=True
            ):
                labels = _classify(component)
                for index, label in enumerate(_CLASSES):
                    counts[name][label] += int(np.count_nonzero(labels == index))
    return {"shape": list(values.shape), "dtype": values.dtype.str, "class_counts": counts}


def _array_difference(before: np.ndarray, after: np.ndarray, *, phase: bool) -> dict:
    # 数値コアは一次元配列だけを返す。意図せぬ高次元配列をflattenしない。
    if before.ndim != 1 or after.ndim != 1:
        raise ValueError("comparison expects one-dimensional result arrays")
    same_shape = before.shape == after.shape
    same_dtype = before.dtype == after.dtype
    report = {
        "before": _array_summary(before),
        "after": _array_summary(after),
        "shape_equal": same_shape,
        "dtype_equal": same_dtype,
        "bitwise_equal": same_shape and same_dtype,
        "classifications_equal": None,
        "jointly_finite_count": 0,
        "max_abs_difference": None,
        "difference_reason": None,
    }
    if phase:
        report["max_phasor_difference"] = None
    if not same_shape:
        report["difference_reason"] = "array shapes differ; no alignment or interpolation applied"
        return report
    if (before.dtype.kind == "b") != (after.dtype.kind == "b") or (
        (before.dtype.kind == "c") != (after.dtype.kind == "c")
    ):
        report["difference_reason"] = "array numeric kinds differ"
        return report

    classifications_equal = True
    maximum = 0.0
    phasor_maximum = 0.0
    overflow = False
    for start in range(0, before.size, _CHUNK):
        old = before[start : start + _CHUNK]
        new = after[start : start + _CHUNK]
        if report["bitwise_equal"] and old.tobytes() != new.tobytes():
            report["bitwise_equal"] = False
        if old.dtype.kind == "b":
            classifications_equal &= bool(np.array_equal(old, new))
            continue
        for first, second in zip(_components(old), _components(new), strict=True):
            classifications_equal &= bool(np.array_equal(_classify(first), _classify(second)))
        finite = np.isfinite(old) & np.isfinite(new)
        count = int(np.count_nonzero(finite))
        report["jointly_finite_count"] += count
        if not count:
            continue
        # float32どうしの比較もfloat64で差を評価する。float64自体の範囲を
        # 超える差はnullと理由にし、JSONへInfinityを流さない。
        dtype = np.complex128 if old.dtype.kind == "c" else np.float64
        first = old[finite].astype(dtype, copy=False)
        second = new[finite].astype(dtype, copy=False)
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            differences = np.abs(first - second)
        if not np.all(np.isfinite(differences)):
            overflow = True
        else:
            maximum = max(maximum, float(np.max(differences)))
        if phase:
            # ±πの枝をまたぐ位相を約2πの誤差と判断しない。両位相の
            # 単位複素数間の距離を追加し、通常の数値差と区別する。
            phasor_difference = np.abs(np.exp(1j * first) - np.exp(1j * second))
            phasor_maximum = max(phasor_maximum, float(np.max(phasor_difference)))
    report["classifications_equal"] = classifications_equal
    if before.dtype.kind == "b":
        report["difference_reason"] = "Boolean masks use exact comparison"
    elif not report["jointly_finite_count"]:
        report["difference_reason"] = "no jointly finite samples"
    elif overflow:
        report["difference_reason"] = "finite-sample difference exceeds float64 range"
    else:
        report["max_abs_difference"] = maximum
    if phase and report["jointly_finite_count"]:
        report["max_phasor_difference"] = phasor_maximum
    return report


def _scalar(value: object) -> object:
    if isinstance(value, float) and not math.isfinite(value):
        classification = "nan" if math.isnan(value) else "+inf" if value > 0 else "-inf"
        return {"value": None, "classification": classification}
    return value


def compare_results(before: object, after: object) -> dict:
    """同型の結果の直接フィールドを比較し、有限なJSON値だけを返す。

    親結果は呼出し側が処理履歴の各段階として別に比較する。取得情報や
    品質の再判定は行わない。異なる長さの列の差や物理的な合否を捏造しない。
    """
    if type(before) not in _RESULT_TYPES or type(after) is not type(before):
        raise TypeError("comparison requires two supported results of the same type")
    report = {"result_type": type(before).__name__, "arrays": {}, "scalars": {}, "configs": {}}
    for field in fields(before):
        if field.name in _PARENT_FIELDS:
            continue
        first = getattr(before, field.name)
        second = getattr(after, field.name)
        if isinstance(first, np.ndarray) and isinstance(second, np.ndarray):
            report["arrays"][field.name] = _array_difference(
                first, second, phase=field.name == "phase_rad"
            )
        elif type(first) in _CONFIG_TYPES and type(second) is type(first):
            report["configs"][field.name] = {
                "before": asdict(first),
                "after": asdict(second),
                "equal": first == second,
            }
        elif (first is None or type(first) in (str, bool, int, float)) and (
            second is None or type(second) in (str, bool, int, float)
        ):
            left, right = _scalar(first), _scalar(second)
            report["scalars"][field.name] = {
                "before": left,
                "after": right,
                "equal": left == right,
            }
        elif (
            type(first) is tuple
            and type(second) is tuple
            and all(type(value) is str for value in (*first, *second))
        ):
            # D044の選択/非選択IDと理由を取得順のまま比較する。個数だけが
            # 同じ別集合や、順序が変わった履歴を同一と報告しない。
            report.setdefault("sequences", {})[field.name] = {
                "before": list(first),
                "after": list(second),
                "equal": first == second,
            }
    return report
