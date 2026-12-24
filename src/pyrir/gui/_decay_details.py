"""残響時間の数値と根拠を、元のIRの開始位置と対応付けて確認する。"""

import math
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QFont,
    QKeySequence,
    QShortcut,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
)

from pyrir._decay_models import BandDecay, DecayFit, NoiseEstimate, NoiseWindow, ReverberationResult

from ._decay_plot import in_observation, style_decay_axes
from ._plot_area import PlotArea
from .common import attach_help, help_topic, show_help
from .history import series_style


def band_name(hz: int) -> str:
    if not hz:
        return "広帯域"
    return f"{hz // 1000} kHz" if hz >= 1000 else f"{hz} Hz"


def cautions(result: ReverberationResult, band: BandDecay, fit: DecayFit) -> tuple[str, ...]:
    notes = band.estimate.warnings if band.estimate else ()
    return (*result.warnings, *notes, *fit.warnings)


def fit_summary(fit: DecayFit, notes: tuple[str, ...]) -> tuple[str, str]:
    if fit.time_s is None:
        return "—", "算出不可"
    return f"{fit.time_s:.3f} 秒", "※ 要確認" if notes else "算出済み"


def _percent(pct: float, limit: int | None = None) -> str:
    # 入力はすでに百分率。微小な差や許容幅を超えた差を丸めで隠さない。
    if 0 < pct < 0.01:
        return "0.01%未満"
    if limit is not None and pct > limit and round(pct, 2) == limit:
        return f"{limit}%超"
    return f"{pct:.2f}%"


def candidate_text(result: ReverberationResult, seconds: float) -> str:
    status = "不採用" if in_observation(result, seconds) else "観測範囲外・不採用"
    return f"交点候補　{seconds:.6f} 秒（{status}）"


def crossing_failure(result: ReverberationResult, estimate: NoiseEstimate) -> str:
    """3指標に共通する不成立理由を表と詳細でそろえる。候補時刻は通常の推定のもの。"""
    diagnostic = estimate.diagnostic
    lines = [f"T20・T30・T60　算出不可　{estimate.reason}"]
    if diagnostic is None:
        return lines[0]
    if diagnostic.detail:
        prefix = "通常　" if diagnostic.retry_detail else ""
        lines.append(prefix + diagnostic.detail)
    if diagnostic.candidate_s is not None:
        lines.append(candidate_text(result, diagnostic.candidate_s))
    if diagnostic.interval_s is not None:
        start, stop = diagnostic.interval_s
        name = "通常の区間" if diagnostic.retry_detail else "確認区間"
        lines.append(f"{name}　{start:.6f} ～ {stop:.6f} 秒")
    indices = diagnostic.point_indices
    if indices:
        # 大量の点が続く場合は代表点だけを掲載。図には全点を残す。
        if len(indices) > 3:
            lines.append(f"強い点が{len(indices)}か所あります。最も強い点を示します。")
            indices = (max(indices, key=lambda i: estimate.levels_db[i]),)
        for i in indices:
            point = f"強い点　{estimate.times_s[i]:.6f} 秒"
            if diagnostic.noise_power is not None and diagnostic.noise_power > 0:
                excess = estimate.levels_db[i] - 10 * math.log10(diagnostic.noise_power)
                point += f"　「雑音（仮）」との差 {excess:+.2f} dB"
            lines.append(point)
    if diagnostic.retry_detail:
        lines.append(f"\n低域の再推定　{diagnostic.retry_detail}")
        if diagnostic.retry_interval_s is not None:
            start, stop = diagnostic.retry_interval_s
            lines.append(f"再推定の区間　{start:.6f} ～ {stop:.6f} 秒")
            lines.append(
                "紫の斜線の中も、図の点は短い区間ごとの平均です。再推定では長めの区間で平均します。"
            )
    return "\n".join(lines)


def _noise_description(window: NoiseWindow) -> str:
    # 雑音図の縦軸は最も強い区間が基準。ここでは雑音の推定値との差を示す。
    shifts = ["±1 dB"]
    shifts.extend(f"{value:+.2f} dB" for value in window.check_bounds_db if abs(value) > 1)
    return (
        f"雑音を測った区間　{window.start_s:.6f} ～ {window.stop_s:.6f} 秒（終端を除く）\n"
        f"雑音の推定値との差　{window.lower_db:+.2f} ～ {window.upper_db:+.2f} dB"
        "（交点直後や薄緑の帯の外も含む）\n"
        f"試算で雑音の推定値を変えた幅　{'、'.join(shifts)}"
    )


