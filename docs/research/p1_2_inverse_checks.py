"""P1.2 の式を小さな合成例で確認する。測定アプリの実装・試験ではない。

実行例: python docs/research/p1_2_inverse_checks.py > /tmp/p1-2-result.json
出力は JSON の標準出力だけで、リポジトリ内のファイルを自動更新しない。
数値設定は例示用。測定の既定値や研究用途の精度基準には流用しない。
"""

from __future__ import annotations

import json
import math
import platform

import numpy as np

EPS = np.finfo(float).eps
# 小さな倍精度計算の算術残差だけを確認する許容幅。設計品質の閾値ではない。
ALGEBRA_TOL = 4096 * EPS
FS, NX, AMPLITUDE, FADE = 4096.0, 512, 0.25, 32
F0, F1, ALPHA = 100.0, 1200.0, 1e-8
BAND_EDGES = (100.0, 160.0, 1000.0, 1200.0)
DESIGN_LENGTHS = (1024, 2048, 4096, 8192)
DENSE_LENGTH = 65536  # 全設計長に共通の評価点。全周波数の証明ではない。
OFF_BIN_HZ = (137.123, 379.337, 997.119, 1090.173)
TAPS = {31: 0.75, 38: -0.28, 73: 0.16}


def residual(got: np.ndarray | float, expected: np.ndarray | float) -> float:
    """比較量が小さいときは絶対残差、1を超えるときは振幅で尺度化する。"""
    return float(np.max(np.abs(got - expected)) / max(1.0, np.max(np.abs(expected))))


def real_checked(values: np.ndarray) -> tuple[np.ndarray, float]:
    """実質的な共役対称性の欠落を .real だけで隠さない。"""
    imaginary = float(np.max(np.abs(values.imag)))
    assert imaginary / max(1.0, float(np.max(np.abs(values)))) < ALGEBRA_TOL
    return values.real, imaginary


def direct_convolution(x: np.ndarray, h: np.ndarray) -> np.ndarray:
    """既知の短い FIR による期待値を FFT と独立な和で計算する。"""
    nonzero = [(j, float(v)) for j, v in enumerate(h) if v != 0]
    return np.array(
        [
            math.fsum(v * float(x[n - j]) for j, v in nonzero if 0 <= n - j < len(x))
            for n in range(len(x) + len(h) - 1)
        ]
    )


def direct_dtft(values: np.ndarray, omega: float) -> complex:
    """格子に乗らない周波数を、FFT や補間を使わず有限和で確認する。"""
    return complex(
        math.fsum(float(v) * math.cos(omega * n) for n, v in enumerate(values)),
        -math.fsum(float(v) * math.sin(omega * n) for n, v in enumerate(values)),
    )


def mask(frequencies: np.ndarray) -> np.ndarray:
    """線形周波数上の raised cosine。励振範囲の外側と DC/Nyquist は0。"""
    f = np.abs(frequencies)
    low, pass_low, pass_high, high = BAND_EDGES
    result = np.zeros_like(f)
    result[(pass_low <= f) & (f <= pass_high)] = 1.0
    rising, falling = (low < f) & (f < pass_low), (pass_high < f) & (f < high)
    result[rising] = np.sin(np.pi / 2 * (f[rising] - low) / (pass_low - low)) ** 2
    result[falling] = (
        np.cos(np.pi / 2 * (f[falling] - pass_high) / (high - pass_high)) ** 2
    )
    return result


def excitation() -> np.ndarray:
    """終端を含まない時刻列で ESS を生成し、両端のフェードを適用する。"""
    sweep_scale = (NX / FS) / math.log(F1 / F0)
    time = np.arange(NX) / FS
    taper = np.ones(NX)
    ramp = np.sin(np.pi / 2 * np.arange(FADE) / (FADE - 1)) ** 2
    taper[:FADE], taper[-FADE:] = ramp, ramp[::-1]
    result = (
        AMPLITUDE
        * taper
        * np.sin(2 * np.pi * F0 * sweep_scale * np.expm1(time / sweep_scale))
    )
    assert result[0] == result[-1] == 0 and max(abs(result)) <= AMPLITUDE
    return result


