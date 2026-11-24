"""学校のWASAPIレベル確認03とIR測定01を、共通のラグ軸と4秒の解析区間で比較する。"""

import argparse
import hashlib
import json
from pathlib import Path

import matplotlib as mpl
import numpy as np
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter
from scipy.fft import rfft

RATE = 48_000
OFFSET = 1_048_576
WINDOW = 4 * RATE
BAND_HZ = (25, 18_000)
IR_SAMPLES = 2_817_151
LEVEL_REPORT = Path(__file__).with_name("school-p63-level-03-ir.json")
MEASURED_SHA256 = "5cda451e6426d4baab87e203bacbf445c4b0f7ef0f45f85ec3c168812cca2449"
SOURCES = (("レベル確認03（再解析）", "#20688a"), ("IR測定01（保存IR）", "#b45129"))


def read_ir(path, digest):
    samples = np.load(path, allow_pickle=False)
    if samples.dtype.str != "<f8" or samples.shape != (IR_SAMPLES,):
        raise ValueError(f"{path} の配列形式またはIR長が学校の測定記録と一致しません")
    if hashlib.sha256(samples.tobytes()).hexdigest() != digest:
        raise ValueError(f"{path} のIRがこの比較に用いた記録と一致しません")
    return samples


def read_level_ir(path, report_path):
    # FFTの演算順に依存するIRの末尾ビットは実行環境間で異なり得る。
    # 再計算したIRはそのときのJSONと照合し、取得元と時間軸を保存済み03と結び付ける。
    report = json.loads(report_path.read_bytes())
    reference = json.loads(LEVEL_REPORT.read_bytes())
    for key in ("session_id", "stream_id", "excitation_sha256", "recording_sha256"):
        if report[key] != reference[key]:
            raise ValueError(f"{report_path} の {key} がレベル確認03の記録と一致しません")
    expected = {
        "sample_rate_hz": RATE,
        "ir_samples": IR_SAMPLES,
        "ir_zero_index": OFFSET,
        "first_lag_samples": -OFFSET,
        "stop_lag_samples_exclusive": IR_SAMPLES - OFFSET,
        "delay_correction_applied": False,
    }
    if any(report[key] != value for key, value in expected.items()):
        raise ValueError(f"{report_path} の標本レート・IR長または時間軸が比較条件と異なります")
    return read_ir(path, report["ir_sha256"])


