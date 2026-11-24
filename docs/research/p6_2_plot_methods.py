"""D051の方式間比較。学校PCのPyRIRスペクトルZIPとMATLAB累積MATから図を再現する。"""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib as mpl
import numpy as np
from matplotlib.figure import Figure
from matplotlib.ticker import FixedLocator, FuncFormatter
from p6_2_compare_methods import D050, STATISTICS, matlab_spectra, pyrir_spectra, source

REPORT = Path(__file__).with_name("school-p62-method-comparison-01.json")
STYLE = {
    "font.family": ["Noto Sans CJK JP", "DejaVu Sans"],
    "font.size": 10.5,
    "text.color": "#263741",
    "axes.labelcolor": "#2b414d",
    "axes.spines.right": False,
    "axes.spines.top": False,
    "axes.edgecolor": "#819098",
    "xtick.color": "#40515b",
    "ytick.color": "#40515b",
}


def comparison_figure(archive, mat):
    report = json.loads(REPORT.read_bytes())
    for key, path in (("pyrir_zip", archive), ("matlab_mat", mat), ("d050", D050)):
        if source(path)["sha256"] != report["sources"][key]["sha256"]:
            raise ValueError(f"{path}: 全帯域統計を算出した原本と異なります")
    grid = report["grid"]
    reference = json.loads(D050.read_bytes())
    pyrir, _ = pyrir_spectra(archive, reference, grid)
    matlab, _ = matlab_spectra(mat, grid)

    # 全帯域の統計は保存済みの比較JSONの値を使う。図だけを対数間隔601点の最寄りビンで表示する。
    bins = np.unique(
        np.rint(np.geomspace(grid["first_band_bin"], grid["last_band_bin"], 601)).astype(int)
    )
    indices = bins - grid["first_band_bin"]
    frequency = bins * (grid["sample_rate_hz"] / grid["fft_length"])
    lower, upper = report["passband_hz"]
    edges = np.r_[lower, np.sqrt(frequency[:-1] * frequency[1:]), upper]

    fig = Figure(figsize=(12.1, 9.2))
    fig.text(0.099, 0.963, "PyRIRとMATLABで測った音響インパルス応答", size=20, weight="bold")
    fig.text(
        0.099,
        0.930,
        "各3回・同一のアンプとマイク配置　｜　48 kHz、励振 −30 dBFS　｜　全長IRの振幅応答",
        size=11,
        color="#435864",
    )
    response = fig.add_axes([0.10, 0.65, 0.85, 0.22])
    response.set_title("6回の振幅応答", loc="left", size=13, weight="bold")
    styles = ["-", "--", ":"]
    aliases, samples = {}, {}
    for name, captures, color in (("PyRIR", pyrir, "#1e6399"), ("MATLAB", matlab, "#b04c22")):
        for number, (key, spectrum) in enumerate(captures.items(), 1):
            aliases[key] = f"{name[0]}{number}"
            samples[key] = spectrum[indices]
            response.plot(
                frequency,
                samples[key],
                c=color,
                linestyle=styles[number - 1],
                linewidth=1.15,
                alpha=0.85,
                label=f"{name} {number}",
            )
    response.set_ylabel("振幅 (dB)")
    response.legend(
        loc="lower right",
        ncol=3,
        fontsize=9,
        frameon=True,
        facecolor="white",
        edgecolor="none",
        handlelength=2.2,
        columnspacing=1.25,
    )
    response.set_axisbelow(True)
    response.grid(which="major", color="#d5dce0", linewidth=0.55)

    heat = fig.add_axes([0.10, 0.18, 0.50, 0.36])
    dots = fig.add_axes([0.646, 0.18, 0.304, 0.36])
    heat.set_title("周波数ごとの振幅差（行名の順に減算）", loc="left", size=12, weight="bold")
    dots.set_title("同じ組の帯域全体の差", loc="left", size=12, weight="bold", pad=26)

    # 方式内3組ずつと方式間9組の境界に余白を入れ、ヒートマップと統計図の行をそろえる。
    pairs = report["pairs"]
    centers = np.r_[np.arange(3) + 0.5, np.arange(3) + 4.25, np.arange(9) + 8.0]
    labels = []
    for group in (slice(0, 3), slice(3, 6), slice(6, 15)):
        y = centers[group]
        differences = []
        for pair in pairs[group]:
            left, right = pair["minuend"], pair["subtrahend"]
            differences.append(samples[left] - samples[right])
            labels.append(f"{aliases[left]} − {aliases[right]}")
        mesh = heat.pcolormesh(
            edges,
            np.r_[y - 0.5, y[-1] + 0.5],
            differences,
            cmap="RdBu_r",
            vmin=-6,
            vmax=6,
            shading="flat",
            rasterized=True,
        )
        heat.hlines(y[:-1] + 0.5, lower, upper, color="white", lw=0.6)
        dots.axhspan(y[0] - 0.5, y[-1] + 0.5, color="#f1f5f7", zorder=-2)

    heat.set_yticks(centers, labels, fontsize=9)
    heat.tick_params(axis="y", length=0, pad=7)
    for axis in (heat, response):
        axis.set_xscale("log")
        axis.set_xlim(lower, upper)
        axis.xaxis.set_major_locator(
            FixedLocator([25, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 18000])
        )
        axis.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    for axis in (heat, dots):
        axis.set_ylim(centers[-1] + 0.5, 0)
    heat.spines[:].set_visible(False)
    heat.set_xlabel("周波数 (Hz)")
    dots.set_axisbelow(True)
    dots.set_yticks([])
    for y in centers:
        dots.axhline(y, color="white", linewidth=1)
    dots.axvline(0, color="#88959c", linewidth=1)
    markers = (
        ("#27778a", "v", "符号付き中央値"),
        ("#ab4a27", "o", "絶対差の中央値"),
        ("#292d48", "s", "絶対差の95%点"),
    )
    for field, (color, marker, title) in zip(STATISTICS, markers, strict=True):
        dots.scatter(
            [pair[field] for pair in pairs],
            centers,
            c=color,
            s=31,
            marker=marker,
            label=title,
            zorder=3,
        )
    dots.set_xlim(-0.59, 4.77)
    dots.set_xlabel("振幅差 (dB)")
    dots.set_xticks([0, 1, 2, 3, 4])
    dots.grid(axis="x", color="#d6dde0", linewidth=0.6)
    dots.spines["left"].set_visible(False)
    dots.legend(
        loc="lower left",
        bbox_to_anchor=(0.0, 1.006),
        ncol=3,
        frameon=False,
        fontsize=8.2,
        handlelength=0.65,
        columnspacing=0.7,
        handletextpad=0.28,
        borderaxespad=0,
    )
    fig.text(
        0.10,
        0.593,
        "P1〜P3 = PyRIRの1〜3回目　　 M1〜M3 = MATLABの1〜3回目",
        size=10.6,
        color="#405560",
    )
    bar_ax = fig.add_axes([0.105, 0.087, 0.229, 0.011])
    colorbar = fig.colorbar(
        mesh, cax=bar_ax, orientation="horizontal", extend="both", ticks=[-6, -3, 0, 3, 6]
    )
    colorbar.set_label("符号付き振幅差 (dB)", fontsize=9.4, labelpad=0.4)
    colorbar.ax.tick_params(labelsize=9)
    fig.text(
        0.39,
        0.096,
        "周波数図は25 Hz〜18 kHzを対数間隔で601点抜粋。色の両端は±6 dBを超える値も含む。",
        size=9.5,
        color="#405560",
    )
    fig.text(
        0.39,
        0.068,
        "各組の統計は等間隔の全1,061,406点。追加の窓・平滑化・個別の正規化なし。",
        size=9.5,
        color="#405560",
    )
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="学校PCのスペクトルZIP")
    parser.add_argument("mat", type=Path, help="3回を含む累積MAT")
    parser.add_argument("--output", type=Path, required=True, help="新しく作る比較図PNG")
    args = parser.parse_args()
    with mpl.rc_context(STYLE):
        figure = comparison_figure(args.archive, args.mat)
        with TemporaryDirectory(dir=args.output.parent) as directory:
            staged = Path(directory) / "comparison.png"
            figure.savefig(staged, format="png", dpi=170, facecolor="white")
            if os.name == "nt":
                staged.rename(args.output)
            else:
                os.link(staged, args.output)


if __name__ == "__main__":
    main()
