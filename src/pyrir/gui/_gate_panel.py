"""全長IRの表示を保ったまま、周波数応答に使う区間だけを編集する。"""

import math
import unicodedata
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ._gate_analysis import Gate, GateAnalysis
from .common import attach_help, help_button
from .history import series_style


def _seconds(value, rate):
    # そのまま秒数を確定しても元の整数標本に戻る桁数。48 kHzなら小数5桁。
    digits = max(1, math.ceil(math.log10(rate)))
    return f"{value:.{digits}f}".rstrip("0").rstrip(".")


def _time_box(row, title):
    label = QLabel(title)
    field = QLineEdit()
    field.setAccessibleName(f"切り出しの{title}時刻（秒）")
    field.setAlignment(Qt.AlignmentFlag.AlignRight)
    field.setMaximumWidth(field.fontMetrics().horizontalAdvance("−00.000000") + 26)
    label.setBuddy(field)
    row.addWidget(label)
    row.addWidget(field)
    row.addWidget(QLabel("秒"))
    return field


class GatePanel(QWidget):
    """選択した全測定に同じ解析方法を使い、時間範囲は測定別に調整する。"""

    changed = Signal()
    target_chosen = Signal(str)

    def __init__(self, zoom):
        super().__init__()
        self.zoom = zoom
        self.analysis = GateAnalysis()
        self._reports = {}
        self._editing = False
        self.toggle = QCheckBox("基本波応答を切り出してFFT")
        self.target = QComboBox()
        self.target.setAccessibleName("調整する測定")
        self.target.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target.setMinimumContentsLength(2)
        self.target.setMaximumWidth(200)
        self.compare = QCheckBox("切り出さない場合と比較")
        self.compare.hide()
        self._primary = QHBoxLayout()
        self._primary.addWidget(self.toggle)
        self._primary.addWidget(help_button(self.toggle, "p59"))
        self._primary.addWidget(self.target, 1)
        self._choices = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._choices.addLayout(self._primary)
        self._choices.addWidget(self.compare, 0, Qt.AlignmentFlag.AlignLeft)
        header = QHBoxLayout()
        header.addLayout(self._choices)
        header.addStretch(1)
        self._amplitude_graph = False
        self._spectrum_graph = False
        self.fields = QWidget()
        self._rows = QBoxLayout(QBoxLayout.Direction.TopToBottom, self.fields)
        self._rows.setContentsMargins(0, 0, 0, 0)
        fields = QHBoxLayout()
        self._rows.addLayout(fields)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(4)
        self.start = _time_box(fields, "開始")
        fields.addSpacing(6)
        self.stop = _time_box(fields, "終了")
        self.reset = QPushButton("自動に戻す")
        self.enlarge = QPushButton("範囲を拡大")
        self.enlarge.clicked.connect(self.zoom.focus_gate)
        actions = QHBoxLayout()
        actions.addWidget(self.enlarge)
        actions.addWidget(self.reset)
        actions.addStretch()
        self._rows.addLayout(actions)

        self.note = QLabel()
        self.note.setProperty("muted", True)
        self.warning = QLabel()
        self.warning.setProperty("attention", True)
        for label in (self.note, self.warning):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 0)
        layout.setSpacing(3)
        layout.addLayout(header)
        layout.addWidget(self.fields)
        layout.addWidget(self.note)
        layout.addWidget(self.warning)
        attach_help(self.toggle, "p59")
        attach_help(self.target, "gate-target")
        attach_help(self.start, "gate-start")
        attach_help(self.stop, "gate-stop")
        attach_help(self.reset, "gate-reset")
        attach_help(self.enlarge, "gate-zoom")
        attach_help(self.compare, "gate-compare")

        self.toggle.toggled.connect(self._toggle)
        self.target.currentIndexChanged.connect(self._choose_target)
        self.start.editingFinished.connect(self._commit)
        self.stop.editingFinished.connect(self._commit)
        self.reset.clicked.connect(self._reset)
        self.analysis.updated.connect(self._updated)
        self.zoom.gate_moved.connect(self._display_times)
        self.zoom.gate_released.connect(self._release)
        self.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_choices()
        # なじみのある秒数を途中で切らないよう、狭いときはボタンを1段下へ移す。
        self._rows.setDirection(
            QBoxLayout.Direction.LeftToRight
            if self.width() >= self.fontMetrics().horizontalAdvance("0") * 54 + 80
            else QBoxLayout.Direction.TopToBottom
        )

    def _fit_choices(self):
        # 狭い画面では2段にし、比較欄を出す前から同じ高さを確保する。
        width = self._primary.sizeHint().width() + self.compare.sizeHint().width() + 12
        self._choices.setDirection(
            QBoxLayout.Direction.TopToBottom
            if self._amplitude_graph and self.width() < width
            else QBoxLayout.Direction.LeftToRight
        )

    @property
    def active(self):
        return self.toggle.isChecked() and bool(self._reports)

    @property
    def current(self) -> Gate | None:
        source = self._reports.get(self.target.currentData())
        return self.analysis.entries.get(id(source))

    def select(self, selected, current):
        """追加読込後も編集中の系列を保ち、一覧で指定された測定を優先する。"""
        reports = {
            series_style(i)[0]: r
            for i, r in selected
            if "_fft_source" in r and "ir" in r.get("_zoom", {})
        }
        prior = self._reports.get(self.target.currentData())
        self._reports = reports
        with QSignalBlocker(self.target):
            self.target.clear()
            for letter, report in reports.items():
                self.target.addItem(f"{letter}　{Path(report['path']).name}", letter)
            for preferred in (current, prior):
                index = next((i for i, r in enumerate(reports.values()) if r is preferred), None)
                if index is not None:
                    self.target.setCurrentIndex(index)
                    break
        self.analysis.select(reports.values(), self.active)
        self._select()

    def spectrum(self, report):
        # 変換待ちや失敗時に、全長の線を切り出し後の応答として見せない。
        if not self.active:
            return report
        gate = self.analysis.entries.get(id(report))
        return gate.result if gate is not None else None

    def show_for(self, kind, *, graph):
        self._editing = kind == "ir" and graph
        spectral = kind in ("magnitude", "phase", "phase_corrected")
        self._spectrum_graph = spectral and graph
        self.setVisible(bool(self._reports) and (self._editing or spectral))
        self.fields.setVisible(self.active and self._editing and self.current is not None)
        self.target.setVisible(self.active and self._editing and len(self._reports) > 1)
        amplitude = kind == "magnitude" and graph
        if amplitude != self._amplitude_graph:
            self._amplitude_graph = amplitude
            policy = self.compare.sizePolicy()
            policy.setRetainSizeWhenHidden(amplitude)
            self.compare.setSizePolicy(policy)
        self.compare.setVisible(self.active and amplitude)
        first = self._reports.get("A")
        can_compare = first is not None and "magnitude" in first["plots"]
        self.compare.setEnabled(can_compare or self.compare.isChecked())
        self.compare.setToolTip(
            self.compare.accessibleDescription()
            if can_compare
            else "Aの振幅応答を表示できません。インパルス応答のある測定を最初に選んでください。"
        )
        self._fit_choices()
        self._describe()

    def _toggle(self):
        self.analysis.select(self._reports.values(), self.active)
        self._select()
        self.changed.emit()

    def _updated(self):
        # FFTは別スレッドで終了する。数値欄への入力中に値を書き戻さない。
        self._describe()
        self.changed.emit()

    def _describe(self, invalid=""):
        notes = []
        warnings = []
        gate = self.current
        if self.active:
            if gate is not None and self._editing:
                how = "自動" if gate.limits == gate.suggested else "手動"
                notes.append(f"切り出し範囲（{how}）　左右の線をドラッグして調整できます。")
            for letter, report in self._reports.items():
                item = self.analysis.entries.get(id(report))
                issue = (item.error or item.warning) if item else self.analysis.failures[id(report)]
                if issue and (not self._editing or item is gate or not item or item.error):
                    warnings.append((letter + "　" if len(self._reports) > 1 else "") + issue)
            if self._editing and self.pending:
                notes.append("振幅と位相を計算しています…")
        self.note.setText("　".join(notes))
        self.note.setVisible(bool(notes))
        message = invalid or "　".join(warnings[:2])
        if not invalid and len(warnings) > 2:
            message += f"　ほか{len(warnings) - 2}件"
        self.warning.setText(message)
        self.warning.setToolTip("\n".join(warnings))
        # 周波数応答の図では下の注記欄を使い、案内の有無で図を動かさない。
        self.warning.setVisible(bool(message) and not self._spectrum_graph)

    @property
    def pending(self):
        return self.active and any(g.pending for g in self.analysis.entries.values())

    def _choose_target(self):
        self._select()
        report = self._reports.get(self.target.currentData())
        if report is not None:
            self.target_chosen.emit(str(report["path"]))

    def _select(self):
        self.target.setToolTip(
            f"調整する測定　{self.target.currentText()}\n{self.target.accessibleDescription()}"
        )
        gate = self.current
        if self.active and gate:
            self._display_times(*(n / gate.rate for n in gate.limits))
        self._describe()
        self.fields.setVisible(self.active and self._editing and gate is not None)
        self.draw_gate()

    def draw_gate(self):
        gate = self.current
        if self.active and gate and self._editing:
            self.zoom.set_gate(
                *(n / gate.rate for n in gate.limits),
                bounds=tuple(n / gate.rate for n in gate.bounds),
                step=1 / gate.rate,
            )
        else:
            self.zoom.clear_gate()

    def _display_times(self, start, stop):
        rate = self.current.rate
        self.start.setText(_seconds(start, rate))
        self.stop.setText(_seconds(stop, rate))

    def _release(self, start, stop):
        gate = self.current
        if self.active and gate:
            self.analysis.change(gate, (round(start * gate.rate), round(stop * gate.rate)))
            self._select()

    def _reset(self):
        gate = self.current
        if gate:
            self.analysis.change(gate, gate.suggested)
            self._select()

    def _commit(self):
        gate = self.current
        if not self.active or not gate:
            return

        def sample(field):
            text = unicodedata.normalize("NFKC", field.text()).replace("−", "-")
            position = float(text) * gate.rate
            if not math.isfinite(position):
                raise ValueError
            return round(position)

        try:
            start, stop = sample(self.start), sample(self.stop)
            first, last = gate.bounds
            if not first <= start < stop <= last or stop - start < 2:
                raise ValueError
        except ValueError:
            self._display_times(*(n / gate.rate for n in gate.limits))
            first, last = gate.bounds
            self._describe(
                f"開始と終了は {_seconds(first / gate.rate, gate.rate)} ～ "
                f"{_seconds(last / gate.rate, gate.rate)} 秒の範囲で指定してください。"
                "終了は開始より2標本以上後にします。入力を直前の値に戻しました。"
            )
            return
        self.analysis.change(gate, (start, stop))
        self._select()
