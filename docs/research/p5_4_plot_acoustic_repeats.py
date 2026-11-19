"""P5.4 学校PC上の音響IR 3回を、保存した時間原点・振幅尺度で比較する。

リポジトリ直下で python docs/research/p5_4_plot_acoustic_repeats.py を実行する。
school-acoustic-ir-01～03 の正本を読み、図と比較数値だけを新規ZIPに出力する。
"""

import argparse
import hashlib
import io
import json
import platform
from itertools import combinations
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import matplotlib
import numpy as np
import scipy
from matplotlib.figure import Figure

from pyrir.analysis import frequency_response
from pyrir.config import MeasurementConfig
from pyrir.correction import correct_frequency_response
from pyrir.measurement import load_measurement_session
from pyrir.storage import load_bundle

RUNS = ("01", "02", "03")
COLORS = ("#0072B2", "#D55E00", "#009E73")
DB_FLOOR = -120.0  # 図だけの下限。差の算出には丸める前のdBを使う。


def load_reports(root):
    """同一設定・同一校正の異なる3収録を、製品のsession読込検査で確かめる。"""
    reports = []
    for run in RUNS:
        path = root / f"school-acoustic-ir-{run}"
        print(f"Verifying {path.name} ...", flush=True)
        document = load_measurement_session(path)
        if (
            document["status"] != "completed"
            or document["acquisition_status"] != "valid"
            or not document["result_verified"]
            or document["delay_analysis"]["status"] != "applied"
        ):
            raise ValueError(
                f"{path.name}: a verified, completed measurement with applied delay is required"
            )
        for key in ("settings", "calibration_selection", "setup", "excitation_provenance"):
            if reports and document[key] != reports[0][1][key]:
                raise ValueError(f"{path.name}: {key} differs from run 01")
        reports.append((path, document))
    for key in ("stream_id", "session_id"):
        if len({document[key] for _, document in reports}) != len(reports):
            raise ValueError(f"duplicate {key} in the three measurements")
    return reports