def fit_description(result: ReverberationResult, band: BandDecay, fit: DecayFit) -> str:
    name = f"T{fit.width_db}" + ("（参考）" if fit.width_db == 60 else "")
    if fit.time_s is not None:
        rate = result.rate_hz
        # stopは含まない。直線を当てた最後の標本の時刻を示す。
        text = f"{name}　{fit.time_s:.3f} 秒　−5 ～ −{5 + fit.width_db} dB"
        # 注意の理由を試算の数値より前に置き、選んだ欄の「※」をすぐに確かめられるようにする。
        for note in cautions(result, band, fit):
            text += f"\n※ {note}"
        text += (
            f"\n回帰区間 {fit.start / rate:.6f} ～ {(fit.stop - 1) / rate:.6f} 秒　"
            f"直線の傾き {fit.slope_db_s:.2f} dB/秒\n"
            f"直線への近さ R² {fit.r_squared:.5f}　直線からのずれ（残差のRMS）{fit.residual_rms_db:.3f} dB\n"
            f"回帰終了時に残るエネルギーのうち補った割合　{100 * fit.tail_fraction:.3g}%"
        )
    else:
        text = f"{name}　—　{fit.reason}"
    if fit.noise_change_pct is not None:
        text += f"\n雑音の推定値を変えたときの時間の差　最大 {_percent(fit.noise_change_pct, 5)}"
    if fit.endpoint_change_pct is not None:
        text += f"\n積分の終端を変えたときの時間の差　最大 {_percent(fit.endpoint_change_pct, 5)}"
    if fit.post_energy_pct is not None:
        # 試算できない場合と、試算しても秒数が変わらなかった場合を区別する。
        change = (
            "算出できません"
            if fit.post_change_pct is None
            else f"最大 {_percent(fit.post_change_pct, 5)}（目安5%以下）"
        )
        text += f"\n交点後の響きを見積もり直したときの時間の差　{change}"
        portion = _percent(fit.post_energy_pct)
        text += (
            f"\n参考　交点後の成分の割合の試算　{portion}（回帰終了時のエネルギーを100%とした値）"
        )
    if fit.tail_change_pct is not None:
        change = _percent(fit.tail_change_pct)
        text += f"\n参考　補正せずに末尾まで積分したときの時間の差　{change}（判定には使いません）"
    return text


