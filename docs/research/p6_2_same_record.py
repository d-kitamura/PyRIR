"""D052の学校測定。MATLABが保存した同じ励振・録音の3組でIRの振幅を再比較する。"""

import argparse
import hashlib
import json
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

import numpy as np
from matio import load_from_mat
from p6_2_compare_methods import MAT_ROWS, MAT_SHA256, pair_summary, source
from scipy.fft import rfft

from pyrir._spectral import design_candidate
from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.convolution import linear_convolution
from pyrir.inverse import design_inverse, estimate_impulse_response

D051 = Path(__file__).with_name("school-p62-method-comparison-01.json")
PAIRS = (
    ("matlab", "full", "matlab_minus_full"),
    ("matlab", "crop", "matlab_minus_crop"),
    ("crop", "full", "crop_minus_full"),
)
CONFIG = MeasurementConfig(pre_silence_s=0, output_level_dbfs=-30)
COUNTS = CONFIG.sample_counts()


def digest(samples):
    """MATと既存JSONの照合用。配列の内容をリトルエンディアン順で指紋化する。"""
    return hashlib.sha256(samples.astype(samples.dtype.newbyteorder("<"), copy=False)).hexdigest()


def column(struct, field, length):
    array = struct[field].item()
    if array.dtype != np.float64 or array.shape != (length, 1) or not np.isfinite(array).all():
        raise ValueError(f"{field} の型・形状・有限性が確認できません")
    return array[:, 0]


def read_row(row):
    raw = row["RawAudioData"]
    settings = row["OtherMetaData"]["MethodAdvancedSettings"].item()
    expected = {
        "SweepStartFrequency": CONFIG.start_frequency_hz,
        "SweepStopFrequency": CONFIG.stop_frequency_hz,
        "SweepDuration": CONFIG.sweep_duration_s,
        "EndSilenceDuration": CONFIG.post_silence_s,
    }
    if (
        row["Method"] != "Swept Sine"
        or row["SampleRate"] != CONFIG.sample_rate_hz
        or row["ExcitationLevel"] != CONFIG.output_level_dbfs
        or any(settings[key].item().item() != value for key, value in expected.items())
    ):
        raise ValueError("MATに保存された励振・録音の条件が逆設計の条件と異なります")
    if row["SamplesDropped"] != 0 or any(
        np.any(raw[k].item() != 0) for k in ("Underruns", "Overruns")
    ):
        raise ValueError("MATに取得時の破棄標本または異常通知があります")
    x = column(raw, "ExcitationSignal", COUNTS.total_samples)
    y = column(raw, "RecordedSignal", COUNTS.total_samples)
    matlab = column(row["ImpulseResponse"], "Amplitude", COUNTS.post_silence_samples)
    time = column(row["ImpulseResponse"], "Time", matlab.size)
    if not np.allclose(time, np.arange(matlab.size) / CONFIG.sample_rate_hz, rtol=0, atol=1e-15):
        raise ValueError("MATLAB保存IRの時間軸が0始まりの48 kHz格子と異なります")
    return x, y, matlab


def band_db(samples, grid):
    # 全標本を保持したまま末尾をゼロ詰めし、D051と同じ基準で20 log10 |FFT|を取る。
    if samples.size > grid["fft_length"]:
        raise ValueError("共通FFT長では入力末尾が切り捨てられます")
    bins = slice(grid["first_band_bin"], grid["last_band_bin"] + 1)
    magnitude = np.abs(rfft(samples, n=grid["fft_length"])[bins])
    with np.errstate(divide="ignore"):
        return 20 * np.log10(magnitude)


def compare_row(y, matlab, design, reference_q, grid, bands):
    response = estimate_impulse_response(y, design)
    full = response.samples
    crop_slice = slice(response.offset_samples, response.offset_samples + matlab.size)
    crop = full[crop_slice]
    if crop.size != matlab.size:
        raise ValueError("指定した4秒分のラグが全長IRに収まりません")
    spectra = {
        name: band_db(ir, grid) for name, ir in (("matlab", matlab), ("full", full), ("crop", crop))
    }
    pairs = [pair_summary(spectra, *p) for p in PAIRS]
    exploratory = []
    for edges in bands:
        band = slice(
            edges["first_bin"] - grid["first_band_bin"],
            edges["last_bin"] - grid["first_band_bin"] + 1,
        )
        exploratory.append({**edges, "pairs": [pair_summary(spectra, *p, band) for p in PAIRS]})

    # MAT−4秒の極端な差を、両方が有限の点で振幅・周波数とともに残す。
    finite = np.flatnonzero(np.isfinite(spectra["matlab"]) & np.isfinite(spectra["crop"]))
    difference = spectra["matlab"][finite] - spectra["crop"][finite]
    worst = int(finite[np.argmax(np.abs(difference))])
    bin_index = grid["first_band_bin"] + worst
    maximum = {
        "fft_bin": bin_index,
        "frequency_hz": bin_index * grid["sample_rate_hz"] / grid["fft_length"],
        "matlab_db": float(spectra["matlab"][worst]),
        "crop_db": float(spectra["crop"][worst]),
        "absolute_difference_db": float(abs(spectra["matlab"][worst] - spectra["crop"][worst])),
    }

    # 非製品の感度対照だけが未丸めxで得た係数を使う。y・畳み込み・M・切出しは共通。
    reference = linear_convolution(
        y, reference_q, memory_budget_bytes=design.inverse_config.memory_budget_bytes
    )
    controls = []
    for name, samples in (("full", reference.samples), ("crop", reference.samples[crop_slice])):
        unrounded = name + "_x64"
        spectra[unrounded] = band_db(samples, grid)
        controls.append(pair_summary(spectra, name, unrounded, name + "_x32_minus_x64"))
    return {
        "recording_sha256_f64le": digest(y),
        "recording_float32_roundtrip_exact": bool(np.array_equal(y, y.astype(np.float32))),
        "recording_peak_abs_fs": float(np.max(np.abs(y))),
        "recording_abs_at_least_one_samples": int(np.count_nonzero(np.abs(y) >= 1)),
        "matlab_ir_sha256_f64le": digest(matlab),
        "matlab_abs_peak_index_zero_based": int(np.argmax(np.abs(matlab))),
        "pyrir_full_abs_peak_lag_samples": int(np.argmax(np.abs(full))) - response.offset_samples,
        "pyrir_crop_abs_peak_lag_samples": int(np.argmax(np.abs(crop))),
        "pairs": pairs,
        "exploratory_bands": exploratory,
        "matlab_minus_crop_maximum_absolute_in_passband": maximum,
        "rounding_control_pairs": controls,
    }


