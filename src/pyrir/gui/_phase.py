"""検査済みの位相を切り替える。測定時に選んだI/O遅延測定の結果と、閲覧中の表示状態を分ける。"""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ._phase_delay import PhaseDelays
from .common import add_state_label, attach_help, help_button


def phase_reference(document: dict) -> str:
    """表示用の参照値。代表候補を選んだ測定では全試行の中央値を使わない。"""
    delay = document.get("delay_analysis")
    if not delay or delay["status"] != "applied":
        return ""
    reference = delay["reference"]
    seconds = delay.get("reference_delay_s", reference["delay_s"])
    text = f"{seconds * 1000:.6f} ms"
    count = len(reference["included_trial_ids"])
    if assessment := delay.get("assessment"):
        selected = len(assessment["representative_trial_ids"])
        text += f"（代表候補 {selected}/{count} 回、全体は不安定）"
    elif reference["status"] == "insufficient_count":
        text += f"（有効 {count} 回、回数不足）"
    if delay["compatibility"]["path_difference"]:
        text += "　I/O遅延測定時と経路の記録が異なります"
    return text


def _unavailable_reason(document: dict) -> str:
    if "calibration_selection" not in document:
        return "この結果にはI/O遅延の記録がありません。"
    if not document["calibration_selection"]:
        return "このRIRの測定時はI/O遅延が「未選択」でした。"
    if not document.get("delay_analysis"):
        return "I/O遅延測定の結果を選びましたが、補正結果は保存されていません。"
    return "I/O遅延を補正できませんでした。「取得・品質・保存の詳細」を確認してください。"