def plot_envelope(ax, times, samples, color):
    """長い波形の細いピークを失わないよう、各連続区間の最小・最大を描く。"""
    width = max(1, (len(samples) + 1599) // 1600)
    starts = np.arange(0, len(samples), width)
    ends = np.minimum(starts + width, len(samples)) - 1
    centers = (times[starts] + times[ends]) / 2
    if width == 1:
        ax.plot(times, samples, color=color, lw=0.7)
        return
    low = np.minimum.reduceat(samples, starts)
    high = np.maximum.reduceat(samples, starts)
    ax.vlines(centers, low, high, colors=color, lw=0.9)
    # ゼロや表示分解能以下の区間も描き、空白がデータ欠損に見えないようにする。
    ax.scatter(centers, low, color=color, s=0.4)


def mark_recording_regions(ax, document):
    cfg = document["settings"]["measurement"]
    rate = cfg["sample_rate_hz"]
    windows = document["quality_diagnostics"]["windows"]
    for label in ("pre", "tail"):
        window = windows[label]
        if window["state"] == "available":
            ax.axvspan(
                window["start_sample"] / rate,
                window["stop_sample"] / rate,
                color="#E69F00",
                alpha=0.2,
            )
    # 時間は設定の秒数ではなく実励振に用いた整数標本境界から求める。
    counts = MeasurementConfig(**cfg).sample_counts()
    start = counts.pre_silence_samples
    ax.axvspan(start / rate, (start + counts.sweep_samples) / rate, color="#56B4E9", alpha=0.12)


def plot_phase(ax, frequencies, phase, edges):
    """線で±πをまたがず、定義された全FFT標本が占める画素を表示する。"""
    valid = np.isfinite(phase)
    angle_edges = np.linspace(-np.pi, np.pi, 181)
    counts, _, _ = np.histogram2d(frequencies[valid], phase[valid], bins=(edges, angle_edges))
    ax.pcolormesh(
        edges,
        angle_edges,
        counts.T > 0,
        cmap="Blues",
        vmin=0,
        vmax=1,
        shading="flat",
        rasterized=True,
    )
    ax.set(
        xscale="log",
        ylim=(-np.pi, np.pi),
        yticks=[-np.pi, 0.0, np.pi],
        yticklabels=["−π", "0", "π"],
    )


def plot_magnitude(ax, frequencies, magnitude_db, edges, color):
    """対数周波数表示の各区間内にある全FFT標本の振幅範囲を描く。"""
    shown = np.maximum(magnitude_db, DB_FLOOR)
    # 格子の疎な低周波では空の区間がある。空区間への補間は行わない。
    indices = np.minimum(np.searchsorted(edges, frequencies, side="right") - 1, len(edges) - 2)
    low = np.full(len(edges) - 1, np.inf)
    high = np.full_like(low, -np.inf)
    np.minimum.at(low, indices, shown)
    np.maximum.at(high, indices, shown)
    valid = low <= high
    centers = np.sqrt(edges[:-1] * edges[1:])[valid]
    ax.vlines(centers, low[valid], high[valid], lw=1.2, color=color)
    ax.scatter(centers, low[valid], s=1.0, color=color)
    ax.scatter(centers, high[valid], s=1.0, color=color)
    ax.set(xscale="log", xlim=(edges[0], edges[-1]))


def plot_run(index, path, document, raw_axes, time_axes, freq_axes, zoom_centers):
    """1回ずつ大きなbundleを解放する。比較に必要なIRと帯域内の振幅だけ残す。"""
    print(f"Plotting {path.name} ...", flush=True)
    delay = document["delay_analysis"]
    ref = delay["bundle"]
    bundle = load_bundle(path / ref["path"])
    if bundle.bundle_id != ref["bundle_id"]:
        raise ValueError(f"{path.name}: delay-analysis bundle changed after verification")
    correction = bundle.records[delay["record_ids"]["correction"]]
    view = correction.view  # 保存された全長・矩形のviewを読み、同じviewの位相を補正する。
    if view.is_modified or view.samples.size != view.source.samples.size:
        raise ValueError(f"{path.name}: expected full rectangular IR")
    rate = view.sample_rate_hz
    color = COLORS[index]
    y = view.source.recording
    x = view.source.design.excitation
    t = np.arange(len(y)) / rate
    if index == 0:
        plot_envelope(raw_axes[0], t, x, "#414141")
        raw_axes[0].set_ylabel("Output [FS]")
        mark_recording_regions(raw_axes[0], document)
    ax = raw_axes[index + 1]
    plot_envelope(ax, t, y, color)
    ax.set_ylabel(f"Input {RUNS[index]} [FS]")
    mark_recording_regions(ax, document)

    for column, times in enumerate((view.times_s, correction.times_s)):
        ax_full, ax_zoom = time_axes[index, 2 * column : 2 * column + 2]
        plot_envelope(ax_full, times, view.samples, color)
        ax_full.set_xlim(times[0], times[-1])
        ax_full.axvline(0, lw=0.6, color="#444444", linestyle=":")
        # 拡大部分もピーク整列しない。3回に同じ01基準の表示範囲を用いる。
        low, high = zoom_centers[column] - 0.003, zoom_centers[column] + 0.007
        left, right = np.searchsorted(times, [low, high])
        ax_zoom.plot(1000 * times[left:right], view.samples[left:right], color=color, lw=0.9)
        ax_zoom.set_xlim(low * 1000, high * 1000)

    response = frequency_response(view)
    corrected = correct_frequency_response(response, correction)
    band = response.passband_mask
    f = response.frequencies_hz[band]
    if f.size < 2:
        raise ValueError(f"{path.name}: insufficient FFT bins in evaluation band")
    edges = np.geomspace(f[0], f[-1], 721)
    magnitude = response.magnitude_db[band]
    plot_magnitude(freq_axes[index, 0], f, magnitude, edges, color)
    plot_phase(freq_axes[index, 1], f, response.phase_rad[band], edges)
    plot_phase(freq_axes[index, 2], f, corrected.phase_rad[band], edges)
    mag_error = np.abs(np.abs(response.values[band]) - np.abs(corrected.values[band]))
    row = {
        "run": RUNS[index],
        "session_id": document["session_id"],
        "stream_id": document["stream_id"],
        "session_json_sha256": hashlib.sha256((path / "session.json").read_bytes()).hexdigest(),
        "raw_bundle": document["raw_bundle"],
        "result_bundle": document["result_bundle"],
        "delay_bundle": ref,
        "delay_record_ids": delay["record_ids"],
        "quality_warnings": document["quality_diagnostics"]["warnings"],
        "diagnostic_windows": document["quality_diagnostics"]["windows"],
        "delay_compatibility": delay["compatibility"],
        "bundle_warnings": document["bundle_warnings"],
        "samples": int(view.samples.size),
        "first_lag_samples": view.first_lag_samples,
        "fft_length": response.fft_length,
        "fft_spacing_hz": response.frequency_spacing_hz,
        "passband_bins": int(f.size),
        "phase_undefined_in_band": int(np.count_nonzero(~response.phase_defined[band])),
        "phase_definition_changes_in_band": int(
            np.count_nonzero(
                np.isfinite(response.phase_rad[band]) != np.isfinite(corrected.phase_rad[band])
            )
        ),
        "total_peak_samples": correction.estimate.lag_samples,
        "loopback_samples": correction.correction_samples,
        "corrected_peak_samples": correction.residual_delay_samples,
        "max_before_after_magnitude_abs_difference_re_1": float(np.max(mag_error)),
    }
    return row, view.samples, magnitude


def differences(rows, vectors):
    """共通ラグ・共通FFT格子上で比較。dB差は両側とも有限の点だけを用いる。"""
    for row in rows[1:]:
        for key in ("samples", "first_lag_samples", "fft_length", "passband_bins"):
            if row[key] != rows[0][key]:
                raise ValueError(f"incompatible grids for pairwise comparison: {key}")
    pairs = []
    for i, j in combinations(range(len(rows)), 2):
        ir_a, db_a = vectors[i]
        ir_b, db_b = vectors[j]
        diff = ir_a - ir_b
        finite = np.isfinite(db_a) & np.isfinite(db_b)
        delta = np.abs(db_a[finite] - db_b[finite])
        pairs.append(
            {
                "runs": [RUNS[i], RUNS[j]],
                "full_ir_max_abs_difference": float(np.max(np.abs(diff))),
                "full_ir_rms_difference": float(np.sqrt(np.mean(diff**2))),
                "passband_comparable_db_bins": int(delta.size),
                "passband_abs_db_difference_median": float(np.median(delta))
                if delta.size
                else None,
                "passband_abs_db_difference_p95": float(np.percentile(delta, 95))
                if delta.size
                else None,
            }
        )
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=Path.cwd(), type=Path, help="3測定を保存した親フォルダー")
    args = parser.parse_args()
    destination = args.root / "school-acoustic-ir-01-03-figures.zip"
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"出力先が既にあります: {destination}")
    reports = load_reports(args.root)
    raw_fig = Figure(figsize=(11, 7), layout="constrained")
    ir_fig = Figure(figsize=(16, 8), layout="constrained")
    freq_fig = Figure(figsize=(14, 8), layout="constrained")
    raw_axes = raw_fig.subplots(4, 1, sharex=True, sharey=True)
    time_axes = ir_fig.subplots(3, 4, sharex="col", sharey=True)
    freq_axes = freq_fig.subplots(3, 3, sharex=True, sharey="col")
    raw_fig.suptitle("Saved excitation and recordings | blue: sweep, amber: diagnostic windows")
    ir_fig.suptitle(
        "Full rectangular IR | shared coefficient scale, provisional loopback reference"
    )
    freq_fig.suptitle(
        "Full rectangular IR | common FFT grid | magnitude display floor −120 dB | wrapped phase occupancy"
    )
    for ax, title in zip(
        time_axes[0], ("Original", "Original detail", "Corrected", "Corrected detail"), strict=True
    ):
        ax.set_title(title)
    for ax, title in zip(
        freq_axes[0],
        ("Magnitude range [dB re 1]", "Original phase [rad]", "Corrected phase [rad]"),
        strict=True,
    ):
        ax.set_title(title)
    raw_axes[-1].set_xlabel("Array time [s]")
    first = reports[0][1]["delay_analysis"]
    zoom_centers = [first["estimate"]["delay_s"], first["residual_delay_s"]]
    rows, vectors = [], []
    for i, (path, document) in enumerate(reports):
        row, samples, magnitude = plot_run(
            i, path, document, raw_axes, time_axes, freq_axes, zoom_centers
        )
        rows.append(row)
        vectors.append((samples, magnitude))
        time_axes[i, 0].set_ylabel(f"Run {RUNS[i]} | coeff.")
        freq_axes[i, 0].set_ylabel(f"Run {RUNS[i]} | dB re 1")
    for ax, label in zip(
        time_axes[-1], ("Time [s]", "Time [ms]", "Time [s]", "Time [ms]"), strict=True
    ):
        ax.set_xlabel(label)
    for ax in freq_axes[-1]:
        ax.set_xlabel("Frequency [Hz]")

    # ゲインがほぼ一定のときに丸め誤差を目立たせない。3回すべての共通縦軸。
    magnitude_axis = freq_axes[0, 0]
    low_db, high_db = magnitude_axis.get_ylim()
    if high_db - low_db < 1:
        center_db = (low_db + high_db) / 2
        magnitude_axis.set_ylim(center_db - 0.5, center_db + 0.5)
    magnitude_axis.ticklabel_format(axis="y", style="plain", useOffset=False)

    doc = reports[0][1]
    summary = {
        "versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "matplotlib": matplotlib.__version__,
        },
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "measurement": doc["settings"]["measurement"],
        "analysis_signature": doc["calibration_selection"]["analysis_signature"],
        "reference": first["reference"],
        "methods": {
            "recordings": "Stored excitation and recording in the IR graph, verified against the session. Sample times i/fs. Full views show extrema of contiguous time blocks.",
            "impulse_responses": "Full rectangular IR on the original lag grid (i-D)/fs. Corrected axis subtracts the selected provisional loopback delay. All coefficients unchanged.",
            "frequency_responses": "pyrir.frequency_response defaults: real FFT with next_fast_len(N, real=True), original lag origin, no normalization or smoothing. Corrected H = H exp(+2πjfτ).",
            "diagnostic_windows": "start_sample inclusive, stop_sample exclusive",
            "pairwise": "No peak alignment or gain normalization. Every jointly finite linear-frequency FFT bin in the evaluation band has equal weight in dB differences.",
            "display": "720 logarithmic frequency intervals. Magnitude extrema in each interval, floor -120 dB for display only. Wrapped phase uses 180 angular intervals; a cell is colored if it contains any defined bin.",
        },
        "runs": rows,
        "pairs": differences(rows, vectors),
    }
    # 図の生成・検査が成功してから、新しいZIPだけを作る。既存ファイルは上書きしない。
    images = {}
    for name, fig in [
        ("recordings", raw_fig),
        ("impulse-responses", ir_fig),
        ("frequency-responses", freq_fig),
    ]:
        with io.BytesIO() as buffer:
            fig.savefig(buffer, dpi=140, format="png")
            images[name + ".png"] = buffer.getvalue()
    payload = json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
    with destination.open("xb") as stream:
        try:
            with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
                archive.writestr("summary.json", payload)
                for filename, data in images.items():
                    archive.writestr(filename, data)
        except BaseException:
            stream.close()
            destination.unlink()
            raise
    print(f"保存しました: {destination}")


if __name__ == "__main__":
    main()
