"""正本と独立したfloat32 WAVの書出しと、その保存記録の検査。

NPYの精度・長さ・時間原点を変えず、IRごとに選択した1種類を出力する。
このモジュールは検証済みのrecordグラフを受ける内部実装。WAVだけが失敗
した場合はartifactの診断に残すが、自分の部分ファイルを除去できない場合は
例外を上位へ返し、完成bundleとして公開してはいけない。
"""

from __future__ import annotations

import errno
import hashlib
import math
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.io import wavfile

_CHUNK_SAMPLES = 256 * 1024
_UINT32_MAX = 2**32 - 1
# SciPy 1.17のmono IEEE float32: RIFF+fmt(18 bytes)+fact+data = 58 bytes。
_WAV_HEADER_BYTES = 58
_FORMATS = frozenset({"full", "lag_zero", "loopback_corrected"})
_DIAGNOSTICS = (
    "changed_sample_count",
    "max_abs_error",
    "underflow_to_zero_count",
    "subnormal_count",
)
_ARTIFACT_KEYS = frozenset(
    {
        "id",
        "status",
        "path",
        "media_type",
        "source_id",
        "quantity",
        "encoding",
        "file_size",
        "sha256",
        "parameters",
        "diagnostic",
    }
)
_PARAMETER_KEYS = frozenset(
    {
        "source_array_id",
        "source_dtype",
        "target_dtype",
        "rounding",
        "normalization",
        "sample_rate_hz",
        "source_start_index",
        "source_stop_index",
        "first_lag_samples",
        "time_origin_s",
        "delay_correction_applied",
        "waveform_delay_correction_applied",
        "coordinate_correction_applied",
        "calibration_record_id",
        "requested_ir_wav_format",
        *_DIAGNOSTICS,
    }
)
_QUANTITY_KIND = {
    "excitation": "excitation",
    "recording": "recording",
    "full_ir": "impulse_response",
    "ir_from_lag_zero": "impulse_response",
    "ir_from_loopback_zero": "impulse_response",
    "ir_view": "ir_view",
    "coordinate_corrected_ir": "delay_correction",
}


