"""Qtイベントループを塞がずに1操作を実行し、終了と保存を待つ。"""

import json
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal


def _worker_program() -> str:
    # Windowsのgui-scriptsはpythonwで起動する。子には標準pipeを持つpythonを使う。
    executable = Path(sys.executable)
    if sys.platform == "win32" and executable.name.casefold() == "pythonw.exe":
        return str(executable.with_name("python.exe"))
    return sys.executable


class JobRunner(QObject):
    progress = Signal(dict)
    succeeded = Signal(str, dict)
    failed = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process: QProcess | None = None
        self.kind: str | None = None
        self._request = b""
        self._cancel_requested = False
        self._terminal: tuple[str, dict | str] | None = None
        self._stderr = b""

    @property
    def is_busy(self) -> bool:
        return self._process is not None

    def start(self, kind: str, payload: dict) -> None:
        if self.is_busy:
            raise RuntimeError("実行中の操作が終了するまでお待ちください。")
        # GUI側の入力をこの時点で固定する。Qtのスレッドから音声APIを呼ばない。
        self._request = json.dumps({"kind": kind, "payload": payload}, allow_nan=False).encode(
            "ascii"
        )
        self._terminal = None
        self._cancel_requested = False
        self._stderr = b""
        self.kind = kind
        process = QProcess(self)
        if sys.platform == "win32" and "enable_asio" in payload:
            # sounddeviceは最初のimport時に変数の「存在」でDLLを選ぶ。
            # 保守用に標準DLLを指定した場合は、親が持つ値が "0" でも子から除く。
            environment = QProcessEnvironment.systemEnvironment()
            if payload["enable_asio"]:
                environment.insert("SD_ENABLE_ASIO", "1")
            else:
                environment.remove("SD_ENABLE_ASIO")
            process.setProcessEnvironment(environment)
        self._process = process
        process.started.connect(self._started)
        process.readyReadStandardOutput.connect(self._read_events)
        process.readyReadStandardError.connect(self._read_errors)
        process.errorOccurred.connect(self._process_error)
        process.finished.connect(self._finished)
        if getattr(sys, "frozen", False):
            # 配布版の sys.executable はGUI本体。標準入出力のある専用の子を使う。
            process.start(str(Path(sys._MEIPASS) / "PyRIR-worker.exe"), [])
        else:
            process.start(_worker_program(), ["-m", "pyrir.gui.worker"])

    def _started(self):
        request = self._request
        if self._cancel_requested:
            # 起動待ちの中断を、最初の録再要求と同時に届ける。
            request = json.dumps({**json.loads(request), "cancelled_at_start": True}).encode(
                "ascii"
            )
        self._process.write(request + b"\n")

    def cancel(self) -> None:
        # 起動前のクリックも保持する。kill/terminateによる正本の書込み中断はしない。
        if self._process is not None and not self._cancel_requested:
            self._cancel_requested = True
            if self._process.state() == QProcess.ProcessState.Running:
                self._process.write(b'{"cancel":true}\n')

    def _read_events(self):
        while self._process.canReadLine():
            line = bytes(self._process.readLine())
            try:
                event = json.loads(line)
                kind, data = event["event"], event["data"]
                if kind == "progress" and isinstance(data, dict):
                    self.progress.emit(data)
                elif kind == "result" and isinstance(data, dict):
                    self._terminal = ("result", data)
                elif kind == "error" and isinstance(data, str):
                    self._terminal = ("error", data)
                else:
                    raise ValueError("予期しない応答形式です。")
            except (ValueError, KeyError, TypeError) as exc:
                self._terminal = ("error", f"実行プロセスの応答を読み取れません。{exc}")

    def _read_errors(self):
        # バックエンドの詳細は終了異常時の診断用に末尾だけ残す。
        self._stderr = (self._stderr + bytes(self._process.readAllStandardError()))[-8192:]

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            # FailedToStartではfinishedが発火しない。
            self._complete("error", f"実行プロセスを起動できません。{self._process.errorString()}")

    def _finished(self, exit_code, exit_status):
        self._read_events()
        self._read_errors()
        terminal = self._terminal
        if exit_status == QProcess.ExitStatus.CrashExit or terminal is None:
            detail = self._stderr.decode("utf-8", errors="replace").strip()
            terminal = ("error", f"実行プロセスが終了しました（終了コード {exit_code}）。{detail}")
        elif exit_code != 0 and terminal[0] == "result":
            terminal = ("error", f"実行プロセスが異常終了しました（終了コード {exit_code}）。")
        self._complete(*terminal)

    def _complete(self, event, data):
        # 終了後にのみ通知する。受信側が次の操作を直ちに開始しても旧状態を消さない。
        self._process.deleteLater()
        self._process = None
        kind, self.kind = self.kind, None
        self._request = b""
        if event == "result":
            self.succeeded.emit(kind, data)
        else:
            self.failed.emit(kind, data)
