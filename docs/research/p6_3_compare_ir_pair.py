"""学校のWASAPI共有で取得した2回の相対IRを、保存したラグとゲインのまま比較する。"""

import argparse
import hashlib
import io
import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from p1_4_delay_checks import estimate_peak
from p6_1_level_session import PEAK_SEARCH
from scipy.fft import rfft, rfftfreq

HERE = Path(__file__).parent
# 同じ学校で使った4秒窓にそろえる。全長FFTも計算し、窓の選択による違いを残す。
WINDOW_S = 4
BANDS_HZ = ((25, 18_000), (25, 100), (100, 10_000), (10_000, 18_000))


def read_measurement(archive, session):
    """共有された2ファイルだけを検査する。未共有の他の配列やWAVは検証対象外。"""
    with ZipFile(archive) as z:
        manifest_bytes = z.read("manifest.json")
        manifest = json.loads(manifest_bytes)
        records = {r["id"]: r for r in manifest["records"]}
        arrays = {a["id"]: a for a in manifest["arrays"]}
        result = session["result_bundle"]
        ir = records[result["response_record_id"]]
        if (
            manifest["bundle_id"] != result["bundle_id"]
            or ir["id"] not in manifest["roots"]
            or ir["kind"] != "impulse_response"
        ):
            raise ValueError("測定01の索引と結果マニフェストが一致しません")
        recording = records[ir["recording_id"]]
        design = records[ir["design_id"]]
        desc = arrays[ir["samples_array_id"]]
        name = Path(desc["path"]).name
        if sorted(z.namelist()) != sorted(["manifest.json", name]) or desc["role"] != "ir":
            raise ValueError("マニフェストとそこに記載された全長IRを指定してください")
        npy = z.read(name)
    if len(npy) != desc["file_size"] or hashlib.sha256(npy).hexdigest() != desc["sha256"]:
        raise ValueError("IRファイルのサイズまたはSHA-256が一致しません")
    samples = np.load(io.BytesIO(npy), allow_pickle=False)
    diagnostic = json.loads(recording["acquisition"]["flags"]["pyrir_acquisition_v1"])
    if (
        diagnostic["stream_id"] != session["stream_id"]
        or diagnostic["status"] != "valid"
        or diagnostic["captured_samples"] != session["captured_samples"]
        or recording["kind"] != "recording"
        or design["kind"] != "inverse_design"
        or recording["sample_rate_hz"] != design["measurement_config"]["sample_rate_hz"]
        or design["measurement_config"] != session["settings"]["measurement"]
        or design["inverse_config"] != session["settings"]["inverse"]
        or session["calibration_selection"] is not None
        or samples.dtype.str != desc["dtype"]
        or samples.dtype.str != "<f8"
        or samples.shape != (session["captured_samples"] + design["fft_length"] - 1,)
        or list(samples.shape) != desc["shape"]
        or not np.all(np.isfinite(samples))
    ):
        raise ValueError("取得記録またはIRの条件が一致しません")
    callbacks = diagnostic["callbacks"]
    acquisition = {
        "callbacks": len(callbacks),
        "captured_samples": diagnostic["captured_samples"],
        "submitted_samples": diagnostic["submitted_samples"],
        "status_flags": dict(Counter(flag for cb in callbacks for flag in cb["flags"])),
        "timing_issues": dict(Counter(issue for cb in callbacks for issue in cb["timing_issues"])),
    }
    with archive.open("rb") as stream:
        archive_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    return (
        samples,
        design,
        {
            "archive_sha256": archive_hash,
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "bundle_id": manifest["bundle_id"],
            "ir_record_id": ir["id"],
            "ir_array_id": desc["id"],
            "ir_npy_sha256": desc["sha256"],
            "stream_id": diagnostic["stream_id"],
            "acquisition": acquisition,
        },
    )


def peak_result(samples, offset, rate):
    # P1.4の独立な全長有限sinc計算を使う。異なる録再の主ピークは別々に推定する。
    search = (PEAK_SEARCH.search_start_s * rate, PEAK_SEARCH.search_stop_s * rate)
    result = estimate_peak(samples, -offset, search)
    if result["status"] != "estimated":
        raise ValueError(f"主ピークを推定できません: {result['status']}")
    return {
        "integer_lag": result["integer_lag"],
        "lag_samples": result["lag_samples"],
        "delay_ms": result["lag_samples"] * 1000 / rate,
        "amplitude": result["polarity_at_peak"] * result["peak_magnitude"],
    }


