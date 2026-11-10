"""P2.5製品推定器の小さい理想例と、既定条件の全長IRを確認する。

有限sincやFFTシフトで真値を作らず、P1.4の連続帯域積分から理想核を作る。
後半は実float32励振→逆設計→合成録音→全長IR→主ピーク推定の製品経路。
実行には数GiBの作業メモリを使う。初期条件・判定値は結果を見る前に固定する。
"""

from __future__ import annotations

import json
import math
import platform
import time
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path

import numpy as np
import scipy
from scipy.integrate import quad

from pyrir.config import DelayConfig, MeasurementConfig
from pyrir.delay import PeakDelayEstimate, estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse, design_inverse, estimate_impulse_response

_BAND = (20.0, 25.0, 18_000.0, 20_000.0)
_RATE = 48_000.0
_HALF_LENGTH = 32_768
_DELAY_LIMIT = 1e-3
_REFINEMENT_LIMIT = 1e-5


def _integral(low: float, high: float, points: np.ndarray) -> np.ndarray:
    width = high - low
    return width * np.sinc(width * points) * np.exp(1j * math.pi * (low + high) * points)


def _cosine_integral(low: float, high: float, points: np.ndarray) -> np.ndarray:
    width = high - low
    phase = np.exp(-1j * math.pi * low / width)
    return (
        phase * _integral(low, high, points + 1 / (2 * width))
        + phase.conjugate() * _integral(low, high, points - 1 / (2 * width))
    ) / 2


def _kernel(points: np.ndarray) -> np.ndarray:
    """k(t)=2∫B(fsν)cos(2πνt)dν。真の絶対主ピークはt=0。"""
    low, start, stop, high = np.asarray(_BAND) / _RATE
    return (
        2
        * (
            (_integral(low, start, points) - _cosine_integral(low, start, points)) / 2
            + _integral(start, stop, points)
            + (_integral(stop, high, points) + _cosine_integral(stop, high, points)) / 2
        ).real
    )


def _quadrature(point: float) -> float:
    low, start, stop, high = np.asarray(_BAND) / _RATE
    pieces = (
        (low, start, lambda f: math.sin(math.pi * (f - low) / (2 * (start - low))) ** 2),
        (start, stop, lambda f: 1.0),
        (stop, high, lambda f: math.cos(math.pi * (f - stop) / (2 * (high - stop))) ** 2),
    )
    return 2 * math.fsum(
        quad(fn, a, b, weight="cos", wvar=2 * math.pi * point, epsabs=1e-13, epsrel=1e-13)[0]
        for a, b, fn in pieces
    )


def _tail_bound() -> dict:
    """P1.4の純粋な理想核だけに有効な、打切りによる位置上界。"""
    low, start, stop, high = np.asarray(_BAND) / _RATE
    constant = ((start - low) ** -2 + (high - stop) ** -2) / (2 * math.pi)
    distance = _HALF_LENGTH - 0.5
    epsilon0 = 4 * constant / (3 * math.pi * distance**3)
    epsilon1 = 4 * constant / (3 * distance**3) + 2 * constant / (math.pi * distance**4)
    epsilon2 = (
        4 * math.pi * constant / (3 * distance**3)
        + 4 * constant / distance**4
        + 32 * constant / (5 * math.pi * distance**5)
    )
    value_lower = 2 * (stop - start) * math.cos(math.pi * high)
    curvature_lower = math.cos(math.pi * high) * (8 * math.pi**2 / 3) * (stop**3 - start**3)
    return {
        "position_bound_samples": epsilon1 / curvature_lower,
        "value_remains_positive": bool(epsilon0 < value_lower),
        "strict_concavity_preserved": bool(epsilon2 < curvature_lower),
        "derivative_bracket_preserved": bool(epsilon1 < curvature_lower / 2),
    }


