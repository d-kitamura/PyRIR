"""取得側が集計した短い区間のレベルと、開始以降の最大値・クリップ候補を表示する。"""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .common import attach_help, help_button

# 目盛りの端で切るのは棒の長さだけ。低レベルの入力も無音と区別して数値を残す。
_FLOOR_DBFS = -72


def _position(dbfs: float, width: int) -> int:
    ratio = (dbfs - _FLOOR_DBFS) / -_FLOOR_DBFS
    return round(width * min(1.0, max(0.0, ratio)))


def _level_text(dbfs: float | None) -> str:
    return "無音" if dbfs is None else f"{dbfs:z.1f} dBFS"


class _Bar(QWidget):
    """横軸はdBFSの等間隔。ハイコントラストでもOSが指定する色を使う。"""

    def __init__(self, parent: QWidget, *, rms: bool = False):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._rms = rms
        self.level_dbfs: float | None = None
        self.maximum_dbfs: float | None = None

    def sizeHint(self) -> QSize:
        return QSize(200, max(20, self.fontMetrics().height()))

    def set_level(self, dbfs: float | None) -> None:
        self.level_dbfs = dbfs
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        width = self.width()
        filled = _position(self.level_dbfs, width) if self.level_dbfs is not None else 0
        with QPainter(self) as painter:
            height = self.height()
            palette = self.palette()
            ink = palette.highlight().color()
            # 共通テーマを使うときだけRMSの青を少し明るくする。高コントラスト
            # ではアプリのスタイルシートが外れ、OSの強調色をそのまま使う。
            if self._rms and QApplication.instance().styleSheet():
                ink = ink.lighter(125)
            painter.fillRect(self.rect(), palette.alternateBase())
            painter.fillRect(0, 0, filled, height, ink)
            # 目盛りの数字は下にまとめ、棒の中では区切り線だけを引く。
            for dbfs in range(_FLOOR_DBFS + 12, 0, 12):
                x = _position(dbfs, width)
                color = palette.highlightedText() if x < filled else palette.placeholderText()
                painter.fillRect(x, 0, 1, height, color)
            # 上限は右端で示す。下限に届かない間は、空の棒に目印だけを出さない。
            if self.maximum_dbfs is not None and self.maximum_dbfs >= _FLOOR_DBFS:
                x = min(width - 3, max(0, _position(self.maximum_dbfs, width) - 1))
                painter.fillRect(x - 1, 0, 5, height, palette.base())
                painter.fillRect(x, 0, 3, height, palette.text())


