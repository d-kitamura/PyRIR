"""WASAPIの排他01・同日共有01・排他02を取得順に並べ、同じ検出スコアで比較する。"""

import argparse
from pathlib import Path

import matplotlib as mpl
import numpy as np
from matplotlib.figure import Figure
from p6_3_exclusive_clicks import (
    SHARED_RESTART_SESSION,
    THRESHOLD_DB,
    event_groups,
    transient_score,
)
from p6_3_exclusive_raw import load_capture

HERE = Path(__file__).parent
TRIALS = (
    ("排他01", "exclusive", HERE / "school-p63-exclusive-level-01-session.json"),
    ("共有01", "shared", SHARED_RESTART_SESSION),
    ("排他02", "exclusive", HERE / "school-p63-exclusive-level-02-session.json"),
)


def comparison_figure(raw_dirs):
    """索引の識別子と励振を照合し、各15秒のスコアをその録音自身の開始時刻から描く。"""
    fig = Figure(figsize=(9.9, 6.25))
    axes = fig.subplots(3, sharex=True, sharey=True)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.85, bottom=0.18, hspace=0.46)
    first_excitation = None
    for ax, raw, (title, mode, session) in zip(axes, raw_dirs, TRIALS, strict=True):
        y, x, meta = load_capture(raw, session)
        if first_excitation is None:
            first_excitation = x
        if (
            meta["wasapi_mode"] != mode
            or meta["sample_rate_hz"] != 48000
            or y.size != 720000
            or not np.array_equal(x, first_excitation)
        ):
            raise ValueError("各試行のモード・収録長・実励振を確認してください")

        # 同じ取得波形に対する従来の判定を再使用する。各回の波形や検出時刻は整列しない。
        times, scores = transient_score(y, meta["sample_rate_hz"])
        groups = event_groups(times, scores)
        color = "#ae5028" if mode == "exclusive" else "#26748a"
        ax.axvspan(1, 11, color="#e9eef2", alpha=0.75, linewidth=0)
        ax.axhline(THRESHOLD_DB, color="#4d5961", ls="--", lw=0.95)
        ax.plot(times, scores, color=color, lw=0.62)
        ax.scatter(
            [g["time_s"] for g in groups],
            [g["score_db"] for g in groups],
            s=25,
            facecolors="none",
            edgecolors=color,
            zorder=3,
        )
        ax.set_title(title, loc="left", fontweight="semibold")
        ax.set_title(f"{len(groups)}群　最大 {scores.max():.2f} dB", loc="right", fontsize=10)
        ax.grid(axis="y", alpha=0.22, lw=0.65)
        ax.spines[["top", "right"]].set_visible(False)
    axes[-1].set(xlim=(0, 15), xticks=np.arange(16), xlabel="各録音の先頭からの時間（秒）")
    axes[1].set_ylabel("周辺に対する上昇量（dB）")
    fig.suptitle("11月25日　排他・共有・排他のマイク録音", x=0.09, y=0.976, ha="left", fontsize=16)
    fig.text(
        0.09,
        0.062,
        f"網掛けはスイープの出力設定（1〜11秒）。破線は3〜15 kHzの検出閾値 {THRESHOLD_DB:g} dB、"
        "丸印は閾値に達した各群の最大値。",
        size=9.3,
    )
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exclusive01", type=Path, help="排他01のrawフォルダー")
    parser.add_argument("shared01", type=Path, help="再起動後の同日共有01のrawフォルダー")
    parser.add_argument("exclusive02", type=Path, help="排他02のrawフォルダー")
    parser.add_argument("--output", type=Path, required=True, help="新規のPNGファイル")
    args = parser.parse_args()
    style = {
        "font.family": "sans-serif",
        "font.sans-serif": ["Noto Sans CJK JP", "Yu Gothic", "Meiryo", "DejaVu Sans"],
        "font.size": 10.5,
        "text.color": "#253b46",
        "axes.labelcolor": "#304855",
    }
    with mpl.rc_context(style):
        fig = comparison_figure((args.exclusive01, args.shared01, args.exclusive02))
        with args.output.open("xb") as output:
            fig.savefig(output, format="png", dpi=175, facecolor="white")


if __name__ == "__main__":
    main()
