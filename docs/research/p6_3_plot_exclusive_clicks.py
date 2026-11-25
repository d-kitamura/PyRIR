"""WASAPI排他・共有のマイク録音を、共通色尺度のスペクトログラムと検出スコアで比較する。"""

import argparse
from pathlib import Path

import matplotlib as mpl
import numpy as np
from matplotlib.figure import Figure
from p6_3_exclusive_clicks import BAND_HZ, THRESHOLD_DB, event_groups, transient_score
from p6_3_exclusive_raw import load_capture
from scipy.signal import stft

SPECTROGRAM_FRAME = 512
SPECTROGRAM_HOP = 128
DISPLAY_GROUP = 4


def display_spectrum(recording, rate):
    """短い縦筋が縮小描画で消えないよう、隣接4フレームの最大振幅を表示する。"""
    frequency, times, spectrum = stft(
        recording.astype(np.float64),
        rate,
        window="hann",
        nperseg=SPECTROGRAM_FRAME,
        noverlap=SPECTROGRAM_FRAME - SPECTROGRAM_HOP,
        boundary=None,
        padded=False,
    )
    starts = np.arange(0, len(times), DISPLAY_GROUP)
    amplitude = np.maximum.reduceat(np.abs(spectrum), starts, axis=1)
    # 各列はSTFT窓中心の集約区間を表す。両端に実在しないゼロ埋め窓を描かない。
    half_hop = SPECTROGRAM_HOP / (2 * rate)
    time_edges = np.r_[times[starts] - half_hop, times[-1] + half_hop]
    half_bin = rate / (2 * SPECTROGRAM_FRAME)
    frequency_edges = np.r_[0, frequency[1:] - half_bin, rate / 2]
    return time_edges, frequency_edges, amplitude