def _highlight_sections(info: QTextEdit) -> None:
    """コピーする数値と改行を保ち、各指標の見出しと注意を読み分けやすくする。"""
    paragraphs = QTextBlockFormat()
    paragraphs.setLineHeight(140, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
    cursor = QTextCursor(info.document())
    cursor.select(QTextCursor.SelectionType.Document)
    cursor.mergeBlockFormat(paragraphs)
    # 色は閲覧中にOSの高コントラスト設定が切り替わっても追随させる。
    heading = QTextCharFormat()
    heading.setFontWeight(QFont.Weight.Bold)
    warning = QTextCharFormat()
    warning.setFontWeight(QFont.Weight.DemiBold)
    block = info.document().begin()
    while block.isValid():
        line = block.text()
        if line.startswith(
            ("選択中　", "T20　", "T30　", "T60（参考）", "T20・T30・T60", "低域の再推定　", "※ ")
        ):
            cursor = QTextCursor(block)
            cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
            cursor.mergeCharFormat(warning if line.startswith("※ ") else heading)
        block = block.next()


class DecayDetails(QDialog):
    """計算を行った時点の開始候補を示す。表示用のFFT窓は参照しない。"""

    def __init__(
        self,
        parent,
        report: dict,
        result: ReverberationResult,
        band: BandDecay,
        index: int,
        width_db: int,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        letter, color = series_style(index)
        self.setWindowTitle(f"開始点と残響時間の詳細　{letter}　{Path(report['path']).name}")
        self.resize(880, 680)
        # 詳細は別ウィンドウなので、メイン画面のF1は届かない。
        shortcut = QShortcut(QKeySequence("F1"), self)
        shortcut.activated.connect(
            lambda: show_help(self, help_topic(QApplication.focusWidget()) or "decay-start")
        )
        layout = QVBoxLayout(self)
        chosen = next(fit for fit in band.curve.fits if fit.width_db == width_db)
        value, verdict = fit_summary(chosen, cautions(result, band, chosen))
        metric = f"T{width_db}" + ("（参考）" if width_db == 60 else "")
        heading = QLabel(
            f"{letter}　{band_name(band.band_hz)}　／　{metric}　　{value}　　{verdict}"
        )
        heading.setProperty("section", True)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        panes = QSplitter(Qt.Orientation.Vertical)
        panes.setChildrenCollapsible(False)
        layout.addWidget(panes, 1)
        graph = self.graph = PlotArea("残響解析の開始位置と時間波形", "decay-start")
        graph.gesture.single_line(True)
        graph.note.setObjectName("decayNote")
        panes.addWidget(graph)
        axes = graph.figure.subplots()
        start = result.start_lag_samples / result.rate_hz
        # 最初は到来の近傍。ドラッグ・縮小すると前後の元の標本も確認できる。
        from .results_data import visible_series

        extent = (start - 0.012, start + 0.030)
        wave = visible_series(report, "ir", extent)
        (trace,) = axes.plot(wave["x"], wave["y"], color=color, linewidth=1.1)
        axes.axvline(start, linestyle="--", color="#b42c52", label="解析開始")
        axes.set_xlim(extent)
        axes.set_xlabel("時間（I/O遅延を含む） [s]")
        axes.set_ylabel("振幅（相対値）")
        style_decay_axes(axes)
        axes.legend(prop=graph.plot_font(), loc="upper right").set_in_layout(False)
        graph.style_axes(axes)

        # 開始線には触れず、リセット時にも全長の縮小図でなく到来付近を描き直す。
        def redraw_wave():
            points = visible_series(report, "ir", axes.get_xlim())
            trace.set_data(points["x"], points["y"])

        graph.zoom.bind(axes, "ir", [])
        graph.zoom.changed.connect(redraw_wave)
        graph.note.setText(
            f"解析開始（赤い破線）　{start:.6f} 秒（{result.start_lag_samples:,} 標本）　"
            f"観測の最終時刻　{(result.stop_lag_samples - 1) / result.rate_hz:.6f} 秒"
        )
        info = QTextEdit()
        info.setReadOnly(True)
        info.setAccessibleName("残響時間の判定と回帰区間")
        attach_help(info, "decay-trials")
        lines = [f"{letter}　{band_name(band.band_hz)}　以下の時刻は赤い破線を0秒としています。"]
        if band.curve.corrected:
            lines.append(
                f"雑音との交点　{band.estimate.intersection_s:.6f} 秒　"
                f"開始時のエネルギーと交点後に補った分の比　{band.curve.margin_db:.1f} dB"
            )
        if not any(fit.time_s for fit in band.curve.fits):
            lines.extend(result.warnings)
            if band.estimate:
                lines.extend(band.estimate.warnings)
        if band.estimate and band.estimate.reason:
            lines.append(crossing_failure(result, band.estimate))
        else:
            # T60を開いたときも、他の2つの説明をスクロールせずに理由を読めるようにする。
            lines.append("選択中　" + fit_description(result, band, chosen))
            if any(fit.post_energy_pct is not None for fit in band.curve.fits):
                lines.append(
                    "交点後に響きがもっと残っていた場合を想定し、"
                    "交点後のエネルギーを試算値とその2倍に替えて、それぞれ残響時間を求めました。"
                )
            if band.estimate and band.estimate.window is not None:
                lines.append(_noise_description(band.estimate.window))
            t20, t30, _ = band.curve.fits
            if t20.time_s and t30.time_s:
                change = 100 * (t30.time_s / t20.time_s - 1)
                lines.append(f"T20を基準にしたT30の差　{change:+.1f}%")
            lines.extend(
                fit_description(result, band, fit) for fit in band.curve.fits if fit is not chosen
            )
        info.setPlainText("\n\n".join(lines))
        _highlight_sections(info)
        info.setObjectName("decayReasons")
        panes.addWidget(info)
        panes.setSizes([310, 280])
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("閉じる")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
