"""P1.3のDC処理案を小さな合成例で比較する。

標準ライブラリとNumPyのみ。製品実装・精度試験・既定値の採用ではない。
出力はJSONの標準出力だけで、スクリプト自身はファイルを書き換えない。
"""

from __future__ import annotations

import json
import math
import platform

import numpy as np


def full_convolution(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """全長を保持したFFTによる線形畳み込み。適用時の長さを別に確保する。"""
    length = len(left) + len(right) - 1
    fft_length = 2 ** math.ceil(math.log2(length))
    return np.fft.irfft(
        np.fft.rfft(left, fft_length) * np.fft.rfft(right, fft_length), fft_length
    )[:length]


def rectangular_record_response(length: int, inverse: np.ndarray) -> np.ndarray:
    """記録区間で1の系列とqの畳み込みを、FFTと独立な累積和の差で求める。"""
    indices = np.arange(length + len(inverse) - 1)
    prefix_sum = np.concatenate(([0.0], np.cumsum(inverse)))
    first = np.maximum(0, indices - length + 1)
    last = np.minimum(indices + 1, len(inverse))
    return prefix_sum[last] - prefix_sum[first]


def illustrative_excitation_and_inverse() -> tuple[np.ndarray, np.ndarray, dict]:
    """P1.2の定義に沿う小規模例。48 kHzの測定候補プロファイルとは別。"""
    sample_rate = 4096.0
    sweep_count, pre_count, post_count = 4096, 512, 1024
    low, pass_low, pass_high, high = 20.0, 25.0, 1600.0, 1800.0
    amplitude, fade_count, alpha = 0.1, 64, 1e-8
    record_count = pre_count + sweep_count + post_count
    inverse_count = 2 ** math.ceil(math.log2(2 * record_count + 1))
    delay = inverse_count // 2
    sweep_scale = sweep_count / sample_rate / math.log(high / low)
    phase = (
        2
        * np.pi
        * low
        * sweep_scale
        * np.expm1(np.arange(sweep_count) / sample_rate / sweep_scale)
    )
    sweep = amplitude * np.sin(phase)
    fade = np.sin(np.pi * np.arange(fade_count) / (2 * (fade_count - 1))) ** 2
    sweep[:fade_count] *= fade
    sweep[-fade_count:] *= fade[::-1]
    excitation = np.pad(sweep, (pre_count, post_count))
    spectrum = np.fft.rfft(excitation, inverse_count)
    frequency = np.fft.rfftfreq(inverse_count, 1 / sample_rate)
    band = np.zeros_like(frequency)
    band[(pass_low <= frequency) & (frequency <= pass_high)] = 1
    rising = (low < frequency) & (frequency < pass_low)
    falling = (pass_high < frequency) & (frequency < high)
    band[rising] = (
        np.sin(np.pi * (frequency[rising] - low) / (2 * (pass_low - low))) ** 2
    )
    band[falling] = (
        np.cos(np.pi * (frequency[falling] - pass_high) / (2 * (high - pass_high))) ** 2
    )
    regularizer = alpha * float(np.dot(excitation, excitation))
    inverse = np.roll(
        np.fft.irfft(
            band * spectrum.conj() / (abs(spectrum) ** 2 + regularizer), inverse_count
        ),
        delay,
    )
    config = {
        "fs_Hz": sample_rate,
        "Ns": sweep_count,
        "Npre": pre_count,
        "Npost": post_count,
        "M": inverse_count,
        "D": delay,
        "band_edges_Hz": [low, pass_low, pass_high, high],
        "A": amplitude,
        "fade_samples": fade_count,
        "alpha_example_only": alpha,
    }
    return excitation, inverse, config


def main() -> dict:
    excitation, inverse, config = illustrative_excitation_and_inverse()
    record_count, pre_count, delay = len(excitation), config["Npre"], config["D"]
    clean_record = np.zeros(record_count)
    # 最大遅延512に対し後続無音1024標本があるので、有音応答の尾部は欠けない。
    taps = ((64, 0.8), (128, -0.2), (512, 0.03))
    for lag, gain in taps:
        clean_record[lag:] += gain * excitation[: record_count - lag]
    clean_response = full_convolution(clean_record, inverse)
    rectangular_response = rectangular_record_response(record_count, inverse)
    roi = slice(delay, delay + 1024)
    offset = 0.01
    with_offset = clean_record + offset
    cases = {}
    # 無雑音の先頭無音区間だけは、既知の定数を正しく推定できる設定。
    configurations = (
        ("constant_offset_uncorrected", with_offset, offset, 0.0),
        (
            "constant_offset_pre_mean",
            with_offset,
            offset,
            float(np.mean(with_offset[:pre_count])),
        ),
        (
            "constant_offset_record_mean",
            with_offset,
            offset,
            float(np.mean(with_offset)),
        ),
        ("clean_record_mean", clean_record, 0.0, float(np.mean(clean_record))),
    )
    for name, observed, true_offset, subtracted_mean in configurations:
        difference = (
            full_convolution(observed - subtracted_mean, inverse) - clean_response
        )
        # (y + c w - μ w)*q - y*q = (c - μ)(w*q)。期待値は累積和で算出。
        expected = (true_offset - subtracted_mean) * rectangular_response
        identity_error = float(np.max(abs(difference - expected)))
        if identity_error >= 1e-12:
            raise AssertionError("The finite-record offset identity failed.")
        cases[name] = {
            "subtracted_value": subtracted_mean,
            "max_abs_error_all_lags": float(np.max(abs(difference))),
            "max_abs_error_lag_0_to_1023": float(np.max(abs(difference[roi]))),
            "roi_error_over_clean_peak": float(
                np.max(abs(difference[roi])) / np.max(abs(clean_response[roi]))
            ),
            "finite_offset_identity_error": identity_error,
        }
    # 未刺激区間にも低周波外乱がある反例。平均値を純粋なDCと同一視できない。
    interference = 0.002 * np.sin(
        2 * np.pi * 2.0 * np.arange(record_count) / config["fs_Hz"] + 0.3
    )
    disturbed = with_offset + interference
    pre_mean = float(np.mean(disturbed[:pre_count]))
    corrected = full_convolution(disturbed - pre_mean, inverse)
    expected_difference = (
        full_convolution(interference, inverse)
        + (offset - pre_mean) * rectangular_response
    )
    model_error = float(np.max(abs(corrected - clean_response - expected_difference)))
    if model_error >= 1e-12:
        raise AssertionError("The pre-mean bias identity failed.")
    return {
        "scope": "illustrative DC identities; no production defaults or measurement validation",
        "versions": {"python": platform.python_version(), "numpy": np.__version__},
        "arithmetic_tolerance_example_only": 1e-12,
        "config": config,
        "known_FIR_taps": {str(lag): gain for lag, gain in taps},
        "known_constant_offset": offset,
        "clean_record_mean": float(np.mean(clean_record)),
        "inverse_DC_sum": float(np.sum(inverse)),
        "clean_peak": float(np.max(abs(clean_response))),
        "cases": cases,
        "pre_mean_with_two_hz_interference": {
            "interference_amplitude": 0.002,
            "interference_frequency_Hz": 2.0,
            "interference_phase_rad": 0.3,
            "estimated_offset": pre_mean,
            "offset_estimation_bias": pre_mean - offset,
            "finite_record_identity_error": model_error,
        },
    }


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
