"""結果の図に共通する操作欄、キャンバスと注記。狭い画面では図の中だけをスクロールする。"""

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ._zoom import PlotZoom
from .common import attach_help, plot_font_path


class _PlotCanvas(FigureCanvasQTAgg):
    def sizeHint(self) -> QSize:
        # Qtが直前の描画寸法に縛られると、画面を縮めても軸と注記を収められない。
        return self.minimumSize()


class _PlotNote(QLabel):
    """表示点数の桁や解析方法で改行が変わっても、周波数応答の図を動かさない。"""

    _full = ""
    compact = ""

    def single_line(self, enabled):
        if enabled == (not self.wordWrap()):
            return
        self.setWordWrap(not enabled)
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored if enabled else QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Preferred,
        )
        if not enabled:
            self.setToolTip("")
            self.setAccessibleDescription("")
        self.setText(self._full)

    def setText(self, text):
        self._full = text
        if not self.wordWrap():
            self.setToolTip(text)
            self.setAccessibleDescription(text)
            metrics = self.fontMetrics()
            if self.compact and metrics.horizontalAdvance(text) > self.width():
                text = (
                    self.compact if metrics.horizontalAdvance(self.compact) <= self.width() else "ⓘ"
                )
            text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, self.width())
        super().setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.wordWrap():
            self.setText(self._full)


class PlotArea(QScrollArea):
    """波形とスペクトログラムで操作を統一し、表示範囲は別々に持つ。"""

    def __init__(self, name: str, topic: str):
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        plot = QWidget()
        plot.setObjectName("plotArea")
        self.setWidget(plot)
        layout = QVBoxLayout(plot)
        layout.setContentsMargins(0, 0, 0, 0)
        self.figure = Figure(figsize=(6, 3), layout="constrained")
        self.canvas = _PlotCanvas(self.figure)
        self.canvas.setMinimumHeight(220)
        self.canvas.setAccessibleName(name)
        self.zoom = PlotZoom(self.canvas)
        self.zoom_out = self._step_button(False)
        self.zoom_scale = QLabel("—")
        self.zoom_scale.setMinimumWidth(self.fontMetrics().horizontalAdvance("×1.25"))
        self.zoom_scale.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_scale.setToolTip("グラフを開いたときの横軸を基準にした表示倍率です。")
        self.zoom_in = self._step_button(True)
        self.reset_zoom = QPushButton(QIcon("pyrir:reset.svg"), "リセット")
        self.reset_zoom.setAccessibleName("ズームをリセット")
        self.reset_zoom.setObjectName("resetZoom")
        self.reset_zoom.setEnabled(False)
        self.reset_zoom.clicked.connect(self.zoom.reset)
        self.zoom.changed.connect(self.update_reset)
        self.zoom.axes_changed.connect(self.update_reset)
        attach_help(self, topic)
        attach_help(self.reset_zoom, "zoom-reset")
        self.tools = QHBoxLayout()
        self.gesture = _PlotNote()
        self.gesture.compact = "図の操作 ⓘ"
        self.gesture.setProperty("muted", True)
        self.gesture.setWordWrap(True)
        self.gesture.setText("ホイールで横軸を拡大・縮小　Ctrlで縦横同時　ドラッグで移動")
        self.tools.addWidget(self.gesture, 1)
        self.tools.addWidget(self.zoom_out)
        self.tools.addWidget(self.zoom_scale)
        self.tools.addWidget(self.zoom_in)
        self.tools.addWidget(self.reset_zoom)
        layout.addLayout(self.tools)
        layout.addWidget(self.canvas, 1)
        self.note = _PlotNote()
        self.note.setProperty("muted", True)
        self.note.setWordWrap(True)
        self.footer = QHBoxLayout()
        self.footer.addWidget(self.note, 1)
        layout.addLayout(self.footer)

    def _step_button(self, inward: bool) -> QPushButton:
        button = QPushButton()
        button.setProperty("compact", True)
        button.setIcon(QIcon("pyrir:zoomin.svg" if inward else "pyrir:zoomout.svg"))
        action = "拡大" if inward else "縮小"
        button.setAccessibleName("横軸を" + action)
        button.setToolTip(f"グラフの中央を基準に、横軸を{action}します。")
        attach_help(button, "plot")
        button.setEnabled(False)
        button.clicked.connect(lambda: self.zoom.step(inward))
        return button

    def update_reset(self):
        self.reset_zoom.setEnabled(self.zoom.active)
        self.zoom_in.setEnabled(self.zoom.can_step(True))
        self.zoom_out.setEnabled(self.zoom.can_step(False))
        scale = self.zoom.horizontal_scale
        self.zoom_scale.setText("—" if scale is None else f"×{scale:.3g}")
        self.zoom_scale.setAccessibleName("横軸の表示倍率 " + self.zoom_scale.text())

    def plot_font(self):
        return FontProperties(
            fname=str(plot_font_path()), size=max(10, self.font().pointSizeF() - 1)
        )

    def style_axes(self, axes):
        font = self.plot_font()
        for label in (
            axes.xaxis.label,
            axes.yaxis.label,
            axes.xaxis.get_offset_text(),
            axes.yaxis.get_offset_text(),
            *axes.get_xticklabels(),
            *axes.get_yticklabels(),
        ):
            label.set_fontproperties(font)
