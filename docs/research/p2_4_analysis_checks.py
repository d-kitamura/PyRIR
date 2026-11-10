"""小さな既知系で、P2.4の窓・周波数表示と雑音／尾部の影響を記録する。

製品APIの励振→有限逆FIR→全長IR→窓→周波数応答を使う。無雑音との差、
窓そのものの差、録音欠落を別々に計算し、窓によるSNR改善を一般化しない。
末尾の独立例だけは既知タップをIR容器へ注入し、測定経路とは区別する。
大きな既定プロファイルや実機試験は実行しない。再現コマンドは同名notes参照。
"""

from __future__ import annotations

import json
import math
import platform
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path

import matplotlib
import numpy as np
import scipy

from pyrir.analysis import FrequencyResponse, frequency_response
from pyrir.config import IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.plotting import plot_frequency_response
from pyrir.windowing import IRView, prepare_impulse_response

_OUTPUT_DIRECTORY = Path(__file__).resolve().parent
_SEED = 20261110
_NOISE_STD_FS = 1e-3
_FFT_LENGTH = 8192
_ARITHMETIC_TOLERANCE = 1e-10
_BOUND_SLACK = 5e-13


def _rms(values: np.ndarray) -> float:
    """この小さな診断の有限配列のRMS。比や自動的なSNR判定ではない。"""
    return float(np.sqrt(np.mean(np.abs(values) ** 2)))


def _dtft(view: IRView, frequency_hz: float) -> complex:
    """FFTとは別にmath.fsumの有限指数和で、元のラグと尺度を確認する。"""
    omega = math.tau * frequency_hz / view.sample_rate_hz
    return complex(
        math.fsum(
            float(value) * math.cos(omega * (view.first_lag_samples + index))
            for index, value in enumerate(view.samples)
        ),
        math.fsum(
            -float(value) * math.sin(omega * (view.first_lag_samples + index))
            for index, value in enumerate(view.samples)
        ),
    )


def _check(observed: float, limit: float) -> dict:
    return {"observed": observed, "limit": limit, "passed": bool(observed <= limit)}


def _save_figure(
    clean_views: dict[str, IRView],
    clean_response: FrequencyResponse,
    noisy_responses: dict[str, FrequencyResponse],
) -> str:
    """公開の周波数図APIを出発点に、比較線と時間波形を加えた一枚を保存する。"""
    figure = plot_frequency_response(noisy_responses["full"])
    magnitude_axes, phase_axes = figure.axes
    grid = figure.add_gridspec(3, 1, height_ratios=(1.1, 1, 1))
    magnitude_axes.set_subplotspec(grid[1])
    phase_axes.set_subplotspec(grid[2])
    time_axes = figure.add_subplot(grid[0])
    figure.set_size_inches(10, 9)

    full = clean_views["full"]
    tapered = clean_views["tukey"]
    time_axes.plot(full.times_s, full.samples, color="0.35", label="Full clean finite-band IR")
    time_axes.plot(tapered.times_s, tapered.samples, color="C2", label="Crop + Tukey, clean")
    time_axes.axvline(tapered.stop_lag_samples / full.sample_rate_hz, color="C3", ls="--")
    time_axes.annotate(
        "Late reflection at 137 samples",
        xy=(137 / full.sample_rate_hz, full.samples[137 + full.source.offset_samples]),
        xytext=(0.07, 0.3),
        arrowprops={"arrowstyle": "->", "color": "0.3"},
    )
    time_axes.set_xlim(-0.04, 0.18)
    time_axes.set_xlabel("Time relative to analysis origin [s]")
    time_axes.set_ylabel("Relative IR coefficient")
    time_axes.set_title("Known FIR: direct path, early reflection, late reflection")
    time_axes.grid(True, alpha=0.3)
    time_axes.legend(loc="upper right", fontsize=8)

    for axes in (magnitude_axes, phase_axes):
        axes.lines[0].set_label("Full noisy")
        axes.lines[0].set_alpha(0.65)
        axes.lines[0].set_linewidth(0.9)
    for label, response, color, style in (
        ("Full clean reference", clean_response, "black", "--"),
        ("Crop noisy", noisy_responses["crop"], "C1", "-"),
        ("Crop + Tukey noisy", noisy_responses["tukey"], "C2", "-"),
    ):
        band = response.passband_mask
        magnitude_axes.semilogx(
            response.frequencies_hz[band],
            response.magnitude_db[band],
            label=label,
            color=color,
            ls=style,
            lw=1,
        )
        phase_axes.semilogx(
            response.frequencies_hz[band],
            response.phase_rad[band],
            label=label,
            color=color,
            ls=style,
            lw=1,
        )
    magnitude_axes.set_title("Same noise realization; bias and noise are evaluated separately")
    magnitude_axes.legend(loc="lower left", fontsize=8)
    figure.suptitle("PyRIR P2.4: finite-record and window tradeoffs", fontsize=14)
    name = "p2-4-analysis-example.png"
    figure.savefig(_OUTPUT_DIRECTORY / name, dpi=140)
    return name


