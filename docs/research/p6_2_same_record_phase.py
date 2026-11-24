"""D053の学校測定。共通録音の4秒IRについて時間原点を検算し、位相差を求める。"""

import argparse
import json
from importlib.metadata import version
from pathlib import Path

import numpy as np
from matio import load_from_mat
from p6_2_compare_methods import MAT_ROWS, MAT_SHA256, source
from p6_2_same_record import CONFIG, column, digest, read_row
from scipy.fft import rfft
from scipy.signal import correlate, fftconvolve

from pyrir.analysis import frequency_response
from pyrir.config import IRWindowConfig, SpectrumConfig
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.windowing import prepare_impulse_response

D052 = Path(__file__).with_name("school-p62-same-record-01.json")
SEARCH_RADIUS = 1024


def principal_difference(matlab, pyrir):
    """両スペクトルの位相が定義される点で、MATLAB−PyRIRの主値を度で返す。"""
    finite = np.isfinite(matlab) & np.isfinite(pyrir)
    zero = (matlab == 0) | (pyrir == 0)
    valid = finite & ~zero
    # 各複素数を位相角から単位円へ移す。小振幅の積によるunderflowを回避する。
    unit_m = np.exp(1j * np.angle(matlab[valid]))
    unit_p = np.exp(1j * np.angle(pyrir[valid]))
    difference = np.angle(unit_m * unit_p.conj(), deg=True)
    difference[difference == 180.0] = -180.0
    return valid, difference, int(np.count_nonzero(~finite))


def phase_summary(matlab, pyrir, first_bin, last_bin, grid):
    bins = slice(first_bin, last_bin + 1)
    matlab, pyrir = matlab[bins], pyrir[bins]
    valid, difference, nonfinite = principal_difference(matlab, pyrir)
    if not difference.size:
        raise ValueError("指定帯域で両方式の位相を比較できるビンがありません")
    absolute = np.abs(difference)
    median, p95 = np.percentile(absolute, [50, 95], method="linear")
    arg = int(np.argmax(absolute))
    idx = int(np.flatnonzero(valid)[arg])
    fft_bin = first_bin + idx
    excluded = int(valid.size - difference.size)
    return {
        "valid_bins": int(difference.size),
        "excluded_bins": excluded,
        "nonfinite_bins": nonfinite,
        "finite_zero_bins": excluded - nonfinite,
        "signed_principal_median_deg": float(np.median(difference)),
        "absolute_median_deg": float(median),
        "absolute_p95_deg": float(p95),
        "worst": {
            "fft_bin": fft_bin,
            "frequency_hz": fft_bin * grid["sample_rate_hz"] / grid["fft_length"],
            "signed_deg": float(difference[arg]),
            "matlab_db": float(20 * np.log10(abs(matlab[idx]))),
            "pyrir_db": float(20 * np.log10(abs(pyrir[idx]))),
        },
    }


def forward_check(recording, predicted, radius):
    """y[n]と予測p[n−s]を比較。全sで同じyの区間を使い、ゲインを適合しない。"""
    size = recording.size
    if not 1 <= radius < size / 2 or predicted.size < size:
        raise ValueError("予測または比較対象の原録音が探索範囲より短すぎます")
    observed = recording[radius : size - radius]
    norm = np.linalg.norm(observed)
    if norm == 0:
        raise ValueError("比較区間の録音のエネルギーが0です")
    # 始点jの予測窓と固定した観測窓の二乗残差を、内積と窓内二乗和から全て求める。
    # 式の定数 ||y||² は順位に影響しない。s=radius−jで正が予測を遅らせる向き。
    predicted = predicted[:size]
    dot = correlate(predicted, observed, mode="valid", method="fft")
    energy = np.r_[0.0, np.cumsum(predicted**2)]
    cost = energy[observed.size :] - energy[: -observed.size] - 2 * dot
    best, runner = (int(radius - j) for j in np.argsort(cost, kind="stable")[:2])
    # 報告する残差は、エネルギー同士の差し引きによる桁落ちを避けて直接計算する。
    errors = {}
    for shift in sorted({-1, 0, 1, best, runner}):
        start = radius - shift
        residual = observed - predicted[start : start + observed.size]
        errors[str(shift)] = float(np.linalg.norm(residual) / norm)
    return {
        "best_shift_samples": best,
        "runner_up_shift_samples": runner,
        "relative_l2_at_shift": errors,
    }


def saved_phase_check(struct, matlab):
    """保存IRがMATの位相列を自身の周波数軸で再現するかを確認する（単位rad）。"""
    count, length, step = 16_384, 196_608, 6
    frequency = column(struct, "Frequency", count)
    phase = column(struct, "Phase", count)
    bins = step * np.arange(count)
    if not np.array_equal(frequency, bins * CONFIG.sample_rate_hz / length):
        raise ValueError("MATの位相表示の周波数軸を照合できません")
    # 表示に保存された格子を選んでからunwrapする。方式間比較にはこちらの枝を使わない。
    spectrum = rfft(matlab, n=length)[bins]
    if not np.all(np.isfinite(spectrum) & (spectrum != 0)):
        raise ValueError("MATの保存位相との照合に未定義の点があります")
    delta = np.unwrap(np.angle(spectrum)) - phase
    return {"finite_points": count, "maximum_absolute_difference_rad": float(np.max(abs(delta)))}


