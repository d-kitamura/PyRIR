"""P5.4の共有抜粋を検査し、原波形を変えず診断図を作る研究用スクリプト。

session.jsonと完全なraw bundleが入力。resultが省かれているので、完全session
の検査とは区別する。STFTのピークをP2.5の遅延値や機器単独のTHDに転用しない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import matplotlib
import numpy as np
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


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def spectrum(samples: np.ndarray, rate: float):
    # 平均除去・時間移動なし。同じHann窓・同じ色尺度で原x/yを比較する。
    frequencies, times, coefficients = signal.stft(
        samples.astype(np.float64),
        fs=rate,
        window="hann",
        nperseg=2048,
        noverlap=1792,
        boundary=None,
        padded=False,
        scaling="spectrum",
    )
    amplitude = np.abs(coefficients)
    amplitude[1:-1] *= 2  # 実信号の片側振幅。DC/Nyquistは倍にしない。
    return frequencies, times, 20 * np.log10(np.maximum(amplitude, 1e-15))


def selected_ridge(samples, rate, time_s, low_hz, high_hz):
    # 図で選んだ範囲の局所ピーク。自動alias分類ではなく、候補の座標を記録する。
    # ゼロ詰めは表示・ピーク標本化のためで、1024点窓の物理分解能は改善しない。
    center = round(time_s * rate)
    window = signal.windows.hann(1024, sym=False)
    frame = samples[center - 512 : center + 512].astype(np.float64)
    amplitude = np.abs(np.fft.rfft(frame * window, n=32768)) / window.sum()
    amplitude[1:-1] *= 2
    frequency = np.fft.rfftfreq(32768, 1 / rate)
    peaks, _ = signal.find_peaks(amplitude)
    peaks = peaks[(frequency[peaks] >= low_hz) & (frequency[peaks] <= high_hz)]
    index = peaks[np.argmax(amplitude[peaks])]
    return {
        "time_s": time_s,
        "search_hz": [low_hz, high_hz],
        "peak_hz": float(frequency[index]),
        "windowed_amplitude_dbfs": float(20 * np.log10(amplitude[index])),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    document = _json((args.input / "session.json").read_bytes())
    _structure(document)
    bundle = load_bundle(args.input / "raw")
    assert bundle.bundle_id == document["raw_bundle"]["bundle_id"]
    recording = bundle.records[document["raw_bundle"]["record_id"]]
    _check_raw(bundle, recording, document)
    _check_quality_warnings(document)
    _check_wav(bundle, document)
    x, y = recording.excitation.samples, recording.samples
    rate = recording.sample_rate_hz
    assert signal_levels(x) == document["levels"]["output"]
    assert signal_levels(y) == document["levels"]["input"]
    assert assess_recording_quality(recording) == document["quality_diagnostics"]
    hashes = {
        "session.json": digest(args.input / "session.json"),
        "raw/manifest.json": digest(args.input / "raw/manifest.json"),
    }
    for item in [*bundle.manifest["arrays"], *bundle.manifest["artifacts"]]:
        path = bundle.path / item["path"]
        hashes["raw/" + item["path"]] = digest(path)
        assert hashes["raw/" + item["path"]] == item["sha256"]
    for artifact in bundle.artifacts:
        wav_rate, samples = wavfile.read(bundle.path / artifact["path"])
        original = bundle.arrays[artifact["parameters"]["source_array_id"]]
        assert wav_rate == rate and samples.dtype == original.dtype
        assert samples.tobytes() == original.tobytes()

    acquisition = json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"])
    # 配列の原点とAPI時刻は別。診断の異常を波形シフトで消さない。
    callbacks = acquisition["callbacks"]
    timing_counts = {}
    sample_offset = captured_offset = submitted_offset = 0
    for sequence, entry in enumerate(callbacks):
        assert entry["sequence"] == sequence
        assert entry["sample_offset"] == sample_offset
        assert entry["captured_offset"] == captured_offset
        assert entry["submitted_offset"] == submitted_offset
        assert not entry["flags"]
        sample_offset += entry["frames"]
        captured_offset += entry["captured_frames"]
        submitted_offset += entry["submitted_frames"]
        for issue in entry["timing_issues"]:
            timing_counts[issue] = timing_counts.get(issue, 0) + 1
    assert captured_offset == y.size and submitted_offset == x.size
    assert not acquisition["errors"] and not acquisition["reasons"]

    spectra = [spectrum(samples, rate) for samples in (x, y)]
    fig, axes = plt.subplots(3, 1, figsize=(12, 9), layout="constrained")
    for ax, (frequency, times, db), title in zip(
        axes[:2], spectra, ["Saved excitation", "Recorded microphone input"], strict=True
    ):
        mesh = ax.pcolormesh(
            times,
            frequency / 1000,
            db,
            shading="auto",
            vmin=-110,
            vmax=-30,
            cmap="magma",
            rasterized=True,
        )
        ax.set(xlim=(0, 15), ylim=(0, 24), ylabel="Frequency [kHz]", title=title)
        for boundary in (1, 11):
            ax.axvline(boundary, color="cyan", linewidth=0.8)
    fig.colorbar(mesh, ax=axes[:2], label="One-sided Hann STFT amplitude [dBFS]")
    count = round(0.1 * rate)
    for samples, label in [(x, "Output"), (y, "Input")]:
        rms = np.sqrt(np.mean(samples.astype(float).reshape(-1, count) ** 2, axis=1))
        axes[2].plot(
            (np.arange(rms.size) + 0.5) * count / rate,
            20 * np.log10(np.maximum(rms, 1e-15)),
            label=label,
        )
    axes[2].set(
        xlim=(0, 15),
        ylim=(-120, -20),
        xlabel="Unshifted array time [s]",
        ylabel="100 ms RMS [dBFS]",
    )
    axes[2].grid()
    axes[2].legend()
    fig.savefig(args.output / "overview.png", dpi=150)
    plt.close(fig)

    # 終盤拡大と警告に使った実0.5秒窓のPSD。異なる量を同じdB尺度と呼ばない。
    frequency, times, db = spectra[1]
    fig, axes = plt.subplots(2, 1, figsize=(12, 8), layout="constrained")
    mesh = axes[0].pcolormesh(
        times,
        frequency / 1000,
        db,
        shading="auto",
        vmin=-110,
        vmax=-40,
        cmap="magma",
        rasterized=True,
    )
    axes[0].set(
        xlim=(8.0, 11.2),
        ylim=(0, 12),
        xlabel="Unshifted array time [s]",
        ylabel="Frequency [kHz]",
        title="Recorded late sweep: folded-looking ridges",
    )
    fig.colorbar(mesh, ax=axes[0], label="STFT amplitude [dBFS]")
    windows = {}
    for label, start, stop in [("Pre 0-0.5 s", 0, 0.5), ("Tail 14.5-15 s", 14.5, 15)]:
        section = y[round(start * rate) : round(stop * rate)].astype(float)
        f, psd = signal.welch(
            section,
            fs=rate,
            window="hann",
            nperseg=16000,
            noverlap=8000,
            detrend=False,
            scaling="density",
        )
        bands = {}
        for low, high in [(0, 80), (80, 160), (160, 500), (500, 2000), (2000, 24000)]:
            power = np.sum(psd[(f >= low) & (f < high)]) * (f[1] - f[0])
            bands[f"{low}-{high}_Hz"] = float(10 * np.log10(power))
        windows[label] = {
            "start_s": start,
            "stop_s": stop,
            "rms_dbfs": signal_levels(section)["rms_dbfs"],
            "welch_peak_hz": float(f[np.argmax(psd)]),
            "welch_band_power_dbfs": bands,
        }
        axes[1].plot(f, 10 * np.log10(np.maximum(psd, 1e-30)), label=label)
    axes[1].set(
        xlim=(0, 500),
        xlabel="Frequency [Hz]",
        ylabel="PSD [dB FS squared/Hz]",
        title="Fixed diagnostic windows; no detrending",
    )
    axes[1].grid()
    axes[1].legend()
    fig.savefig(args.output / "late-sweep-and-tail.png", dpi=150)
    plt.close(fig)

    ridges = [
        selected_ridge(y, rate, *row)
        for row in [
            (10.30, 7700, 8500),
            (10.38, 5700, 6500),
            (10.46, 3600, 4300),
            (10.58, 250, 650),
            (10.64, 1000, 1800),
            (10.72, 3600, 4400),
        ]
    ]
    # 後付けの記述モデル。内部サンプルレート・物理遅延を同定した値ではない。
    # 通常ESSでは時間差と周波数倍率の曖昧さもあり、校正に流用しない。
    fold_model = []
    for row in ridges:
        source_hz = 20 * 1000 ** ((row["time_s"] - 1 - 0.041) / 10)
        candidate_hz = abs(44100 - 3 * source_hz)
        fold_model.append(
            {
                "time_s": row["time_s"],
                "candidate_hz": candidate_hz,
                "observed_minus_candidate_hz": row["peak_hz"] - candidate_hz,
            }
        )
    summary = {
        "scope": "raw bundle and session index; result bundle not supplied",
        "hashes": hashes,
        "levels": document["levels"],
        "warnings": document["warnings"],
        "callback_count": len(callbacks),
        "callback_frame_counts": sorted({entry["frames"] for entry in callbacks}),
        "captured_counter_total": captured_offset,
        "submitted_counter_total": submitted_offset,
        "callback_capacity_total": sample_offset,
        "last_callback_captured": callbacks[-1]["captured_frames"],
        "api_timing_issue_counts": timing_counts,
        "leading_zero_samples": document["quality_diagnostics"]["leading_zero_samples"],
        "selected_ridges": ridges,
        "illustrative_fold_model": {
            "formula": "abs(44100 - 3 * 20 * 1000 ** ((t - 1 - 0.041) / 10))",
            "status": "descriptive hypothesis only; not internal rate or delay measurement",
            "comparison": fold_model,
        },
        "fixed_windows": windows,
        "stft": {
            "window": "periodic Hann",
            "samples": 2048,
            "hop": 256,
            "detrend": False,
            "boundary": None,
            "padded": False,
        },
        "ridge_window_samples": 1024,
        "ridge_fft_samples": 32768,
        "welch": {
            "window": "periodic Hann",
            "samples": 16000,
            "overlap": 8000,
            "detrend": False,
            "scaling": "density",
        },
    }
    (args.output / "metrics.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print("Raw/source/WAV/diagnostic checks passed; figures and metrics written.")


if __name__ == "__main__":
    main()