class _Scale(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(200, self.fontMetrics().height())

    def paintEvent(self, event: QPaintEvent) -> None:
        metrics = self.fontMetrics()
        # 狭いときは刻みを間引き、端のラベルを内側に寄せる。
        step = 12 if self.width() >= 12 * metrics.horizontalAdvance("-72") else 24
        with QPainter(self) as painter:
            painter.setPen(self.palette().windowText().color())
            for dbfs in range(_FLOOR_DBFS, 1, step):
                label = str(dbfs)
                width = metrics.horizontalAdvance(label)
                center = _position(dbfs, self.width())
                x = max(0, min(center - width // 2, self.width() - width))
                painter.drawText(x, metrics.ascent(), label)


class _Channel(QGroupBox):
    """現在値と、停止後にも残す集計結果を分ける。"""

    def __init__(self, title: str):
        super().__init__(title)
        grid = QGridLayout(self)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self.peak = QLabel()
        self.rms = QLabel()
        self.peak_bar = _Bar(self)
        self.rms_bar = _Bar(self, rms=True)
        for row, (name, value, bar) in enumerate(
            (("ピーク", self.peak, self.peak_bar), ("RMS", self.rms, self.rms_bar))
        ):
            value.setAccessibleDescription(f"{title}の{name}")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value.setMinimumWidth(value.fontMetrics().horizontalAdvance("-888.8 dBFS"))
            grid.addWidget(QLabel(name), row, 0)
            grid.addWidget(bar, row, 1)
            grid.addWidget(value, row, 2)
        grid.addWidget(_Scale(self), 2, 1)
        summary = QHBoxLayout()
        self.maximum = QLabel()
        self.clipping = QLabel()
        summary.addWidget(self.maximum)
        summary.addStretch()
        summary.addWidget(self.clipping)
        grid.addLayout(summary, 3, 0, 1, 3)

    def show_current(self, levels: dict | None, *, stopped: bool = False) -> None:
        available = levels is not None and levels["state"] != "missing"
        placeholder = "停止中" if stopped else "未取得"
        for field, label, bar in (
            ("peak_dbfs", self.peak, self.peak_bar),
            ("rms_dbfs", self.rms, self.rms_bar),
        ):
            dbfs = levels[field] if available else None
            bar.set_level(dbfs)
            label.setText(_level_text(dbfs) if available else placeholder)

    def show_summary(self, levels: dict | None) -> None:
        if levels and levels["state"] != "missing":
            self.peak_bar.maximum_dbfs = levels["max_peak_dbfs"]
            maximum = _level_text(levels["max_peak_dbfs"])
            count = levels["clip_count"]
            clips = f"{count:,} 標本"
        else:
            self.peak_bar.maximum_dbfs = None
            maximum = clips = "未取得"
            count = 0
        self.peak_bar.update()
        self.maximum.setText(f"開始後の最大ピーク（太線）　{maximum}")
        attention = count > 0
        self.clipping.setText(("注意　" if attention else "") + f"クリップ候補　{clips}")
        if attention != bool(self.clipping.property("attention")):
            self.clipping.setProperty("attention", attention)
            self.clipping.style().unpolish(self.clipping)
            self.clipping.style().polish(self.clipping)


class MonitorPanel(QWidget):
    """開始・停止を要求し、実際の機器の解放を待ってから次の開始を許す。"""

    start_requested = Signal(bool)
    stop_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("レベルモニター")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.silent = QPushButton("無音で開始")
        self.silent.setProperty("primary", True)
        self.repeat = QPushButton("測定信号を反復（音が出ます）")
        self.stop = QPushButton("モニター停止")
        self.stop.setProperty("danger", True)
        self.silent.clicked.connect(lambda: self.start_requested.emit(False))
        self.repeat.clicked.connect(lambda: self.start_requested.emit(True))
        self.stop.clicked.connect(self.stop_requested)
        controls = QHBoxLayout()
        for button, topic in ((self.silent, "monitor"), (self.repeat, "monitor-repeat")):
            attach_help(button, topic)
            controls.addWidget(button, 1)
            controls.addWidget(help_button(button, topic))
            controls.addSpacing(8)
        attach_help(self.stop, "stop")
        controls.addWidget(self.stop)
        layout.addLayout(controls)

        self.input = _Channel("入力　機器から受け取った信号")
        self.output = _Channel("出力　アプリが機器へ送る信号")
        layout.addWidget(self.input)
        layout.addWidget(self.output)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setProperty("attention", True)
        layout.addWidget(self.warning)
        legend = QHBoxLayout()
        note = QLabel(
            "約0.1秒ごとのデジタル値（dBFS）です。音圧は分かりません。"
            "クリップ候補は開始からの合計です。"
        )
        note.setProperty("muted", True)
        note.setWordWrap(True)
        legend.addWidget(note, 1)
        legend.addWidget(help_button(self, "p56"))
        layout.addLayout(legend)
        self.reset()

    def reset(self) -> None:
        self._running = False
        self.silent.setEnabled(True)
        self.repeat.setEnabled(True)
        self.stop.setEnabled(False)
        self.status.setText(
            "まずは無音で入力を確認できます。音を出す前に機器の音量を下げてください。"
        )
        for channel in (self.input, self.output):
            channel.show_current(None)
            channel.show_summary(None)
        self.warning.hide()

    def begin(self, repeat: bool) -> None:
        self.reset()
        self._running = True
        self.stop.setEnabled(True)
        if self.silent.hasFocus() or self.repeat.hasFocus():
            self.stop.setFocus()
        self.silent.setEnabled(False)
        self.repeat.setEnabled(False)
        self.status.setText(
            "停止するまで、前後の無音を含めて測定信号を繰り返し再生します。"
            if repeat
            else "出力を無音にして入力を確認します。"
        )

    def update_levels(self, report: dict) -> None:
        # 停止要求後にキューから届いた現在値で、動作中の表示に戻さない。
        if self._running:
            self.input.show_current(report["input"])
            self.output.show_current(report["output"])
            self._show_summary(report)

    def _show_summary(self, report: dict) -> None:
        self.input.show_summary(report["input"])
        self.output.show_summary(report["output"])
        targets = []
        if report["input"]["clip_count"]:
            targets.append("機器の入力ゲイン")
        if report["output"]["clip_count"]:
            targets.append("測定信号の出力レベル")
        self.warning.setVisible(bool(targets))
        if targets:
            self.warning.setText(
                f"停止した状態で{'と'.join(targets)}を下げて、もう一度確認してください。"
            )

    def stopping(self) -> None:
        self._running = False
        self.stop.setEnabled(False)
        self.status.setText("モニターを停止しています。")
        for channel in (self.input, self.output):
            channel.show_current(None, stopped=True)

    def finish(self, report: dict | None = None, *, error: str = "") -> None:
        self.stopping()
        if error:
            self.status.setText(f"{error}\n最大ピークとクリップ候補は最後の表示更新までの値です。")
        else:
            # 正常停止時の最終集計には、表示更新の後に届いた端数も含む。
            if report:
                self._show_summary(report)
            self.status.setText(
                "停止しました。本測定を始めるには、「測定条件」に戻って設定を確認してください。"
            )
        self.silent.setEnabled(True)
        self.repeat.setEnabled(True)
