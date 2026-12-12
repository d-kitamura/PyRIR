"""原録音から判断支援情報を作る。波形・取得状態・IRを変更しない。

先頭／末尾0.5秒は録再配列の座標であり、マイクでの刺激到来時刻ではない。
閾値は測定仕様§4–6の工学的な注意喚起値で、規格の合否値ではない。
末尾レベルが低くても、未取得の応答・非線形性・SNRを保証できない。
"""

from __future__ import annotations

import math

import numpy as np

from pyrir._acquisition_models import REPETITIONS_FLAG
from pyrir.levels import signal_levels
from pyrir.storage import Recording

__all__ = ["assess_recording_quality", "validate_quality_report", "QUALITY_WARNING_CODES"]

QUALITY_WARNING_CODES = frozenset(
    {
        "input_out_of_range",
        "pre_mean_bias_candidate",
        "recording_tail_level_elevated",
        "recording_tail_without_reference",
        "pre_window_unavailable",
        "tail_window_unavailable",
    }
)

_FORMAT = "pyrir-measurement-quality"
_VERSION = "1.0.0"
_WINDOW_SECONDS = 0.5
_CLIP_FS = 10 ** (-0.1 / 20)
_DC_FS = 1e-3
_TAIL_RATIO = math.sqrt(2)
_TAIL_DB = 10 * math.log10(2)


def _events(samples, *, threshold: float, inclusive: bool, state: str) -> dict:
    """取得と同じdtypeで閾値を比較する。非有限列の有限部分だけを数えない。"""
    dtype = None if samples is None else str(samples.dtype)
    effective = threshold if samples is None else float(samples.dtype.type(threshold))
    result = {
        "state": "available" if state in ("finite", "zero") else state,
        "threshold_fs": effective,
        "comparison_dtype": dtype,
        "inclusive": inclusive,
        "count": None,
        "longest_run": None,
        "first_index": None,
        "first_sign": None,
    }
    if result["state"] != "available":
        return result
    absolute = np.abs(samples)
    boundary = samples.dtype.type(threshold)
    mask = absolute >= boundary if inclusive else absolute > boundary
    count = int(np.count_nonzero(mask))
    result.update(count=count, longest_run=0)
    if count:
        first = int(np.argmax(mask))
        # Falseで両端を挟み、各連続区間の始点／終点を対にする。
        edges = np.flatnonzero(np.diff(np.concatenate(([False], mask, [False]))))
        result.update(
            longest_run=int(np.max(edges[1::2] - edges[::2])),
            first_index=first,
            first_sign="positive" if samples[first] > 0 else "negative",
        )
    return result


def _mean(samples, peak: float) -> float:
    """尺度を変えて和のoverflowを避ける。平均はDC除去に利用しない。"""
    if peak == 0:
        return 0.0
    return peak * (math.fsum(float(v) / peak for v in samples) / samples.size)


def _window(samples, start, stop, reasons) -> dict:
    result = {
        "state": "unavailable" if reasons else "available",
        "reasons": list(reasons),
        "start_sample": start,
        "stop_sample": stop,
        "mean_fs": None,
        "levels": None,
    }
    if not reasons:
        values = samples[start:stop]
        levels = signal_levels(values)
        result.update(mean_fs=_mean(values, levels["peak_fs"]), levels=levels)
    return result


def _tail_comparison(pre: dict, tail: dict) -> dict:
    result = {
        "state": "unavailable",
        "elevated": None,
        "rms_ratio": None,
        "ratio_state": "unavailable",
        "level_difference_db": None,
    }
    if pre["state"] != "available" or tail["state"] != "available":
        return result
    a, b = pre["levels"], tail["levels"]
    if a["state"] == "zero":
        state = "both_zero" if b["state"] == "zero" else "zero_reference"
        result.update(state=state, ratio_state=state)
        return result
    if b["state"] == "zero":
        result.update(state="zero_tail", elevated=False, rms_ratio=0.0, ratio_state="zero")
        return result
    # 非ゼロ列の線形RMSがunderflowした場合も、実際の全ゼロとは区別する。
    difference = b["rms_dbfs"] - a["rms_dbfs"]
    # subnormalは正でも間隔が粗く、sqrt(2)*最小subnormalが同じ値へ
    # 丸まる。その範囲は非ゼロのlog値を使い、同じRMSを上昇と判定しない。
    if a["rms_fs"] >= np.finfo(np.float64).tiny and b["rms_fs"] >= np.finfo(np.float64).tiny:
        elevated = b["rms_fs"] >= _TAIL_RATIO * a["rms_fs"]
        ratio = b["rms_fs"] / a["rms_fs"]
    else:
        elevated = difference >= _TAIL_DB
        try:
            ratio = 10 ** (difference / 20)
        except OverflowError:
            ratio = math.inf
    ratio_state = (
        "finite" if math.isfinite(ratio) and ratio > 0 else "overflow" if ratio else "underflow"
    )
    result.update(
        state="evaluated",
        elevated=bool(elevated),
        rms_ratio=ratio if ratio_state == "finite" else None,
        ratio_state=ratio_state,
        level_difference_db=difference,
    )
    return result


