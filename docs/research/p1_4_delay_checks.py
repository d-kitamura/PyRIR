"""P1.4 の主ピーク時刻を確認する数学プローブ。製品・音声取得コードではない。

実行: python docs/research/p1_4_delay_checks.py > /tmp/p1-4-delay-results.json
標準出力に JSON を出すだけで、ファイルを書き換えない。
分数遅延の真値は帯域関数の解析積分から作り、有限 sinc や周期シフトで作らない。
"""

from __future__ import annotations

import json
import math
import platform

import numpy as np
import scipy
from scipy.fft import irfft, rfft
from scipy.integrate import quad
from scipy.optimize import brentq, minimize_scalar

SAMPLE_RATE_HZ = 48_000
BAND_HZ = (20.0, 25.0, 18_000.0, 20_000.0)
HALF_LENGTHS = (2048, 4096, 8192, 16384, 32768, 65536)
GRID_DENSITIES = (32, 64)
LOCAL_RADIUS = 1.0
OPTIMIZER_XATOL = 1e-10
OPTIMIZER_MAXITER = 100
TIE_RELATIVE_TOLERANCE = 64 * np.finfo(np.float64).eps
LIMITS = {
    "noiseless_delay_error_samples": 1e-3,
    "grid_or_record_refinement_difference_samples": 1e-5,
    "analytic_interpolation_tail_position_bound_samples": 1e-5,
    "closed_form_vs_quadrature_absolute_error": 1e-11,
    "integer_translation_or_gain_invariance_samples": 1e-8,
}


def exponential_integral(low: float, high: float, time: np.ndarray) -> np.ndarray:
    """∫low^high exp(j2πνt)dν。sinc により t=0 の極限も同じ式で扱う。"""
    width = high - low
    return width * np.sinc(width * time) * np.exp(1j * np.pi * (low + high) * time)


def cosine_integral(low: float, high: float, time: np.ndarray) -> np.ndarray:
    """同じ積分に cos(π(ν−low)/(high−low)) を掛けたもの。"""
    width = high - low
    return 0.5 * (
        np.exp(-1j * np.pi * low / width)
        * exponential_integral(low, high, time + 1 / (2 * width))
        + np.exp(1j * np.pi * low / width)
        * exponential_integral(low, high, time - 1 / (2 * width))
    )


def ideal_kernel(time: np.ndarray, band_hz: tuple = BAND_HZ) -> np.ndarray:
    """k(t)=2∫B(fsν)cos(2πνt)dν を区分ごとの閉形式で直接計算する。"""
    low, pass_low, pass_high, high = np.asarray(band_hz) / SAMPLE_RATE_HZ
    rising = 0.5 * (
        exponential_integral(low, pass_low, time) - cosine_integral(low, pass_low, time)
    )
    plateau = exponential_integral(pass_low, pass_high, time)
    falling = 0.5 * (
        exponential_integral(pass_high, high, time)
        + cosine_integral(pass_high, high, time)
    )
    return 2 * (rising + plateau + falling).real


def quadrature_kernel(time: float) -> float:
    """閉形式とは別に、元の帯域マスクを重み付き数値積分する。"""
    low, pass_low, pass_high, high = np.asarray(BAND_HZ) / SAMPLE_RATE_HZ
    pieces = (
        (
            low,
            pass_low,
            lambda f: math.sin(math.pi / 2 * (f - low) / (pass_low - low)) ** 2,
        ),
        (pass_low, pass_high, lambda f: 1.0),
        (
            pass_high,
            high,
            lambda f: math.cos(math.pi / 2 * (f - pass_high) / (high - pass_high)) ** 2,
        ),
    )
    return 2 * math.fsum(
        quad(
            function,
            first,
            last,
            weight="cos",
            wvar=2 * math.pi * time,
            epsabs=1e-13,
            epsrel=1e-13,
            limit=200,
        )[0]
        for first, last, function in pieces
    )


