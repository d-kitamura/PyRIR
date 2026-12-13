"""残響時間の数値と根拠を、元のIRの開始位置と対応付けて確認する。"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextEdit, QVBoxLayout

from pyrir._decay_models import BandDecay, DecayFit, ReverberationResult

from ._plot_area import PlotArea
from .history import series_style


def band_name(hz: int) -> str:
    if not hz:
        return "広帯域"
    return f"{hz // 1000} kHz" if hz >= 1000 else f"{hz} Hz"


def cautions(result: ReverberationResult, band: BandDecay, fit: DecayFit) -> tuple[str, ...]:
    notes = band.estimate.warnings if band.estimate else ()
    return (*result.warnings, *notes, *fit.warnings)


def fit_description(result: ReverberationResult, band: BandDecay, fit: DecayFit) -> str:
    name = f"T{fit.width_db}" + ("（参考）" if fit.width_db == 60 else "")
    if fit.time_s is None:
        return f"{name}　—　{fit.reason}"
    rate = result.rate_hz
    # stopは含まない。直線を当てた最後の標本の時刻を示す。
    text = (
        f"{name}　{fit.time_s:.3f} 秒　−5 ～ −{5 + fit.width_db} dB\n"
        f"回帰区間 {fit.start / rate:.6f} ～ {(fit.stop - 1) / rate:.6f} 秒　"
        f"傾き {fit.slope_db_s:.2f} dB/秒　R² {fit.r_squared:.5f}\n"
        f"残差のRMS {fit.residual_rms_db:.3f} dB　"
        f"回帰終了時に残るエネルギーのうち補った割合 {100 * fit.tail_fraction:.3g}%"
    )
    notes = cautions(result, band, fit)
    return text + ("\n要確認　" + " ".join(notes) if notes else "")


class DecayDetails(QDialog):
    """計算を行った時点の開始候補を示す。表示用のFFT窓は参照しない。"""

    def __init__(
        self, parent, report: dict, result: ReverberationResult, band: BandDecay, index: int
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        letter, color = series_style(index)
        self.setWindowTitle(f"開始点と残響時間の詳細　{letter}　{Path(report['path']).name}")
        self.resize(830, 680)
        layout = QVBoxLayout(self)
        graph = self.graph = PlotArea("残響解析の開始位置と時間波形", "p61")
        layout.addWidget(graph, 3)
        axes = graph.figure.subplots()
        start = result.start_lag_samples / result.rate_hz
        # 最初は到来の近傍。ドラッグ・縮小すると前後の元の標本も確認できる。
        from .results_data import visible_series

        extent = (start - 0.012, start + 0.030)
        wave = visible_series(report, "ir", extent)
        (trace,) = axes.plot(wave["x"], wave["y"], color=color, linewidth=1.1)
        axes.axvline(start, linestyle="--", color="#b42c52", label="解析開始")
        axes.set_xlim(extent)
        axes.set_xlabel("未補正ラグ [s]")
        axes.set_ylabel("相対IR係数")
        axes.grid(True, alpha=0.6, color="#c5d7e3")
        axes.legend(prop=graph.plot_font(), loc="upper right").set_in_layout(False)
        graph.style_axes(axes)

        # 開始線には触れず、リセット時にも全長の縮小図でなく到来付近を描き直す。
        def redraw_wave():
            points = visible_series(report, "ir", axes.get_xlim())
            trace.set_data(points["x"], points["y"])

        graph.zoom.bind(axes, "ir", [])
        graph.zoom.changed.connect(redraw_wave)
        graph.note.setText(
            f"解析開始　{start:.6f} 秒（{result.start_lag_samples:,} 標本）　"
            f"観測上限　{(result.stop_lag_samples - 1) / result.rate_hz:.6f} 秒"
        )
        info = QTextEdit()
        info.setReadOnly(True)
        info.setAccessibleName("残響時間の判定と回帰区間")
        lines = [f"{letter}　{band_name(band.band_hz)}　以下の時刻は解析開始からの秒数です。"]
        if band.curve.corrected:
            lines.append(
                f"雑音との交点　{band.estimate.intersection_s:.6f} 秒　"
                f"開始時のエネルギーと末尾の補完量の比　{band.curve.margin_db:.1f} dB"
            )
        t20, t30, _ = band.curve.fits
        if t20.time_s and t30.time_s:
            change = 100 * (t30.time_s / t20.time_s - 1)
            lines.append(f"T20を基準にしたT30の差　{change:+.1f}%")
        if not any(fit.time_s for fit in band.curve.fits):
            lines.extend(result.warnings)
            if band.estimate:
                lines.extend(band.estimate.warnings)
        lines.extend(fit_description(result, band, fit) for fit in band.curve.fits)
        info.setPlainText("\n\n".join(lines))
        layout.addWidget(info, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("閉じる")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