def _decisions(report: dict) -> tuple[dict, dict, list[dict]]:
    pre, tail = report["windows"]["pre"], report["windows"]["tail"]
    dc = {
        "state": pre["state"],
        "candidate": None if pre["state"] != "available" else abs(pre["mean_fs"]) >= _DC_FS,
    }
    comparison = _tail_comparison(pre, tail)
    warnings = []

    def warn(code, message, severity="warning"):
        warnings.append({"code": code, "severity": severity, "message": message})

    if report["over_range"]["state"] == "available" and report["over_range"]["count"]:
        warn(
            "input_out_of_range", "録音に絶対値1 FSを超える値があります。原録音は変更していません。"
        )
    if dc["candidate"]:
        warn(
            "pre_mean_bias_candidate",
            "先頭の出力無音区間に平均の偏りがあります。DC・低域成分・外乱を確認してください。自動補正は行いません。",
        )
    if comparison["elevated"]:
        warn(
            "recording_tail_level_elevated",
            "録音末尾のRMSが先頭区間より約3.01 dB以上高くなっています。応答尾部や外乱を確認してください。",
        )
    if comparison["state"] == "zero_reference":
        warn(
            "recording_tail_without_reference",
            "先頭区間が全ゼロで、録音末尾は非ゼロです。RMS比を定義できません。接続・開始状態・応答尾部等を確認してください。",
        )
    for label, window in (("pre", pre), ("tail", tail)):
        if window["state"] != "available":
            warn(
                f"{label}_window_unavailable",
                f"{'先頭' if label == 'pre' else '末尾'}0.5秒の診断を評価できません: "
                + ", ".join(window["reasons"]),
                "info",
            )
    return dc, comparison, warnings