def one_sample_control():
    """既知の1標本遅れで位相差と、予測を遅らせる符号の両方を確認する。"""
    length = 128
    impulse = np.zeros(length)
    impulse[7] = 1
    delayed = np.roll(impulse, 1)
    # Nyquistは±180度の枝の境界にあるため、ここではDC〜その1ビン手前を使う。
    _, measured, _ = principal_difference(rfft(delayed)[:-1], rfft(impulse)[:-1])
    expected = -360 * np.arange(length // 2) / length
    error = float(np.max(np.abs(measured - expected)))
    shift = forward_check(delayed, impulse, 3)["best_shift_samples"]
    if error > 1e-11 or shift != 1:
        raise ValueError("既知の1標本遅延の位相または残差探索の符号を再現できません")
    return {"known_shift_samples": 1, "best_shift_samples": shift, "max_phase_error_deg": error}


def compare(mat):
    prior = json.loads(D052.read_bytes())
    sources = {"matlab_mat": source(mat), "d052": source(D052)}
    if sources["matlab_mat"]["sha256"] != MAT_SHA256:
        raise ValueError("D052で使用した最終累積MAT（03）を指定してください")
    table = load_from_mat(mat)["measurementData"]
    if list(table.index) != MAT_ROWS:
        raise ValueError("MATの取得番号・順序がD052と一致しません")
    grid = prior["grid"]
    x, _, _ = read_row(table.iloc[0])
    x32 = x.astype(np.float32)
    if digest(x32) != prior["paired_input"]["excitation_for_product_sha256_f32le"]:
        raise ValueError("製品用の励振がD052と一致しません")
    design = design_inverse(x32, CONFIG, recording_samples=x.size)
    if design.offset_samples != prior["inverse"]["offset_samples"]:
        raise ValueError("再設計した逆FIRのオフセットがD052と一致しません")
    rows = []
    for (name, row), old in zip(table.iterrows(), prior["rows"], strict=True):
        row_x, y, matlab = read_row(row)
        if (
            name != old["row"]
            or not np.array_equal(x, row_x)
            or digest(y) != old["recording_sha256_f64le"]
            or digest(matlab) != old["matlab_ir_sha256_f64le"]
        ):
            raise ValueError(f"{name}: 保存励振・原録音・IRをD052と照合できません")
        response = estimate_impulse_response(y, design)
        window = IRWindowConfig(start_lag_samples=0, stop_lag_samples=matlab.size, taper_alpha=0)
        view = prepare_impulse_response(response, window)
        spectrum = frequency_response(
            view, SpectrumConfig(fft_length=grid["fft_length"], phase_min_magnitude=0)
        )
        matlab_spectrum = rfft(matlab, n=grid["fft_length"])

        primary = phase_summary(
            matlab_spectrum, spectrum.values, grid["first_band_bin"], grid["last_band_bin"], grid
        )
        bands = []
        for band in old["exploratory_bands"]:
            edges = {k: v for k, v in band.items() if k != "pairs"}
            stats = phase_summary(
                matlab_spectrum, spectrum.values, edges["first_bin"], edges["last_bin"], grid
            )
            bands.append({**edges, **stats})
        # どちらの再構成も共通のMAT保存x64に同じ畳み込みを適用する。
        # この探索値を位相やIRの補正に用いない。電気的ループバックの測定でもない。
        forward = {
            key: forward_check(y, fftconvolve(x, h, mode="full"), SEARCH_RADIUS)
            for key, h in (("matlab", matlab), ("pyrir", view.samples))
        }
        rows.append(
            {
                "row": name,
                "phase": primary,
                "exploratory_bands": bands,
                "forward": forward,
                "matlab_saved_phase": saved_phase_check(row["PhaseResponse"], matlab),
            }
        )
    return {
        "sources": sources,
        "software": {p: version(p) for p in ("pyrir", "mat-io", "numpy", "scipy")},
        "grid": grid,
        "passband_hz": prior["passband_hz"],
        "comparison": {
            "phase_difference": "principal MATLAB minus PyRIR, degrees in [-180, 180)",
            "minimum_magnitude": 0,
            "lag_start_stop_exclusive": [0, prior["ir_support"]["matlab_samples"]],
            "pyrir_inverse_offset_samples": design.offset_samples,
        },
        "origin": {
            "prediction": "linear convolution of the saved float64 excitation with each 4 s IR",
            "residual": "norm(y[n] - predicted[n-shift]) / norm(y[n])",
            "observed_start_stop_exclusive": [SEARCH_RADIUS, x.size - SEARCH_RADIUS],
            "shift_search_inclusive": [-SEARCH_RADIUS, SEARCH_RADIUS],
        },
        "native_phase_grid": {
            "fft_length": 196_608,
            "first_bin": 0,
            "bin_step": 6,
            "spacing_hz": 1.46484375,
            "last_frequency_hz": 23998.53515625,
        },
        "one_sample_control": one_sample_control(),
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mat", type=Path, help="3行を含む最終累積MAT")
    parser.add_argument("--output", type=Path, required=True, help="新しく作る検証JSON")
    args = parser.parse_args()
    report = json.dumps(compare(args.mat), indent=2, allow_nan=False)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(report + "\n")


if __name__ == "__main__":
    main()
