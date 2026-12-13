"""インパルス応答の「残響時間」。表の1セルと、図の1本の回帰を対応させる。"""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from pyrir._decay_models import DEFAULT_BANDS, WIDTHS_DB

from ._decay_analysis import DecayAnalysis
from ._decay_details import (
    DecayDetails,
    band_name,
    candidate_text,
    cautions,
    crossing_failure,
    fit_description,
)
from ._decay_plot import DecayPlot
from ._plot_area import PlotArea
from .common import attach_help, help_button
from .history import series_style


class DecayView(PlotArea):
    def __init__(self):
        super().__init__("残響エネルギー減衰曲線と回帰直線", "p61")
        self.analysis = DecayAnalysis(self)
        self.analysis.updated.connect(self._completed)
        self.plot = DecayPlot(self)
        self._shown = False
        self._rows = []
        self._current = None
        self.gesture.single_line(True)
        self.gesture.compact = "図の操作 ⓘ"
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.controls = QHBoxLayout()
        self.controls.setContentsMargins(0, 5, 0, 0)
        self.controls.setSpacing(12)
        self._pairs = []
        self.band = self._field("帯域", "decay-band")
        for hz in DEFAULT_BANDS:
            self.band.addItem(band_name(hz), hz)
        self.band.setCurrentIndex(self.band.findData(1000))
        self.interval = self._field("回帰", "decay-interval")
        for width in WIDTHS_DB:
            self.interval.addItem(f"T{width}" if width != 60 else "T60（参考）", width)
        self.interval.setCurrentIndex(1)
        self.source = self._field("測定", "decay-source")
        self.diagnostics = QCheckBox("雑音を確認")
        attach_help(self.diagnostics, "decay-noise")
        self.extra = QWidget()
        extra = QHBoxLayout(self.extra)
        extra.setContentsMargins(0, 0, 0, 0)
        extra.addWidget(self.diagnostics)
        extra.addWidget(help_button(self.diagnostics, "decay-noise"))
        self.controls.addWidget(self.extra)
        self.controls.addStretch()
        self.inspect = QPushButton("開始点を確認")
        self.inspect.setObjectName("resetZoom")
        attach_help(self.inspect, "decay-start")
        self.inspect.clicked.connect(self._inspect)
        self.tools.insertWidget(1, self.inspect)
        self.table = self._create_table()
        layout = self.widget().layout()
        layout.insertLayout(0, self.controls)
        layout.addWidget(self.table)
        self.band.currentIndexChanged.connect(self._change_band)
        self.interval.currentIndexChanged.connect(self._change_focus)
        self.source.currentIndexChanged.connect(self._change_source)
        self.diagnostics.toggled.connect(self._change_band)

    def _field(self, title, topic):
        pair = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        pair.setSpacing(4)
        label = QLabel(title)
        box = QComboBox()
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        label.setBuddy(box)
        box.setAccessibleName(f"残響時間の{title}")
        attach_help(box, topic)
        pair.addWidget(label)
        pair.addWidget(box)
        self.controls.addLayout(pair)
        self._pairs.append((pair, label, box))
        return box

    def _create_table(self):
        table = QTableWidget(0, 6)
        table.setAccessibleName("測定・帯域ごとの残響時間と判定")
        attach_help(table, "decay-table")
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setHorizontalHeaderLabels(
            ["帯域", "測定", "T20 [s]", "T30 [s]", "T60 [s] 参考", "判定"]
        )
        table.verticalHeader().hide()
        table.setTabKeyNavigation(False)
        table.setWordWrap(False)
        table.setAlternatingRowColors(True)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(table.fontMetrics().horizontalAdvance("0.000 ※") + 20)
        for column in (1, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        table.currentCellChanged.connect(self._choose_cell)
        return table

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "table"):
            self._fit()

    def _fit(self):
        # 一覧を表示する狭い画面では見出しを各欄の上に置き、表の中だけをスクロールする。
        room = self.viewport().width()
        fields = [pair for _, _, pair in self._pairs if not pair.isHidden()]
        # 表示領域が狭いときだけ、雑音の確認を図の操作と同じ行に移す。
        minimum = sum(box.sizeHint().width() for box in fields)
        compact = room < minimum + self.extra.sizeHint().width() + 60
        if compact != self.gesture.isHidden():
            self.gesture.setHidden(compact)
            if compact:
                self.tools.insertWidget(0, self.extra)
            else:
                self.controls.insertWidget(len(self._pairs), self.extra)
        controls = 60 + (0 if compact else self.extra.sizeHint().width())
        controls += sum(
            label.sizeHint().width() + box.sizeHint().width() + 4
            for _, label, box in self._pairs
            if not box.isHidden()
        )
        for pair, _, _ in self._pairs:
            pair.setDirection(
                QBoxLayout.Direction.TopToBottom
                if room < controls
                else QBoxLayout.Direction.LeftToRight
            )
        table = self.table
        row = max(self.fontMetrics().height() + 6, table.verticalHeader().minimumSectionSize())
        table.verticalHeader().setDefaultSectionSize(row)
        header = table.horizontalHeader().sizeHint().height() + 2 * table.frameWidth()
        height = max(header + 3 * row, min(header + 7 * row, round(self.height() * 0.35)))
        if self.height() < 540:
            # 最小幅では図の下に判定理由と表の横スクロールバーが収まるようにする。
            height = header + 3 * row + table.horizontalScrollBar().sizeHint().height()
        table.setFixedHeight(height)
        if table.currentItem():
            table.scrollToItem(table.currentItem())

    @property
    def pending(self):
        return sum(entry.pending for entry in self.analysis.entries.values())

    def clear(self):
        self.select([], None, False)

    def select(self, selected, current, show):
        entries = self.analysis.entries
        # 名前を選んだときはその測定に従い、追加・削除だけなら表で見ていた測定を追う。
        if (
            self._shown == show
            and self._current is current
            and list(entries) == [index for index, _ in selected]
            and all(entries[i].report is report for i, report in selected)
        ):
            return
        previous = entries.get(self.source.currentData())
        target = current if current is not self._current or previous is None else previous.report
        self._current = current
        self._shown = show
        self.analysis.select(selected, show)
        with QSignalBlocker(self.source):
            self.source.clear()
            for index, report in selected:
                self.source.addItem(series_style(index)[0], index)
                if report is target:
                    self.source.setCurrentIndex(self.source.count() - 1)
        for field in self._pairs[-1][1:]:
            field.setVisible(len(selected) > 1)
        if not show:
            self.plot.clear()
            self._rows.clear()
            self.table.setRowCount(0)
            self.note.clear()
            return
        self._populate()
        self._refresh(keep=False)

    def _completed(self):
        self._populate()
        self._refresh(keep=True)

    def _populate(self):
        # 同じ周波数で各測定を隣同士に置く。参照元が未取得でも行の順番を動かさない。
        entries = self.analysis.entries
        table = self.table
        self._rows = [(b, i) for b in range(self.band.count()) for i in entries]
        with QSignalBlocker(table):
            table.setColumnHidden(1, len(entries) == 1)
            table.setRowCount(len(self._rows))
            for row, (b, i) in enumerate(self._rows):
                entry = entries[i]
                letter, color = series_style(i)
                self._put(row, 0, self.band.itemText(b))
                badge = self._put(row, 1, letter, Path(entry.report["path"]).name)
                badge.setForeground(QColor(color))
                if not entry.result:
                    message = entry.error or "計算中…"
                    for col in range(2, 5):
                        self._put(row, col, "—" if entry.error else "…", message)
                    self._put(row, 5, "対象外" if entry.error else "計算中", message)
                    continue
                result = entry.result
                band = result.bands[b]
                if band.estimate and band.estimate.reason:
                    # 交点が求まらないと3欄とも「—」。どこからでも同じ理由を一度だけ読める。
                    info = crossing_failure(result, band.estimate)
                    for col in range(2, 5):
                        self._put(row, col, "—", info)
                    self._put(row, 5, "算出不可", info)
                    continue
                warning = False
                available = 0
                reasons = []
                for col, fit in enumerate(band.curve.fits, start=2):
                    notes = cautions(result, band, fit)
                    text = "—"
                    if fit.time_s is not None:
                        available += 1
                        warning |= bool(notes)
                        text = f"{fit.time_s:.3f}" + (" ※" if notes else "")
                    info = fit_description(result, band, fit)
                    reasons.append(info)
                    self._put(row, col, text, info)
                if warning:
                    state = "要確認"
                elif not available:
                    state = "算出不可"
                else:
                    state = "算出" if available == len(band.curve.fits) else "一部算出"
                self._put(row, 5, state, "\n\n".join(reasons))
        self._fit()

    def _put(self, row, col, text, hint=""):
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setToolTip(hint)
        if hint:
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, hint)
        self.table.setItem(row, col, item)
        return item

    def _choose_cell(self, row, col, *_):
        if row < 0 or not self._shown:
            return
        band, index = self._rows[row]
        keep = self.band.currentIndex() == band
        if self.diagnostics.isChecked() and index != self.source.currentData():
            keep = False
        with QSignalBlocker(self.band), QSignalBlocker(self.source), QSignalBlocker(self.interval):
            self.band.setCurrentIndex(band)
            self.source.setCurrentIndex(self.source.findData(index))
            if 2 <= col <= 4:
                self.interval.setCurrentIndex(col - 2)
        self._refresh(keep=keep, select_cell=False)

    def _change_band(self):
        self._refresh(keep=False)

    def _change_source(self):
        # 雑音図は選択中の1件だけ。別測定の短い波形が図の外に隠れないようにする。
        self._refresh(keep=not self.diagnostics.isChecked())

    def _change_focus(self):
        self._refresh(keep=True)

    def _refresh(self, *, keep, select_cell=True):
        index = self.source.currentData()
        entries = self.analysis.entries
        if not self._shown or index not in entries:
            return
        b = self.band.currentIndex()
        if select_cell:
            row = self._rows.index((b, index))
            with QSignalBlocker(self.table):
                self.table.setCurrentCell(row, self.interval.currentIndex() + 2)
        entry = entries[index]
        self.source.setToolTip(
            f"{Path(entry.report['path']).name}\n{self.source.accessibleDescription()}"
        )
        self.inspect.setEnabled(entry.result is not None)
        diagnostics = self.diagnostics.isChecked()
        series = [
            (i, e.result)
            for i, e in entries.items()
            if e.result and (not diagnostics or i == index)
        ]
        self.plot.draw(
            series,
            index,
            self.band.currentData(),
            self.interval.currentData(),
            diagnostics=diagnostics,
            keep=keep,
        )
        self._describe(entry, index, b)

    def _describe(self, entry, index, b):
        result = entry.result
        label = f"{series_style(index)[0]}　{self.band.currentText()}　"
        more = []
        if entry.error or result is None:
            text = entry.error or "響きと雑音を調べています…"
        else:
            band = result.bands[b]
            fit = band.curve.fits[self.interval.currentIndex()]
            estimate = band.estimate
            if self.diagnostics.isChecked():
                if estimate and estimate.diagnostic is not None:
                    diagnostic = estimate.diagnostic
                    text = estimate.reason or fit.reason
                    # 低下幅や点数が足りない場合、何を確認したかを図の直下でも示す。
                    if diagnostic.detail and not diagnostic.point_indices:
                        text = diagnostic.detail
                    if diagnostic.retry_detail:
                        text = "通常　" + text
                        more.append("低域の再推定　" + diagnostic.retry_detail)
                    summary = []
                    if diagnostic.candidate_s is not None:
                        candidate = candidate_text(result, diagnostic.candidate_s)
                        summary.append(
                            "通常の" + candidate if diagnostic.retry_detail else candidate
                        )
                    if diagnostic.point_indices:
                        summary.append(f"強い点 {len(diagnostic.point_indices)}か所")
                    summary.append("「開始点を確認」で理由を読めます。")
                    more.append("　".join(summary))
                elif estimate and estimate.intersection_s is not None:
                    text = f"雑音との交点　{estimate.intersection_s:.3f} 秒（響きと雑音が同じ強さになる目安）"
                    if estimate.window:
                        text += "　薄緑の帯で雑音を推定しました。"
                    # 交点が求まっても、選択した深さまで確かめられるとは限らない。
                    if fit.time_s is None:
                        more.append(f"T{fit.width_db}　—　{fit.reason}")
                else:
                    text = fit.reason
            elif fit.time_s is not None:
                text = (
                    f"T{fit.width_db}　{fit.time_s:.3f} 秒　"
                    f"回帰 −5 ～ −{5 + fit.width_db} dB　直線への近さ R² {fit.r_squared:.4f}"
                )
            else:
                text = f"T{fit.width_db}　—　{fit.reason}"
                if fit.post_energy_pct is not None:
                    # 本計算は回帰下端まで届いた。追加試算での不成立と区別する。
                    more.append(
                        f"−{5 + fit.width_db} dBには達しています。「開始点を確認」で試算の結果を読めます。"
                    )
                elif band.curve.corrected and band.curve.levels_db.size:
                    more.append(
                        f"オレンジの破線（−{5 + fit.width_db} dB）は、"
                        f"T{fit.width_db}を求めるために必要な下がり幅の目安です。"
                    )
                elif estimate and estimate.diagnostic and estimate.diagnostic.retry_detail:
                    more.append(
                        "雑音を含む未補正の曲線です。「雑音を確認」で通常の方法と低域の再推定を比べられます。"
                    )
                elif estimate and estimate.levels_db.size:
                    more.append(
                        "雑音を含む未補正の曲線です。「雑音を確認」で区間ごとの音の強さを表示します。"
                    )
            notes = cautions(result, band, fit)
            if notes and fit.time_s is not None:
                # 1行に絞る。注意が複数あるときは全件を読める場所に案内する。
                extra = "　ほかの注意は「開始点を確認」へ。" if len(notes) > 1 else ""
                more.append("※ 要確認　" + notes[0] + extra)
        if self.band.currentData() == 0 and len(self.analysis.entries) > 1:
            more.append(
                "広帯域は機器や測定音にも左右されます。「条件を比較」で違いを確認してください。"
            )
        if self.pending:
            more.append(f"計算中　残り{self.pending}件")
        elif any(e.error for e in self.analysis.entries.values()) and not entry.error:
            more.append("表示できない測定があります。表で選ぶと理由を確認できます。")
        self.note.setText("\n".join([label + text, *more]))

    def _inspect(self):
        index = self.source.currentData()
        entry = self.analysis.entries.get(index)
        if entry and entry.result:
            band = entry.result.bands[self.band.currentIndex()]
            DecayDetails(
                self, entry.report, entry.result, band, index, self.interval.currentData()
            ).open()
