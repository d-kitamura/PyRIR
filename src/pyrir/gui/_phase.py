"""検査済みの位相を切り替える。測定時に選んだI/O遅延測定の結果と、閲覧中の表示状態を分ける。"""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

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
        return (
            "このRIRの測定時はI/O遅延が「未選択」でした。"
            "手順4の「RIR測定への反映」は保存済みのRIRには適用されません。"
            "補正するには、オンにしてRIRを測り直してください。"
        )
    if not document.get("delay_analysis"):
        return "I/O遅延測定の結果を選びましたが、補正結果は保存されていません。"
    return "I/O遅延を補正できませんでした。「取得・品質・保存の詳細」を確認してください。"


class PhaseControl(QWidget):
    """操作できないときも理由とヘルプを読めるようにする。"""

    def __init__(self):
        super().__init__()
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
        layout.addLayout(row)
        layout.addWidget(self.note)
        self.reset()

    def reset(self) -> None:
        # 別のセッションにチェックを引き継がず、旧グラフの再描画も起こさない。
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(False)
        self.toggle.setEnabled(False)
        self.reference = ""
        self.reason = ""
        self.state.clear()
        self.note.clear()
        self.hide()

    def configure(self, document: dict, *, available: bool, issue: str | None) -> None:
        self.reset()
        self.reference = phase_reference(document)
        if available and self.reference and not issue:
            self.toggle.setEnabled(True)
        else:
            self.reason = issue or _unavailable_reason(document)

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
        self.note.setToolTip(text)
        self.note.setAccessibleDescription(text)
        if len(references) > 3 and self.toggle.isEnabled():
            text = "各測定の参照値は「条件を比較」で確認できます。"
        self.note.setText(text)
        self.show()
