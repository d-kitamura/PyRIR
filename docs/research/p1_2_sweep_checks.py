"""P1.2 の独立導出を小さな数値例で確認し、結果を JSON で標準出力へ出す。

測定アプリの実装・試験ではなく、実機用の既定値や許容誤差も定めない。
標準ライブラリのみを使う。原資料の式・コードの移植ではない。
スクリプト自身はファイルを書き換えず、結果の保存は呼び出し側で行う。
"""

from __future__ import annotations

import cmath
import json
import math


def require(condition: bool, explanation: str) -> None:
    """Python の最適化オプションでも確認を省略しない。"""
    if not condition:
        raise AssertionError(explanation)


def fade_weight(
    sample_index: int,
    sample_count: int,
    fade_in_samples: int,
    fade_out_samples: int,
) -> float:
    """両端を含むフェード長の規約を確認するための小さな参照式。"""
    fade_lengths = (fade_in_samples, fade_out_samples)
    if any(length < 0 or length == 1 for length in fade_lengths):
        raise ValueError("Fade lengths must be zero or at least two samples.")
    if sum(fade_lengths) > sample_count:
        raise ValueError("The fade intervals must not overlap.")

    # 長さ0では分母を計算しない。長さ1は上で明示的に拒否する。
    leading_weight = 1.0
    if fade_in_samples >= 2 and sample_index < fade_in_samples:
        leading_weight = (
            math.sin(math.pi * sample_index / (2 * (fade_in_samples - 1))) ** 2
        )
    trailing_weight = 1.0
    if fade_out_samples >= 2 and sample_index >= sample_count - fade_out_samples:
        trailing_weight = (
            math.sin(
                math.pi
                * (sample_count - 1 - sample_index)
                / (2 * (fade_out_samples - 1))
            )
            ** 2
        )
    return leading_weight * trailing_weight


def check_phase_and_fades() -> dict[str, object]:
    """連続位相の標本と区間積分、フェード境界、振幅の上限を照合する。"""
    sample_rate_hz = 48_000.0
    sample_count = 4_800
    start_frequency_hz, end_frequency_hz = 100.0, 10_000.0
    duration_s = sample_count / sample_rate_hz
    log_ratio = math.log(end_frequency_hz / start_frequency_hz)
    sweep_time_constant_s = duration_s / log_ratio

    def phase_rad(sample_index: int) -> float:
        return (
            2
            * math.pi
            * start_frequency_hz
            * sweep_time_constant_s
            * math.expm1(sample_index / (sample_rate_hz * sweep_time_constant_s))
        )

    def interval_phase_rad(sample_index: int) -> float:
        # 一区間の周波数積分を独立に表す。2π f[n]/fs の近似ではない。
        return (
            2
            * math.pi
            * start_frequency_hz
            * sweep_time_constant_s
            * math.expm1(1 / (sample_rate_hz * sweep_time_constant_s))
            * math.exp(log_ratio * sample_index / sample_count)
        )

    checked_indices = (0, 1, 100, sample_count - 1)
    increment_relative_error = max(
        abs((phase_rad(index + 1) - phase_rad(index)) / interval_phase_rad(index) - 1)
        for index in checked_indices
    )
    boundary_frequency_hz = start_frequency_hz * math.exp(
        duration_s / sweep_time_constant_s
    )
    last_sample_frequency_hz = start_frequency_hz * math.exp(
        (sample_count - 1) / (sample_rate_hz * sweep_time_constant_s)
    )
    require(
        math.isclose(boundary_frequency_hz, end_frequency_hz, rel_tol=1e-14),
        "The continuous phase boundary must reach the requested end frequency.",
    )
    require(
        last_sample_frequency_hz < end_frequency_hz,
        "The end-exclusive grid must stop before the frequency boundary.",
    )
    # これはこの計算例の丸め誤差を確認する値で、製品精度の合否基準ではない。
    require(increment_relative_error < 1e-11, "Integrated phase increments disagree.")

    fade_cases = 0
    for length in range(4, 32):
        for fade_in in (0, *range(2, length + 1)):
            for fade_out in (0, *range(2, length - fade_in + 1)):
                weights = [
                    fade_weight(index, length, fade_in, fade_out)
                    for index in range(length)
                ]
                require(min(weights) >= 0 and max(weights) <= 1, "Fade exceeds [0, 1].")
                if fade_in:
                    require(weights[0] == 0, "The leading fade must start at zero.")
                if fade_out:
                    require(weights[-1] == 0, "The trailing fade must end at zero.")
                fade_cases += 1

    rejected_one_sample_cases = 0
    for fade_in, fade_out in ((1, 0), (0, 1), (1, 1), (1, 2), (2, 1)):
        try:
            fade_weight(0, 8, fade_in, fade_out)
        except ValueError:
            rejected_one_sample_cases += 1
        else:
            raise AssertionError("A one-sample fade must be rejected.")

    # A は実現されたピーク値ではなく上限。ピーク・RMS正規化を加えない。
    peak_bound = 0.125
    waveform = [
        peak_bound
        * fade_weight(index, sample_count, 100, 100)
        * math.sin(phase_rad(index))
        for index in range(sample_count)
    ]
    measured_peak = max(map(abs, waveform))
    require(measured_peak <= peak_bound, "The waveform exceeds its amplitude bound.")
    require(math.fsum(value * value for value in waveform) > 0, "Excitation is zero.")
    return {
        "sample_rate_hz": sample_rate_hz,
        "sample_count": sample_count,
        "duration_s": duration_s,
        "start_frequency_hz": start_frequency_hz,
        "end_frequency_hz": end_frequency_hz,
        "last_sample_instantaneous_hz": last_sample_frequency_hz,
        "boundary_instantaneous_hz": boundary_frequency_hz,
        "phase_increment_relative_error": increment_relative_error,
        "valid_fade_cases": fade_cases,
        "rejected_one_sample_fade_cases": rejected_one_sample_cases,
        "realized_peak": measured_peak,
        "requested_peak_bound": peak_bound,
    }


