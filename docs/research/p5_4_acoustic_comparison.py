"""P5.4のNUX01／ORANGE02を原尺度・同じ解析条件で比較する研究用スクリプト。

再現例（リポジトリ直下、plot依存を導入した環境）::

    .venv/bin/python docs/research/p5_4_acoustic_comparison.py \
        /workspace/analysis/p5-4-school-acoustic-level-01 \
        /workspace/analysis/p5-4-school-acoustic-level-02 \
        docs/research/p5-4-school-acoustic-level-02

各入力はsession.jsonと完全なraw bundle。result未共有なので完全session検査では
ない。波形の正規化・平均除去・時間移動は行わず、機器の性能順位や原因を認定しない。
01で観察した稜線のモデルを02へ当てはめる処理は含まない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from dataclasses import asdict, dataclass
from pathlib import Path

import matplotlib
import numpy as np
import scipy
from numpy.typing import NDArray
from scipy import signal
from scipy.io import wavfile

from pyrir._measurement_session import (
    _check_quality_warnings,
    _check_raw,
    _check_wav,
    _json,
    _structure,
)
from pyrir.levels import signal_levels
from pyrir.quality import assess_recording_quality
from pyrir.storage import load_bundle

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

FIXED_WINDOWS = {"pre": (0.0, 0.5), "tail": (14.5, 15.0)}
BANDS_HZ = [(0, 80), (80, 160), (160, 500), (500, 2000), (2000, 24000)]
STFT_SAMPLES, STFT_HOP = 2048, 256
WELCH_SAMPLES, WELCH_OVERLAP = 16000, 8000
COLOR_LIMITS_DBFS = (-110, -30)


@dataclass
class Run:
    """入力配列と検査記録。samplesはロードされた原dtypeのまま保持する。"""

    label: str
    path: Path
    x: NDArray
    y: NDArray
    rate_hz: float
    metadata: dict


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_run(path: Path, label: str) -> Run:
    """製品loaderと索引照合で検査する。原ファイルには書き込まない。"""
    document = _json((path / "session.json").read_bytes())
    _structure(document)
    bundle = load_bundle(path / "raw")
    require(bundle.bundle_id == document["raw_bundle"]["bundle_id"], "raw bundle ID mismatch")
    recording = bundle.records[document["raw_bundle"]["record_id"]]
    _check_raw(bundle, recording, document)
    _check_quality_warnings(document)
    _check_wav(bundle, document)
    x, y = recording.excitation.samples, recording.samples
    rate = recording.sample_rate_hz
    # 固定時刻を使う今回の限定解析を、異なる長さ・標本化周波数へ黙って流用しない。
    require(rate == 48000 and x.shape == y.shape == (720000,), "Expected 48 kHz / 15 s")
    require(x.dtype == y.dtype == np.dtype("float32"), "Expected saved float32 x/y")
    require(signal_levels(x) == document["levels"]["output"], "Output levels mismatch")
    require(signal_levels(y) == document["levels"]["input"], "Input levels mismatch")
    require(
        assess_recording_quality(recording) == document["quality_diagnostics"],
        "Quality diagnostics mismatch",
    )
    hashes = {
        "session.json": digest(path / "session.json"),
        "raw/manifest.json": digest(path / "raw/manifest.json"),
    }
    for item in [*bundle.manifest["arrays"], *bundle.manifest["artifacts"]]:
        actual = digest(bundle.path / item["path"])
        require(actual == item["sha256"], f"Hash mismatch: {item['path']}")
        hashes["raw/" + item["path"]] = actual
    wav_checks = []
    for artifact in bundle.artifacts:
        wav_rate, samples = wavfile.read(bundle.path / artifact["path"])
        original = bundle.arrays[artifact["parameters"]["source_array_id"]]
        equal = (
            wav_rate == rate
            and samples.dtype == original.dtype
            and samples.shape == original.shape
            and samples.tobytes() == original.tobytes()
        )
        require(equal, f"WAV/NPY bit mismatch: {artifact['path']}")
        wav_checks.append({"path": artifact["path"], "npy_bit_equal": equal})
    return Run(
        label,
        path,
        x,
        y,
        rate,
        {
            "bundle_id": bundle.bundle_id,
            "hashes": hashes,
            "wav_checks": wav_checks,
            "levels": document["levels"],
            "warnings": document["warnings"],
            "quality_diagnostics": document["quality_diagnostics"],
            "measurement_config": asdict(recording.excitation.measurement_config),
            "saved_dtype": x.dtype.str,
            "source_payload_sha256": hashlib.sha256(x.tobytes()).hexdigest(),
        },
    )


def spectrum(samples: NDArray, rate_hz: float) -> tuple[NDArray, NDArray, NDArray]:
    # float64への拡張だけ行い、元の振幅・配列時刻を保つ。解析上のDC除去もしない。
    frequency, times, coefficients = signal.stft(
        samples.astype(np.float64),
        fs=rate_hz,
        window="hann",
        nperseg=STFT_SAMPLES,
        noverlap=STFT_SAMPLES - STFT_HOP,
        detrend=False,
        boundary=None,
        padded=False,
        scaling="spectrum",
    )
    amplitude = np.abs(coefficients)
    amplitude[1:-1] *= 2  # 片側振幅。DCとNyquistは倍にしない。
    # これは描画用の下限。原信号と数値統計には適用しない。
    return frequency, times, 20 * np.log10(np.maximum(amplitude, 1e-15))


def plot_spectra(runs: list[Run], output: Path) -> None:
    # bit一致した励振を1枚、各原録音を2枚。同じ色・時間・周波数尺度を使用する。
    spectra = [spectrum(runs[0].x, runs[0].rate_hz)] + [
        spectrum(run.y, run.rate_hz) for run in runs
    ]
    titles = ["Shared saved excitation", *[run.label + " recorded input" for run in runs]]
    for filename, time_limits, frequency_limit in [
        ("overview-comparison.png", (0, 15), 24),
        ("late-sweep-comparison.png", (8, 11.2), 12),
    ]:
        fig, axes = plt.subplots(3, 1, figsize=(12, 9), layout="constrained")
        for ax, (frequency, times, db), title in zip(axes, spectra, titles, strict=True):
            mesh = ax.pcolormesh(
                times,
                frequency / 1000,
                db,
                shading="auto",
                vmin=COLOR_LIMITS_DBFS[0],
                vmax=COLOR_LIMITS_DBFS[1],
                cmap="magma",
                rasterized=True,
            )
            ax.set(
                xlim=time_limits,
                ylim=(0, frequency_limit),
                ylabel="Frequency [kHz]",
                title=title,
            )
            for boundary in (1, 11):
                if time_limits[0] <= boundary <= time_limits[1]:
                    ax.axvline(boundary, color="cyan", linewidth=0.8)
        axes[-1].set_xlabel("Unshifted array time [s]")
        fig.colorbar(mesh, ax=axes, label="One-sided Hann STFT amplitude [dBFS]")
        fig.savefig(output / filename, dpi=150)
        plt.close(fig)


def analyze_windows(run: Run) -> tuple[dict, dict]:
    statistics, spectra = {}, {}
    for label, (start_s, stop_s) in FIXED_WINDOWS.items():
        section = run.y[round(start_s * run.rate_hz) : round(stop_s * run.rate_hz)].astype(
            np.float64
        )
        require(section.size == 24000, "Expected 0.5 s diagnostic window")
        f, psd = signal.welch(
            section,
            fs=run.rate_hz,
            window="hann",
            nperseg=WELCH_SAMPLES,
            noverlap=WELCH_OVERLAP,
            detrend=False,
            scaling="density",
        )
        bands = {}
        for low_hz, high_hz in BANDS_HZ:
            selected = (f >= low_hz) & (f < high_hz)
            # 最終帯域のみNyquistも含め、帯域総和は全PSD標本の和と一致させる。
            if high_hz == run.rate_hz / 2:
                selected |= f == high_hz
            power = float(np.sum(psd[selected]) * (f[1] - f[0]))
            bands[f"{low_hz}-{high_hz}_Hz"] = {
                "power_fs_squared": power,
                "power_dbfs": float(10 * np.log10(power)),
            }
        statistics[label] = {
            "start_s": start_s,
            "stop_s": stop_s,
            "sample_count": section.size,
            "unwindowed_rms_dbfs": signal_levels(section)["rms_dbfs"],
            "welch_peak_hz": float(f[np.argmax(psd)]),
            "welch_band_power": bands,
            "welch_total_power_dbfs": float(10 * np.log10(np.sum(psd) * (f[1] - f[0]))),
        }
        spectra[label] = f, psd
    # RMSは全24000点を等重み、Welchは2区間のHann重み付き推定であり同じ量ではない。
    statistics["tail_minus_pre_rms_db"] = (
        statistics["tail"]["unwindowed_rms_dbfs"] - statistics["pre"]["unwindowed_rms_dbfs"]
    )
    statistics["tail_minus_pre_welch_band_power_db"] = {
        band: statistics["tail"]["welch_band_power"][band]["power_dbfs"]
        - statistics["pre"]["welch_band_power"][band]["power_dbfs"]
        for band in statistics["pre"]["welch_band_power"]
    }
    return statistics, spectra


def plot_noise(runs: list[Run], spectra: list[dict], output: Path) -> None:
    fig, axes = plt.subplots(2, 1, figsize=(12, 8), layout="constrained")
    for run, run_spectra, color in zip(runs, spectra, ["tab:blue", "tab:orange"], strict=True):
        for label, linestyle in [("pre", "--"), ("tail", "-")]:
            f, psd = run_spectra[label]
            for ax in axes:
                ax.plot(
                    f,
                    10 * np.log10(np.maximum(psd, 1e-30)),
                    color=color,
                    linestyle=linestyle,
                    linewidth=1,
                    label=f"{run.label} {label} {FIXED_WINDOWS[label]} s",
                )
    axes[0].set(xlim=(0, 500), title="Low-frequency PSD in fixed 0.5 s diagnostic windows")
    axes[1].set(xscale="log", xlim=(500, 24000), title="Same PSD, higher-frequency range")
    for ax in axes:
        ax.set(ylim=(-150, -65), xlabel="Frequency [Hz]", ylabel="PSD [dB FS squared/Hz]")
        ax.grid(alpha=0.3)
        ax.legend(fontsize="small")
    fig.savefig(output / "noise-psd-comparison.png", dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nux_input", type=Path)
    parser.add_argument("orange_input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    runs = [inspect_run(args.nux_input, "NUX01"), inspect_run(args.orange_input, "ORANGE02")]
    same_x = runs[0].x.tobytes() == runs[1].x.tobytes()
    same_config = runs[0].metadata["measurement_config"] == runs[1].metadata["measurement_config"]
    require(same_x and same_config, "This comparison expects the same saved excitation/config")
    args.output.mkdir(parents=True, exist_ok=True)
    plot_spectra(runs, args.output)
    statistics, spectra = zip(*(analyze_windows(run) for run in runs), strict=True)
    plot_noise(runs, list(spectra), args.output)
    between_runs = {}
    for label in FIXED_WINDOWS:
        between_runs[label] = {
            "rms_db": statistics[1][label]["unwindowed_rms_dbfs"]
            - statistics[0][label]["unwindowed_rms_dbfs"],
            "welch_band_power_db": {
                band: statistics[1][label]["welch_band_power"][band]["power_dbfs"]
                - statistics[0][label]["welch_band_power"][band]["power_dbfs"]
                for band in statistics[0][label]["welch_band_power"]
            },
        }
    # 入力の保存ビット保持を、描画や解析の数値差とは別に実行後も確認する。
    for run in runs:
        for relative_path, before in run.metadata["hashes"].items():
            require(
                digest(run.path / relative_path) == before, "Input file changed during analysis"
            )
    summary = {
        "scope": "raw bundles and session indexes; result bundles not supplied",
        "source_bit_equal": same_x,
        "measurement_config_equal": same_config,
        "input_hashes_unchanged_after_analysis": True,
        "runs": {
            run.label: {**run.metadata, "fixed_windows": stats}
            for run, stats in zip(runs, statistics, strict=True)
        },
        "orange_minus_nux_db": between_runs,
        "stft": {
            "window": "periodic Hann",
            "samples": STFT_SAMPLES,
            "hop": STFT_HOP,
            "fft_samples": STFT_SAMPLES,
            "frequency_grid_hz": 48000 / STFT_SAMPLES,
            "hann_enbw_hz": 1.5 * 48000 / STFT_SAMPLES,
            "window_duration_s": STFT_SAMPLES / 48000,
            "detrend": False,
            "boundary": None,
            "padded": False,
            "one_sided_amplitude": True,
            "shared_color_limits_dbfs": COLOR_LIMITS_DBFS,
        },
        "welch": {
            "window": "periodic Hann",
            "samples": WELCH_SAMPLES,
            "overlap": WELCH_OVERLAP,
            "fft_samples": WELCH_SAMPLES,
            "segments_per_half_second_window": 2,
            "frequency_grid_hz": 3.0,
            "hann_enbw_hz": 4.5,
            "window_duration_s": WELCH_SAMPLES / 48000,
            "detrend": False,
            "scaling": "density",
            "band_power": "sum(PSD bins) * df; [low, high), final band includes Nyquist",
            "interpretation": "approximate Hann-weighted power, not unwindowed 0.5 s RMS",
        },
        "interpretation_limits": [
            "No normalization, time alignment, DC removal, or calibration applied",
            "FFT grid spacing is not the resolving power of the Hann window",
            "Spectrogram amplitudes are windowed components, not THD or band power",
            "No fitted folding model, internal sample-rate estimate, or causal identification",
            "Single takes with different acoustic paths/settings are not an equipment ranking",
        ],
        "analysis_versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "matplotlib": matplotlib.__version__,
        },
    }
    (args.output / "comparison-metrics.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print("Raw/index/WAV checks passed; shared excitation is bit-identical; inputs unchanged.")
    print("Common-scale figures and comparison-metrics.json written.")


if __name__ == "__main__":
    main()