def compare(mat):
    sources = {"matlab_mat": source(mat), "d051": source(D051)}
    if sources["matlab_mat"]["sha256"] != MAT_SHA256:
        raise ValueError("D051で確認した最終累積MAT（03）を指定してください")
    old = json.loads(D051.read_bytes())
    grid = old["grid"]
    bands = [{k: v for k, v in band.items() if k != "pairs"} for band in old["exploratory_bands"]]
    table = load_from_mat(mat)["measurementData"]
    if list(table.index) != MAT_ROWS or grid["sample_rate_hz"] != CONFIG.sample_rate_hz:
        raise ValueError("MATの行または周波数格子がD051と一致しません")
    if old["passband_hz"] != [CONFIG.passband_start_hz, CONFIG.passband_stop_hz]:
        raise ValueError("D051の比較帯域が逆設計の通過帯域と異なります")

    # 元の14秒すべてを使う。生成・追加フェード・前無音の追加・振幅調整を行わない。
    # 各行で保存励振の同一性を確認できるので、製品の逆FIRを設計するのは一度でよい。
    x, _, _ = read_row(table.iloc[0])
    x32 = x.astype(np.float32)
    inv = InverseConfig()
    design = design_inverse(x32, CONFIG, inv, recording_samples=x.size)

    # 固定Mの対照では製品と同じ候補生成式を使い、xに従うλも同じ規則で計算する。
    # x64で公開設計APIを通した場合の受入・再探索を意味しない。
    lambda64 = inv.regularization_alpha * float(np.dot(x, x))
    reference_q = design_candidate(x, CONFIG, lambda64, design.fft_length).coefficients
    rows = []
    for (name, row), prior in zip(table.iterrows(), old["matlab_runs"], strict=True):
        row_x, y, matlab = read_row(row)
        if (
            not np.array_equal(x, row_x)
            or name != prior["row"]
            or digest(matlab) != prior["ir_sha256"]
        ):
            raise ValueError(f"{name}: 共通励振またはD051の保存IRを照合できません")
        rows.append({"row": name, **compare_row(y, matlab, design, reference_q, grid, bands)})

    diff = design.excitation - x
    nonzero = np.flatnonzero(x)
    full_length = x.size + design.fft_length - 1
    return {
        "sources": sources,
        "software": {p: version(p) for p in ("pyrir", "mat-io", "numpy", "scipy")},
        "grid": grid,
        "magnitude": "20*log10(abs(rFFT)), unscaled, equal weight per finite linear-frequency bin",
        "passband_hz": old["passband_hz"],
        "paired_input": {
            "excitation_samples": x.size,
            "recording_samples": x.size,
            "excitation_first_and_last_nonzero_index": [int(nonzero[0]), int(nonzero[-1])],
            "excitation_sha256_f64le": digest(x),
            "excitation_for_product_sha256_f32le": digest(x32),
            "excitation_rounding_max_abs_fs": float(np.max(np.abs(diff))),
            "excitation_rounding_relative_l2": float(np.linalg.norm(diff) / np.linalg.norm(x)),
            "recording_dtype": "float64",
            "samples_dropped_underruns_overruns": [0, 0, 0],
        },
        "inverse": {
            "sweep_hz": [CONFIG.start_frequency_hz, CONFIG.stop_frequency_hz],
            "pre_silence_sweep_end_silence_seconds": [
                CONFIG.pre_silence_s,
                CONFIG.sweep_duration_s,
                CONFIG.post_silence_s,
            ],
            "nominal_excitation_dbfs": CONFIG.output_level_dbfs,
            **asdict(inv),
            "lambda_product_x32": design.regularization_lambda,
            "lambda_fixed_length_control_x64": lambda64,
            "attempts": [
                {
                    "fft_length": a.fft_length,
                    "passed": a.evaluation.passed,
                    "failure_reasons": a.evaluation.failure_reasons,
                }
                for a in design.attempts
            ],
            "filter_length_samples": design.fft_length,
            "offset_samples": design.offset_samples,
        },
        "ir_support": {
            "full_samples": full_length,
            "full_lag_start_stop_exclusive": [
                -design.offset_samples,
                full_length - design.offset_samples,
            ],
            "crop_lag_start_stop_exclusive": [0, COUNTS.post_silence_samples],
            "matlab_samples": COUNTS.post_silence_samples,
            "matlab_time_seconds": "sample index / sample rate; first index zero",
        },
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mat", type=Path, help="学校で取得したMATLABの最終累積MAT（3行）")
    parser.add_argument("--output", type=Path, required=True, help="新しく作る比較JSON")
    args = parser.parse_args()
    report = json.dumps(compare(args.mat), indent=2, allow_nan=False)
    with args.output.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(report + "\n")


if __name__ == "__main__":
    main()