def assess_recording_quality(recording: Recording) -> dict:
    """実取得列を優先して診断する。戻り値はNaN/Infを含まないJSON値。

    acquired_samplesがあればそれを使い、なければsamplesを読む。前後窓は
    有効・全長・有限の取得と実出力の無音区間が確認できる場合だけ評価する。
    取得不明・中断を配列の見かけから成功に変えず、不足区間も補わない。
    """
    if type(recording) is not Recording:
        raise TypeError("recording must be Recording")
    field = "acquired_samples" if recording.acquired_samples is not None else "samples"
    samples = getattr(recording, field)
    acquisition = recording.acquisition
    status, completion = acquisition.get("status"), acquisition.get("completion")
    expected = acquisition.get("expected_samples")
    if status not in ("valid", "invalid", "unknown"):
        raise ValueError("unsupported acquisition status")
    if completion not in ("complete", "partial", "not_started", "unknown"):
        raise ValueError("unsupported acquisition completion")
    if expected is not None and (type(expected) is not int or expected < 0):
        raise ValueError("expected_samples must be a nonnegative integer or None")
    count = 0 if samples is None else int(samples.size)
    product = _WINDOW_SECONDS * recording.sample_rate_hz
    whole = math.floor(product)
    width = whole + int(product - whole >= 0.5)
    levels = signal_levels(samples)
    excitation = recording.excitation
    output = None if excitation is None else excitation.samples
    report = {
        "format": _FORMAT,
        "schema_version": _VERSION,
        "definitions": {
            "sample_rate_hz": recording.sample_rate_hz,
            "window_duration_s": _WINDOW_SECONDS,
            "window_samples": width,
            "clipping_threshold_dbfs": -0.1,
            "clipping_threshold_fs": _CLIP_FS,
            "dc_threshold_fs": _DC_FS,
            "tail_rms_ratio_threshold": _TAIL_RATIO,
            "tail_power_ratio_threshold": 2.0,
            "tail_level_difference_db": _TAIL_DB,
        },
        "source": {"field": field, "dtype": None if samples is None else str(samples.dtype)},
        "acquisition": {
            "status": status,
            "completion": completion,
            "expected_samples": expected,
            "captured_samples": count,
        },
        "input_levels": levels,
        "output_levels": signal_levels(output),
        "leading_zero_samples": None,
        "clipping": _events(samples, threshold=_CLIP_FS, inclusive=True, state=levels["state"]),
        "over_range": _events(samples, threshold=1.0, inclusive=False, state=levels["state"]),
    }
    if samples is not None:
        nonzero = samples != 0
        report["leading_zero_samples"] = int(np.argmax(nonzero)) if np.any(nonzero) else count
    reasons = []
    if width == 0:
        reasons.append("window_rounds_to_zero")
    if status != "valid" or completion != "complete":
        reasons.append("acquisition_not_valid_complete")
    if expected is None:
        reasons.append("expected_samples_unknown")
    elif count != expected:
        reasons.append("recording_length_mismatch")
    if levels["state"] not in ("finite", "zero"):
        reasons.append("recording_" + levels["state"])
    counts = None
    if excitation is None:
        reasons.append("excitation_missing")
    else:
        counts = excitation.sample_counts
        # 反復時にも実励振は1周期分を保存する。録音は全周期を通して診断し、
        # 冒頭の無音と最終周期末尾の無音を比べる。
        repetitions = acquisition.get("flags", {}).get(REPETITIONS_FLAG, "1")
        if (
            counts != excitation.measurement_config.sample_counts()
            or counts.total_samples != output.size
            or not output.size
            or expected is None
            or expected % output.size
            or repetitions != str(expected // output.size)
            or recording.sample_rate_hz != excitation.measurement_config.sample_rate_hz
        ):
            reasons.append("excitation_metadata_mismatch")
        if report["output_levels"]["state"] not in ("finite", "zero"):
            reasons.append("excitation_nonfinite_or_empty")
    pre_reasons, tail_reasons = list(reasons), list(reasons)
    tail_start = None if expected is None else expected - width
    if counts is not None:
        if counts.pre_silence_samples < width:
            pre_reasons.append("pre_silence_too_short")
        if counts.post_silence_samples < width:
            tail_reasons.append("post_silence_too_short")
        if not reasons and counts.pre_silence_samples >= width and np.any(output[:width] != 0):
            pre_reasons.append("planned_pre_window_not_zero")
        if not reasons and counts.post_silence_samples >= width and np.any(output[-width:] != 0):
            tail_reasons.append("planned_tail_window_not_zero")
    report["windows"] = {
        "pre": _window(samples, 0, width, pre_reasons),
        "tail": _window(samples, tail_start, expected, tail_reasons),
    }
    report["dc"], report["tail"], report["warnings"] = _decisions(report)
    return report


def _compare_values(stored, expected, path: tuple[str, ...], *, mean_scale=0.0):
    """配列保持とは別のスカラー再計算許容。状態・閾値・件数は厳密。"""
    if isinstance(expected, dict):
        if type(stored) is not dict or stored.keys() != expected.keys():
            raise ValueError("quality report keys mismatch: " + ".".join(path))
        if "mean_fs" in expected and expected.get("levels") is not None:
            mean_scale = expected["levels"]["peak_fs"]
        for key in expected:
            _compare_values(stored[key], expected[key], path + (key,), mean_scale=mean_scale)
        return
    if isinstance(expected, list):
        if type(stored) is not list or len(stored) != len(expected):
            raise ValueError("quality report list mismatch: " + ".".join(path))
        for item, reference in zip(stored, expected, strict=True):
            _compare_values(item, reference, path, mean_scale=mean_scale)
        return
    key = path[-1]
    if expected is None or isinstance(expected, (str, bool, int)):
        equal = type(stored) is type(expected) and stored == expected
    elif type(stored) is not float or not math.isfinite(stored):
        equal = False
    elif "definitions" in path or key == "threshold_fs" or key == "peak_fs":
        equal = stored == expected
    elif key in ("peak_dbfs", "rms_dbfs", "level_difference_db"):
        equal = math.isclose(stored, expected, rel_tol=0, abs_tol=1e-10)
    elif key == "mean_fs":
        equal = math.isclose(stored, expected, rel_tol=1e-12, abs_tol=1e-12 * mean_scale)
    elif key in ("rms_fs", "rms_ratio"):
        equal = math.isclose(stored, expected, rel_tol=1e-12, abs_tol=0)
    else:
        equal = stored == expected
    if not equal:
        raise ValueError("quality report value mismatch: " + ".".join(path))


def validate_quality_report(stored: dict, recording: Recording) -> None:
    """正本から再計算して照合し、判定は保存スカラーから再評価する。

    OS間のRMS等の丸めで閾値の直近だけ判定が反転しても、許容差内の保存値と
    その値から得た一貫した通知を保持する。波形やIRの許容値を緩めない。
    """
    if type(stored) is not dict:
        raise ValueError("quality report must be a dictionary")
    expected = assess_recording_quality(recording)
    if stored.keys() != expected.keys():
        raise ValueError("quality report keys mismatch")
    for key in expected:
        if key not in ("dc", "tail", "warnings"):
            _compare_values(stored[key], expected[key], (key,))
    # 先に全観測値を正本へ照合したので、保存値を判定の基準にできる。
    dc, tail, warnings = _decisions(stored)
    for key, value in (("dc", dc), ("tail", tail), ("warnings", warnings)):
        _compare_values(stored[key], value, (key,))