def check_muller_corrections() -> dict[str, object]:
    """R02 式(5)/(9)を、周波数単位への不変性と両端の条件で照合する。"""
    start_frequency_hz, end_frequency_hz = 100.0, 10_000.0
    sample_count = 4_800
    ratio_multiplier_hz = math.exp(
        math.log(end_frequency_hz / start_frequency_hz) / sample_count
    )
    ratio_multiplier_khz = math.exp(
        math.log((end_frequency_hz / 1_000) / (start_frequency_hz / 1_000))
        / sample_count
    )
    printed_difference_hz = math.exp(
        math.log(end_frequency_hz - start_frequency_hz) / sample_count
    )
    printed_difference_khz = math.exp(
        math.log(end_frequency_hz / 1_000 - start_frequency_hz / 1_000) / sample_count
    )
    require(ratio_multiplier_hz == ratio_multiplier_khz, "The ratio depends on units.")
    require(
        printed_difference_hz != printed_difference_khz,
        "The counterexample must expose the printed difference's unit dependence.",
    )

    start_delay, end_delay = 7.0, 119.0

    def group_delay(frequency_hz: float) -> float:
        return start_delay + (end_delay - start_delay) * math.log(
            frequency_hz / start_frequency_hz
        ) / math.log(end_frequency_hz / start_frequency_hz)

    for frequency, expected in (
        (start_frequency_hz, start_delay),
        (end_frequency_hz, end_delay),
    ):
        require(
            math.isclose(group_delay(frequency), expected, rel_tol=0, abs_tol=1e-12),
            "The logarithmic interpolation misses its endpoint.",
        )
    return {
        "ratio_multiplier_hz_and_khz": ratio_multiplier_hz,
        "printed_difference_multiplier_hz": printed_difference_hz,
        "printed_difference_multiplier_khz": printed_difference_khz,
        "group_delay_boundaries": [
            group_delay(start_frequency_hz),
            group_delay(end_frequency_hz),
        ],
    }