def main() -> None:
    measurement = MeasurementConfig(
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
    excitation = generate_excitation(measurement)
    taps = {0: 0.8, 13: -0.2, 137: 0.03}
    system = np.zeros(138, dtype=np.float64)
    for lag, value in taps.items():
        system[lag] = value
    # 合成録音は独立な直接畳み込み。全長を保持した393標本で、尾部を欠かさない。
    recording = np.convolve(excitation.astype(np.float64), system)
    design = design_inverse(excitation, measurement, recording_samples=recording.size)
    random = np.random.default_rng(_SEED)
    noise = random.normal(0, _NOISE_STD_FS, size=recording.size)
    clean = estimate_impulse_response(recording, design)
    noisy = estimate_impulse_response(recording + noise, design)

    windows = {
        "full": IRWindowConfig(),
        "crop": IRWindowConfig(start_lag_samples=-32, stop_lag_samples=80),
        "tukey": IRWindowConfig(start_lag_samples=-32, stop_lag_samples=80, taper_alpha=0.5),
    }
    clean_views = {
        name: prepare_impulse_response(clean, config) for name, config in windows.items()
    }
    noisy_views = {
        name: prepare_impulse_response(noisy, config) for name, config in windows.items()
    }
    spectrum = SpectrumConfig(fft_length=_FFT_LENGTH)
    clean_responses = {
        name: frequency_response(view, spectrum) for name, view in clean_views.items()
    }
    noisy_responses = {
        name: frequency_response(view, spectrum) for name, view in noisy_views.items()
    }
    reference = clean_responses["full"]
    band = reference.passband_mask

    # 雑音の線形伝播は、別の直接畳み込みv*qと照合する。
    expected_noise = np.convolve(noise, design.coefficients)
    observed_noise = noisy.samples - clean.samples
    noise_scale = max(1.0, float(np.linalg.norm(noise) * np.linalg.norm(design.coefficients)))
    checks = {
        "noise_linear_convolution_normalized_max_error": _check(
            float(np.max(np.abs(observed_noise - expected_noise))) / noise_scale,
            _ARITHMETIC_TOLERANCE,
        ),
    }
    rows = {}
    for name, view in clean_views.items():
        clean_spectrum = clean_responses[name]
        noisy_spectrum = noisy_responses[name]
        bias = clean_spectrum.values - reference.values
        propagated_noise = noisy_spectrum.values - clean_spectrum.values
        total_error = noisy_spectrum.values - reference.values
        sampled_change = float(np.max(np.abs(bias)))
        checks[f"{name}_sampled_change_bound"] = _check(
            sampled_change, view.modification_l1_norm + _BOUND_SLACK
        )
        direct_errors = [
            abs(clean_spectrum.values[index] - _dtft(view, clean_spectrum.frequencies_hz[index]))
            for index in (0, 1, 113, 512, 987, 2048, 3200, 4096)
        ]
        checks[f"{name}_direct_dtft_normalized_max_error"] = _check(
            max(direct_errors) / max(1.0, float(np.sum(np.abs(view.samples)))),
            _ARITHMETIC_TOLERANCE,
        )
        rows[name] = {
            "window_config": asdict(windows[name]),
            "retained_samples": view.samples.size,
            "first_lag_samples": view.first_lag_samples,
            "stop_lag_samples": view.stop_lag_samples,
            "clean_processing_modification_l1": view.modification_l1_norm,
            "clean_processing_modification_l2": view.modification_l2_norm,
            "clean_processing_change_max_on_fft_grid": sampled_change,
            "clean_processing_bias_passband_rms": _rms(bias[band]),
            "propagated_noise_ir_l2": float(
                np.linalg.norm(noisy_views[name].samples - view.samples)
            ),
            "propagated_noise_passband_rms": _rms(propagated_noise[band]),
            "total_error_to_full_clean_passband_rms": _rms(total_error[band]),
        }

    # 録音尾部64標本の欠落と、IRの切出しを区別する。短い録音からのIRは
    # 比較のためだけ末尾0埋めする。これで欠落した信号が復元する訳ではない。
    omitted = 64
    truncated = estimate_impulse_response(recording[:-omitted], design)
    truncated_response = frequency_response(prepare_impulse_response(truncated), spectrum)
    missing_recording = np.zeros_like(recording)
    missing_recording[-omitted:] = recording[-omitted:]
    expected_missing = np.convolve(missing_recording, design.coefficients)
    observed_missing = clean.samples - np.pad(truncated.samples, (0, omitted))
    checks["missing_recording_convolution_normalized_max_error"] = _check(
        float(np.max(np.abs(observed_missing - expected_missing)))
        / max(1.0, float(np.linalg.norm(missing_recording) * np.linalg.norm(design.coefficients))),
        _ARITHMETIC_TOLERANCE,
    )
    missing_bias = reference.values - truncated_response.values
    missing = {
        "omitted_recording_samples": omitted,
        "omitted_recording_duration_s": omitted / measurement.sample_rate_hz,
        "missing_recording_l2": float(np.linalg.norm(missing_recording)),
        "ir_change_l1_bound": float(np.sum(np.abs(observed_missing))),
        "response_change_max_on_fft_grid": float(np.max(np.abs(missing_bias))),
        "response_change_passband_rms": _rms(missing_bias[band]),
    }

    # 独立な窓の反例: 正しい全長IRを推定したとの主張ではなく、既知タップを
    # 容器に注入する。主音と早い反射は窓の平坦部、遅い0.03の反射だけが欠落。
    exact_taps = np.zeros_like(clean.samples)
    for lag, value in taps.items():
        exact_taps[lag + clean.offset_samples] = value
    exact_taps.setflags(write=False)
    injected = replace(clean, samples=exact_taps)
    injected_full = frequency_response(prepare_impulse_response(injected), spectrum)
    injected_window = prepare_impulse_response(injected, windows["tukey"])
    injected_response = frequency_response(injected_window, spectrum)
    injected_difference = injected_full.values - injected_response.values
    expected_late_tap = 0.03 * np.exp(
        -2j * np.pi * injected_full.frequencies_hz * 137 / measurement.sample_rate_hz
    )
    checks["injected_late_tap_analytic_response_max_error"] = _check(
        float(np.max(np.abs(injected_difference - expected_late_tap))), 1e-12
    )
    checks["injected_late_tap_l1_bound_error"] = _check(
        abs(injected_window.modification_l1_norm - 0.03), 1e-15
    )

    figure = _save_figure(clean_views, reference, noisy_responses)
    results = {
        "scope": "Small synthetic product-API diagnostic; no physical measurement or broad SNR claim",
        "metadata": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "pyrir": version("pyrir"),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "matplotlib": matplotlib.__version__,
        },
        "measurement_config": asdict(measurement),
        "inverse_config": asdict(design.inverse_config),
        "design": {
            "fft_length": design.fft_length,
            "offset_samples": design.offset_samples,
            "accepted_sampled_design": design.attempts[-1].evaluation.passed,
            "excitation_samples": excitation.size,
            "recording_samples": recording.size,
            "full_ir_samples": clean.samples.size,
        },
        "known_system_taps": taps,
        "noise": {"generator": "NumPy default_rng / PCG64", "seed": _SEED, "std_fs": _NOISE_STD_FS},
        "frequency_grid": {
            "fft_length": _FFT_LENGTH,
            "spacing_hz": reference.frequency_spacing_hz,
            "passband_fft_samples": int(np.count_nonzero(band)),
            "magnitude_unit": "dB re unit gain 1; not dBFS or SPL",
        },
        "window_cases": rows,
        "recording_tail_omission": missing,
        "injected_exact_tap_fixture": {
            "scope": "Artificial sample replacement, not the finite-band estimated response",
            "omitted_late_tap_lag_samples": 137,
            "omitted_late_tap_gain": 0.03,
            "modification_l1": injected_window.modification_l1_norm,
            "response_change_magnitude_min": float(np.min(np.abs(injected_difference))),
            "response_change_magnitude_max": float(np.max(np.abs(injected_difference))),
        },
        "checks": checks,
        "figure": figure,
    }
    output = _OUTPUT_DIRECTORY / "p2-4-analysis-results.json"
    output.write_text(json.dumps(results, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    if not all(check["passed"] for check in checks.values()):
        raise RuntimeError(f"P2.4 diagnostic check failed; inspect {output}")
    print(f"{len(checks)} diagnostic checks passed; wrote {output.name} and {figure}")


if __name__ == "__main__":
    main()