def dft_check() -> dict:
    # 8乗根と二進分数を使い、FFT 出力を期待値へ使い回さない。
    values = np.array([1 / 8, -1 / 2, 3 / 4, 1 / 4, -3 / 8, 1 / 16, 7 / 8, -1 / 8])
    s = math.sqrt(0.5)
    roots = [1 + 0j, s - 1j * s, -1j, -s - 1j * s, -1 + 0j, -s + 1j * s, 1j, s + 1j * s]
    expected = np.array(
        [
            complex(
                math.fsum(
                    float(v) * roots[k * n % 8].real for n, v in enumerate(values)
                ),
                math.fsum(
                    float(v) * roots[k * n % 8].imag for n, v in enumerate(values)
                ),
            )
            for k in range(8)
        ]
    )
    forward, inverse = (
        residual(np.fft.fft(values), expected),
        residual(np.fft.ifft(expected), values),
    )
    assert max(forward, inverse) < ALGEBRA_TOL
    return {
        "forward_minus_sign_no_scale_error": forward,
        "inverse_plus_sign_one_over_M_error": inverse,
    }


def periodic_checks(x: np.ndarray, y: np.ndarray, lam: float) -> dict:
    """既知 FIR の解析式で設計格子上の恒等式を確認し、循環性も露出させる。"""
    m, k = 2048, np.arange(2048)
    x_fft = np.fft.fft(x, m)
    power = abs(x_fft) ** 2
    band = mask(np.fft.fftfreq(m, 1 / FS))
    inverse = band * x_fft.conjugate() / (power + lam)
    response = band * power / (power + lam)
    h_true = sum(v * np.exp(-2j * np.pi * k * n / m) for n, v in TAPS.items())
    estimated = np.fft.fft(y, m) * inverse
    model_error = residual(estimated, response * h_true)
    kernel, _ = real_checked(np.fft.ifft(response))
    output, _ = real_checked(np.fft.ifft(estimated))
    shift_error = residual(output, sum(v * np.roll(kernel, n) for n, v in TAPS.items()))
    assert max(model_error, shift_error) < ALGEBRA_TOL

    # 雑音を含む恒等式の確認であり、現場の SNR 保証ではない。
    noise = np.random.default_rng(1202).normal(0.0, 2e-5, len(y))
    noise_error = residual(
        np.fft.fft(y + noise, m) * inverse,
        response * h_true + np.fft.fft(noise, m) * inverse,
    )
    assert noise_error < ALGEBRA_TOL
    scale_errors = {}
    for c in (0.4, -0.4, 2.0):
        scaled_x = np.fft.fft(c * x, m)
        scaled_lambda = ALPHA * math.fsum(float(v) ** 2 for v in c * x)
        scaled_inverse = (
            band * scaled_x.conjugate() / (abs(scaled_x) ** 2 + scaled_lambda)
        )
        error = residual(np.fft.fft(c * y, m) * scaled_inverse, estimated)
        assert error < ALGEBRA_TOL
        scale_errors[str(c)] = {
            "lambda_ratio": scaled_lambda / lam,
            "expected_c_squared": c * c,
            "response_error": error,
        }

    # IFFT の一周期と、同じ係数を使った線形畳み込みの先頭 M 点は別物。
    q, _ = real_checked(np.fft.ifft(inverse))
    linear = np.convolve(y, q)
    folded = np.zeros(m)
    np.add.at(folded, np.arange(len(linear)) % m, linear)
    fold_error, crop_error = residual(folded, output), residual(linear[:m], output)
    assert fold_error < ALGEBRA_TOL and crop_error > 1e6 * ALGEBRA_TOL
    truncated_error = residual(np.fft.fft(y[:-90], m) * inverse, response * h_true)
    assert truncated_error > 1e6 * ALGEBRA_TOL
    return {
        "M": m,
        "known_FIR_spectral_identity_error": model_error,
        "explicit_periodic_shift_error": shift_error,
        "additive_noise_identity_error": noise_error,
        "noise_seed": 1202,
        "noise_sigma_example": 2e-5,
        "scale_equivariance": scale_errors,
        "folded_linear_equals_periodic_error": fold_error,
        "initial_M_linear_crop_differs_by": crop_error,
        "truncated_capture_removed_samples": 90,
        "truncated_capture_identity_error": truncated_error,
    }