def spectral_difference(level, measured, rate, fft_length):
    frequency = rfftfreq(fft_length, 1 / rate)
    magnitudes = [np.abs(rfft(samples, n=fft_length)) for samples in (level, measured)]
    bands = []
    for low, high in BANDS_HZ:
        # 帯域両端のビンを含め、線形周波数格子の各ビンに同じ重みを与える。
        select = (frequency >= low) & (frequency <= high)
        left, right = (m[select] for m in magnitudes)
        if np.any(left == 0) or np.any(right == 0):
            raise ValueError("評価帯域に振幅ゼロのビンがあります")
        delta = 20 * np.log10(right) - 20 * np.log10(left)
        bands.append(
            {
                "band_hz": [low, high],
                "bins": int(delta.size),
                "median_signed_db": float(np.median(delta)),
                "median_abs_db": float(np.median(np.abs(delta))),
                "p95_abs_db": float(np.percentile(np.abs(delta), 95)),
            }
        )
    return {"fft_length": fft_length, "bin_width_hz": rate / fft_length, "bands": bands}


def compare(level_path, level_report_path, archive):
    ref = json.loads(level_report_path.read_bytes())
    session = json.loads((HERE / "school-p63-ir-01-session.json").read_bytes())
    level = np.load(level_path, allow_pickle=False)
    measured, design, identity = read_measurement(archive, session)
    rate = design["measurement_config"]["sample_rate_hz"]
    offset = design["offset_samples"]
    if (
        level.shape != measured.shape
        or level.dtype != measured.dtype
        or hashlib.sha256(level).hexdigest() != ref["ir_sha256"]
        or ref["stream_id"]
        != json.loads((HERE / "school-p63-level-03-session.json").read_bytes())["stream_id"]
        or ref["stream_id"] == identity["stream_id"]
        or ref["sample_rate_hz"] != rate
        or ref["ir_zero_index"] != offset
        or offset + int(WINDOW_S * rate) > level.size
        or ref["fft_length"] < level.size
    ):
        raise ValueError("レベル確認03のIR・指紋・時間軸を確認してください")
    before, after = (peak_result(samples, offset, rate) for samples in (level, measured))
    # 定義済みの03の製品APIでの結果は、独立した補間の検算にもなる。
    if abs(before["lag_samples"] - ref["peak_delay"]["lag_samples"]) > 1e-5:
        raise ValueError("参照IRの主ピークが以前の推定と一致しません")
    window = slice(offset, offset + int(rate * WINDOW_S))
    a, b = level[window], measured[window]
    return {
        "level_03_ir_samples_sha256": ref["ir_sha256"],
        "measure_01": identity,
        "sample_rate_hz": rate,
        "ir_samples_each": level.size,
        "zero_lag_index": offset,
        "peak_search_s": [PEAK_SEARCH.search_start_s, PEAK_SEARCH.search_stop_s],
        "level_03_peak": before,
        "measure_01_peak": after,
        "peak_difference_samples_01_minus_03": after["lag_samples"] - before["lag_samples"],
        "peak_amplitude_ratio_db_01_over_03": 20
        * np.log10(abs(after["amplitude"] / before["amplitude"])),
        "window_lag_samples_half_open": [0, a.size],
        "waveform_cosine_similarity_at_zero_shift": np.dot(a, b)
        / (np.linalg.norm(a) * np.linalg.norm(b)),
        "rectangular_0_to_4_s": spectral_difference(a, b, rate, a.size),
        "full_ir": spectral_difference(level, measured, rate, ref["fft_length"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("level_npy", type=Path, help="レベル確認03から再計算した全長NPY")
    parser.add_argument("level_report", type=Path, help="同じ計算から得た03の解析JSON")
    parser.add_argument("measure_zip", type=Path, help="今回の測定01の比較用ZIP")
    args = parser.parse_args()
    print(
        json.dumps(
            compare(args.level_npy, args.level_report, args.measure_zip), indent=2, allow_nan=False
        )
    )
