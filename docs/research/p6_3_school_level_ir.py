"""P6.3のWASAPIレベル確認03から未補正の全長IRをオフラインで計算する。"""

import argparse
import hashlib
import json
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

import numpy as np
from p6_1_level_session import PEAK_SEARCH
from scipy.fft import rfft
from scipy.io import wavfile

from pyrir.analysis import frequency_response
from pyrir.config import InverseConfig
from pyrir.delay import estimate_peak_delay
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.storage import Recording, load_bundle
from pyrir.windowing import prepare_impulse_response

SESSION = Path(__file__).with_name("school-p63-level-03-session.json")


def sample_hash(values):
    """NPYのヘッダーを除いた、リトルエンディアン標本列の指紋。"""
    little_endian = values.astype(values.dtype.newbyteorder("<"), copy=False)
    return hashlib.sha256(little_endian).hexdigest()


def analyze(raw):
    session = json.loads(SESSION.read_bytes())
    ref = session["raw_bundle"]
    bundle = load_bundle(raw)
    recording = bundle.records[ref["record_id"]]
    if bundle.bundle_id != ref["bundle_id"] or not isinstance(recording, Recording):
        raise ValueError("レベル確認03に対応する録音bundleを指定してください")
    if bundle.warnings or recording.excitation is None or recording.samples is None:
        raise ValueError("照合済みの原録音と実励振が必要です")
    diagnostic = json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"])
    x, y = recording.excitation.samples, recording.samples
    config = recording.excitation.measurement_config
    if (
        recording.acquisition["status"] != "valid"
        or recording.acquisition["completion"] != "complete"
        or diagnostic["stream_id"] != session["stream_id"]
        or y.size != session["captured_samples"]
        or x.size != y.size
        or asdict(config) != session["settings"]["measurement"]
    ):
        raise ValueError("取得診断または測定条件とレベル確認03の索引が一致しません")

    # レベル確認モードでは音響IRの設計条件は保存されない。D020の製品既定値を採用する。
    design = design_inverse(x, config, InverseConfig(), recording_samples=y.size)
    ir = estimate_impulse_response(y, design)
    # 学校ASIOの音響測定と同じ事前定義の探索範囲。ピークは波形を動かさず観測する。
    peak = estimate_peak_delay(ir, PEAK_SEARCH)
    spectrum = frequency_response(prepare_impulse_response(ir))
    bins = np.flatnonzero(spectrum.passband_mask)
    if bins.size == 0 or ir.samples.size > spectrum.fft_length:
        raise ValueError("全長の周波数格子または通過帯域を確認できません")

    # 完全な実効カーネル κ=x*q のラグ0をFFT配列の先頭に置き、目標の単位ゲインと照合。
    # ここで観測するのはデジタル逆処理の誤差であり、アンプ・マイクの測定誤差ではない。
    kernel = design.effective_kernel
    padded = np.pad(kernel, (0, spectrum.fft_length - kernel.size))
    response = rfft(np.roll(padded, -design.offset_samples))[bins]
    absolute = np.abs(response)
    fine = design.attempts[-1].evaluation.fine
    report = {
        "session_id": session["session_id"],
        "stream_id": diagnostic["stream_id"],
        "session_json_sha256": hashlib.sha256(SESSION.read_bytes()).hexdigest(),
        "raw_bundle_id": bundle.bundle_id,
        "raw_record_id": ref["record_id"],
        "raw_manifest_sha256": hashlib.sha256((raw / "manifest.json").read_bytes()).hexdigest(),
        "software": {p: version(p) for p in ("pyrir", "numpy", "scipy")},
        "sample_rate_hz": recording.sample_rate_hz,
        "excitation_sha256": sample_hash(x),
        "recording_sha256": sample_hash(y),
        "ir_sha256": sample_hash(ir.samples),
        "excitation_samples": x.size,
        "recording_samples": y.size,
        "ir_samples": ir.samples.size,
        "first_lag_samples": -ir.offset_samples,
        "stop_lag_samples_exclusive": ir.samples.size - ir.offset_samples,
        "ir_zero_index": ir.offset_samples,
        "fft_length": spectrum.fft_length,
        "passband_hz": [config.passband_start_hz, config.passband_stop_hz],
        "first_band_bin": int(bins[0]),
        "last_band_bin": int(bins[-1]),
        "passband_bins": int(bins.size),
        "finite_magnitude_bins_in_passband": int(np.isfinite(spectrum.magnitude_db[bins]).sum()),
        "delay_correction_applied": False,
        "inverse": {
            "filter_length_samples": design.fft_length,
            "sha256_f64le": sample_hash(design.coefficients),
            "regularization_alpha": design.inverse_config.regularization_alpha,
            "lambda": design.regularization_lambda,
            "accepted": design.attempts[-1].evaluation.passed,
            "candidate_lengths": [a.fft_length for a in design.attempts],
            "fine_validation_grid_fft_length": fine.grid_length,
            "fine_validation_grid_errors": asdict(fine.small),
            "passband_max_abs_complex_error_from_unity": float(np.max(np.abs(response - 1))),
            "passband_max_abs_gain_error_db": float(np.max(np.abs(20 * np.log10(absolute)))),
        },
        "peak_delay": {
            "method_version": peak.method_version,
            "search": asdict(PEAK_SEARCH),
            "status": peak.status,
            "reason": peak.reason,
            "integer_lag_samples": peak.integer_lag_samples,
            "integer_peak_value": None
            if peak.integer_lag_samples is None
            else float(ir.samples[ir.offset_samples + peak.integer_lag_samples]),
            "fractional_offset_samples": peak.fractional_offset_samples,
            "lag_samples": peak.lag_samples,
            "delay_s": peak.delay_s,
            "peak_value": peak.peak_value,
        },
    }
    return report, ir.samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path, help="展開したレベル確認03のrawフォルダー")
    parser.add_argument(
        "output", type=Path, help="解析JSON・全長NPY・全長WAVを保存する新規フォルダー"
    )
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.raw.resolve()):
        raise ValueError("出力先はrawフォルダーの外に指定してください")
    report, samples = analyze(args.raw)
    args.output.mkdir(exist_ok=False)
    np.save(args.output / "wasapi-full-ir.npy", samples, allow_pickle=False)
    # WAVは同じラグ範囲・符号・ゲインを保ち、float32への丸めだけを行う。
    wavfile.write(
        args.output / "wasapi-full-ir.wav", int(report["sample_rate_hz"]), samples.astype("<f4")
    )
    (args.output / "school-p63-level-03-ir.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    main()
