"""録音の時間配分と、スイープの周波数範囲に対する平坦帯域の位置を表示する。"""

import math

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QBrush, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from pyrir.config import MeasurementConfig


def _duration(seconds: float) -> str:
    """短い区間も指数表記を避けて読めるようにする。"""
    if 0 < seconds < 0.001:
        return f"{seconds * 1000:g} ms"
    return f"{seconds:g} 秒"


def _log_span(low_hz: float, high_hz: float) -> float:
    """周波数比の自然対数。近い値でも両端の対数を直接引かずに幅を求める。"""
    difference = (high_hz - low_hz) / low_hz
    if math.isfinite(difference):
        return math.log1p(difference)
    # 個々の周波数が有限でも、比がfloatの上限を超えることがある。
    return math.log(high_hz) - math.log(low_hz)


class _SpanBar(QWidget):
    """全幅を1として対象区間を塗る。ラベルは狭い区間にも重ならないよう棒の外に置く。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._span: tuple[float, float] | None = None

    def sizeHint(self) -> QSize:
        return QSize(120, max(10, self.fontMetrics().height()))

    def set_span(self, span: tuple[float, float] | None) -> None:
        self._span = span
        self.setVisible(span is not None)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._span is None:
            return
        # 色や細い区間の幅だけで判断せずに済むよう、外側は斜線で区別し、
        # 1画素未満の区間でも説明文には実際の値を残す。
        left, right = (round(edge * self.width()) for edge in self._span)
        color = self.palette().highlight().color()
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), self.palette().base())
            painter.fillRect(self.rect(), QBrush(color, Qt.BrushStyle.BDiagPattern))
            painter.fillRect(left, 0, right - left, self.height(), color)
            painter.setPen(color)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class _RecordingTimeline(QWidget):
    """前後の無音を含めた全録音区間。左端は録音開始、右端は録音終了。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("本測定の録音時間（秒）")
        self.setToolTip(
            "塗りつぶした区間でスイープを再生します。斜線の間は音を出さずに録音します。"
        )
        self.repetitions = 0
        self.total_seconds = 0.0
        self._span: tuple[float, float] | None = None

    def sizeHint(self) -> QSize:
        # スイープの番号と秒数の目盛りを上下に分ける。
        return QSize(140, 2 * self.fontMetrics().height() + 16)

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
        painter.fillRect(track, self.palette().base())
        painter.fillRect(track, QBrush(color, Qt.BrushStyle.BDiagPattern))
        start, stop = self._span
        # 1周期が1画素より短い場合は全周期の有音割合を濃さで示す。
        # 入力途中に極端な回数が指定されても、描画の反復回数は画面幅まで。
        if self.repetitions > width:
            painter.setOpacity(stop - start)
            painter.fillRect(track, color)
            painter.setOpacity(1.0)
        else:
            cycle = width / self.repetitions
            caption = f"{self.repetitions}回目"
            show_number = (
                cycle * (stop - start) >= self.fontMetrics().horizontalAdvance(caption) + 8
            )
            painter.setPen(self.palette().highlightedText().color())
            for i in range(self.repetitions):
                left = round((i + start) * cycle)
                right = round((i + stop) * cycle)
                sweep = QRect(left, 0, right - left, height)
                painter.fillRect(sweep, color)
                if i and start == 0 and stop == 1 and cycle >= 3:
                    # 前後とも無音がない場合も、隣り合うスイープを区別する。
                    painter.drawLine(left, 1, left, height - 2)
                if show_number:
                    painter.drawText(sweep, Qt.AlignmentFlag.AlignCenter, f"{i + 1}回目")
        painter.setPen(color)
        painter.drawRect(track.adjusted(0, 0, -1, -1))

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
        height = self.fontMetrics().height() + 8
        with QPainter(self) as painter:
            self._draw_sweeps(painter, height)
            self._draw_ruler(painter, height)


class MeasurementOverview(QWidget):
    """設定値から作る模式図。音声配列を作らず、機器や逆フィルタの検証はしない。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAccessibleName("録音時間と周波数の内訳")
        self._bands: tuple[str, ...] = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.time_bar = _RecordingTimeline(self)
        self.band_label = QLabel()
        self.band_bar = _SpanBar(self)
        self.band_label.setWordWrap(True)
        self.band_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.time_bar)
        layout.addWidget(self.band_label)
        layout.addWidget(self.band_bar)
        self.band_bar.setToolTip(
            "棒全体がスイープの周波数範囲です。塗りつぶしは平坦帯域で、"
            "斜線の範囲では端に向かって解析の重みが小さくなります。"
        )
        self.set_config(None)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._fit_captions()

    def _fit_captions(self) -> None:
        # 狭い画面では項目名と数値の間を避けて、項目単位で折り返す。
        # 入れ子になったフォームでは折り返し後の高さが確保されない場合がある。
        label = self.band_label
        caption = "　".join(self._bands)
        if label.fontMetrics().horizontalAdvance(caption) > self.width():
            caption = "\n".join(self._bands)
        label.setText(caption)
        label.setMinimumHeight(0)
        label.setMinimumHeight(max(0, label.heightForWidth(self.width())))
        label.setVisible(bool(self._bands))

    def set_config(self, config: MeasurementConfig | None, repetitions: int | None = 1) -> None:
        """入力中・保存信号の確認前は古い設定の図を消す。"""
        self.time_bar.set_config(config, repetitions)
        if config is None:
            self._bands = ()
            self.band_bar.set_span(None)
            self._fit_captions()
            self.setAccessibleDescription("")
            return

        # 同じ周波数比を同じ幅で描く。棒は帯域の境界を示し、応答の大きさを表さない。
        start = config.start_frequency_hz
        stop = config.stop_frequency_hz
        low = config.passband_start_hz
        high = config.passband_stop_hz
        width = _log_span(start, stop)
        self.band_bar.set_span((_log_span(start, low) / width, _log_span(start, high) / width))
        first, last, lower, upper = (str(hz).removesuffix(".0") for hz in (start, stop, low, high))
        self._bands = (f"スイープ（対数）{first}～{last} Hz", f"■ 平坦帯域 {lower}～{upper} Hz")
        self._fit_captions()
        self.setAccessibleDescription(
            self.time_bar.accessibleDescription()
            + "。".join(part.lstrip("■ ") for part in self._bands)
        )