def comparison_figure(exclusive, shared, rate=48_000, *, shared_title="共有モード　レベル確認03"):
    """同じ基準のマイク波形から、全時間区間の像と本解析と同一のイベント時刻を描く。"""
    if exclusive.shape != shared.shape or exclusive.ndim != 1 or exclusive.size != 15 * rate:
        raise ValueError("同じ長さの15秒のモノラル録音2本を指定してください")
    recordings = (exclusive, shared)
    spectra = [display_spectrum(y, rate) for y in recordings]
    # 両方に同じ0 dBを使う。個別の最大値への正規化は収録間のレベル差を消してしまう。
    reference = max(amplitude.max() for _, _, amplitude in spectra)
    if not np.isfinite(reference) or reference <= 0:
        raise ValueError("振幅の色尺度を定める有限な非ゼロ信号が必要です")

    fig = Figure(figsize=(10.2, 7.75))
    grid = fig.add_gridspec(
        3,
        2,
        left=0.085,
        right=0.90,
        bottom=0.16,
        top=0.89,
        width_ratios=[1, 0.019],
        height_ratios=[1, 1, 1],
        wspace=0.045,
        hspace=0.45,
    )
    top = fig.add_subplot(grid[0, 0])
    middle = fig.add_subplot(grid[1, 0], sharex=top)
    score_axis = fig.add_subplot(grid[2, 0], sharex=top)
    for ax, (time_edges, freq_edges, amplitude), title in zip(
        (top, middle),
        spectra,
        ("排他モード　レベル確認01", shared_title),
        strict=True,
    ):
        relative_db = 20 * np.log10(np.maximum(amplitude / reference, 1e-8))
        mesh = ax.pcolormesh(
            time_edges,
            freq_edges / 1000,
            relative_db,
            vmin=-78,
            vmax=0,
            cmap="magma",
            shading="flat",
            rasterized=True,
        )
        ax.set_title(title, loc="left")
        ax.set_ylabel("周波数（kHz）")
        ax.set_yticks([0, 6, 12, 18, 24])
        ax.tick_params(axis="x", labelbottom=False)
    cbar = fig.colorbar(mesh, cax=fig.add_subplot(grid[:2, 1]), extend="min")
    cbar.set_label("STFT相対振幅（dB）")

    # 検出はスペクトログラムの色・表示下限に依存しない。スイープ前後の無音区間も含める。
    for recording, name, color in (
        (shared, "共有", "#26748a"),
        (exclusive, "排他", "#ae5028"),
    ):
        times, scores = transient_score(recording, rate)
        groups = event_groups(times, scores, THRESHOLD_DB)
        score_axis.plot(
            times, scores, lw=0.55, alpha=0.85, color=color, label=f"{name}　{len(groups)}群"
        )
        score_axis.scatter(
            [group["time_s"] for group in groups],
            [group["score_db"] for group in groups],
            s=23,
            edgecolors=color,
            facecolors="none",
            zorder=4,
        )
    score_axis.axhline(
        THRESHOLD_DB, color="#535760", ls="--", lw=1, label=f"閾値　{THRESHOLD_DB:g} dB"
    )
    score_axis.set_title("周辺の同じ周波数に対する広帯域成分の上昇量", loc="left")
    score_axis.set_ylabel("スコア（dB）")
    score_axis.set_xlabel("各録音の先頭からの時間（秒）")
    score_axis.set_yticks([0, 10, 20, 30, 40])
    score_axis.set_xticks(np.arange(0, 16))
    score_axis.set_xlim(0, exclusive.size / rate)
    score_axis.legend(loc="upper right", frameon=False, fontsize=9)
    score_axis.grid(axis="y", alpha=0.24, lw=0.7)
    score_axis.spines[["right", "top"]].set_visible(False)
    fig.suptitle("WASAPI 排他・共有モードのマイク録音", x=0.085, y=0.975, ha="left", fontsize=16)
    fig.text(
        0.085,
        0.062,
        "上・中段の0 dBは2録音を通じた最大STFT振幅。Hann窓512標本、ホップ128標本、表示は連続4窓の最大値。",
        fontsize=9,
    )
    fig.text(
        0.085,
        0.031,
        f"下段は{BAND_HZ[0] // 1000}〜{BAND_HZ[1] // 1000} kHzの検出スコア。丸印は各群の最大値。"
        "スイープの出力設定は1〜11秒。",
        fontsize=9,
    )
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exclusive_raw", type=Path, help="排他レベル確認01のrawフォルダー")
    parser.add_argument(
        "shared_raw", type=Path, help="比較する共有録音のrawフォルダー（既定はレベル確認03）"
    )
    parser.add_argument(
        "--shared-after-restart",
        action="store_true",
        help="共有録音に排他録音と同日の再起動後レベル確認01を使う",
    )
    parser.add_argument("--output", type=Path, required=True, help="新しく保存するPNG")
    args = parser.parse_args()
    here = Path(__file__).parent
    exclusive, x_ex, ex = load_capture(
        args.exclusive_raw, here / "school-p63-exclusive-level-01-session.json"
    )
    # 照合する索引と図のラベルを一緒に選ぶ。rawフォルダーの名前から取得日は推定しない。
    if args.shared_after_restart:
        shared_index = "school-p63-shared-after-restart-01-session.json"
        shared_title = "共有モード　再起動後のレベル確認01（排他録音と同じ11月25日）"
    else:
        shared_index = "school-p63-level-03-session.json"
        shared_title = "共有モード　レベル確認03"
    shared, x_sh, sh = load_capture(args.shared_raw, here / shared_index)
    if (ex["sample_rate_hz"], sh["sample_rate_hz"]) != (48_000, 48_000) or not np.array_equal(
        x_ex, x_sh
    ):
        raise ValueError("同一の48 kHz励振に対する録音2本が必要です")
    style = {
        "font.family": "sans-serif",
        "font.sans-serif": ["Noto Sans CJK JP", "Yu Gothic", "Meiryo", "DejaVu Sans"],
        "font.size": 10.5,
        "text.color": "#253b46",
        "axes.labelcolor": "#304855",
        "axes.titlesize": 12,
    }
    with mpl.rc_context(style):
        figure = comparison_figure(exclusive, shared, shared_title=shared_title)
        with args.output.open("xb") as handle:
            figure.savefig(handle, format="png", dpi=175, facecolor="white")


if __name__ == "__main__":
    main()
