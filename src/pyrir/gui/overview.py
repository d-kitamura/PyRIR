"""録音の時間配分と、スイープの周波数範囲に対する平坦帯域の位置を表示する。"""

import math

from PySide6.QtCore import QSize, Qt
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


class MeasurementOverview(QWidget):
    """設定値から作る模式図。音声配列を作らず、機器や逆フィルタの検証はしない。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAccessibleName("録音時間と周波数の内訳")
        self._times: tuple[str, ...] = ()
        self._bands: tuple[str, ...] = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.time_label = QLabel()
        self.time_bar = _SpanBar(self)
        self.band_label = QLabel()
        self.band_bar = _SpanBar(self)
        for label, bar in ((self.time_label, self.time_bar), (self.band_label, self.band_bar)):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(label)
            layout.addWidget(bar)
        self.time_bar.setToolTip(
            "塗りつぶしはスイープを再生する時間です。斜線の間は音を出さずに録音します。"
        )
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
        for label, parts in ((self.time_label, self._times), (self.band_label, self._bands)):
            lines = []
            metrics = label.fontMetrics()
            for part in parts:
                if lines and metrics.horizontalAdvance(lines[-1] + "　" + part) <= self.width():
                    lines[-1] += "　" + part
                else:
                    lines.append(part)
            label.setText("\n".join(lines))
            label.setMinimumHeight(0)
            label.setMinimumHeight(max(0, label.heightForWidth(self.width())))
            label.setVisible(bool(parts))

    def set_config(self, config: MeasurementConfig | None) -> None:
        """入力中・保存信号の確認前は古い設定の図を消す。"""
        if config is None:
            self._times = self._bands = ()
            self.time_bar.set_span(None)
            self.band_bar.set_span(None)
            self._fit_captions()
            self.setAccessibleDescription("")
            return

        counts = config.sample_counts()
        rate = config.sample_rate_hz
        before = counts.pre_silence_samples
        sweep = counts.sweep_samples
        after = counts.post_silence_samples
        # 信号生成時と同じ丸め済みの標本数を使用。フェードはスイープに含まれる。
        self._times = (
            f"1回分　再生前の無音 {_duration(before / rate)}",
            f"→　■ スイープ {_duration(sweep / rate)}",
            f"→　再生後の録音 {_duration(after / rate)}",
        )
        total = counts.total_samples
        self.time_bar.set_span((before / total, (before + sweep) / total))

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
            "。".join(part.lstrip("→　■ ") for part in self._times + self._bands)
        )
