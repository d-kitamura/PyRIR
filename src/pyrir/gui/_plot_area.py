"""結果の図に共通する操作欄、キャンバスと注記。狭い画面では図の中だけをスクロールする。"""

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ._zoom import PlotZoom
from .common import attach_help, plot_font_path


class _PlotCanvas(FigureCanvasQTAgg):
    def sizeHint(self) -> QSize:
        # Qtが直前の描画寸法に縛られると、画面を縮めても軸と注記を収められない。
        return self.minimumSize()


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
        self.reset_zoom = QPushButton("ズームをリセット")
        self.reset_zoom.setObjectName("resetZoom")
        self.reset_zoom.setEnabled(False)
        self.reset_zoom.clicked.connect(self.zoom.reset)
        self.zoom.changed.connect(self.update_reset)
        attach_help(self, topic)
        attach_help(self.reset_zoom, "plot")
        tools = QHBoxLayout()
        gesture = QLabel("ホイールで横軸を拡大・縮小　Ctrlで縦横同時　ドラッグで移動")
        gesture.setProperty("muted", True)
        gesture.setWordWrap(True)
        tools.addWidget(gesture, 1)
        tools.addWidget(self.reset_zoom)
        layout.addLayout(tools)
        layout.addWidget(self.canvas, 1)
        self.note = QLabel()
        self.note.setProperty("muted", True)
        self.note.setWordWrap(True)
        self.footer = QHBoxLayout()
        self.footer.addWidget(self.note, 1)
        layout.addLayout(self.footer)

    def update_reset(self):
        self.reset_zoom.setEnabled(self.zoom.active)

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
