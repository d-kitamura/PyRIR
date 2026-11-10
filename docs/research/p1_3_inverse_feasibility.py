"""P1.3 の候補設定を有限逆 FIR で評価する独立した検討用スクリプト。

実行例: python docs/research/p1_3_inverse_feasibility.py > /tmp/p1-3-result.json
標準出力へ JSON を出すだけで、ファイルは書き換えない。
閾値はこの実験の観測前に提案した数値設計目標であり、実機精度や SNR の保証ではない。
約100万標本の配列と大きな FFT を使う。少なくとも数 GiB の空きメモリを用意する。
"""

from __future__ import annotations

import json
import math
import platform

import numpy as np
import scipy
from scipy.fft import irfft, rfft

SAMPLE_RATE_HZ = 48_000
SWEEP_SAMPLES = 480_000
PRE_SAMPLES = 48_000
POST_SAMPLES = 192_000
FADE_SAMPLES = 480
AMPLITUDE_BOUND = 0.1
BAND_EDGES_HZ = (20.0, 25.0, 18_000.0, 20_000.0)
REGULARIZATION_ALPHA = 1e-8
DESIGN_LENGTHS = (2**21, 2**22)
VALIDATION_LENGTHS = (2**24, 2**25)
METRIC_BLOCK = 2**18
DIRECT_DTFT_BLOCK = 2**15
OFF_GRID_FREQUENCIES_HZ = (20.137, 24.891, 25.117, 997.123, 17_999.731, 19_997.113)
# この計算例の結果に合わせて変更しない。全周波数での上限の証明とは別である。
PROPOSED_LIMITS = {
    "sampled_total_complex_error": 1e-4,
    "sampled_regularization_bias": 1e-5,
    "sampled_finite_FIR_error": 8e-5,
    "sampled_M_doubling_difference": 1e-5,
    "grid_refinement_maximum_change": 1e-6,
}


def band_mask(frequency_hz: np.ndarray) -> np.ndarray:
    """P1.2 で定義した線形周波数上の sin²/cos² 遷移帯域。"""
    low, pass_low, pass_high, high = BAND_EDGES_HZ
    result = np.zeros_like(frequency_hz)
    rising = (low < frequency_hz) & (frequency_hz < pass_low)
    falling = (pass_high < frequency_hz) & (frequency_hz < high)
    result[(pass_low <= frequency_hz) & (frequency_hz <= pass_high)] = 1.0
    result[rising] = (
        np.sin(np.pi / 2 * (frequency_hz[rising] - low) / (pass_low - low)) ** 2
    )
    result[falling] = (
        np.cos(np.pi / 2 * (frequency_hz[falling] - pass_high) / (high - pass_high))
        ** 2
    )
    return result


def excitation_reference() -> np.ndarray:
    """出力形式の float32 に変換した実系列を、float64 の解析参照へ戻す。"""
    duration_s = SWEEP_SAMPLES / SAMPLE_RATE_HZ
    scale_s = duration_s / math.log(BAND_EDGES_HZ[3] / BAND_EDGES_HZ[0])
    sample_indices = np.arange(SWEEP_SAMPLES)
    phase = (
        2
        * np.pi
        * BAND_EDGES_HZ[0]
        * scale_s
        * np.expm1(sample_indices / (SAMPLE_RATE_HZ * scale_s))
    )
    sweep = AMPLITUDE_BOUND * np.sin(phase)
    fade = np.sin(np.pi / 2 * np.arange(FADE_SAMPLES) / (FADE_SAMPLES - 1)) ** 2
    sweep[:FADE_SAMPLES] *= fade
    sweep[-FADE_SAMPLES:] *= fade[::-1]
    return np.pad(
        sweep.astype(np.float32).astype(np.float64), (PRE_SAMPLES, POST_SAMPLES)
    )