def interpolation_tail_bound(half_length: int) -> dict:
    """無限理想kの打切り上界。導出・適用範囲は同名 notes を参照。"""
    low, pass_low, pass_high, high = np.asarray(BAND_HZ) / SAMPLE_RATE_HZ
    constant = ((pass_low - low) ** -2 + (high - pass_high) ** -2) / (2 * np.pi)
    distance = half_length - 0.5
    value_error = 4 * constant / (3 * np.pi * distance**3)
    derivative_error = 4 * constant / (3 * distance**3) + 2 * constant / (
        np.pi * distance**4
    )
    second_derivative_error = (
        4 * np.pi * constant / (3 * distance**3)
        + 4 * constant / distance**4
        + 32 * constant / (5 * np.pi * distance**5)
    )
    # |t−τ|≤1/2 ではcosが正。平坦帯域だけの積分で曲率を下から抑える。
    curvature_lower = (
        np.cos(np.pi * high) * 8 * np.pi**2 / 3 * (pass_high**3 - pass_low**3)
    )
    value_lower = 2 * (pass_high - pass_low) * np.cos(np.pi * high)
    return {
        "half_length": half_length,
        "kernel_tail_constant": float(constant),
        "local_curvature_lower_bound": float(curvature_lower),
        "interpolation_value_tail_bound": float(value_error),
        "local_positive_value_preserved": bool(value_error < value_lower),
        "interpolation_derivative_tail_bound": float(derivative_error),
        "interpolation_second_derivative_tail_bound": float(second_derivative_error),
        "local_strict_concavity_preserved": bool(
            second_derivative_error < curvature_lower
        ),
        "local_endpoint_derivative_signs_preserved": bool(
            derivative_error < 0.5 * curvature_lower
        ),
        "peak_position_tail_bound_samples": float(derivative_error / curvature_lower),
    }


def sinc_evaluator(values: np.ndarray, anchor_index: int):
    """有限の全係数を使う sinc 補間。巨大な添字をsinへ入れない。"""
    offsets = np.arange(len(values)) - anchor_index
    parity = np.where(offsets % 2 == 0, 1.0, -1.0)
    signed = values * parity

    def evaluate(local_time: float) -> float:
        nearest = round(local_time)
        nearest_index = anchor_index + nearest
        if local_time == nearest:
            return float(values[nearest_index])
        # 最近傍の項だけsincで別計算し、整数付近の大きな項との相殺を避ける。
        denominator = local_time - offsets
        denominator[nearest_index] = np.inf
        remainder = np.sum(signed / denominator, dtype=np.float64)
        return float(
            values[nearest_index] * np.sinc(local_time - nearest)
            + math.sin(math.pi * local_time) / math.pi * remainder
        )

    def derivative(local_time: float) -> float:
        nearest = round(local_time)
        nearest_index = anchor_index + nearest
        small_offset = local_time - nearest
        if abs(small_offset) < 1e-3:
            # sinc' のTaylor展開。整数付近の二つの大きな項の差を避ける。
            nearest_derivative = (
                -(math.pi**2) * small_offset / 3
                + math.pi**4 * small_offset**3 / 30
                - math.pi**6 * small_offset**5 / 840
            )
        else:
            nearest_derivative = math.cos(
                math.pi * small_offset
            ) / small_offset - math.sin(math.pi * small_offset) / (
                math.pi * small_offset**2
            )
        denominator = local_time - offsets
        denominator[nearest_index] = np.inf
        sine = 0.0 if local_time == nearest else math.sin(math.pi * local_time)
        remainder = math.cos(math.pi * local_time) * np.sum(
            signed / denominator
        ) - sine / math.pi * np.sum(signed / denominator**2)
        return float(values[nearest_index] * nearest_derivative + remainder)

    return evaluate, derivative


