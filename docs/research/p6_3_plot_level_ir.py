"""学校のWASAPI録音から再推定した未補正IRと、その全長の振幅応答を描く。"""

import argparse
import hashlib
import json
from pathlib import Path

import matplotlib as mpl
import numpy as np
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter
from scipy.fft import rfft


def plot_ir(samples, report):
    if samples.dtype.str != "<f8" or samples.shape != (report["ir_samples"],):
        raise ValueError("IRの形式または長さが再解析記録と一致しません")
    if hashlib.sha256(samples.tobytes()).hexdigest() != report["ir_sha256"]:
        raise ValueError("IRのSHA-256が再解析記録と一致しません")

    rate = report["sample_rate_hz"]
    first_lag = report["first_lag_samples"]
    peak = report["peak_delay"]
    peak_index = peak["integer_lag_samples"] - first_lag
    peak_ms = 1000 * peak["delay_s"]

    fig = Figure(figsize=(11.2, 7.5))
    grid = fig.add_gridspec(
        2,
        2,
        left=0.10,
        right=0.967,
        bottom=0.16,
        top=0.795,
        wspace=0.25,
        hspace=0.66,
        height_ratios=(1, 1.17),
    )
    overview = fig.add_subplot(grid[0, 0])
    detail = fig.add_subplot(grid[0, 1])
    spectrum = fig.add_subplot(grid[1, :])
    fig.text(0.055, 0.937, "WASAPI共有の録音から推定した音響インパルス応答", size=20, weight="bold")
    fig.text(
        0.055,
        0.890,
        "URX44V  →  ORANGE CRUSH MINI  →  SM58    ｜    学校・録音03、48 kHz、励振 −36 dBFS",
        size=11.3,
    )

    # 全長は時間区間内の上下端を描く。等間隔に標本を抜き出すと単発のピークを失う。
    edges = np.linspace(0, samples.size, 1201, dtype=int)
    times = (first_lag + 0.5 * (edges[:-1] + edges[1:] - 1)) / rate
    overview.vlines(
        times,
        np.minimum.reduceat(samples, edges[:-1]),
        np.maximum.reduceat(samples, edges[:-1]),
        linewidth=0.8,
        color="#206586",
    )
    overview.set_xlim(first_lag / rate, (first_lag + samples.size - 1) / rate)
    overview.set_title("全長IR（時間区間ごとの最小値〜最大値）", loc="left")
    overview.set_xlabel("未補正ラグ（秒）")
    overview.set_ylabel("IR振幅")

    # 詳細図だけを拡大。縦軸の尺度は左図と共通にし、描く波形にも時間補正を加えない。
    left = max(0, peak_index - round(0.003 * rate))
    right = min(samples.size, peak_index + round(0.010 * rate) + 1)
    time_ms = 1000 * (first_lag + np.arange(left, right)) / rate
    detail.plot(time_ms, samples[left:right], lw=1.0, c="#206586")
    detail.axvline(
        peak_ms, ls="--", lw=1.0, c="#ae4d26", label=f"補間した主ピーク  {peak_ms:.3f} ms"
    )
    detail.set_xlim(time_ms[0], time_ms[-1])
    detail.set_ylim(overview.get_ylim())
    detail.set_title("主ピーク付近（各標本）", loc="left")
    detail.set_xlabel("未補正ラグ（ms）")
    detail.legend(frameon=False, loc="upper right", fontsize=8.7)

    nfft = report["fft_length"]
    if nfft < samples.size:
        raise ValueError("FFT長が不足してIRの末尾が失われます")
    low, high = report["passband_hz"]
    bin_width = rate / nfft
    first, last = report["first_band_bin"], report["last_band_bin"]
    freqs = np.arange(first, last + 1) * bin_width
    amplitudes = np.abs(rfft(samples, n=nfft)[first : last + 1])
    if not np.all(np.isfinite(amplitudes) & (amplitudes > 0)):
        raise ValueError("この測定の対数振幅図には、正かつ有限なスペクトルが必要です")
    db = 20 * np.log10(amplitudes)
    # 表示帯域を対数等間隔に分ける。最終区間だけ上端を含め、対象ビンを全て一度ずつ使う。
    edges_hz = np.geomspace(low, high, 301)
    breaks = np.searchsorted(freqs, edges_hz)
    breaks[-1] = freqs.size
    if np.any(np.diff(breaks) <= 0):
        raise ValueError("表示区間にFFTビンが含まれていません")
    starts = breaks[:-1]
    bottom = np.minimum.reduceat(db, starts)
    top = np.maximum.reduceat(db, starts)
    median = [np.median(db[a:b]) for a, b in zip(starts, breaks[1:], strict=True)]
    spectrum.stairs(
        top, edges_hz, baseline=bottom, fill=True, color="#abcada", label="最小値〜最大値"
    )
    spectrum.stairs(median, edges_hz, baseline=None, lw=1.35, color="#164f71", label="中央値")
    spectrum.set_xscale("log")
    spectrum.set_xlim(low, high)
    spectrum.set_xticks([25, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 18000])
    spectrum.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    spectrum.set_title("全長IRの相対振幅応答", loc="left")
    spectrum.set_xlabel("周波数（Hz）")
    spectrum.set_ylabel("伝達ゲイン（dB）")
    spectrum.legend(loc="lower center", frameon=False, ncol=2)
    for axis in (overview, detail, spectrum):
        axis.grid(True, alpha=0.37, lw=0.65)
        axis.set_axisbelow(True)
        axis.spines[["top", "right"]].set_visible(False)
    fig.text(
        0.055,
        0.064,
        f"全長{samples.size:,}標本をゼロ詰めしてFFT。25 Hz〜18 kHzの{db.size:,}ビンを対数等間隔の300区間に分けて表示。",
        size=9.5,
    )
    fig.text(
        0.055, 0.025, "ラグ0は逆FIRの既知オフセットを除いた時刻。I/O往復遅延を含む。", size=9.5
    )
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ir", type=Path, help="再解析で生成した全長IR（NPY）")
    parser.add_argument("report", type=Path, help="同じIRの再解析記録（JSON）")
    parser.add_argument("--output", type=Path, required=True, help="新しく作るPNG")
    args = parser.parse_args()
    report = json.loads(args.report.read_bytes())
    samples = np.load(args.ir, allow_pickle=False)
    style = {
        "font.family": ["Noto Sans CJK JP", "DejaVu Sans"],
        "font.size": 10.7,
        "text.color": "#253b46",
        "axes.labelcolor": "#304855",
        "axes.titlesize": 12.6,
    }
    with mpl.rc_context(style):
        fig = plot_ir(samples, report)
        with args.output.open("xb") as handle:
            fig.savefig(handle, format="png", dpi=170, facecolor="white")


if __name__ == "__main__":
    main()