def inverse_coefficients(reference: np.ndarray, length: int, lam: float) -> np.ndarray:
    """既知の D=length/2 を循環シフトで配置し、全係数を保持する。"""
    spectrum = rfft(reference, length)
    frequencies = np.arange(length // 2 + 1) * SAMPLE_RATE_HZ / length
    inverse = band_mask(frequencies) * spectrum.conjugate() / (abs(spectrum) ** 2 + lam)
    # DC と Nyquist は実数の0。rfft/irfft の共役対称な規約を使用する。
    return np.roll(irfft(inverse, length), length // 2)


def exact_tail_relation(reference: np.ndarray, coefficients: np.ndarray) -> dict:
    """循環カーネルのゼロ延長との差に対する厳密な L1 関係の右辺。"""
    kernel_length = len(reference) + len(coefficients) - 1
    fft_length = 1 << (kernel_length - 1).bit_length()
    kernel = irfft(
        rfft(reference, fft_length) * rfft(coefficients, fft_length), fft_length
    )[:kernel_length]
    return {
        "linear_kernel_length": kernel_length,
        "linear_convolution_FFT_length": fft_length,
        "linear_vs_folded_kernel_L1_bound": 2
        * float(np.sum(abs(kernel[len(coefficients) :]))),
        "kernel_at_known_offset": float(kernel[len(coefficients) // 2]),
        "inverse_energy": float(np.dot(coefficients, coefficients)),
    }


def validation_metrics(
    reference_spectrum: np.ndarray,
    coefficients: np.ndarray,
    grid_length: int,
    lam: float,
    previous_response: np.ndarray | None,
) -> tuple[dict, np.ndarray]:
    """周波数点ごとの最大値を小ブロックで計算し、一時配列を抑える。"""
    effective = rfft(coefficients, grid_length)
    effective *= reference_spectrum
    delay = len(coefficients) // 2
    # この例では G と D は2の冪。巨大な角度を作らず、同じ根を周期利用する。
    period = grid_length // delay
    roots = np.exp(2j * np.pi * np.arange(period) / period)
    maxima = {
        "total_complex_error": 0.0,
        "regularization_bias": 0.0,
        "finite_FIR_error": 0.0,
        "passband_gain_error_dB": 0.0,
        "passband_phase_error_rad": 0.0,
        "M_doubling_difference": None if previous_response is None else 0.0,
    }
    for first in range(0, len(effective), METRIC_BLOCK):
        last = min(first + METRIC_BLOCK, len(effective))
        indices = np.arange(first, last)
        frequencies = indices * SAMPLE_RATE_HZ / grid_length
        band = band_mask(frequencies)
        power = abs(reference_spectrum[first:last]) ** 2
        regularized_target = band * power / (power + lam)
        response = effective[first:last]
        response *= roots[indices % period]
        maxima["total_complex_error"] = max(
            maxima["total_complex_error"], float(np.max(abs(response - band)))
        )
        maxima["regularization_bias"] = max(
            maxima["regularization_bias"], float(np.max(abs(regularized_target - band)))
        )
        maxima["finite_FIR_error"] = max(
            maxima["finite_FIR_error"],
            float(np.max(abs(response - regularized_target))),
        )
        passband = (BAND_EDGES_HZ[1] <= frequencies) & (frequencies <= BAND_EDGES_HZ[2])
        if np.any(passband):
            maxima["passband_gain_error_dB"] = max(
                maxima["passband_gain_error_dB"],
                float(np.max(abs(20 * np.log10(abs(response[passband]))))),
            )
            maxima["passband_phase_error_rad"] = max(
                maxima["passband_phase_error_rad"],
                float(np.max(abs(np.angle(response[passband])))),
            )
        if previous_response is not None:
            maxima["M_doubling_difference"] = max(
                maxima["M_doubling_difference"],
                float(np.max(abs(response - previous_response[first:last]))),
            )
    return {"grid_length": grid_length, **maxima}, effective


def direct_dtft(values: np.ndarray, frequency_hz: float, origin: int = 0) -> complex:
    """FFT格子外の有限和。既知の原点を指数に入れ、巨大な位相回転を後付けしない。"""
    parts = []
    omega = 2 * np.pi * frequency_hz / SAMPLE_RATE_HZ
    for first in range(0, len(values), DIRECT_DTFT_BLOCK):
        last = min(first + DIRECT_DTFT_BLOCK, len(values))
        indices = np.arange(first, last) - origin
        terms = values[first:last] * np.exp(-1j * omega * indices)
        parts.append(np.sum(terms, dtype=np.complex128))
    return complex(math.fsum(v.real for v in parts), math.fsum(v.imag for v in parts))


def main() -> dict:
    reference = excitation_reference()
    energy = float(np.dot(reference, reference))
    lam = REGULARIZATION_ALPHA * energy
    coefficients = {m: inverse_coefficients(reference, m, lam) for m in DESIGN_LENGTHS}
    rows = {
        m: {
            "inverse_length": m,
            "processing_offset": m // 2,
            **exact_tail_relation(reference, q),
            "grids": [],
        }
        for m, q in coefficients.items()
    }
    for grid_length in VALIDATION_LENGTHS:
        reference_spectrum = rfft(reference, grid_length)
        previous = None
        for m, q in coefficients.items():
            result, response = validation_metrics(
                reference_spectrum, q, grid_length, lam, previous
            )
            rows[m]["grids"].append(result)
            previous = response
        del previous, response, reference_spectrum
    for m, q in coefficients.items():
        coarse, fine = rows[m]["grids"]
        quality_fields = (
            "total_complex_error",
            "regularization_bias",
            "finite_FIR_error",
        )
        rows[m]["grid_refinement_maximum_change"] = max(
            abs(fine[key] - coarse[key]) for key in quality_fields
        )
        direct_checks = []
        # 格子外の点に加え、マスクの区分が切り替わる厳密な端点も直接評価する。
        for frequency_hz in (*OFF_GRID_FREQUENCIES_HZ, *BAND_EDGES_HZ):
            x_dtft = direct_dtft(reference, frequency_hz)
            q_dtft = direct_dtft(q, frequency_hz, m // 2)
            band = float(band_mask(np.array([frequency_hz]))[0])
            target = band * abs(x_dtft) ** 2 / (abs(x_dtft) ** 2 + lam)
            direct_checks.append(
                {
                    "frequency_hz": frequency_hz,
                    "finite_FIR_error": abs(x_dtft * q_dtft - target),
                    "regularization_bias": abs(target - band),
                    "total_complex_error": abs(x_dtft * q_dtft - band),
                }
            )
        rows[m]["off_grid_direct_DTFT"] = direct_checks[: len(OFF_GRID_FREQUENCIES_HZ)]
        rows[m]["band_edge_direct_DTFT"] = direct_checks[len(OFF_GRID_FREQUENCIES_HZ) :]
    return {
        "scope": "one candidate profile; sampled feasibility only; no product or hardware validation",
        "versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "configuration": {
            "sample_rate_hz": SAMPLE_RATE_HZ,
            "sweep_samples": SWEEP_SAMPLES,
            "pre_samples": PRE_SAMPLES,
            "post_samples": POST_SAMPLES,
            "fade_samples_each": FADE_SAMPLES,
            "band_edges_hz": BAND_EDGES_HZ,
            "amplitude_bound": AMPLITUDE_BOUND,
            "output_dtype": "float32",
            "analysis_dtype": "float64",
            "actual_reference_samples": len(reference),
            "alpha": REGULARIZATION_ALPHA,
            "excitation_energy": energy,
            "lambda": lam,
            "initial_M_rule_result": 1 << (2 * len(reference)).bit_length(),
        },
        "proposed_limits_declared_before_probe": PROPOSED_LIMITS,
        "results": list(rows.values()),
    }


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2, allow_nan=False))