class PhaseControl(QWidget):
    """操作できないときも理由とヘルプを読めるようにする。"""

    target_chosen = Signal(str)

    def __init__(self):
        super().__init__()
        self.delays = PhaseDelays(self)
        self._reports = {}
        self._sources = {}
        self.target = QComboBox()
        self.target_label = QLabel("対象のRIR")
        self.target_label.setBuddy(self.target)
        self.target.setAccessibleName(self.target_label.text())
        attach_help(self.target, "phase-target")
        self.target.currentIndexChanged.connect(self._target_changed)
        self.source = QComboBox()
        source_label = QLabel("補正に使うI/O遅延")
        source_label.setBuddy(self.source)
        self.source.setAccessibleName(source_label.text())
        self.source.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.source.setMinimumContentsLength(10)
        self.source.setMaximumWidth(520)
        attach_help(self.source, "phase-delay")
        self.source.activated.connect(self._choose)
        selection = QHBoxLayout()
        selection.addWidget(self.target_label)
        selection.addWidget(self.target)
        selection.addWidget(source_label)
        selection.addWidget(self.source, 3)
        selection.addWidget(help_button(self.source, "phase-delay"))
        selection.addStretch(1)
        self.feedback = QLabel()
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        self.delays.changed.connect(self._update_source)
        self.delays.failed.connect(self._failed)
        self.toggle = QCheckBox("I/O遅延を除いて表示")
        attach_help(self.toggle, "p22")
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.toggle)
        row.addWidget(help_button(self.toggle, "p22"))
        row.addSpacing(4)
        self.state = add_state_label(row, "phaseState")
        row.addStretch()
        layout = QVBoxLayout(self)
        layout.setSpacing(3)
        layout.setContentsMargins(0, 3, 0, 0)
        layout.addLayout(selection)
        layout.addWidget(self.feedback)
        layout.addLayout(row)
        layout.addWidget(self.note)
        self.reset()

    def reset(self) -> None:
        # 別のセッションにチェックを引き継がず、旧グラフの再描画も起こさない。
        self.select({}, None)
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(False)
        self.toggle.setEnabled(False)
        self.reference = ""
        self.reason = ""
        self.state.clear()
        self.note.clear()
        self.hide()

    def select(self, reports, current):
        previous = self._reports.get(self.target.currentData())
        self._reports = reports
        self.delays.select(reports.values())
        with QSignalBlocker(self.target):
            self.target.clear()
            for letter, report in reports.items():
                self.target.addItem(letter, letter)
                self.target.setItemData(
                    self.target.count() - 1, report["path"], Qt.ItemDataRole.ToolTipRole
                )
            for preferred in (current, previous):
                key = next((key for key, r in reports.items() if r is preferred), None)
                if key:
                    self.target.setCurrentIndex(self.target.findData(key))
                    break
        self.target_label.setVisible(len(reports) > 1)
        self.target.setVisible(len(reports) > 1)
        self._update_source()

    def set_sources(self, entries):
        self._sources = {row["path"]: row["session_id"] for row in entries}
        self._update_source()

    def _target_changed(self):
        self._update_source()
        self.show_mode({key: self.value(r) for key, r in self._reports.items()}, multiple=True)
        if report := self._reports.get(self.target.currentData()):
            self.target_chosen.emit(str(report["path"]))

    def _update_source(self):
        report = self._reports.get(self.target.currentData())
        active = self.delays.reference(report)
        paths = list(self._sources)
        if active and active.path not in self._sources:
            paths.insert(0, active.path)
        with QSignalBlocker(self.source):
            self.source.clear()
            self.source.addItem("測定時の設定")
            for path in paths:
                self.source.addItem(Path(path).name, path)
                self.source.setItemData(self.source.count() - 1, path, Qt.ItemDataRole.ToolTipRole)
            self.source.addItem("別のフォルダを選択…")
            if active:
                self.source.setCurrentIndex(self.source.findData(active.path))
        busy = self.delays.pending is not None
        self.source.setEnabled(bool(report) and not busy)
        self.target.setEnabled(not busy)
        self.feedback.setVisible(busy)
        self.feedback.setText(
            f"「{Path(self.delays.pending.path).name}」を読み込んでいます…" if busy else ""
        )

    def _choose(self, index):
        report = self._reports.get(self.target.currentData())
        if not report:
            return
        path = self.source.itemData(index)
        if index == self.source.count() - 1:
            path = QFileDialog.getExistingDirectory(
                self, "I/O遅延測定のセッションフォルダを選択", str(Path(report["path"]).parent)
            )
            if not path or self._reports.get(self.target.currentData()) is not report:
                self._update_source()
                return
        self.delays.choose(report, path, self._sources.get(path))
        if self.delays.pending:
            self._update_source()

    def _failed(self, reason):
        self._update_source()
        self.feedback.setText(reason + "　選択は変更していません。")
        self.feedback.show()

    def value(self, report):
        ref = self.delays.reference(report)
        if ref:
            return f"{ref.delay_s * 1000:.6f} ms（表示用、{ref.label}）"
        return phase_reference(report["document"])

    def configure(self, report: dict, *, available: bool, issue: str | None, checked: bool):
        self.reference = self.value(report)
        self.reason = issue or (
            _unavailable_reason(report["document"])
            + "「補正に使うI/O遅延」で、RIR測定の前後どちらの結果も選べます。"
        )
        self.toggle.setEnabled(available)
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(available and checked)

    def show_mode(self, references: dict[str, str], *, multiple: bool) -> None:
        self.state.setText("暫定補正" if self.toggle.isChecked() else "未補正")
        # 何件表示してもグラフを押し出さないように、全件の参照値はツールチップにも残す。
        if not self.toggle.isEnabled():
            text = self.reason
        elif not multiple:
            text = "参照値　" + next(iter(references.values()))
        else:
            values = [f"{label} {value or '補正なし'}" for label, value in references.items()]
            text = "参照値　" + " ／ ".join(values)
        if any(self.delays.reference(r) for r in self._reports.values()):
            text += "　測定条件が合うかはご自身でご確認ください。"
        self.note.setToolTip(text)
        self.note.setAccessibleDescription(text)
        if len(references) > 3 and self.toggle.isEnabled():
            key = self.target.currentData()
            text = f"参照値　{key} {references.get(key) or '補正なし'}　全件の参照値はここにマウスを合わせると表示されます。"
        self.note.setText(text)
        self.show()