def estimate_peak(
    values: np.ndarray, first_lag: int, search: tuple, density: int = 64
) -> dict:
    """離散絶対主ピーク近傍だけを補間する。連続全域最大は主張しない。"""
    if values.ndim != 1 or len(values) < 3 or not np.all(np.isfinite(values)):
        return {"status": "nonfinite_or_invalid_array"}
    first = max(0, math.ceil(search[0] - first_lag))
    last = min(len(values) - 1, math.floor(search[1] - first_lag))
    if last - first < 2:
        return {"status": "insufficient_search_interval"}
    magnitudes = np.abs(values[first : last + 1])
    maximum = float(np.max(magnitudes))
    if maximum == 0:
        return {"status": "zero_search_signal"}
    tied = np.flatnonzero(maximum - magnitudes <= TIE_RELATIVE_TOLERANCE * maximum)
    groups = np.split(tied, np.flatnonzero(np.diff(tied) > 1) + 1)
    if len(groups) > 1:
        return {
            "status": "separated_equal_peaks",
            "tied_lags": (tied + first + first_lag).tolist(),
        }
    if len(tied) > 2:
        return {"status": "flat_peak", "tied_sample_count": len(tied)}
    anchor = first + int(tied[0])
    anchor_lag = first_lag + anchor
    if anchor <= first or anchor >= last or anchor <= 0 or anchor >= len(values) - 1:
        return {"status": "search_boundary", "integer_lag": anchor_lag}
    # 別の局所候補を保存する。比や距離をSNRの合否閾値へ読み替えない。
    candidates = (
        np.flatnonzero(
            (magnitudes[1:-1] >= magnitudes[:-2]) & (magnitudes[1:-1] >= magnitudes[2:])
        )
        + 1
    )
    candidates = sorted(candidates, key=lambda index: (-magnitudes[index], index))[:8]
    summary = [
        {
            "lag_samples": int(index + first + first_lag),
            "relative_magnitude": float(magnitudes[index] / maximum),
            "distance_from_selected_samples": int(index + first - anchor),
        }
        for index in candidates
    ]
    evaluate, derivative = sinc_evaluator(values, anchor)
    grid = np.linspace(-LOCAL_RADIUS, LOCAL_RADIUS, 2 * density + 1)
    grid_values = np.array([abs(evaluate(float(point))) for point in grid])
    best = int(np.argmax(grid_values))
    if best == 0 or best == len(grid) - 1:
        return {"status": "interpolation_boundary", "integer_lag": anchor_lag}
    result = minimize_scalar(
        lambda offset: -abs(evaluate(float(offset))),
        bounds=(float(grid[best - 1]), float(grid[best + 1])),
        method="bounded",
        options={"xatol": OPTIMIZER_XATOL, "maxiter": OPTIMIZER_MAXITER},
    )
    if not result.success or not np.isfinite(result.fun):
        return {"status": "optimizer_failed", "integer_lag": anchor_lag}
    # 目的値の丸めによる平坦化を避け、同じ補間の解析導関数で停留点を磨く。
    polarity = int(np.sign(evaluate(float(result.x))))
    bracket_left, bracket_right = float(grid[best - 1]), float(grid[best + 1])
    if (
        polarity * derivative(bracket_left) <= 0
        or polarity * derivative(bracket_right) >= 0
    ):
        return {"status": "stationary_point_not_bracketed", "integer_lag": anchor_lag}
    local_peak, root_result = brentq(
        derivative,
        bracket_left,
        bracket_right,
        xtol=OPTIMIZER_XATOL,
        maxiter=OPTIMIZER_MAXITER,
        full_output=True,
    )
    if not root_result.converged:
        return {"status": "stationary_point_not_converged", "integer_lag": anchor_lag}
    peak_lag = anchor_lag + local_peak
    if peak_lag <= search[0] or peak_lag >= search[1]:
        return {"status": "search_boundary", "integer_lag": anchor_lag}
    left, center, right = abs(values[anchor - 1 : anchor + 2])
    curvature = left - 2 * center + right
    parabola = None if curvature >= 0 else anchor_lag + 0.5 * (left - right) / curvature
    return {
        "status": "estimated",
        "integer_lag": anchor_lag,
        "lag_samples": peak_lag,
        "local_offset_samples": local_peak,
        "peak_magnitude": abs(evaluate(local_peak)),
        "polarity_at_peak": int(np.sign(evaluate(local_peak))),
        "adjacent_equal_sample_count": len(tied),
        "grid_density_per_sample": density,
        "optimizer_iterations": int(result.nit),
        "stationary_root_iterations": int(root_result.iterations),
        "parabolic_lag_samples": None if parabola is None else float(parabola),
        "local_candidates": summary,
    }


