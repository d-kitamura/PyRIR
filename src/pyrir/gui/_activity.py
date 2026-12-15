"""操作中の経過時間と、画面の下端に収まる案内・エラーの原文を分けて表示する。"""

from PySide6.QtCore import QElapsedTimer, Qt, QTimer
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

_NEXT_ACTION = {
    "inventory": "機器の接続と電源を確かめ、「デバイス情報を更新」を押してください。",
    "check": "「接続」で入出力の機器、チャンネルとサンプルレートを確認してください。",
    "monitor": "レベルモニターを続けられません。「接続」で接続テストを行ってください。",
    "inspect_excitation": "測定信号を読み込めません。保存先と「信号の記録ID」を確認してください。",
    "history": "測定データ一覧を読み込めません。測定結果を保存したフォルダを選び直してください。",
    "open": "保存結果を確認できません。session.json と保存時のファイル一式が必要です。",
}


def failure_hint(kind: str, message: str) -> str:
    """診断文を操作の案内に変換する。原文や保存記録の成否判定には手を加えない。"""
    if kind in ("check", "monitor", "measure", "level_check", "calibrate") and (
        "audio catalog changed" in message
    ):
        return (
            "機器の一覧が変わりました。「接続」でデバイス情報を更新し、入出力を選び直してください。"
        )
    if message.startswith("PermissionError:"):
        return "ファイルへのアクセスが拒否されました。保存先の権限を確認してください。"
    if message.startswith("FileExistsError:") and kind in ("measure", "level_check", "calibrate"):
        if kind == "calibrate":
            return "同名の保存先があります。手順1の「セッション名」を変更してください。"
        return "同名の保存先があります。「測定」で新しいセッション名を指定してください。"
    if message.startswith("FileNotFoundError: 保存先の親フォルダ"):
        if kind == "calibrate":
            return "手順1の「I/O遅延測定の保存先」に、既存のフォルダを選んでください。"
        return "保存先が見つかりません。「測定」で親フォルダを選び直してください。"
    # 画面の入力検査やワーカーで既に日本語の案内を用意している場合は優先する。
    # 例外名・長いパス・ドライバの出力は選択してコピーできる詳細欄に残す。
    line = (
        message.partition("\n")[0].removeprefix("ValueError: ").removeprefix("AudioBackendError: ")
    )
    if kind == "measure":
        if "actual excitation or measurement configuration differs from calibration" in message:
            return "I/O遅延測定時と測定信号が異なります。遅延を測り直すか、手順4の「RIR測定への反映」を外してください。"
        if "inverse regularization differs from calibration" in message:
            return "I/O遅延測定時と正則化係数が異なります。遅延を測り直すか、手順4の「RIR測定への反映」を外してください。"
        if "calibration acquisition configuration mismatch" in message:
            if "connection_id" in message:
                return (
                    "I/O遅延を測ったときと接続が異なります。今の接続でI/O遅延を測り直してください。"
                )
            return "I/O遅延測定時と設定が異なります。接続と機器の設定を確認してください。"
        if "max_callback_records" in message or "manifest" in message and "budget" in message:
            return (
                "録音中の診断記録が上限を超えます。スイープ回数を減らすか、1回を短くしてください。"
            )
        if message.startswith("MemoryError:") or "memory budget" in message:
            return "予定した録音がメモリの上限を超えます。スイープ回数を減らすか、1回を短くしてください。"
    if message.startswith("MemoryError:") or "memory budget" in message:
        return "処理に必要なメモリを確保できません。使用メモリの上限と空き容量を確認してください。"
    if len(line) > 72:
        # 帯域などの入力エラーは、設定方法を残し、入力した値の列は詳細へ送る。
        first, separator, _ = line.partition("。")
        line = first + separator
    if len(line) <= 72 and line.endswith(("。", "ません", "ください")):
        return line
    return _NEXT_ACTION.get(
        kind, "操作に失敗しました。エラーの詳細で原因と保存先を確認してください。"
    )


class Activity(QWidget):
    """処理中の案内とエラーを保ち、閲覧中は通常の案内だけを隠す。"""

    def __init__(self):
        super().__init__()
        self.notice = QLabel()
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        self.notice.setObjectName("statusMessage")
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.elapsed = QLabel()
        self.elapsed.setProperty("muted", True)
        self.elapsed.setToolTip("この操作を始めてからの時間（分・秒）。準備や終了処理も含みます。")
        self.elapsed.setAccessibleDescription(self.elapsed.toolTip())
        self.elapsed.hide()
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._detail = ""
        self._quiet = False
        self._important = False
        self.details_button = QPushButton("エラーの詳細")
        self.details_button.clicked.connect(self._show_details)
        self.details_button.hide()
        bar = QHBoxLayout(self)
        bar.setContentsMargins(0, 0, 8, 0)
        bar.addWidget(self.notice, 1)
        bar.addWidget(self.elapsed)
        bar.addWidget(self.details_button)

    def start(self) -> None:
        self._clock.start()
        self._tick()
        self.elapsed.show()
        self._timer.start(1000)

    def _tick(self) -> None:
        # イベント処理が遅れる場合もあるため、通知回数を時計の代わりにしない。
        minutes, seconds = divmod(self._clock.elapsed() // 1000, 60)
        self.elapsed.setText(f"経過 {minutes}:{seconds:02d}")

    def finish(self) -> None:
        self._timer.stop()
        self.elapsed.hide()

    def set_quiet(self, enabled: bool) -> None:
        self._quiet = enabled
        self.setVisible(not enabled or self._important)

    def message(self, text: str, *, important: bool = False) -> None:
        changed = self.notice.text() != text
        self._important = important
        self._detail = ""
        self.details_button.hide()
        self.notice.setText(text)
        self.notice.setVisible(bool(text))
        if self._quiet:
            self.setVisible(important)
        # 作業の区切りと案内だけを通知し、秒表示やメーターの更新は読み上げない。
        if text and changed and self.isVisible() and QAccessible.isActive():
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self.notice, text))

    def problem(self, summary: str, detail: str) -> None:
        self.message(summary, important=True)
        self._detail = detail
        self.details_button.show()

    def _show_details(self) -> None:
        # 別の操作が始まっても、ダイアログに表示した原文とコピーする内容を一致させる。
        detail = self._detail
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("エラーの詳細")
        dialog.resize(610, 340)
        title = QLabel()
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setText(self.notice.text())
        title.setWordWrap(True)
        body = QTextEdit()
        body.setReadOnly(True)
        body.setTabChangesFocus(True)
        body.document().setDocumentMargin(12)
        body.setAccessibleName("エラーの原文")
        body.setPlainText(detail)
        copy = QPushButton("原文をコピー")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(detail))
        close = QPushButton("閉じる")
        close.setDefault(True)
        close.clicked.connect(dialog.accept)
        actions = QHBoxLayout()
        actions.addWidget(copy)
        actions.addStretch()
        actions.addWidget(close)
        layout = QVBoxLayout(dialog)
        layout.addWidget(title)
        layout.addWidget(body, 1)
        layout.addLayout(actions)
        dialog.open()