class _WavConditionError(ValueError):
    """I/Oを始める前に決まる形式・数値上の不成立。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class _Request:
    source_id: str
    quantity: str
    parameters: dict


def _source_request(
    record: dict, records: Mapping[str, dict], arrays: Mapping, ir_wav_format: str
) -> _Request | None:
    """グラフから出力原点を導く。数値波形の再解析や校正の再選択はしない。"""
    kind = record["kind"]
    coordinate_corrected = kind == "delay_correction"
    calibration_id = None
    requested_format = None
    first_lag = 0
    start = 0
    if kind == "excitation":
        array_id = record["output_array_id"]
        fs = record["measurement_config"]["sample_rate_hz"]
        quantity = "excitation"
    elif kind == "recording":
        array_id = record["samples_array_id"]
        if array_id is None:
            return None  # 未取得の波形を零列や架空のWAVへ置き換えない。
        fs = record["sample_rate_hz"]
        quantity = "recording"
    elif kind == "impulse_response":
        design = records[record["design_id"]]
        fs = design["measurement_config"]["sample_rate_hz"]
        array_id = record["samples_array_id"]
        requested_format = ir_wav_format
        if ir_wav_format == "full":
            quantity = "full_ir"
            first_lag = -design["offset_samples"]
        elif ir_wav_format == "lag_zero":
            quantity = "ir_from_lag_zero"
            start = design["offset_samples"]
        else:
            quantity = "ir_from_loopback_zero"
            start = None
            first_lag = None
    elif kind in {"ir_view", "delay_correction"}:
        view = records[record["view_id"]] if coordinate_corrected else record
        source = records[view["source_id"]]
        design = records[source["design_id"]]
        fs = design["measurement_config"]["sample_rate_hz"]
        array_id = view["samples_array_id"]
        first_lag = view["first_lag_samples"]
        quantity = "coordinate_corrected_ir" if coordinate_corrected else "ir_view"
        if coordinate_corrected:
            calibration_id = record["calibration_id"]
    else:
        return None
    time_origin = None if first_lag is None else first_lag / fs
    if coordinate_corrected:
        # 波形を動かさない派生座標でも、明示選択した代表値を原点へ反映する。
        # 親の全体中央値で上書きせず、参照先assessmentの保持値を使う。
        assessment_id = record.get("assessment_id")
        time_origin -= (
            records[assessment_id]["representative_delay_s"]
            if assessment_id is not None
            else records[calibration_id]["delay_s"]
        )
    parameters = {
        "source_array_id": array_id,
        "source_dtype": arrays[array_id].dtype.newbyteorder("<").str,
        "target_dtype": "<f4",
        "rounding": "nearest_ties_to_even",
        "normalization": "none",
        "sample_rate_hz": fs,
        "source_start_index": start,
        "source_stop_index": int(arrays[array_id].size),
        "first_lag_samples": first_lag,
        "time_origin_s": time_origin,
        # 座標補正を記録しても、WAV標本列を補正したと表示しない。
        "delay_correction_applied": coordinate_corrected,
        "waveform_delay_correction_applied": False,
        "coordinate_correction_applied": coordinate_corrected,
        "calibration_record_id": calibration_id,
        "requested_ir_wav_format": requested_format,
        **{key: None for key in _DIAGNOSTICS},
    }
    return _Request(record["id"], quantity, parameters)


def build_wav_requests(
    records: list[dict],
    arrays: Mapping[str, np.ndarray],
    roots: Sequence[str],
    *,
    ir_wav_format: str = "full",
) -> list[_Request]:
    """自動対象と明示した派生IRだけを列挙する。未選択形式を要求しない。"""
    if not isinstance(ir_wav_format, str) or ir_wav_format not in _FORMATS:
        raise ValueError("ir_wav_format must be 'full', 'lag_zero', or 'loopback_corrected'")
    by_id = {record["id"]: record for record in records}
    if len(by_id) != len(records):
        raise ValueError("duplicate record ID in WAV graph")
    root_ids = set(roots)
    if not root_ids <= by_id.keys():
        raise ValueError("WAV root ID is missing from records")
    requests = []
    for record in records:
        if record["kind"] not in {"excitation", "recording", "impulse_response"}:
            if record["id"] not in root_ids:
                continue
        request = _source_request(record, by_id, arrays, ir_wav_format)
        if request is not None:
            requests.append(request)
    return requests


def _format_limits(fs: object, sample_count: int) -> int:
    if isinstance(fs, bool) or not isinstance(fs, (float, int, np.floating, np.integer)):
        raise _WavConditionError("invalid_sample_rate", "WAV sample rate must be a number")
    rate = float(fs)
    if not math.isfinite(rate) or rate <= 0 or not rate.is_integer():
        raise _WavConditionError(
            "noninteger_sample_rate", "WAV requires a positive integer sample rate; no rounding"
        )
    if rate > _UINT32_MAX // 4:
        raise _WavConditionError("sample_rate_limit", "float32 mono WAV byte rate exceeds uint32")
    if sample_count * 4 + _WAV_HEADER_BYTES - 8 > _UINT32_MAX:
        raise _WavConditionError(
            "riff_size_limit", "WAV exceeds the supported RIFF size; RF64 is off"
        )
    return int(rate)


def _conversion_diagnostics(samples: np.ndarray) -> dict:
    """全長float32列の確保前に、有限性と変換限界を有界作業領域で確認する。"""
    if samples.ndim != 1 or samples.dtype.kind != "f" or samples.dtype.itemsize not in (4, 8):
        raise _WavConditionError("unsupported_samples", "WAV requires a 1D float32/float64 array")
    changed = underflow = subnormal = 0
    max_error = 0.0
    tiny = np.finfo(np.float32).tiny
    for start in range(0, samples.size, _CHUNK_SAMPLES):
        source = samples[start : start + _CHUNK_SAMPLES]
        if not np.isfinite(source).all():
            raise _WavConditionError("nonfinite_samples", "WAV source contains NaN or infinity")
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            converted = np.asarray(source, dtype="<f4")
        if not np.isfinite(converted).all():
            raise _WavConditionError(
                "float32_overflow", "WAV conversion produces nonfinite float32"
            )
        exact = np.asarray(source, dtype=np.float64)
        promoted = np.asarray(converted, dtype=np.float64)
        changed += int(np.count_nonzero(exact != promoted))
        underflow += int(np.count_nonzero((exact != 0) & (promoted == 0)))
        subnormal += int(np.count_nonzero((converted != 0) & (np.abs(converted) < tiny)))
        with np.errstate(under="ignore"):
            max_error = max(max_error, float(np.max(np.abs(exact - promoted), initial=0.0)))
    return {
        "changed_sample_count": changed,
        "max_abs_error": max_error,
        "underflow_to_zero_count": underflow,
        "subnormal_count": subnormal,
    }


def _converted_samples(samples: np.ndarray) -> np.ndarray:
    if samples.dtype == np.dtype("<f4") and samples.flags.c_contiguous:
        return samples
    result = np.empty(samples.size, dtype="<f4")
    with np.errstate(under="ignore"):
        for start in range(0, samples.size, _CHUNK_SAMPLES):
            result[start : start + _CHUNK_SAMPLES] = samples[start : start + _CHUNK_SAMPLES]
    return result


def _verify_written(path: Path, expected: np.ndarray, rate: int) -> tuple[int, str]:
    """書いた列とのビット一致を検査する。Windowsでもmmapを明示的に閉じる。"""
    actual_rate, actual = wavfile.read(path, mmap=bool(expected.size))
    try:
        if actual_rate != rate or actual.dtype != np.dtype("<f4") or actual.shape != expected.shape:
            raise ValueError("written WAV rate, dtype, or shape does not match the request")
        for start in range(0, expected.size, _CHUNK_SAMPLES):
            if not np.array_equal(
                actual[start : start + _CHUNK_SAMPLES].view(np.uint32),
                expected[start : start + _CHUNK_SAMPLES].view(np.uint32),
            ):
                raise ValueError("written WAV payload does not match converted float32 bits")
    finally:
        if isinstance(actual, np.memmap):
            actual._mmap.close()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("written WAV is not a regular file")
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
        after = os.fstat(handle.fileno())
    if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ):
        raise ValueError("written WAV changed during verification")
    if before.st_size != expected.size * 4 + _WAV_HEADER_BYTES:
        raise ValueError("written WAV has an unexpected RIFF length")
    return before.st_size, digest.hexdigest()


def _remove_own_partial(path: Path, identity: tuple[int, int] | None) -> None:
    if identity is None:
        return
    try:
        current = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(current.st_mode) or (current.st_dev, current.st_ino) != identity:
        raise OSError("cannot safely remove a replaced partial WAV")
    path.unlink()  # 失敗時は上位へ返し、部分ファイルを完成bundleへ残さない。


def _new_artifact(request: _Request, index: int) -> dict:
    return {
        "id": f"e_{request.quantity}_{index:06d}",
        "status": "failed",
        "path": None,
        "media_type": "audio/wav",
        "source_id": request.source_id,
        "quantity": request.quantity,
        "encoding": "ieee_float32",
        "file_size": None,
        "sha256": None,
        "parameters": dict(request.parameters),
        "diagnostic": None,
    }


def export_wavs(
    directory: Path,
    records: list[dict],
    arrays: Mapping[str, np.ndarray],
    roots: Sequence[str],
    *,
    enabled: bool = True,
    ir_wav_format: str = "full",
) -> list[dict]:
    """要求したWAVごとの成否を返す。正本の書込み・完成公開は呼出側の責務。

    ``loopback_corrected`` は未実装の要求を診断へ残すための値で、波形へ
    校正を適用しない。WAVがoffなら要求も警告も作らない。書込み先は自身の
    staging内であり、既存ファイルへ上書きせずexclusive creationを使う。
    """
    if type(enabled) is not bool:
        raise TypeError("enabled must be bool")
    requests = build_wav_requests(records, arrays, roots, ir_wav_format=ir_wav_format)
    if not enabled:
        return []
    artifacts = []
    blocked_reason = None
    for index, request in enumerate(requests, 1):
        artifact = _new_artifact(request, index)
        parameters = artifact["parameters"]
        artifacts.append(artifact)
        if blocked_reason is not None:
            artifact["status"] = "skipped"
            artifact["diagnostic"] = {
                "code": "previous_io_failure",
                "message": blocked_reason,
                "error_type": None,
            }
            continue
        path = directory / "exports" / f"{artifact['id']}.wav"
        identity = None
        try:
            if request.quantity == "ir_from_loopback_zero":
                raise _WavConditionError(
                    "unsupported_ir_wav_format",
                    "事前計測したループバック遅延を波形へ反映するWAV保存形式は未実装です。",
                )
            source = arrays[parameters["source_array_id"]]
            start, stop = parameters["source_start_index"], parameters["source_stop_index"]
            if type(start) is not int or not 0 <= start <= stop <= source.size:
                raise ValueError("WAV source interval is invalid")
            rate = _format_limits(parameters["sample_rate_hz"], stop - start)
            samples = source[start:stop]
            parameters.update(_conversion_diagnostics(samples))
            converted = _converted_samples(samples)
            path.parent.mkdir(exist_ok=True)
            folder_info = path.parent.lstat()
            if not stat.S_ISDIR(folder_info.st_mode) or (
                getattr(folder_info, "st_file_attributes", 0) & 0x400
            ):
                raise OSError("WAV export directory must not be a link or reparse point")
            with path.open("xb") as handle:
                info = os.fstat(handle.fileno())
                identity = (info.st_dev, info.st_ino)
                wavfile.write(handle, rate, converted)
                handle.flush()
            file_size, digest = _verify_written(path, converted, rate)
            artifact.update(
                status="written",
                path=f"exports/{artifact['id']}.wav",
                file_size=file_size,
                sha256=digest,
            )
        except (OSError, ValueError, RuntimeError, MemoryError, OverflowError) as exc:
            _remove_own_partial(path, identity)
            artifact["diagnostic"] = {
                "code": exc.code if isinstance(exc, _WavConditionError) else "wav_write_failed",
                "message": str(exc) or type(exc).__name__,
                "error_type": None if isinstance(exc, _WavConditionError) else type(exc).__name__,
            }
            if isinstance(exc, OSError) and exc.errno in {
                errno.ENOSPC,
                errno.EDQUOT,
                errno.EACCES,
                errno.EPERM,
                errno.EIO,
                errno.ENODEV,
            }:
                blocked_reason = f"WAV export was not attempted after {type(exc).__name__}: {exc}"
    return artifacts


def _exact_keys(value: object, keys: frozenset[str], label: str) -> dict:
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError(f"{label}: unexpected or missing fields")
    return value


def _nonnegative_integer(value: object, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label}: expected a nonnegative integer")
    return value


def validate_artifacts(records: list[dict], descriptors: list[dict], artifacts: list[dict]) -> None:
    """artifactの構造・参照・原点を検査する。実ファイルの検査は呼出側が行う。

    ``parameters`` の固定キーは ``_PARAMETER_KEYS``。値の由来は対象recordと
    descriptorから独立に導き、Dだけの切出しや座標補正を別の処理に偽装した
    metadataを拒否する。WAVの後日の欠落・破損はこの構造検査とは分離する。
    """
    if not isinstance(artifacts, list):
        raise ValueError("artifacts must be a list")
    by_id = {record["id"]: record for record in records}
    by_array = {array["id"]: array for array in descriptors}
    shapes = {}
    for key, value in by_array.items():
        # descriptorの完全な検証はI/O層の責務。ただし検査の呼出順にかかわらず、
        # 空shapeや任意のdtype構文をここでNumPyへ渡さない。
        shape, dtype = value.get("shape"), value.get("dtype")
        if (
            not isinstance(shape, list)
            or len(shape) != 1
            or type(shape[0]) is not int
            or shape[0] < 0
            or not isinstance(dtype, str)
            or dtype not in {"<f4", "<f8", "<c16", "|b1"}
        ):
            raise ValueError(f"array {key}: invalid shape/dtype for WAV source metadata")
        shapes[key] = SimpleNamespace(size=shape[0], dtype=np.dtype(dtype))
    seen_ids, seen_sources = set(), set()
    for artifact in artifacts:
        _exact_keys(artifact, _ARTIFACT_KEYS, "artifact")
        artifact_id = artifact["id"]
        if not isinstance(artifact_id, str) or not re.fullmatch(r"e_[a-z0-9_]{1,62}", artifact_id):
            raise ValueError("artifact ID must have the e_ prefix and at most 64 safe characters")
        if artifact_id in seen_ids:
            raise ValueError(f"duplicate artifact ID: {artifact_id}")
        seen_ids.add(artifact_id)
        label = f"artifact {artifact_id}"
        source_id = artifact["source_id"]
        if not isinstance(source_id, str) or source_id not in by_id:
            raise ValueError(f"{label}: missing source record")
        if source_id in seen_sources:
            raise ValueError(f"{label}: multiple WAV formats for the same record")
        seen_sources.add(source_id)
        quantity = artifact["quantity"]
        if (
            not isinstance(quantity, str)
            or _QUANTITY_KIND.get(quantity) != by_id[source_id]["kind"]
        ):
            raise ValueError(f"{label}: quantity does not match source kind")
        if artifact["media_type"] != "audio/wav" or artifact["encoding"] != "ieee_float32":
            raise ValueError(f"{label}: unsupported media type or encoding")
        params = _exact_keys(artifact["parameters"], _PARAMETER_KEYS, label + " parameters")
        chosen = params["requested_ir_wav_format"]
        if by_id[source_id]["kind"] == "impulse_response":
            if not isinstance(chosen, str) or chosen not in _FORMATS:
                raise ValueError(f"{label}: invalid requested IR WAV format")
        elif chosen is not None:
            raise ValueError(f"{label}: IR WAV format on a non-IR record")
        try:
            expected = _source_request(by_id[source_id], by_id, shapes, chosen or "full")
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{label}: invalid source metadata") from exc
        if expected is None or expected.quantity != quantity:
            raise ValueError(f"{label}: incompatible output quantity")
        for key, value in expected.parameters.items():
            if key in _DIAGNOSTICS:
                continue
            actual = params[key]
            if isinstance(value, bool):
                valid = type(actual) is bool and actual == value
            elif isinstance(value, int):
                valid = type(actual) is int and actual == value
            elif isinstance(value, float):
                valid = type(actual) in (float, int) and math.isfinite(actual) and actual == value
            else:
                valid = type(actual) is type(value) and actual == value
            if not valid:
                raise ValueError(f"{label}: parameter {key} does not match its source")
        source_array = by_array[params["source_array_id"]]
        expected_role = {"excitation": "excitation", "recording": "recording"}.get(quantity, "ir")
        if source_array["role"] != expected_role:
            raise ValueError(f"{label}: source array role does not match quantity")
        status = artifact["status"]
        if status not in ("written", "failed", "skipped"):
            raise ValueError(f"{label}: unknown export status")
        values = [params[key] for key in _DIAGNOSTICS]
        if any(value is None for value in values):
            if status == "written" or not all(value is None for value in values):
                raise ValueError(f"{label}: incomplete conversion diagnostics")
        else:
            if params["source_start_index"] is None:
                raise ValueError(f"{label}: conversion diagnostics on an unimplemented format")
            count = params["source_stop_index"] - params["source_start_index"]
            for key in ("changed_sample_count", "underflow_to_zero_count", "subnormal_count"):
                if _nonnegative_integer(params[key], label + " " + key) > count:
                    raise ValueError(f"{label}: conversion count exceeds sample count")
            error = params["max_abs_error"]
            if type(error) not in (int, float) or not math.isfinite(error) or error < 0:
                raise ValueError(f"{label}: invalid conversion error")
            if params["underflow_to_zero_count"] > params["changed_sample_count"]:
                raise ValueError(f"{label}: inconsistent zero-rounding count")
            if params["underflow_to_zero_count"] + params["subnormal_count"] > count:
                raise ValueError(f"{label}: zero/subnormal counts exceed sample count")
            if (params["changed_sample_count"] == 0) != (error == 0):
                raise ValueError(f"{label}: changed count does not match zero/nonzero error")
            if source_array["dtype"] == "<f4" and (
                params["changed_sample_count"] != 0 or params["underflow_to_zero_count"] != 0
            ):
                raise ValueError(f"{label}: float32 source cannot have conversion rounding")
        if status == "written":
            if quantity == "ir_from_loopback_zero":
                raise ValueError(f"{label}: unimplemented format cannot be written")
            if source_array["dtype"] not in ("<f4", "<f8"):
                raise ValueError(f"{label}: WAV source dtype must be float32 or float64")
            count = params["source_stop_index"] - params["source_start_index"]
            _format_limits(params["sample_rate_hz"], count)
            if artifact["path"] != f"exports/{artifact_id}.wav":
                raise ValueError(f"{label}: path must be the fixed relative WAV path")
            if _nonnegative_integer(artifact["file_size"], label + " file_size") != (
                count * 4 + _WAV_HEADER_BYTES
            ):
                raise ValueError(f"{label}: WAV size does not match sample count")
            digest = artifact["sha256"]
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError(f"{label}: invalid WAV hash")
            if artifact["diagnostic"] is not None:
                raise ValueError(f"{label}: a written artifact must not have failure diagnostics")
        else:
            if any(artifact[key] is not None for key in ("path", "file_size", "sha256")):
                raise ValueError(f"{label}: failed/skipped artifact must not reference a file")
            diagnostic = _exact_keys(
                artifact["diagnostic"], frozenset({"code", "message", "error_type"}), label
            )
            for key in ("code", "message"):
                if not isinstance(diagnostic[key], str) or not diagnostic[key]:
                    raise ValueError(f"{label}: diagnostic {key} must be nonempty text")
            if diagnostic["error_type"] is not None and not isinstance(
                diagnostic["error_type"], str
            ):
                raise ValueError(f"{label}: diagnostic error_type must be text or null")