def ideal_case(
    delay: float,
    gain: float,
    half_length: int,
    density: int = 64,
    band_hz: tuple = BAND_HZ,
) -> dict:
    center = round(delay)
    first = center - half_length
    indices = np.arange(first, center + half_length + 1)
    values = gain * ideal_kernel(indices - delay, band_hz)
    result = estimate_peak(values, first, (delay - 100, delay + 100), density)
    row = {
        "true_delay_samples": delay,
        "gain": gain,
        "half_length": half_length,
        **result,
    }
    if result["status"] == "estimated":
        row["absolute_error_samples"] = abs(result["lag_samples"] - delay)
        row["parabolic_absolute_error_samples"] = abs(
            result["parabolic_lag_samples"] - delay
        )
    return row


def compact_kernel() -> tuple[np.ndarray, int, dict]:
    """P1.2/P1.3と同じ式の短い例。既定48kHzプロファイルの検証ではない。"""
    rate, sweep_count, pre, post = 4800, 4800, 480, 1920
    band = (20.0, 25.0, 1800.0, 2000.0)
    duration = sweep_count / rate
    scale = duration / math.log(band[3] / band[0])
    phase = (
        2 * np.pi * band[0] * scale * np.expm1(np.arange(sweep_count) / (rate * scale))
    )
    sweep = 0.1 * np.sin(phase)
    fade = np.sin(np.pi / 2 * np.arange(48) / 47) ** 2
    sweep[:48] *= fade
    sweep[-48:] *= fade[::-1]
    reference = np.pad(sweep.astype(np.float32).astype(np.float64), (pre, post))
    length = 1 << (2 * len(reference)).bit_length()
    frequencies = np.arange(length // 2 + 1) * rate / length
    mask = np.zeros_like(frequencies)
    rising = (band[0] < frequencies) & (frequencies < band[1])
    falling = (band[2] < frequencies) & (frequencies < band[3])
    mask[(band[1] <= frequencies) & (frequencies <= band[2])] = 1
    mask[rising] = (
        np.sin(np.pi / 2 * (frequencies[rising] - band[0]) / (band[1] - band[0])) ** 2
    )
    mask[falling] = (
        np.cos(np.pi / 2 * (frequencies[falling] - band[2]) / (band[3] - band[2])) ** 2
    )
    spectrum = rfft(reference, length)
    regularizer = 1e-8 * float(np.dot(reference, reference))
    inverse = np.roll(
        irfft(mask * spectrum.conjugate() / (abs(spectrum) ** 2 + regularizer), length),
        length // 2,
    )
    convolution_length = len(reference) + length - 1
    fft_length = 1 << (convolution_length - 1).bit_length()
    kernel = irfft(rfft(reference, fft_length) * rfft(inverse, fft_length), fft_length)[
        :convolution_length
    ]
    return (
        kernel,
        length // 2,
        {
            "sample_rate_hz": rate,
            "sweep_samples": sweep_count,
            "pre_samples": pre,
            "post_samples": post,
            "fade_samples_each": 48,
            "band_hz": band,
            "alpha": 1e-8,
            "inverse_length": length,
            "known_processing_offset": length // 2,
        },
    )


def main() -> dict:
    quadrature_rows = []
    for time in (0.0, 0.5, 13.25, 100.75, 4999.5):
        closed = float(ideal_kernel(np.array(time)))
        integrated = quadrature_kernel(time)
        quadrature_rows.append(
            {
                "time_samples": time,
                "closed_form": closed,
                "quadrature": integrated,
                "absolute_difference": abs(closed - integrated),
            }
        )
    refinement = []
    selected_half_length = None
    previous = None
    for half in HALF_LENGTHS:
        cases = [
            ideal_case(delay, 1.0, half, density)
            for delay in (13.25, 13.5, 13.75)
            for density in GRID_DENSITIES
        ]
        if any(case["status"] != "estimated" for case in cases):
            raise RuntimeError("A noiseless refinement fixture did not yield a peak")
        grid_change = max(
            abs(cases[index]["lag_samples"] - cases[index + 1]["lag_samples"])
            for index in range(0, len(cases), 2)
        )
        fine_lags = [cases[index]["lag_samples"] for index in (1, 3, 5)]
        record_change = (
            None
            if previous is None
            else max(abs(a - b) for a, b in zip(fine_lags, previous, strict=True))
        )
        bound = interpolation_tail_bound(half)
        row = {
            "half_length": half,
            "cases": cases,
            "grid_refinement_difference_samples": grid_change,
            "record_refinement_difference_samples": record_change,
            "analytic_tail_bounds": bound,
        }
        refinement.append(row)
        if (
            record_change is not None
            and grid_change <= 1e-5
            and record_change <= 1e-5
            and bound["peak_position_tail_bound_samples"] <= 1e-5
            and bound["local_strict_concavity_preserved"]
            and bound["local_positive_value_preserved"]
            and bound["local_endpoint_derivative_signs_preserved"]
            and max(case["absolute_error_samples"] for case in cases) <= 1e-3
        ):
            selected_half_length = half
            break
        previous = fine_lags
    if selected_half_length is None:
        raise RuntimeError("Declared refinement/tail limits were not met")
    half = selected_half_length
    fixtures = [
        (delay, gain)
        for delay in (13.25, 13.5, 13.75)
        for gain in (0.125, -0.75, 1.0, 2.0)
    ]
    fixtures += [(delay, 1.0) for delay in (-13.75, -13.5, -13.25, 0.0, 13.0, 137.0)]
    fixtures += [
        (13 + fraction, 1.0) for fraction in (0.1, 0.2, 0.3, 0.4, 0.6, 0.7, 0.8, 0.9)
    ]
    ideal_rows = [ideal_case(delay, gain, half) for delay, gain in fixtures]
    narrower_band = (20.0, 200.0, 8000.0, 10000.0)
    narrow_rows = [
        ideal_case(delay, 1.0, half, band_hz=narrower_band)
        for delay in (13.25, 13.5, 13.75)
    ]
    # 雑音は補間入力上の既知外乱。現場の録音SNRを模擬・保証するものではない。
    indices = np.arange(-half, half + 1)
    clean = ideal_kernel(indices - 13.25)
    noise_rows = []
    for noise_db in (-80, -40, -20, 0):
        sigma = float(np.max(abs(clean))) * 10 ** (noise_db / 20)
        for seed in (0, 1, 2):
            noisy = clean + np.random.default_rng(seed).normal(0, sigma, len(clean))
            result = estimate_peak(noisy, -half, (-100, 150))
            noise_rows.append(
                {
                    "noise_sigma_dB_relative_to_clean_sample_peak": noise_db,
                    "seed": seed,
                    "sigma": sigma,
                    **result,
                    "error_from_clean_component_samples": None
                    if result["status"] != "estimated"
                    else result["lag_samples"] - 13.25,
                }
            )
    kernel, offset, compact_configuration = compact_kernel()
    base = estimate_peak(kernel, -offset, (-20, 200))
    integer_rows = []
    for delay, gain in ((0, 1.0), (13, 0.125), (13, -0.75), (137, 2.0)):
        shifted = gain * np.pad(kernel, (delay, 0))
        result = estimate_peak(shifted, -offset, (-20, 200))
        integer_rows.append(
            {
                "injected_integer_delay": delay,
                "gain": gain,
                **result,
                "translation_error_samples": None
                if result["status"] != "estimated"
                else result["lag_samples"] - base["lag_samples"] - delay,
            }
        )
    reflected = np.zeros(len(kernel) + 61)
    reflected[13 : 13 + len(kernel)] += kernel
    reflected[61 : 61 + len(kernel)] += 1.4 * kernel
    reflection = {
        "first_nonzero_true_FIR_lag": 13,
        "stronger_true_FIR_lag": 61,
        "true_FIR_gains": [1.0, 1.4],
        **estimate_peak(reflected, -offset, (-20, 200)),
    }
    symmetric_indices = np.arange(43 - 4096, 43 + 4097)
    equal_paths = ideal_kernel(symmetric_indices - 13) + ideal_kernel(
        symmetric_indices - 73
    )
    invalid_cases = {
        "zero": estimate_peak(np.zeros(21), -10, (-5, 5)),
        "flat": estimate_peak(np.ones(21), -10, (-5, 5)),
        "nonfinite": estimate_peak(np.array([0.0, np.nan, 1.0]), -1, (-1, 1)),
        "search_boundary": estimate_peak(
            ideal_kernel(np.arange(-20, 21)), -20, (0, 10)
        ),
        "separated_equal_paths": estimate_peak(
            equal_paths, int(symmetric_indices[0]), (-20, 110)
        ),
    }
    checks = {
        "closed_form_vs_quadrature": max(
            row["absolute_difference"] for row in quadrature_rows
        )
        <= 1e-11,
        "noiseless_delay": all(
            row.get("absolute_error_samples", math.inf) <= 1e-3
            for row in ideal_rows + narrow_rows
        ),
        "integer_translation": all(
            abs(row["translation_error_samples"]) <= 1e-8 for row in integer_rows
        ),
        "fractional_gain_invariance": max(
            max(
                row["lag_samples"]
                for row in ideal_rows
                if row["true_delay_samples"] == delay
            )
            - min(
                row["lag_samples"]
                for row in ideal_rows
                if row["true_delay_samples"] == delay
            )
            for delay in (13.25, 13.5, 13.75)
        )
        <= 1e-8,
        "stronger_reflection_is_not_first_arrival": abs(reflection["lag_samples"] - 61)
        < 1,
        "declared_invalid_cases": all(
            row["status"] != "estimated" for row in invalid_cases.values()
        ),
    }
    return {
        "scope": "mathematical feasibility only; no product, acquisition, clock, or hardware validation",
        "versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "preregistered_limits": LIMITS,
        "configuration": {
            "sample_rate_hz": SAMPLE_RATE_HZ,
            "band_hz": BAND_HZ,
            "half_lengths_to_try": HALF_LENGTHS,
            "selected_half_length": half,
            "grid_densities": GRID_DENSITIES,
            "local_radius_samples": LOCAL_RADIUS,
            "optimizer_xatol": OPTIMIZER_XATOL,
            "optimizer_maxiter": OPTIMIZER_MAXITER,
            "relative_tie_tolerance": TIE_RELATIVE_TOLERANCE,
        },
        "closed_form_oracle_check": quadrature_rows,
        "record_and_grid_refinement": refinement,
        "ideal_delay_cases": ideal_rows,
        "narrower_band": {"band_hz": narrower_band, "cases": narrow_rows},
        "known_additive_noise": noise_rows,
        "compact_finite_inverse": {
            "configuration": compact_configuration,
            "unshifted_estimate": base,
            "integer_cases": integer_rows,
            "two_path_example": reflection,
        },
        "invalid_cases": invalid_cases,
        "declared_checks": checks,
    }


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2, allow_nan=False))