def check_periodic_folding() -> dict[str, object]:
    """IR支持長より短い周期の折り返しを、短い配列の手計算と比較する。"""
    impulse_response = [1.0, 0.5, 0.25, 0.125, 0.0625]
    period_samples = 4
    folded = [
        sum(
            impulse_response[index]
            for index in range(lag, len(impulse_response), period_samples)
        )
        for lag in range(period_samples)
    ]
    require(folded == [1.0625, 0.5, 0.25, 0.125], "The tail did not fold as expected.")
    return {
        "ir_length": len(impulse_response),
        "period_samples": 4,
        "folded_ir": folded,
    }


def check_kaneda_branches() -> dict[str, object]:
    """R17 の DC 分岐と修正位相の解析的群遅延のみを確認する。"""
    transform_length = 64
    effective_sweep_samples = 16.0
    nyquist_bin = transform_length // 2
    phase_scale = (
        math.pi * effective_sweep_samples / (nyquist_bin * math.log(nyquist_bin))
    )
    reciprocal_errors = []
    for bin_index in (0, 1, 2, 8, nyquist_bin):
        # slide109 の DC 定義に対応する slide111 の逆特性は独立の分岐。
        if bin_index == 0:
            excitation_spectrum = 1.0 + 0j
            inverse_spectrum = 1.0 + 0j
        else:
            phase_rad = phase_scale * bin_index * math.log(bin_index)
            excitation_spectrum = cmath.exp(-1j * phase_rad) / math.sqrt(bin_index)
            inverse_spectrum = math.sqrt(bin_index) * cmath.exp(1j * phase_rad)
        reciprocal_errors.append(abs(excitation_spectrum * inverse_spectrum - 1))
    require(
        max(reciprocal_errors) < 1e-14, "The DC/positive-bin inverse is inconsistent."
    )

    first_bin, last_bin = 2.0, 24.0
    exponential_rate = math.log(last_bin / first_bin) / effective_sweep_samples
    log_first_bin = math.log(first_bin)
    delay_errors = []
    phase_factor_modulus_errors = []
    for expected_delay in (0.0, 4.0, 8.0, 16.0):
        # 周波数の指数掃引から独立に点を選ぶ。微分は有限差分ではなく積の微分則。
        frequency_bin = first_bin * math.exp(exponential_rate * expected_delay)
        phase_rad = (
            -2
            * math.pi
            / (transform_length * exponential_rate)
            * frequency_bin
            * (math.log(frequency_bin) - 1 - log_first_bin)
        )
        phase_derivative = (
            -2
            * math.pi
            / (transform_length * exponential_rate)
            * ((math.log(frequency_bin) - 1 - log_first_bin) + 1)
        )
        group_delay_samples = -transform_length / (2 * math.pi) * phase_derivative
        delay_errors.append(abs(group_delay_samples - expected_delay))
        phase_factor_modulus_errors.append(abs(abs(cmath.exp(1j * phase_rad)) - 1))
    require(max(delay_errors) < 1e-12, "The corrected phase misses the group delay.")
    require(
        max(phase_factor_modulus_errors) < 1e-14, "The phase factor changes magnitude."
    )
    # C1π は定数位相なので群遅延に寄与しない。Nyquist条件や波形合成は別の検証。
    return {
        "dc_inverse_value": 1.0,
        "maximum_reciprocal_identity_error": max(reciprocal_errors),
        "checked_group_delay_samples": [0.0, 4.0, 8.0, 16.0],
        "maximum_group_delay_error_samples": max(delay_errors),
        "maximum_complex_phase_modulus_error": max(phase_factor_modulus_errors),
        "full_dft_synthesis_validated": False,
    }


def main() -> None:
    results = {
        "scope": "P1.2 derivation sanity checks; not product tests or measurement defaults",
        "phase_and_fades": check_phase_and_fades(),
        "muller_equations": check_muller_corrections(),
        "periodic_folding": check_periodic_folding(),
        "kaneda_dc_and_group_delay": check_kaneda_branches(),
    }
    print(json.dumps(results, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
