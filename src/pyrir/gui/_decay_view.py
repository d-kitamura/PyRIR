"""帯域別の表から指標を選び、対応する減衰曲線・雑音の推定と判定を確認する。"""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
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
    fit_summary,
)
from ._decay_plot import DecayPlot
from ._plot_area import PlotArea
from .common import attach_help, help_button
from .history import series_style


class _BandsTable(QTableWidget):
    """1件なら7帯域をまとめて見せ、比較中は読める行高を保ってスクロールする。"""

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_rows()

    def fit_rows(self):
        if not self.rowCount():
            return
        line = self.fontMetrics().height()
        height = min(4 * line, max(line + 12, self.viewport().height() // self.rowCount()))
        self.verticalHeader().setDefaultSectionSize(height)
        if self.currentItem():
            self.scrollToItem(self.currentItem())


class DecayView(PlotArea):
    expand_requested = Signal()

    def __init__(self):
        super().__init__("残響エネルギー減衰曲線と回帰直線", "p61")
        self.analysis = DecayAnalysis(self)
        self.analysis.updated.connect(self._completed)
        self.plot = DecayPlot(self)
        self._shown = False
        self._rows = []
        self._current = None
        # 図の拡大や値の再計算でカードを作り直さず、選択・ズーム・キーボード位置を保つ。
        graph = self.takeWidget()
        body = QWidget()
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight, body)
        self.columns.setContentsMargins(0, 0, 0, 0)
        self.columns.setSpacing(14)
        self.band_card = QFrame()
        self._unbounded_width = self.band_card.maximumWidth()
        self.band_card.setProperty("card", True)
        self._make_table()
        self.columns.addWidget(self.band_card)
        self.graph_card = QFrame()
        self.graph_card.setProperty("card", True)
        layout = QVBoxLayout(self.graph_card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        self._make_heading(layout)
        self._make_tools()
        self.note.setObjectName("decayNote")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(graph, 1)
        self.columns.addWidget(self.graph_card, 1)
        self.setWidget(body)
        self.band.currentIndexChanged.connect(self._change_band)
        self.interval.currentIndexChanged.connect(self._change_focus)
        self.source.currentIndexChanged.connect(self._change_source)
        self.diagnostics.toggled.connect(self._change_band)

    @staticmethod
    def _field(title, topic):
        box = QComboBox()
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        box.setAccessibleName(f"残響時間の{title}")
        box.setProperty("decayChoice", True)
        attach_help(box, topic)
        return box

    def _make_heading(self, layout):
        self.heading = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.heading.setSpacing(6)
        self.choices = QHBoxLayout()
        self.choices.setSpacing(4)
        self.band = self._field("帯域", "decay-band")
        for hz in DEFAULT_BANDS:
            self.band.addItem(band_name(hz), hz)
        self.band.setCurrentIndex(self.band.findData(1000))
        self.interval = self._field("回帰", "decay-interval")
        for width in WIDTHS_DB:
            self.interval.addItem(f"T{width}" if width != 60 else "T60 参考", width)
        self.interval.setCurrentIndex(1)
        self.source = self._field("測定", "decay-source")
        self.source.hide()
        self.choices.addWidget(self.source)
        self.choices.addWidget(self.band)
        self.choices.addWidget(self.interval)
        self.choices.addSpacing(5)
        self.value = QLabel("—")
        self.value.setObjectName("decayValue")
        self.value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.choices.addWidget(self.value)
        self.choices.addStretch()
        self.heading.addLayout(self.choices)
        self.verdict = QLabel()
        self.verdict.setObjectName("decayVerdict")
        self.inspect = QPushButton("判定の詳細・開始点を確認")
        self.inspect.setObjectName("decayDetails")
        self.inspect.setEnabled(False)
        attach_help(self.inspect, "decay-start")
        self.inspect.clicked.connect(self._inspect)
        self.actions = QHBoxLayout()
        self.actions.addWidget(self.verdict)
        self.actions.addStretch()
        self.actions.addWidget(self.inspect)
        self.heading.addLayout(self.actions, 1)
        layout.addLayout(self.heading)
        self.explanation = QLabel()
        self.explanation.setProperty("muted", True)
        self.explanation.setTextFormat(Qt.TextFormat.PlainText)
        self.explanation.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.explanation.setWordWrap(True)
        layout.addWidget(self.explanation)

    def _make_tools(self):
        self.gesture.single_line(True)
        self.curve = QPushButton("減衰曲線")
        self.diagnostics = QPushButton("雑音を確認")
        for button, topic in ((self.curve, "decay-interval"), (self.diagnostics, "decay-noise")):
            button.setCheckable(True)
            button.setProperty("decayMode", True)
            attach_help(button, topic)
        self.curve.setChecked(True)
        self.curve.clicked.connect(self._show_curve)
        self.diagnostics.toggled.connect(lambda checked: self.curve.setChecked(not checked))
        self.tools.insertWidget(0, self.curve)
        self.tools.insertWidget(1, self.diagnostics)
        self.tools.insertWidget(2, help_button(self.diagnostics, "decay-noise"))
        self.expand = QPushButton(QIcon("pyrir:expand.svg"), "大きく表示")
        self.expand.setObjectName("decayExpand")
        self.expand.setAccessibleName("大きく表示")
        self.expand.setToolTip("表を隠してグラフを大きく表示します。")
        self.expand.clicked.connect(self.expand_requested)
        self.tools.addWidget(self.expand)
        self.tools.setSpacing(5)

    def _show_curve(self):
        self.curve.setChecked(True)
        self.diagnostics.setChecked(False)

    def set_expanded(self, expanded):
        self.band_card.setHidden(expanded)
        self.expand.setAccessibleName("元に戻す" if expanded else "大きく表示")
        self.expand.setToolTip(
            "表とグラフを表示します。" if expanded else "表を隠してグラフを大きく表示します。"
        )
        self.expand.setIcon(QIcon("pyrir:close.svg" if expanded else "pyrir:expand.svg"))
        self._fit()
        index = self.source.currentData()
        if self._shown and index in self.analysis.entries:
            self._describe(self.analysis.entries[index], self.band.currentIndex())

    def _make_table(self):
        layout = QVBoxLayout(self.band_card)
        layout.setContentsMargins(13, 16, 13, 12)
        layout.setSpacing(10)
        title = QLabel("帯域ごとの残響時間（秒）")
        title.setProperty("section", True)
        layout.addWidget(title)
        hint = QLabel("値や「—」を選ぶと判定の理由が分かります。")
        hint.setProperty("muted", True)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        table = self.table = _BandsTable(0, 6)
        table.setObjectName("decayTable")
        table.setAccessibleName("測定・帯域ごとの残響時間と判定")
        attach_help(table, "decay-table")
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setHorizontalHeaderLabels(["帯域", "測定", "T20", "T30", "T60 参考", "判定"])
        table.verticalHeader().hide()
        table.setTabKeyNavigation(False)
        table.setWordWrap(False)
        table.setShowGrid(False)
        table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        header = table.horizontalHeader()
        header.setMinimumSectionSize(0)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column in (1, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        table.setColumnHidden(5, True)
        table.currentCellChanged.connect(self._choose_cell)
        layout.addWidget(table, 1)

        key = QHBoxLayout()
        warning = QLabel("※ 要確認")
        warning.setProperty("attention", True)
        key.addWidget(warning)
        key.addWidget(QLabel("— 算出不可"))
        key.addStretch()
        self.show_verdict = QCheckBox("判定列")
        attach_help(self.show_verdict, "decay-table")
        self.show_verdict.toggled.connect(self._toggle_verdict)
        key.addWidget(self.show_verdict)
        key.addWidget(help_button(table, "decay-table"))
        layout.addLayout(key)

    def _toggle_verdict(self, checked):
        self.table.setColumnHidden(5, not checked)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "actions"):
            self._fit()

    def _fit(self):
        # 比較時は測定記号の列も確保する。狭い画面ではグラフの下に表をまとめる。
        room = self.viewport().width()
        direction = QBoxLayout.Direction
        # 「※」を省略しないように、帯域と3つの値を表示できる幅を確保する。
        metrics = self.table.fontMetrics()
        cell = max(metrics.horizontalAdvance(text) for text in ("0.000 ※", "T60 参考")) + 14
        width = max(340, 32 + 4 * cell, min(round(self.width() * 0.30), 440))
        if self.source.count() > 1:
            width += metrics.horizontalAdvance("測定") + 30  # スクロールバーを含む
        if self.show_verdict.isChecked():
            width += metrics.horizontalAdvance("算出不可") + 16
        stacked = self.width() < width + 545
        self.columns.setDirection(direction.BottomToTop if stacked else direction.LeftToRight)
        self.band_card.setMinimumWidth(0 if stacked else width)
        self.band_card.setMaximumWidth(self._unbounded_width if stacked else width)
        self.band_card.setMinimumHeight(360 if stacked else 0)
        available = room - 34
        if not stacked and not self.band_card.isHidden():
            available -= width + self.columns.spacing()
        # 狭い場合だけ全画面ボタンの説明をツールチップに移す。
        self.expand.setText(self.expand.accessibleName() if available >= 640 else "")
        self.heading.setDirection(
            direction.TopToBottom
            if available < self.choices.sizeHint().width() + self.actions.sizeHint().width() + 8
            else direction.LeftToRight
        )
        self.table.fit_rows()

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
        self.source.setVisible(len(selected) > 1)
        if not show:
            self.plot.clear()
            self._rows.clear()
            self.table.setRowCount(0)
            self.note.clear()
            self.value.setText("—")
            self.explanation.clear()
            self.verdict.clear()
            self.inspect.setEnabled(False)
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
                name = self._put(row, 0, self.band.itemText(b))
                font = name.font()
                font.setBold(True)
                name.setFont(font)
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
        self._describe(entry, b)
        self._fit()

    def _show_summary(self, result, band, fit):
        notes = cautions(result, band, fit)
        value, verdict = fit_summary(fit, notes)
        self.value.setText(value)
        self.verdict.setText(verdict)
        if fit.time_s is None:
            reason = fit.reason
            others = [
                f"T{other.width_db}"
                for other in band.curve.fits
                if other.width_db != 60 and other.time_s is not None
            ]
            if others:
                reason += f"　同じ帯域の{'・'.join(others)}も確認できます。"
        else:
            reason = notes[0] if notes else "この回帰区間では、計算上の注意点はありません。"
            if fit.warnings and reason in fit.warnings:
                other = band.curve.fits[1 if fit.width_db == 20 else 0]
                if other.time_s is not None:
                    reason += f"　T{other.width_db}を選ぶと、区間による違いを確認できます。"
            if len(notes) > 1:
                reason += "　ほかの注意は「判定の詳細」へ。"
        self.explanation.setText(reason)
        return fit.time_s is None or bool(notes)

    @staticmethod
    def _noise_note(result, estimate, fit):
        more = []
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
                summary.append("通常の" + candidate if diagnostic.retry_detail else candidate)
            if diagnostic.point_indices:
                summary.append(f"強い点 {len(diagnostic.point_indices)}か所")
            summary.append("「開始点を確認」で理由を読めます。")
            more.append("　".join(summary))
        elif estimate and estimate.intersection_s is not None:
            text = (
                f"雑音との交点　{estimate.intersection_s:.3f} 秒（響きと雑音が同じ強さになる目安）"
            )
            if estimate.window:
                text += "　薄緑の帯で雑音を推定しました。"
            # 交点が求まっても、選択した深さまで確かめられるとは限らない。
            if fit.time_s is None:
                more.append(f"T{fit.width_db}　—　{fit.reason}")
        else:
            text = fit.reason
        return [text, *more]

    @staticmethod
    def _curve_note(band, fit):
        estimate = band.estimate
        more = []
        if fit.time_s is not None:
            text = (
                f"回帰区間　−5 ～ −{5 + fit.width_db} dB　　R² {fit.r_squared:.4f}　　"
                "色を付けた区間の傾きから、60 dB下がる時間を求めます。"
            )
        else:
            text = f"回帰下端　−{5 + fit.width_db} dB"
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
        return [text, *more]

    def _describe(self, entry, b):
        result = entry.result
        if entry.error or result is None:
            attention = bool(entry.error)
            self.value.setText("—")
            self.verdict.setText("対象外" if entry.error else "計算中")
            self.explanation.setText("表で測定と帯域を選び、残響時間を確認できます。")
            lines = [entry.error or "響きと雑音を調べています…"]
        else:
            band = result.bands[b]
            fit = band.curve.fits[self.interval.currentIndex()]
            attention = self._show_summary(result, band, fit)
            if self.diagnostics.isChecked():
                lines = self._noise_note(result, band.estimate, fit)
                if len(self.analysis.entries) > 1:
                    lines.append(
                        f"雑音は選択中の測定 {self.source.currentText()} だけを表示します。"
                    )
            else:
                lines = self._curve_note(band, fit)
                # 表を隠した比較表示でも同一帯域・同一指標の値を見比べられる。
                if self.band_card.isHidden() and len(self.analysis.entries) > 1:
                    col = self.interval.currentIndex() + 2
                    values = [
                        f"{series_style(index)[0]}　{self.table.item(row, col).text()}"
                        for row, (band_index, index) in enumerate(self._rows)
                        if band_index == b
                    ]
                    lines.append("残響時間（秒）　" + "　　".join(values))
        if self.band.currentData() == 0 and len(self.analysis.entries) > 1:
            lines.append(
                "広帯域は機器や測定音にも左右されます。「条件を比較」で違いを確認してください。"
            )
        if self.pending:
            lines.append(f"計算中　残り{self.pending}件")
        elif any(e.error for e in self.analysis.entries.values()) and not entry.error:
            lines.append("表示できない測定があります。表で選ぶと理由を確認できます。")
        if self.verdict.property("attention") != attention:
            self.verdict.setProperty("attention", attention)
            self.verdict.style().unpolish(self.verdict)
            self.verdict.style().polish(self.verdict)
        self.note.setText("\n".join(lines))

    def _inspect(self):
        index = self.source.currentData()
        entry = self.analysis.entries.get(index)
        if entry and entry.result:
            band = entry.result.bands[self.band.currentIndex()]
            DecayDetails(
                self, entry.report, entry.result, band, index, self.interval.currentData()
            ).open()
