"""排他・要求ブロック長960標本の録音で、検出スコアと前無音・候補付近の原波形を示す。"""

import argparse
from pathlib import Path

import matplotlib as mpl
import numpy as np
from matplotlib.figure import Figure
from p6_3_exclusive_clicks import FRAME, THRESHOLD_DB, event_groups, transient_score
from p6_3_exclusive_raw import load_capture


def comparison_figure(y, rate, *, run="01"):
    """音圧換算・波形正規化を行わず、相対スコアとデジタル録音振幅を別々に描く。"""
    times, scores = transient_score(y, rate)
    events = event_groups(times, scores)
    if not events:
        raise ValueError("拡大する波形の候補が閾値を超えていません")
    event = max(events, key=lambda group: group["score_db"])
    pre = y[:rate]
    # 前無音のスコアの最大値には、スイープ開始後の標本に触れる窓を含めない。
    pre_score = scores[times + FRAME / (2 * rate) <= 1].max()
    center = round(event["time_s"] * rate)
    relative_samples = np.arange(-round(0.015 * rate), round(0.015 * rate) + 1)
    zoom = y[center + relative_samples]

    fig = Figure(figsize=(10.3, 5.8))
    grid = fig.add_gridspec(
        2,
        2,
        left=0.085,
        right=0.975,
        bottom=0.19,
        top=0.84,
        hspace=0.8,
        wspace=0.25,
        height_ratios=[1.05, 1],
    )
    score_ax = fig.add_subplot(grid[0, :])
    score_ax.axvspan(1, 11, color="#e9eef2", alpha=0.8, linewidth=0)
    score_ax.axhline(THRESHOLD_DB, ls="--", lw=1, color="#535760")
    score_ax.plot(times, scores, lw=0.68, color="#ae5028")
    score_ax.scatter(
        [group["time_s"] for group in events],
        [group["score_db"] for group in events],
        s=37,
        facecolors="none",
        edgecolors="#962f16",
        zorder=3,
    )
    score_ax.set_title("3〜15 kHzの広帯域検出スコア", loc="left")
    score_ax.set_title(
        f"候補の窓中心 {event['time_s']:.3f} 秒　{event['score_db']:.2f} dB",
        loc="right",
        fontsize=10,
    )
    score_ax.set(
        xlim=(0, len(y) / rate),
        xticks=np.arange(16),
        xlabel="録音先頭からの時間（秒）",
        ylabel="周辺からの上昇量（dB）",
    )

    # 下段は入力されたマイク標本の符号を保ち、FSの千分の一を単位に取る。
    for ax, time, samples, title, xlabel in (
        (
            fig.add_subplot(grid[1, 0]),
            np.arange(pre.size) / rate,
            pre,
            "スイープ前のマイク波形",
            "録音先頭からの時間（秒）",
        ),
        (
            fig.add_subplot(grid[1, 1]),
            1000 * relative_samples / rate,
            zoom,
            "候補付近のマイク波形",
            "候補の窓中心からの時間（ms）",
        ),
    ):
        ax.plot(time, samples * 1000, lw=0.75, color="#27677b")
        peak_dbfs = 20 * np.log10(np.max(np.abs(samples.astype(np.float64))))
        ax.set_title(title, loc="left")
        ax.set_title(f"最大振幅 {peak_dbfs:.1f} dBFS", loc="right", fontsize=9)
        ax.set(xlim=(time[0], time[-1]), xlabel=xlabel, ylabel="振幅（mFS）")
    for ax in fig.axes:
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", lw=0.65, alpha=0.22)
    fig.suptitle(
        f"WASAPI 排他モード　要求ブロック長960標本のレベル確認{run}",
        x=0.085,
        y=0.975,
        ha="left",
        fontsize=15.5,
    )
    fig.text(
        0.085,
        0.077,
        f"上段の網掛けはスイープの出力設定（1〜11秒）。閾値は{THRESHOLD_DB:g} dB。"
        f"前無音に収まる窓の最大は{pre_score:.2f} dB。",
        size=9.2,
    )
    fig.text(
        0.085,
        0.037,
        "下段は縦軸の範囲を個別に設定。1 mFS = 0.001 FS。最大振幅は各表示区間内の標本ピーク。",
        size=9.2,
    )
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path, help="排他b960レベル確認のrawフォルダー")
    parser.add_argument(
        "--run", choices=("01", "02"), default="01", help="照合する取得回（既定01）"
    )
    parser.add_argument("--output", required=True, type=Path, help="新規のPNGファイル")
    args = parser.parse_args()
    session = Path(__file__).with_name(f"school-p63-exclusive-b960-{args.run}-session.json")
    y, x, meta = load_capture(args.raw, session)
    if (meta["wasapi_mode"], meta["sample_rate_hz"], y.size) != (
        "exclusive",
        48_000,
        720_000,
    ) or np.any(x[:48_000]):
        raise ValueError("48 kHz・前無音1秒の排他b960録音を指定してください")
    style = {
        "font.family": "sans-serif",
        "font.sans-serif": ["Noto Sans CJK JP", "Yu Gothic", "Meiryo", "DejaVu Sans"],
        "font.size": 10.5,
        "text.color": "#253b46",
        "axes.labelcolor": "#304855",
    }
    with mpl.rc_context(style):
        fig = comparison_figure(y, 48_000, run=args.run)
        with args.output.open("xb") as output:
            fig.savefig(output, format="png", dpi=175, facecolor="white")


if __name__ == "__main__":
    main()
