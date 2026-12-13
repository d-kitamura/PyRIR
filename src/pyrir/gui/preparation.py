"""測定前に確認できる事実を、録再後にしか分からない結果と分けて表示する。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit

from .common import attach_help


def _line(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class CalibrationFeedback(QFrame):
    """開始ボタンの直前に、次の操作または実際に届いた処理段階を示す。"""

    def __init__(self):
        super().__init__()
        self.state = QLabel()
        self.state.setObjectName("calibrationState")
        self.message = _line()
        self.message.setObjectName("calibrationMessage")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.addWidget(self.state, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.message, 1)

    def _display(self, state: str, message: str, *, warning: bool = False):
        self.state.setText(state)
        self.message.setText(message)
        if bool(self.state.property("attention")) != warning:
            self.state.setProperty("attention", warning)
            self.state.style().unpolish(self.state)
            self.state.style().polish(self.state)

    def plan(self, issue: str, instructions: str = ""):
        if issue:
            self._display("未開始", issue)
        else:
            self._display("開始前", instructions)

    def blocked(self, reason: str):
        # 入力の検査で止まった時だけ、信号を出していないと言い切れる。
        self._display("開始できません", f"信号は出ていません。{reason}", warning=True)

    def progress(self, message: str):
        self._display("校正中", message)

    def failed(self, reason: str):
        self._display("校正に失敗", reason, warning=True)

    def show_result(self, summary: str):
        self._display("前回の結果", summary)


class PreparationPanel(QFrame):
    """入力を編集しても機器やファイルには触れず、録音の成否を予告しない。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("preparation")
        self.setAccessibleName("測定の準備状況")
        grid = QGridLayout(self)
        # 下の操作ボタンと左右を揃えるため、外周の余白は固定領域側でまとめて取る。
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(5)
        title = _line("測定の準備")
        title.setObjectName("preparationTitle")
        grid.addWidget(title, 0, 0)
        self.connection = _line()
        self.test = _line()
        self.level = _line()
        self.reference = _line()
        # 長い保存先で設定欄が押し出されないよう、1行で横に移動・コピーできるようにする。
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        self.path.setFrame(False)
        self.path.setMaxLength(2**31 - 1)
        self.path.setAccessibleName("今回の保存先")
        attach_help(self.path, "destination")
        self.path.textChanged.connect(self.path.setToolTip)
        self.sweep_plan = _line()
        self.sweep_plan.hide()
        self.issue = _line()
        self.issue.setProperty("attention", True)
        grid.addWidget(self.connection, 0, 1)
        grid.addWidget(self.test, 0, 2)
        grid.addWidget(_line("任意の操作"), 1, 0)
        grid.addWidget(self.level, 1, 1)
        grid.addWidget(self.reference, 1, 2)
        grid.addWidget(_line("保存先"), 2, 0)
        grid.addWidget(self.path, 2, 1, 1, 2)
        grid.addWidget(self.sweep_plan, 3, 0, 1, 3)
        grid.addWidget(self.issue, 4, 0, 1, 3)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(2, 3)
        self.set_connection("「接続」で入力と出力を選んでください。", "未実施")
        self.clear_level()

    def set_sweep_plan(self, count: int | None, cycle_seconds: float | None):
        # スクロールで回数欄が隠れても、音を出す前に総時間と回数を確認できる。
        text = ""
        if count is not None and count > 1 and cycle_seconds is not None:
            text = (
                f"本測定では音を{count}回鳴らし、合計 {count * cycle_seconds:g} 秒録音します。"
                f"{count}回分の録音を平均して解析します。"
                "レベル確認は1回です。"
            )
        self.sweep_plan.setText(text)
        self.sweep_plan.setVisible(bool(text))

    def set_connection(self, problem: str, test: str):
        self.connection.setText(problem or "入力・出力を選択済み")
        self.test.setText(f"接続テスト（任意）　{test}")

    def set_reference(self, selected: bool):
        self.reference.setText(
            "本測定で校正を参照する（条件が合うか測定時に確認）"
            if selected
            else "本測定で校正を参照しない"
        )

    def clear_level(self):
        self.level.setText("録音レベル未確認")

    def set_level(self, report: dict):
        # 単発確認と本測定のどちらでも録音値が得られる。正常取得でも
        # 全ゼロ、評価不可、クリップ候補を一括して「問題なし」とはしない。
        recording = report["levels"].get("input") or {}
        count = ((report.get("quality_diagnostics") or {}).get("clipping") or {}).get("count")
        if report.get("acquisition_status") != "valid":
            message = "録音が完了していません"
        elif recording.get("state") == "zero":
            message = "無音です。配線と入力を確認"
        elif recording.get("state") != "finite":
            message = "入力レベルを計算できません"
        elif count:
            message = f"入力にクリップ候補 {count} 標本"
        else:
            message = f"入力ピーク {recording['peak_dbfs']:.2f} dBFS"
        # 機器の調整後もモニターの最大値と直近の単発録音を混同しないようにする。
        self.level.setText(f"前回の録音　{message}")