def finite_checks(
    x: np.ndarray, y: np.ndarray, h: np.ndarray, lam: float
) -> list[dict]:
    # 全設計長を同じ周波数で比較し、λ も固定する。
    frequencies = np.fft.fftfreq(DENSE_LENGTH, 1 / FS)
    omega = 2 * np.pi * frequencies / FS
    dense_x = np.fft.fft(x, DENSE_LENGTH)
    band = mask(frequencies)
    ideal_regularized = band * abs(dense_x) ** 2 / (abs(dense_x) ** 2 + lam)
    passband = (abs(frequencies) >= BAND_EDGES[1]) & (abs(frequencies) <= BAND_EDGES[2])
    previous, checks = None, []
    for m in DESIGN_LENGTHS:
        design_x = np.fft.fft(x, m)
        delay = m // 2
        spectrum = (
            np.exp(-2j * np.pi * np.arange(m) * delay / m)
            * mask(np.fft.fftfreq(m, 1 / FS))
            * design_x.conjugate()
            / (abs(design_x) ** 2 + lam)
        )
        q, imaginary = real_checked(np.fft.ifft(spectrum))
        kernel, output = np.convolve(x, q), np.convolve(y, q)
        associativity = residual(output, direct_convolution(kernel, h))
        fft_output, _ = real_checked(
            np.fft.ifft(np.fft.fft(y, len(output)) * np.fft.fft(q, len(output)))
        )
        padded_error = residual(fft_output, output)
        assert max(associativity, padded_error) < ALGEBRA_TOL

        # 周期に折り返した κ をゼロ延長した列との差。連続目標との差ではない。
        folded = kernel[:m].copy()
        folded[: len(kernel) - m] += kernel[m:]
        difference = kernel - np.pad(folded, (0, len(kernel) - m))
        actual_l1 = float(np.sum(abs(difference)))
        expected_l1 = 2 * float(np.sum(abs(kernel[m:])))
        actual_l2, expected_l2 = (
            float(np.linalg.norm(difference)),
            math.sqrt(2) * float(np.linalg.norm(kernel[m:])),
        )
        assert (
            max(residual(actual_l1, expected_l1), residual(actual_l2, expected_l2))
            < ALGEBRA_TOL
        )

        # 既知の解析オフセット D を除く。ピーク位置から D を推定し直さない。
        effective = np.fft.fft(kernel, DENSE_LENGTH) * np.exp(1j * omega * delay)
        finite_error = float(np.max(abs(effective - ideal_regularized)))
        bias = float(np.max(abs(ideal_regularized - band)))
        combined = float(np.max(abs(effective - band)))
        pass_gain = float(np.max(abs(20 * np.log10(abs(effective[passband])))))
        pass_phase = float(np.max(abs(np.angle(effective[passband]))))
        convergence = (
            None if previous is None else float(np.max(abs(effective - previous)))
        )
        previous = effective

        # FFT 格子や補間とは独立に、少数の非格子点を直接 DTFT で確認する。
        off_bin = []
        for hz in OFF_BIN_HZ:
            w = 2 * math.pi * hz / FS
            xx, qq, kk = direct_dtft(x, w), direct_dtft(q, w), direct_dtft(kernel, w)
            product_error = abs(kk - xx * qq) / max(1.0, abs(kk))
            assert product_error < ALGEBRA_TOL
            k_actual = complex(math.cos(w * delay), math.sin(w * delay)) * kk
            b = float(mask(np.array([hz]))[0])
            r = b * abs(xx) ** 2 / (abs(xx) ** 2 + lam)
            off_bin.append(
                {
                    "Hz": hz,
                    "direct_convolution_DTFT_identity_error": product_error,
                    "abs_K_minus_R": abs(k_actual - r),
                    "regularization_bias_R_minus_B": r - b,
                }
            )

        # 既知の遅延位置の値は −0.75 κ[D]。帯域制限後のピークで再正規化しない。
        delta_h = np.zeros(14)
        delta_h[-1] = -0.75
        delta_output = np.convolve(direct_convolution(x, delta_h), q)
        delta_expected = np.pad(-0.75 * kernel, (13, 0))
        delta_error = residual(delta_output, delta_expected)
        assert delta_error < ALGEBRA_TOL
        checks.append(
            {
                "inverse_length": m,
                "initial_placement_length_threshold": 2 * NX + 1,
                "meets_initial_placement_heuristic": m >= 2 * NX + 1,
                "case_role": "below initial placement heuristic"
                if m < 2 * NX + 1
                else "sampled convergence diagnostic",
                "processing_delay_samples": delay,
                "max_imaginary_IFFT_residual": imaginary,
                "linear_associativity_error": associativity,
                "linear_FFT_padding_error": padded_error,
                "tail_fold_L1_actual": actual_l1,
                "tail_fold_L1_expected": expected_l1,
                "tail_fold_L2_actual": actual_l2,
                "tail_fold_L2_expected": expected_l2,
                "common_dense_grid_length": DENSE_LENGTH,
                "sampled_max_abs_K_minus_R": finite_error,
                "sampled_max_abs_R_minus_B": bias,
                "sampled_max_abs_K_minus_B": combined,
                "sampled_passband_max_abs_gain_dB": pass_gain,
                "sampled_passband_max_abs_phase_rad": pass_phase,
                "sampled_previous_length_response_difference": convergence,
                "raw_kappa_at_processing_delay": float(kernel[delay]),
                "negative_gain_delay_13_reference_value": float(
                    delta_output[delay + 13]
                ),
                "negative_gain_delay_identity_error": delta_error,
                "off_bin_direct_DTFT": off_bin,
            }
        )
    return checks


