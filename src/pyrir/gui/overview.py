"""全スイープの録音時間を図で、平坦帯域を数値で表示する。"""

import math

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QBrush, QPainter, QPaintEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from pyrir.config import MeasurementConfig


def _duration(seconds: float) -> str:
    """短い区間も指数表記を避けて読めるようにする。"""
    if 0 < seconds < 0.001:
        return f"{seconds * 1000:g} ms"
    return f"{seconds:g} 秒"


def _silence(painter: QPainter, rect: QRect, widget: QWidget) -> None:
    palette = widget.palette()
    painter.fillRect(rect, palette.alternateBase())
    painter.save()
    painter.setOpacity(0.32)
    painter.fillRect(rect, QBrush(palette.highlight().color(), Qt.BrushStyle.BDiagPattern))
    painter.restore()


class _Key(QLabel):
    """図の塗り分けを凡例にも使う。"""

    def __init__(self, label: str, *, silent: bool = False):
        super().__init__(label)
        self.setContentsMargins(19, 0, 0, 0)
        self._silent = silent
        self.setProperty("muted", True)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        with QPainter(self) as painter:
            swatch = QRect(0, (self.height() - 10) // 2, 13, 10)
            if self._silent:
                _silence(painter, swatch, self)
            else:
                painter.fillRect(swatch, self.palette().highlight())


class _RecordingTimeline(QWidget):
    """前後の無音を含めた全録音区間。左端は録音開始、右端は録音終了。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("本測定の録音時間（秒）")
        self.setToolTip("スイープの再生区間を示す模式図です。斜線の間は音を出さずに録音します。")
        self.repetitions = 0
        self.total_seconds = 0.0
        self._span: tuple[float, float] | None = None

    def sizeHint(self) -> QSize:
        return QSize(140, self._bar_height() + self.fontMetrics().height() + 12)

    def _bar_height(self) -> int:
        return max(44, self.fontMetrics().height() * 2)

    def set_config(self, config: MeasurementConfig | None, repetitions: int | None) -> None:
        if config is None or repetitions is None or repetitions < 1:
            self._span = None
            self.repetitions = 0
            self.total_seconds = 0.0
            self.setAccessibleDescription("")
            self.hide()
            return

        counts = config.sample_counts()
        rate = config.sample_rate_hz
        before = counts.pre_silence_samples
        sweep = counts.sweep_samples
        after = counts.post_silence_samples
        period = counts.total_samples
        # 1回の各区間を標本数に丸めてから繰り返す。フェードはスイープに含まれる。
        self._span = (before / period, (before + sweep) / period)
        self.repetitions = repetitions
        self.total_seconds = period * repetitions / rate
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance(f"0 秒    {self._end_label()}"))
        self.setAccessibleDescription(
            f"再生前の無音 {_duration(before / rate)}。スイープ {_duration(sweep / rate)}。"
            f"再生後の録音 {_duration(after / rate)}。{repetitions}回、合計 {self._end_label()}。"
        )
        self.show()
        self.update()

    def _end_label(self) -> str:
        return f"{self.total_seconds:.10g} 秒"

    def _draw_sweeps(self, painter: QPainter, height: int) -> None:
        if self._span is None:
            return
        width = self.width()
        color = self.palette().highlight().color()
        track = QRect(0, 0, width, height)
        _silence(painter, track, self)
        start, stop = self._span
        # 1周期が1画素より短い場合は全周期の有音割合を濃さで示す。
        # 入力途中に極端な回数が指定されても、描画の反復回数は画面幅まで。
        if self.repetitions > width:
            painter.setOpacity(stop - start)
            painter.fillRect(track, color)
            painter.setOpacity(1.0)
        else:
            cycle = width / self.repetitions
            painter.setPen(self.palette().highlightedText().color())
            for i in range(self.repetitions):
                left = round((i + start) * cycle)
                right = round((i + stop) * cycle)
                sweep = QRect(left, 0, right - left, height)
                painter.fillRect(sweep, color)
                if i and start == 0 and stop == 1 and cycle >= 3:
                    # 前後とも無音がない場合も、隣り合うスイープを区別する。
                    painter.drawLine(left, 1, left, height - 2)
                if sweep.width() > 10:
                    # 時間幅のみ設定から求める。内部の縦線はスイープを表す記号。
                    bars = min(round(sweep.width() / 3), 45)
                    painter.setOpacity(0.6)
                    for bar in range(bars):
                        a = bar / bars
                        x = left + 2 + round((sweep.width() - 4) * a)
                        amplitude = abs(math.sin(1 + a * 13 + a**2 * 35)) * (0.65 + a * 0.35)
                        half = round(height * (0.06 + 0.33 * amplitude))
                        painter.drawLine(x, height // 2 - half, x, height // 2 + half)
                    painter.setOpacity(1)

    def _draw_ruler(self, painter: QPainter, top: int) -> None:
        # 合計秒数に端数があっても両端を優先し、重なる中間ラベルだけ省く。
        metrics = self.fontMetrics()
        width = self.width()
        first, last = "0 秒", self._end_label()
        y = top + 7 + metrics.ascent()
        right = width - metrics.horizontalAdvance(last)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(0, y, first)
        painter.drawText(right, y, last)
        painter.drawLine(0, top, 0, top + 4)
        painter.drawLine(width - 1, top, width - 1, top + 4)
        # 1、2、5の10倍系列で目盛りを配置。秒数が長くても画面幅から個数を決める。
        spacing = metrics.horizontalAdvance("00.00") + 16
        target = self.total_seconds / max(1, width // spacing)
        if not math.isfinite(target):
            return
        base = 10.0 ** math.floor(math.log10(target))
        step = next((size for size in (base, 2 * base, 5 * base) if size >= target), 10 * base)
        previous = metrics.horizontalAdvance(first)
        for i in range(1, math.ceil(self.total_seconds / step)):
            seconds = i * step
            x = round(seconds / self.total_seconds * (width - 1))
            label = f"{seconds:g}"
            size = metrics.horizontalAdvance(label)
            left = x - size // 2
            if left >= previous + 8 and left + size <= right - 8:
                painter.drawLine(x, top, x, top + 3)
                painter.drawText(left, y, label)
                previous = left + size

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._span is None:
            return
        height = self._bar_height()
        with QPainter(self) as painter:
            self._draw_sweeps(painter, height)
            self._draw_ruler(painter, height)


class MeasurementOverview(QWidget):
    """設定値から作る模式図。音声配列を作らず、機器や逆フィルタの検証はしない。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAccessibleName("録音時間と平坦帯域")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        self.time_bar = _RecordingTimeline(self)
        self.sweep_key = _Key("スイープ")
        self.silence_key = _Key("無音出力", silent=True)
        self.band_label = QLabel()
        self.band_label.setWordWrap(True)
        self.band_label.setTextFormat(Qt.TextFormat.PlainText)
        self.band_label.setProperty("muted", True)
        self.band_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        legend = QHBoxLayout()
        legend.setSpacing(12)
        legend.addWidget(self.sweep_key)
        legend.addWidget(self.silence_key)
        legend.addWidget(self.band_label, 1)
        layout.addWidget(self.time_bar)
        layout.addLayout(legend)
        self.set_config(None)

    def set_config(self, config: MeasurementConfig | None, repetitions: int | None = 1) -> None:
        """入力中・保存信号の確認前は古い設定の表示を消す。"""
        self.time_bar.set_config(config, repetitions)
        self.sweep_key.setVisible(not self.time_bar.isHidden())
        self.silence_key.setVisible(not self.time_bar.isHidden())
        caption = ""
        if config is not None:
            # 近接する端点が同じ数値に丸まらないよう、末尾の .0 だけを省く。
            low = str(config.passband_start_hz).removesuffix(".0")
            high = str(config.passband_stop_hz).removesuffix(".0")
            caption = f"平坦帯域 {low}～{high} Hz"
        self.band_label.setText(caption)
        self.band_label.setVisible(bool(caption))
        self.setAccessibleDescription(self.time_bar.accessibleDescription() + caption)