def comparison_figure(level_ir, measured_ir):
    # 先頭はピークと無関係に既知のDから求める。2波形の倍率や遅延を変えない。
    windows = [ir[OFFSET : OFFSET + WINDOW] for ir in (level_ir, measured_ir)]
    peaks = [int(np.argmax(np.abs(w))) for w in windows]
    start = max(0, min(peaks) - round(0.00075 * RATE))
    stop = min(WINDOW, max(peaks) + round(0.0020 * RATE) + 1)
    times = np.arange(start, stop) * (1000 / RATE)
    low, high = BAND_HZ
    first = low * WINDOW // RATE
    last = high * WINDOW // RATE
    frequencies = np.arange(first, last + 1) * (RATE / WINDOW)
    edges = np.geomspace(low, high, 97)
    boundaries = np.searchsorted(frequencies, edges)
    # 最後の区間だけ18 kHzちょうどのビンを含む。
    boundaries[-1] = frequencies.size
    groups = np.diff(boundaries)
    starts = boundaries[:-1]

    figure = Figure(figsize=(10.3, 9.0))
    grid = figure.add_gridspec(
        3,
        1,
        left=0.110,
        right=0.959,
        top=0.832,
        bottom=0.142,
        height_ratios=(1.10, 1.12, 0.90),
        hspace=0.65,
    )
    time_ax = figure.add_subplot(grid[0])
    magnitude_ax = figure.add_subplot(grid[1])
    difference_ax = figure.add_subplot(grid[2], sharex=magnitude_ax)
    figure.text(0.054, 0.951, "WASAPI共有で別々に録音した2回の音響IR", size=19.8, weight="bold")
    figure.text(
        0.054, 0.910, "URX44V → ORANGE CRUSH MINI → SM58　｜　48 kHz、励振 −36 dBFS", size=11.2
    )
    time_ax.set_title("未補正ラグで重ねた主ピーク付近の波形", loc="left")
    spectra = []
    for index, (window, (name, color)) in enumerate(zip(windows, SOURCES, strict=True)):
        style = "-" if index == 0 else "--"
        time_ax.plot(times, window[start:stop], lw=1.5, c=color, ls=style, label=name)
        magnitude = np.abs(rfft(window, n=WINDOW)[first : last + 1])
        if not np.all(np.isfinite(magnitude) & (magnitude > 0)):
            raise ValueError("比較帯域にdB表示できない振幅があります")
        # 帯域曲線は全ビンの平均二乗振幅をdBへ換算。下の差分は平均化の前に求める。
        mean_square = np.add.reduceat(magnitude**2, starts) / groups
        magnitude_ax.stairs(
            10 * np.log10(mean_square),
            edges,
            baseline=None,
            color=color,
            ls=style,
            lw=1.6,
            label=name,
        )
        spectra.append(20 * np.log10(magnitude))
    time_ax.set_xlim(times[0], times[-1])
    time_ax.set_xlabel("未補正ラグ（ms）")
    time_ax.set_ylabel("IR振幅")
    time_ax.legend(loc="upper right", frameon=False)
    magnitude_ax.set_title("ラグ0〜4秒の相対振幅応答（各帯域の平均二乗振幅から算出）", loc="left")
    magnitude_ax.set_ylabel("伝達ゲイン（dB）")
    magnitude_ax.legend(frameon=False, loc="lower center", ncol=2)
    difference = spectra[1] - spectra[0]
    # 周波数点のばらつきと、帯域を代表する符号付き差の両方を表示する。
    # 同じ録音内のビンの分布であり、実験の反復ばらつきの信頼区間ではない。
    stats = np.array(
        [
            np.percentile(difference[a:b], [0, 5, 50, 95, 100])
            for a, b in zip(starts, boundaries[1:], strict=True)
        ]
    ).T
    minimum, p05, median, p95, maximum = stats
    difference_ax.stairs(
        maximum, edges, baseline=minimum, fill=True, color="#dce7eb", label="最小〜最大"
    )
    difference_ax.stairs(
        p95, edges, baseline=p05, fill=True, color="#95b9c9", label="5〜95パーセンタイル"
    )
    difference_ax.stairs(median, edges, baseline=None, color="#193f55", lw=1.2, label="中央値")
    difference_ax.axhline(0, color="#515c60", ls=":", lw=0.8)
    difference_ax.set_title("周波数ビンごとの符号付き振幅差（IR測定01 − レベル確認03）", loc="left")
    difference_ax.set_ylabel("振幅差（dB）")
    difference_ax.set_xlabel("周波数（Hz）")
    difference_ax.set_xscale("log")
    difference_ax.set_xlim(low, high)
    difference_ax.set_xticks([25, 50, 100, 200, 500, 1000, 2000, 5000, 10_000, 18_000])
    difference_ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    difference_ax.legend(loc="lower center", frameon=False, ncol=3, fontsize=9.5)
    for axis in figure.axes:
        axis.grid(True, alpha=0.36, lw=0.65)
        axis.set_axisbelow(True)
        axis.spines[["top", "right"]].set_visible(False)
    figure.text(
        0.054,
        0.065,
        "中段・下段は共通の矩形区間192,000標本のFFT。25〜18,000 Hzの71,901ビンを対数等間隔の96帯域に集約。",
        size=9.3,
    )
    figure.text(
        0.054,
        0.033,
        "各波形は元のラグと振幅で表示。未補正ラグには入出力経路の遅延を含む。",
        size=9.3,
    )
    return figure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("level_ir", type=Path, help="レベル確認03の再解析で得た全長IR（NPY）")
    parser.add_argument("measured_ir", type=Path, help="IR測定01で保存した全長IR（NPY）")
    parser.add_argument(
        "--level-report",
        type=Path,
        default=LEVEL_REPORT,
        help="03のNPYと同じ再解析で生成したJSON（既定はリポジトリの03記録）",
    )
    parser.add_argument("--output", type=Path, required=True, help="新しく作成するPNG")
    args = parser.parse_args()
    level = read_level_ir(args.level_ir, args.level_report)
    measured = read_ir(args.measured_ir, MEASURED_SHA256)
    style = {
        "font.family": ["Noto Sans CJK JP", "DejaVu Sans"],
        "font.size": 10.7,
        "text.color": "#253b46",
        "axes.labelcolor": "#304855",
        "axes.titlesize": 12.2,
    }
    with mpl.rc_context(style):
        fig = comparison_figure(level, measured)
        with args.output.open("xb") as handle:
            fig.savefig(handle, format="png", dpi=175, facecolor="white")


if __name__ == "__main__":
    main()