def _record(result: PeakDelayEstimate) -> dict:
    return {
        "status": result.status,
        "reason": result.reason,
        "lag_samples": result.lag_samples,
        "delay_s": result.delay_s,
        "integer_lag_samples": result.integer_lag_samples,
        "fractional_offset_samples": result.fractional_offset_samples,
        "grid_difference_samples": result.grid_difference_samples,
        "peak_value": result.peak_value,
        "estimated_workspace_bytes": result.estimated_workspace_bytes,
        "method_version": result.method_version,
    }


def _artificial(source: ImpulseResponse, values: np.ndarray, offset: int) -> ImpulseResponse:
    """推定器試験用の人工列。製品の逆処理結果という主張とは区別する。"""
    samples = np.array(values, dtype=np.float64, copy=True)
    samples.flags.writeable = False
    design = replace(source.design, offset_samples=offset, measurement_config=MeasurementConfig())
    return replace(source, samples=samples, design=design)


def main() -> None:
    start_time = time.perf_counter()
    compact = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        passband_start_hz=64,
        passband_stop_hz=400,
        stop_frequency_hz=450,
        sweep_duration_s=256 / 1024,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
    )
    output = generate_excitation(compact)
    design = design_inverse(output, compact, recording_samples=output.size)
    container = estimate_impulse_response(output, design)
    checks = {}
    points = (0.0, 0.5, 13.25, 100.75, 4999.5)
    integral_error = max(
        abs(_kernel(np.array([point]))[0] - _quadrature(point)) for point in points
    )
    checks["closed_form_vs_quadrature"] = bool(integral_error <= 1e-11)
    tail = _tail_bound()
    checks["ideal_finite_tail_bound"] = bool(
        tail["position_bound_samples"] <= _REFINEMENT_LIMIT
        and tail["value_remains_positive"]
        and tail["strict_concavity_preserved"]
        and tail["derivative_bracket_preserved"]
    )
    search = DelayConfig(search_start_s=-100 / _RATE, search_stop_s=100 / _RATE)
    ideal_rows = []
    for true_delay, gain in (
        (-13.25, 1),
        (0.0, 1),
        (13.0, 1),
        (13.25, 0.125),
        (13.5, -0.75),
        (13.75, 2),
    ):
        center = round(true_delay)
        lags = np.arange(center - _HALF_LENGTH, center + _HALF_LENGTH + 1, dtype=np.float64)
        source = _artificial(container, gain * _kernel(lags - true_delay), _HALF_LENGTH - center)
        result = estimate_peak_delay(source, search)
        error = None if result.lag_samples is None else abs(result.lag_samples - true_delay)
        ideal_rows.append(
            {
                "true_delay_samples": true_delay,
                "gain": gain,
                "error_samples": error,
                **_record(result),
            }
        )
        checks[f"ideal_{true_delay}_{gain}"] = bool(
            result.status == "success"
            and error <= _DELAY_LIMIT
            and result.grid_difference_samples <= _REFINEMENT_LIMIT
        )
    lags = np.arange(-_HALF_LENGTH, _HALF_LENGTH + 1, dtype=np.float64)
    clean = _kernel(lags - 13.25)
    noise_rows = []
    for noise_db in (-80, -40, -20, 0):
        for seed in (0, 1, 2):
            sigma = float(np.max(np.abs(clean))) * 10 ** (noise_db / 20)
            values = clean + np.random.default_rng(seed).normal(0, sigma, clean.size)
            result = estimate_peak_delay(_artificial(container, values, _HALF_LENGTH), search)
            noise_rows.append(
                {
                    "noise_std_db_relative_to_clean_ir_peak": noise_db,
                    "seed": seed,
                    "error_samples": None
                    if result.lag_samples is None
                    else result.lag_samples - 13.25,
                    **_record(result),
                }
            )
    reflection = estimate_peak_delay(
        _artificial(container, _kernel(lags - 13) + 1.4 * _kernel(lags - 61), _HALF_LENGTH), search
    )
    checks["strong_reflection_main_peak_is_not_first_arrival"] = bool(
        reflection.status == "success" and reflection.lag_samples > 40
    )
    failures = []
    for name, taps, expected in (
        ("zero", {}, "zero_search_signal"),
        ("flat", {i: 1.0 for i in range(-2, 3)}, "flat_peak"),
        ("equal", {-5: 1.0, 5: 1.0}, "separated_equal_peaks"),
        ("boundary", {-32: 1.0}, "search_boundary"),
    ):
        values = np.zeros(129, dtype=np.float64)
        for lag, gain in taps.items():
            values[lag + 64] = gain
        result = estimate_peak_delay(
            _artificial(container, values, 64),
            DelayConfig(search_start_s=-32 / _RATE, search_stop_s=32 / _RATE),
        )
        failures.append({"case": name, **_record(result)})
        checks[f"failure_{name}"] = result.status == expected and result.delay_s is None
    if not all(checks.values()):
        raise RuntimeError(f"small diagnostic failed before default profile: {checks}")

    # 小さい確認を通った後で、一回だけ既定プロファイルを実行する。
    measurement = MeasurementConfig()
    output = generate_excitation(measurement)
    recording = np.pad(0.5 * output.astype(np.float64), (13, 0))
    tick = time.perf_counter()
    design = design_inverse(output, measurement, recording_samples=recording.size)
    design_seconds = time.perf_counter() - tick
    tick = time.perf_counter()
    source = estimate_impulse_response(recording, design)
    inverse_seconds = time.perf_counter() - tick
    tick = time.perf_counter()
    result = estimate_peak_delay(source)
    delay_seconds = time.perf_counter() - tick
    error = None if result.lag_samples is None else abs(result.lag_samples - 13)
    checks["default_profile_known_integer_delay"] = bool(
        result.status == "success"
        and error <= _DELAY_LIMIT
        and result.grid_difference_samples <= _REFINEMENT_LIMIT
    )
    maximum_rss_gib = None
    if platform.system() == "Linux":
        import resource

        maximum_rss_gib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20
    results = {
        "scope": "Product delay estimator diagnostics; artificial ideal kernels and one default synthetic pipeline; no hardware validation",
        "metadata": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "pyrir": version("pyrir"),
        },
        "limits": {
            "noiseless_error_samples": _DELAY_LIMIT,
            "refinement_difference_samples": _REFINEMENT_LIMIT,
            "integral_error": 1e-11,
        },
        "ideal_fixture": {
            "band_hz": _BAND,
            "sample_rate_hz": _RATE,
            "half_length": _HALF_LENGTH,
            "tail_bound": tail,
            "closed_form_quadrature_max_difference": integral_error,
        },
        "ideal_delays": ideal_rows,
        "noise_examples": noise_rows,
        "strong_reflection": {
            "first_true_fir_tap_lag_samples": 13,
            "stronger_true_fir_tap_lag_samples": 61,
            **_record(reflection),
        },
        "failure_examples": failures,
        "default_profile": {
            "measurement_config": asdict(measurement),
            "inverse_config": asdict(design.inverse_config),
            "source": "0.5 times actual float32 excitation, delayed by13 samples, with complete recording tail",
            "excitation_samples": output.size,
            "recording_samples": recording.size,
            "full_ir_samples": source.samples.size,
            "inverse_length": design.fft_length,
            "known_offset_samples": source.offset_samples,
            "known_integer_delay_samples": 13,
            "error_samples": error,
            "inverse_design_seconds": design_seconds,
            "ir_convolution_seconds": inverse_seconds,
            "peak_estimation_seconds": delay_seconds,
            **_record(result),
        },
        "checks": checks,
        "process_maximum_rss_gib_linux": maximum_rss_gib,
        "total_elapsed_seconds": time.perf_counter() - start_time,
    }
    destination = Path(__file__).with_name("p2-5-delay-results.json")
    destination.write_text(
        json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )
    if not all(checks.values()):
        raise RuntimeError(f"default profile check failed; inspect {destination}")
    print(f"{len(checks)} diagnostic checks passed; wrote {destination.name}")


if __name__ == "__main__":
    main()
