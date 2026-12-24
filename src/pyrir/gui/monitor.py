"""取得側が集計した短い区間のレベルと、開始以降の最大値・クリップ候補を表示する。"""

from PySide6.QtCore import QElapsedTimer, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from ._layout import card
from .common import add_state_label, attach_help, help_button

# 目盛りの端で切るのは棒の長さだけ。低レベルの入力も無音と区別して数値を残す。
_FLOOR_DBFS = -72

# 時間で段階を推測しない。起動以降は子プロセスから届いた作業だけを表示する。
_STARTUP = {
    "launch": ("起動", "音声処理を起動しています。"),
    "signal": ("測定信号", "測定信号を準備しています。"),
    "devices": ("機器の確認", "選んだ機器と入出力の設定を確認しています。"),
    "open": ("接続", "オーディオ機器に接続しています。"),
    "start": ("入出力の開始", "音声の入出力を開始しています。"),
    "samples": ("初回の集計", "最初のレベルを集計しています。"),
}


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
        rows = (
            (
                "ピーク",
                self.peak,
                self.peak_bar,
                "約0.1秒間で最も大きかった信号の振幅です。太線は開始後の最大ピークです。",
            ),
            ("RMS", self.rms, self.rms_bar, "約0.1秒間の信号全体の強さを表す実効値です。"),
        )
        for row, (name, value, bar, hint) in enumerate(rows):
            label = QLabel(name)
            for part in (label, value, bar):
                part.setToolTip(hint)
            value.setAccessibleDescription(f"{title}の{name}。{hint}")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value.setMinimumWidth(value.fontMetrics().horizontalAdvance("-888.8 dBFS"))
            grid.addWidget(label, row, 0)
            grid.addWidget(bar, row, 1)
            grid.addWidget(value, row, 2)
        grid.addWidget(_Scale(self), 2, 1)
        summary = QHBoxLayout()
        self.maximum = QLabel()
        self.clipping = QLabel()
        self.clipping.setToolTip(
            "開始後、信号が−0.1 dBFS以上になった標本の合計です。"
            "数が増えるときは音がひずんでいる可能性があります。"
        )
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
    notice_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("レベルモニター")
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.columns.setContentsMargins(0, 0, 0, 0)
        self.columns.setSpacing(16)
        meters, readings, meter_title = card("入出力レベル")
        self.clear_display = QPushButton(QIcon("pyrir:reset.svg"), "表示をリセット")
        self.clear_display.setProperty("link", True)
        self.clear_display.setToolTip("停止後の最大ピークとクリップ候補の表示を消します。")
        attach_help(self.clear_display, "p56")
        self.clear_display.clicked.connect(self.reset)
        meter_title.addStretch()
        meter_title.addWidget(self.clear_display)
        controls_panel, layout, title = card("レベルモニター")
        title.addStretch()
        self.columns.addWidget(meters, 6, Qt.AlignmentFlag.AlignTop)
        self.columns.addWidget(controls_panel, 5, Qt.AlignmentFlag.AlignTop)
        self.signal_description = QLabel()
        self.signal_description.setWordWrap(True)
        self.signal_description.setProperty("muted", True)
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._update_elapsed)
        self._steps: dict[str, int] = {}
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.state = add_state_label(title, "monitorState")
        layout.addWidget(self.status)
        layout.addWidget(self.signal_description)

        self.silent = QPushButton("無音で開始")
        self.silent.setProperty("primary", True)
        self.repeat = QPushButton("測定信号を反復（音が出ます）")
        self.stop = QPushButton("モニター停止")
        self.stop.setProperty("danger", True)
        for button in (self.silent, self.repeat, self.stop):
            button.setMinimumHeight(41)
        self.silent.clicked.connect(lambda: self.start_requested.emit(False))
        self.repeat.clicked.connect(lambda: self.start_requested.emit(True))
        self.stop.clicked.connect(self.stop_requested)
        for button, topic in ((self.silent, "monitor"), (self.repeat, "monitor-repeat")):
            controls = QHBoxLayout()
            attach_help(button, topic)
            controls.addWidget(button, 1)
            controls.addWidget(help_button(button, topic))
            layout.addLayout(controls)
        attach_help(self.stop, "monitor-stop")
        layout.addWidget(self.stop)

        self.input = _Channel("入力　機器から受け取った信号")
        self.output = _Channel("出力　アプリが機器へ送る信号")
        readings.addWidget(self.input)
        readings.addWidget(self.output)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setProperty("attention", True)
        layout.addWidget(self.warning)
        legend = QHBoxLayout()
        note = QLabel(
            "約0.1秒ごとの信号の強さ（dBFS）を表示します。音圧は測れません。"
            "クリップ候補は開始からの合計です。"
        )
        note.setProperty("muted", True)
        note.setWordWrap(True)
        legend.addWidget(note, 1)
        legend.addWidget(help_button(self, "p56"))
        readings.addLayout(legend)
        self.timing = QLabel()
        self.timing.setToolTip(
            "開始ボタンを押してから最初の値が届くまでの時間です。"
            "録音や再生の遅れを測った値ではありません。"
        )
        self.timing.setProperty("muted", True)
        self.timing.setWordWrap(True)
        self.timing.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.timing)
        self.reset()

    def resizeEvent(self, event):
        if self.width() < 64 * self.fontMetrics().horizontalAdvance("測"):
            self.columns.setDirection(QBoxLayout.Direction.TopToBottom)
        else:
            self.columns.setDirection(QBoxLayout.Direction.LeftToRight)
        super().resizeEvent(event)

    def reset(self) -> None:
        self._running = False
        self.clear_display.setEnabled(False)
        self._timer.stop()
        self._steps.clear()
        self.timing.clear()
        self.timing.hide()
        self.state.setText("開始前")
        self.silent.setEnabled(True)
        self.repeat.setEnabled(True)
        self.stop.setEnabled(False)
        self.status.setText(
            "まず「無音で開始」で入力を確認します。測定音を出す前に、機器の音量を下げてください。"
        )
        for channel in (self.input, self.output):
            channel.show_current(None)
            channel.show_summary(None)
        self.warning.hide()

    def begin(self, repeat: bool) -> None:
        self.reset()
        self._running = True
        self._repeat = repeat
        self._clock.start()
        self._timer.start(1000)
        self._update_elapsed()
        self.preparing("launch")
        self._notice("準備中")
        self.stop.setEnabled(True)
        if self.silent.hasFocus() or self.repeat.hasFocus():
            self.stop.setFocus()
        self.silent.setEnabled(False)
        self.repeat.setEnabled(False)

    def _notice(self, state: str) -> None:
        # ほかの画面に移っても、反復による音出しの予告と停止方法を残す。
        mode = "測定信号を反復（音が出ます）" if self._repeat else "出力は無音"
        self.notice_changed.emit(f"レベルモニター　{state}　{mode}　「停止」または Esc で終了")

    def _update_elapsed(self) -> None:
        if self._timer.isActive():
            self.state.setText(f"準備中　{self._clock.elapsed() // 1000}秒経過")

    def preparing(self, stage: str) -> None:
        if not self._timer.isActive() or stage not in _STARTUP:
            return
        self._steps[stage] = 0 if stage == "launch" else self._clock.elapsed()
        mode = "測定信号を反復します（音が出ます）。" if self._repeat else "出力は無音です。"
        self.status.setText(_STARTUP[stage][1] + mode)

    def _first_levels(self) -> None:
        self._timer.stop()
        elapsed = self._clock.elapsed()
        # 画面で通知を受けた時刻の差。通信や描画待ちも含み、機器の遅延値ではない。
        steps = list(self._steps.items())
        ends = [start for _, start in steps[1:]] + [elapsed]
        # 狭い画面でも項目名と秒数が離れないよう、接続の前で行を分ける。
        lines = [f"初回表示までの目安　{elapsed / 1000:.2f}秒"]
        parts = []
        for (key, start), end in zip(steps, ends, strict=True):
            if key == "open":
                lines.append(" ／ ".join(parts))
                parts = []
            parts.append(f"{_STARTUP[key][0]} {(end - start) / 1000:.2f}秒")
        lines.append(" ／ ".join(parts))
        self.timing.setText("\n".join(lines))
        self.state.setText("動作中")
        self.status.setText(
            "停止するまで、前後の無音を含めて測定信号を繰り返し再生します。"
            if self._repeat
            else "出力は無音です。マイクに向かって話し、声に合わせて入力の棒が動くか確認してください。"
        )
        self._notice("動作中")

    def update_levels(self, report: dict) -> None:
        # 停止要求後にキューから届いた現在値で、動作中の表示に戻さない。
        if self._running:
            if self._timer.isActive() and report["input"]["state"] != "missing":
                self._first_levels()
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
                f"モニターを止めてから{'と'.join(targets)}を下げ、もう一度確認してください。"
            )

    def stopping(self) -> None:
        self._running = False
        self._timer.stop()
        self.state.setText("終了処理中")
        self.stop.setEnabled(False)
        self.status.setText("モニターを停止しています。")
        for channel in (self.input, self.output):
            channel.show_current(None, stopped=True)

    def finish(self, report: dict | None = None, *, error: str = "") -> None:
        self.stopping()
        self.state.setText("中断" if error else "停止中")
        self.timing.setVisible(bool(self.timing.text()))
        if error:
            self.status.setText(f"{error}\n最大ピークとクリップ候補は最後の表示更新までの値です。")
        else:
            # 正常停止時の最終集計には、表示更新の後に届いた端数も含む。
            if report:
                self._show_summary(report)
            self.status.setText(
                "録音は保存していません。本測定を始めるには「測定条件」に戻ってください。"
            )
        self.silent.setEnabled(True)
        self.repeat.setEnabled(True)
        # 動作中の最大ピークとクリップ回数は音声処理側の集計をそのまま残す。
        self.clear_display.setEnabled(True)
