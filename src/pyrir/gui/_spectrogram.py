"""録音信号またはIRの時間周波数表示。振幅の基準を保ち、表示色の範囲だけを調整する。"""

import math
import unicodedata
from decimal import Decimal, InvalidOperation

import numpy as np
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from matplotlib.ticker import MaxNLocator, NullFormatter, StrMethodFormatter
from PySide6.QtCore import QObject, QRunnable, QSignalBlocker, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QWidget,
)

from ._plot_area import PlotArea
from .common import attach_help, help_button

_SILENT_RANGE_DB = (-120.0, 0.0)


class _Controls(QWidget):
    """選択した倍率を保ち、録音のサンプルレートに合わせて点数を換算する。"""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self._grid = QGridLayout(self)
        self._columns = 0
        self._grid.setContentsMargins(0, 6, 0, 0)
        self._pairs = []
        self.fft = self._field("FFT長", "spec-fft")
        self.shift = self._field("シフト長", "spec-shift")
        self.window_function = self._field("窓関数", "spec-window")
        for divisor in (2, 4, 8):
            self.shift.addItem(f"1/{divisor}", divisor)
        self.shift.setCurrentIndex(1)
        for name, key in (
            ("矩形窓", "boxcar"),
            ("ハン窓", "hann"),
            ("ハミング窓", "hamming"),
            ("ブラックマン窓", "blackman"),
        ):
            self.window_function.addItem(name, key)
        self.window_function.setCurrentIndex(1)
        self.frequency = self._field("周波数軸", "spec-axis")
        self.frequency.addItem("対数", "log")
        self.frequency.addItem("線形", "linear")
        self._help = help_button(self, "p58")
        self._help.setMaximumWidth(max(28, 2 * self.fontMetrics().height()))
        self.fit(0)
        for box in (self.fft, self.shift, self.window_function):
            box.currentIndexChanged.connect(self.changed)

    def _field(self, title, topic):
        label = QLabel(title)
        box = QComboBox()
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        label.setBuddy(box)
        box.setAccessibleName(title)
        attach_help(box, topic)
        pair = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        pair.setSpacing(4)
        pair.addWidget(label)
        pair.addWidget(box)
        self._pairs.append((pair, label, box))
        return box

    def fit(self, width):
        # 幅に応じて「横一列」「見出しを上に移す」「2列」の順に切り替える。
        help_width = min(self._help.sizeHint().width(), self._help.maximumWidth())
        room = width - help_width
        inline = sum(
            label.sizeHint().width() + box.sizeHint().width() + 4 for _, label, box in self._pairs
        )
        stacked = sum(
            max(label.sizeHint().width(), box.sizeHint().width()) for _, label, box in self._pairs
        )
        columns = 4 if room >= stacked + 24 else 2
        horizontal = room >= inline + 48
        self._grid.setHorizontalSpacing(12 if horizontal else 6)
        # 横一列のときだけ、余白をヘルプの右の空き列に集める。
        # 各見出しと選択欄は必要な幅のまま並び、狭い画面では各列が幅を分け合う。
        self._grid.setColumnStretch(len(self._pairs) + 1, 1 if horizontal else 0)
        if columns != self._columns:
            if self._columns:
                for pair, _, _ in self._pairs:
                    self._grid.removeItem(pair)
                self._grid.removeWidget(self._help)
            for index, (pair, _, _) in enumerate(self._pairs):
                self._grid.addLayout(pair, index // columns, index % columns)
            self._grid.addWidget(self._help, 0, columns, 4 // columns, 1)
            self._columns = columns
        for pair, _, _ in self._pairs:
            pair.setDirection(
                QBoxLayout.Direction.LeftToRight if horizontal else QBoxLayout.Direction.TopToBottom
            )

    def configure(self, rate):
        from ._stft import default_fft_size

        base = default_fft_size(rate)
        index = self.fft.currentIndex()
        with QSignalBlocker(self.fft):
            self.fft.clear()
            for size in (base // 4, base // 2, base, 2 * base):
                self.fft.addItem(str(size), size)
            self.fft.setCurrentIndex(2 if index < 0 else index)

    def options(self):
        # ワーカーへはQtの部品を渡さず、選択時点の値をまとめて渡す。
        return dict(
            fft_size=self.fft.currentData(),
            hop_divisor=self.shift.currentData(),
            window=self.window_function.currentData(),
        )


class _Delivery(QObject):
    ready = Signal(int, object, str)


class _Transform(QRunnable):
    """描画用の間引き点をFFTせず、読込検査済みの全標本から求める。"""

    def __init__(self, delivery, serial, samples, rate, offset, limits, options):
        super().__init__()
        self.delivery = delivery
        self.serial = serial
        self.samples = samples
        self.rate = rate
        self.offset = offset
        self.limits = limits
        self.options = options

    def run(self):
        try:
            from ._stft import spectrogram

            data = spectrogram(
                self.samples, self.rate, self.offset, time_limits=self.limits, **self.options
            )
        except MemoryError:
            self.delivery.ready.emit(self.serial, None, "計算に必要なメモリが足りません。")
        except Exception as error:
            self.delivery.ready.emit(self.serial, None, str(error))
        else:
            self.delivery.ready.emit(self.serial, data, "")


def _bands(data, limits, logarithmic):
    """多数の格子が1画素に重なる場合も、細いピークを落とさない。"""
    edges = data.frequency_edges
    low, high = limits
    # 直流成分は線形軸だけに載せ、隣の低周波と同じ行にまとめない。
    dc = not logarithmic and low < edges[0] and high > 0
    first = max(0, np.searchsorted(edges, low, side="right") - 1)
    stop = min(len(edges) - 1, np.searchsorted(edges, high))
    if first >= stop and not dc:
        return None
    levels = data.amplitude_db[first:stop]
    frequencies = edges[first : stop + 1]
    rows = 383 if dc else 384
    if len(levels) > rows:
        # 格子を分割しないよう、まとめる境界を元のセルの端に合わせる。
        space = np.geomspace if logarithmic else np.linspace
        target = space(frequencies[0], frequencies[-1], rows + 1)
        indices = np.unique(np.searchsorted(frequencies, target))
        frequencies = frequencies[indices]
        levels = np.maximum.reduceat(levels, indices[:-1], axis=0)
    if dc:
        frequencies = np.r_[0.0, frequencies]
        levels = np.vstack((data.dc_db, levels))
    return frequencies, levels


def _automatic_color_range(levels: np.ndarray) -> tuple[float, float]:
    """全時間・正周波数の最大振幅を基準にする。無音やゼロ詰めは−∞のまま扱う。"""
    # 全体図の各列は時間方向の最大値を保持しているので、短いIRのピークも残る。
    peak = float(levels.max())
    if not math.isfinite(peak):
        return _SILENT_RANGE_DB
    # ちょうど目盛上の音がFFTの丸め誤差だけで次の5 dBに移るのを避ける。
    ceiling = min(0, 5 * math.ceil(round(peak, 9) / 5))
    return ceiling - 80, ceiling


def _color_ticks(floor_db: float, ceiling_db: float) -> list[float]:
    """入力した上下限を必ず表示し、そのすぐ隣に別の目盛が重なるのを避ける。"""
    ticks = MaxNLocator(nbins=7, steps=[1, 2, 2.5, 5, 10]).tick_values(floor_db, ceiling_db)
    margin = 0.6 * (ticks[1] - ticks[0])
    interior = (v for v in ticks if floor_db + margin < v < ceiling_db - margin)
    return [floor_db, *interior, ceiling_db]


def _color_limit_db(text: str) -> float:
    """正負どちらの入力も負のdB値にそろえ、0だけは符号なしにする。"""
    normalized = unicodedata.normalize("NFKC", text).replace("−", "-")
    # 0 dBと、floatでは0に丸まるほど小さな入力を区別してから変換する。
    if "_" in normalized:  # Decimalは文字列中の下線を場所に関係なく無視する。
        raise ValueError
    value = Decimal(normalized).copy_abs()
    if value.is_zero():
        return 0.0
    if not value.is_finite() or not Decimal("1e-250") <= value <= Decimal("1e250"):
        raise ValueError
    return -float(value)


class SpectrogramView(PlotArea):
    """選んだ1件だけを描く。全体図はリセット用に残し、拡大中は見える範囲を再計算する。"""

    def __init__(self):
        super().__init__("スペクトログラム", "p58")
        self.controls = _Controls()
        self.widget().layout().insertWidget(0, self.controls)
        self.controls.changed.connect(self._recalculate)
        self.controls.frequency.currentIndexChanged.connect(self._switch_axis)
        self._floor_db, self._ceiling_db = _SILENT_RANGE_DB
        self._setup_color_range()
        self._delivery = _Delivery()
        self._delivery.ready.connect(self._accept)
        self._running = False
        self._serial = 0
        self._settled = QTimer(self)
        self._settled.setSingleShot(True)
        self._settled.setInterval(90)
        self._settled.timeout.connect(self._refine)
        self.zoom.changed.connect(self._moved)
        self.clear()

    def _setup_color_range(self):
        # カラーバーと同じ順に並べる。Qt側に置くので再描画中も入力を続けられる。
        grid = QGridLayout()
        grid.setVerticalSpacing(2)
        self.footer.addLayout(grid)
        self._color_warning = QLabel()
        self._color_warning.setProperty("attention", True)
        self._color_warning.setWordWrap(True)
        self.widget().layout().addWidget(self._color_warning)

        def add_field(row, title, value, topic):
            label = QLabel(title)
            field = QLineEdit(str(value).removesuffix(".0"))
            field.setAccessibleName(title)
            field.setFixedWidth(self.fontMetrics().horizontalAdvance("−120.00") + 28)
            label.setBuddy(field)
            attach_help(field, topic)
            grid.addWidget(label, row, 0)
            grid.addWidget(field, row, 1)
            grid.addWidget(QLabel("dB"), row, 2)
            field.textEdited.connect(self._color_warning.hide)
            field.editingFinished.connect(lambda: self._apply_color_limit(field))
            return field

        self.auto_color = QCheckBox("色の範囲を自動調整")
        self.auto_color.setChecked(True)
        attach_help(self.auto_color, "color-auto")
        self.auto_color.toggled.connect(self._auto_color_changed)
        grid.addWidget(self.auto_color, 0, 0, 1, 3)
        self.color_ceiling = add_field(1, "カラー上限", self._ceiling_db, "color-ceiling")
        self.color_floor = add_field(2, "カラー下限", self._floor_db, "color-floor")

    def _enable_color_controls(self, enabled: bool):
        # 全体図を待つ間に入力した値を、計算完了時の自動調整で上書きしない。
        for control in (self.auto_color, self.color_ceiling, self.color_floor):
            control.setEnabled(enabled)

    def _auto_color_changed(self, enabled: bool):
        if enabled and self._overview is not None:
            self._color_warning.hide()
            self._set_color_range(*_automatic_color_range(self._overview.amplitude_db))

    def _apply_color_limit(self, field: QLineEdit):
        # 一方を変更しても他方を動かさず、矛盾する場合は編集した値だけを戻す。
        upper = field is self.color_ceiling
        floor, ceiling = self._floor_db, self._ceiling_db
        try:
            value = _color_limit_db(field.text())
        except (ValueError, InvalidOperation):
            example = "-20" if upper else "-65"
            error = f"「{field.accessibleName()}」には {example} のような数値を入力してください。"
        else:
            if upper:
                ceiling = value
            else:
                floor = value
            if floor >= ceiling:
                error = (
                    f"カラー上限は下限（{floor:g} dB）より大きい値にしてください。"
                    if upper
                    else f"カラー下限は上限（{ceiling:g} dB）より小さい値にしてください。"
                )
            elif math.isclose(floor, ceiling, rel_tol=1e-9):
                # 有効数字10桁の目盛で上下限が同じ表示になるような範囲を避ける。
                error = "カラー上限と下限が近すぎます。差を広げてください。"
            else:
                error = ""

        if error:
            self._color_warning.setText(error + "前の値に戻しました。")
            self._color_warning.show()
            value = self._ceiling_db if upper else self._floor_db
            field.setText(str(value).removesuffix(".0"))
        else:
            self._color_warning.hide()
            if (floor, ceiling) != (self._floor_db, self._ceiling_db):
                self.auto_color.setChecked(False)
            self._set_color_range(floor, ceiling)

    def _set_color_range(self, floor: float, ceiling: float):
        self.color_ceiling.setText(str(ceiling).removesuffix(".0"))
        self.color_floor.setText(str(floor).removesuffix(".0"))
        if (floor, ceiling) == (self._floor_db, self._ceiling_db):
            return
        self._floor_db, self._ceiling_db = floor, ceiling
        if self._scale is None:
            return
        # 上下限を戻せば細かな強弱も戻るよう、切り詰め前の表示データを使う。
        self._scale.set_clim(floor, ceiling)
        self._bar.set_ticks(_color_ticks(floor, ceiling))
        self.style_axes(self._bar.ax)
        if self._overview is not None:
            self._draw_data(self._visible)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.controls.fit(self.viewport().width())

    @property
    def pending(self):
        return self._running or self._settled.isActive()

    def clear(self):
        self._serial += 1
        self._queued = None
        self._settled.stop()
        self._report = self._kind = None
        self._samples = self._scale = self._bar = None
        self._overview = self._visible = self._mesh = self._axes = None
        self._enable_color_controls(False)
        self._color_warning.hide()
        if self.auto_color.isChecked():
            self._set_color_range(*_SILENT_RANGE_DB)
        self.zoom.clear()
        self.update_reset()
        self.figure.clear()
        self.canvas.draw_idle()
        self.controls.setEnabled(False)
        self.note.clear()

    def select(self, report, kind, show):
        if self._report is report and self._kind == kind:
            return
        if self._report is not None:
            self.clear()
        if not show or report is None or kind not in ("raw", "ir"):
            return
        self._report, self._kind = report, kind
        self.canvas.draw_idle()
        self._samples = report.get("_zoom", {}).get(kind)
        if self._samples is None:
            self.note.setText(
                "計算に必要な波形がありません。「測定データ一覧」から開き直してください。"
            )
            return
        self._rate = report["document"]["settings"]["measurement"]["sample_rate_hz"]
        self._offset = report["offset_samples"] if kind == "ir" else 0
        self.controls.configure(self._rate)
        self.controls.setEnabled(True)
        self.controls.fit(self.viewport().width())
        self._recalculate()

    def _recalculate(self):
        if self._samples is None:
            return
        self._serial += 1
        self._settled.stop()
        # 設定を変えて比較するときは拡大範囲を保ち、古い条件の色だけを消す。
        self._overview = self._visible = None
        self._enable_color_controls(False)
        if self._mesh is not None:
            self._mesh.remove()
            self._mesh = None
            self.canvas.draw_idle()
        self.note.setText("スペクトログラムを計算しています…")
        self._request(None)

    def _request(self, limits):
        # 連続した操作では待ち行列を増やさず、最後に要求された図だけを作る。
        self._queued = _Transform(
            self._delivery,
            self._serial,
            self._samples,
            self._rate,
            self._offset,
            limits,
            self.controls.options(),
        )
        self._start_next()

    def _start_next(self):
        if self._running or self._queued is None:
            return
        self._running = True
        task, self._queued = self._queued, None
        QThreadPool.globalInstance().start(task)

    @Slot(int, object, str)
    def _accept(self, serial, data, error):
        self._running = False
        self._start_next()
        if serial != self._serial:
            return
        if error or (data is None and self._overview is None):
            self.note.setText("スペクトログラムを計算できません。" + error)
            return
        if self._overview is None:
            # 全体図だけで色を決める。拡大・移動で届く部分図には合わせ直さない。
            if self.auto_color.isChecked():
                self._set_color_range(*_automatic_color_range(data.amplitude_db))
            self._overview = data
            self._enable_color_controls(True)
            self._configure_axes()
            if self.zoom.active:
                self._refine()
                return
        self._draw_data(data)

    def _switch_axis(self):
        if self._overview is None:
            return
        # 縦軸の切替には、計算済みの同じ時刻・周波数格子を使う。
        self._configure_axes()
        self._draw_data(self._visible)

    def _configure_axes(self):
        initial = self._axes is None
        if initial:
            self._setup_axes()
        scale = self.controls.frequency.currentData()
        changed = self._axes.get_yscale() != scale
        lower = self._overview.frequency_edges[0] if scale == "log" else 0
        bounds = (lower, self._rate / 2)
        if initial or changed:
            if scale == "log":
                # 線形軸で負の周波数へ移動していた場合にも正の範囲から始める。
                self._axes.set_ylim(bounds)
            self._axes.set_yscale(scale)
            if scale == "log":
                self._axes.yaxis.set_major_formatter(StrMethodFormatter("{x:g}"))
                self._axes.yaxis.set_minor_formatter(NullFormatter())
        if initial:
            self._axes.set_xlim(self._overview.time_edges[[0, -1]])
            self._axes.set_ylim(bounds)
            self.zoom.bind(self._axes, "spectrogram", [])
        else:
            self.zoom.update_vertical_range(bounds, scale_changed=changed)
        self.style_axes(self._axes)
        self.update_reset()

    def _setup_axes(self):
        axes = self._axes = self.figure.subplots()
        raw = self._kind == "raw"
        axes.set_xlabel("録音開始からの時間 [s]" if raw else "時間（I/O遅延を含む） [s]")
        axes.set_ylabel("周波数 [Hz]")
        # 無音の−∞は描画時だけ下端の色にする。
        self._scale = ScalarMappable(
            norm=Normalize(self._floor_db, self._ceiling_db, clip=True), cmap="viridis"
        )
        bar = self._bar = self.figure.colorbar(
            self._scale,
            ax=axes,
            pad=0.025,
            ticks=_color_ticks(self._floor_db, self._ceiling_db),
            # 等間隔の目盛に合わせた自動の小数桁数では、端の−65.125などが丸まる。
            format=StrMethodFormatter("{x:.10g}"),
        )
        bar.set_label("振幅 [dBFS]" if raw else "振幅 [dB re 1]")
        self.style_axes(bar.ax)

    def _draw_data(self, data):
        if self._mesh is not None:
            self._mesh.remove()
            self._mesh = None
        self._visible = data
        logarithmic = self._axes.get_yscale() == "log"
        bands = _bands(data, self._axes.get_ylim(), logarithmic) if data is not None else None
        if bands is not None:
            frequencies, levels = bands
            self._mesh = self._axes.pcolormesh(
                data.time_edges,
                frequencies,
                np.clip(levels, self._floor_db, self._ceiling_db),
                shading="flat",
                cmap=self._scale.cmap,
                norm=self._scale.norm,
            )
        width = self._overview.window_size
        hop = width // self.controls.shift.currentData()
        self.note.setText(
            f"窓の長さ {1000 * width / self._rate:.2f} ms　"
            f"シフト長 {hop:,} 標本（{1000 * hop / self._rate:.2f} ms）　"
            f"周波数の刻み {self._rate / width:.2f} Hz"
        )
        self.canvas.draw_idle()

    def _moved(self):
        # ドラッグ中は直前の画像をただちに移動し、操作が止まったときだけ細部を更新する。
        if self._overview is None:
            return
        self._serial += 1
        self._queued = None
        self._settled.stop()
        if self.zoom.active:
            self._settled.start()
        else:
            self._draw_data(self._overview)

    def _refine(self):
        limits = self._axes.get_xlim()
        start, end = self._overview.time_edges[[0, -1]]
        if self._overview.frames_per_column == 1 or (limits[0] <= start and limits[1] >= end):
            self._draw_data(self._overview)
        else:
            self._request(limits)