def main() -> dict:
    x = excitation()
    h = np.zeros(max(TAPS) + 1)
    for n, v in TAPS.items():
        h[n] = v
    y = direct_convolution(x, h)
    energy = math.fsum(float(v) ** 2 for v in x)
    lam = ALPHA * energy
    direct_fft, _ = real_checked(
        np.fft.ifft(np.fft.fft(x, len(y)) * np.fft.fft(h, len(y)))
    )
    conv_error = residual(direct_fft, y)
    assert conv_error < ALGEBRA_TOL
    return {
        "scope": "formula checks only; settings illustrative; no product or hardware validation",
        "versions": {"python": platform.python_version(), "numpy": np.__version__},
        "arithmetic_tolerance": ALGEBRA_TOL,
        "machine_epsilon": EPS,
        "configuration": {
            "fs_Hz": FS,
            "Nx": NX,
            "A": AMPLITUDE,
            "fade_samples": FADE,
            "duration_s": NX / FS,
            "f0_Hz": F0,
            "f1_excluded_endpoint_Hz": F1,
            "B_edges_Hz": BAND_EDGES,
            "alpha_example_only": ALPHA,
            "excitation_energy": energy,
            "lambda": lam,
            "lambda_rule": "alpha * sum(x[n]**2)",
            "known_FIR_taps": TAPS,
            "Ny": len(y),
        },
        "DFT_convention": dft_check(),
        "complete_linear_convolution_error": conv_error,
        "periodic_identities_and_negative_controls": periodic_checks(x, y, lam),
        "finite_FIR_inverse_diagnostics": finite_checks(x, y, h, lam),
    }


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2, allow_nan=False))
