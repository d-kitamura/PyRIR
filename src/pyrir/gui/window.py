"""画面とジョブの接続。録再・保存・読込の成否は既存APIの結果から表示する。"""

from collections.abc import Callable
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pyrir.audio_devices import AudioInventory

from ._guide_topics import guide_topics
from .common import attach_help, brand_icon, brand_widget, help_topic, show_help
from .connection import ConnectionPage
from .measurement import MeasurementPage
from .results import ResultsPage
from .runner import JobRunner

_CAPTURE = {"level_check", "measure", "calibrate"}
_STOPPABLE = _CAPTURE | {"monitor"}
_OPERATIONS = {
    "inventory": "デバイス情報を更新中",
    "check": "接続を確認中",
    "inspect_excitation": "保存済みの測定信号を確認中",
    "open": "保存結果を検査中",
    "spectrum": "全長IRの周波数応答を計算中",
    "monitor": "レベルモニター",
    "level_check": "単発レベル確認",
    "measure": "音響測定",
    "calibrate": "ループバック校正",
}
# 通知は段階単位。取得後の保存を含む区間では進捗率や残り時間を推測しない。
_PHASES = {
    "design_inverse": "逆フィルタを準備中",
    "acquire": "録再・原録音の保存中",
    "level_summary": "録音レベルを集計中",
    "quality_diagnostics": "録音の品質を確認中",
    "analyze": "IRの解析・結果の保存中",
    "save_delay_analysis": "I/O遅延を照合し、結果を保存中",
    "assess_initial": "初回5試行を判定中",
    "save_initial": "初回の結果を保存中",
    "additional_trials": "追加の5試行を準備中",
}


class MainWindow(QMainWindow):
    """録再中にもナビゲーションと停止ボタンを同じ場所に保つ。"""

    def __init__(self, runner: JobRunner | None = None) -> None:
        super().__init__()
        self.setWindowTitle("PyRIR")
        self.setWindowIcon(brand_icon())
        self.resize(1080, 780)
        self.runner = runner if runner is not None else JobRunner(self)
        self._active: str | None = None
        self._open_path = ""
        self._source_warnings: list = []
        self._stopping = False
        self._closing = False
        self.connection = ConnectionPage()
        self.measurement = MeasurementPage()
        self.results = ResultsPage()
        self.pages = QStackedWidget()
        self.title = QLabel()
        self.title.setObjectName("pageTitle")
        self.route = QLabel("接続未選択")
        self.route.setTextFormat(Qt.TextFormat.PlainText)
        self.route.setWordWrap(True)
        self.route.setProperty("muted", True)
        self.notice = QLabel(
            "「デバイス情報を更新」から始めます。保存済みの測定は「結果」で開けます。"
        )
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        self.notice.setObjectName("statusMessage")
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.stop = QPushButton("停止")
        self.stop.setProperty("danger", True)
        attach_help(self.stop, "stop")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self._cancel)
        self._build_layout()
        self.connection.refresh_requested.connect(
            lambda: self._start("inventory", {"enable_asio": self.connection.enable_asio})
        )
        self.connection.changed.connect(self._connection_changed)
        self.connection.check_requested.connect(self._check)
        self.measurement.start_requested.connect(self._capture)
        self.measurement.monitor.start_requested.connect(self._monitor)
        self.measurement.monitor.stop_requested.connect(self._cancel)
        self.measurement.monitor.notice_changed.connect(self.notice.setText)
        self.measurement.inspect_excitation_requested.connect(
            lambda source: self._start("inspect_excitation", source)
        )
        self.results.open_requested.connect(self.open_session)
        self.results.calibration_requested.connect(self._review_calibration)
        self.results.spectrum_requested.connect(
            lambda path: self._start("spectrum", {"path": path})
        )
        self.runner.progress.connect(self._progress)
        self.runner.succeeded.connect(self._finished)
        self.runner.failed.connect(self._failed)
        for key, callback in (("F1", self._help), ("Escape", self._cancel)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(callback)
        QApplication.instance().focusChanged.connect(self._focus_changed)
        self._navigate(0)
        self._update_preparation()

    def _build_layout(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 20, 12, 16)
        side.setSpacing(8)
        side.addWidget(brand_widget())
        side.addSpacing(14)
        self.navigation = QButtonGroup(self)
        for index, (title, widget) in enumerate(
            (("接続", self.connection), ("測定", self.measurement), ("結果", self.results))
        ):
            button = QPushButton(title)
            button.setProperty("nav", True)
            button.setCheckable(True)
            button.setMinimumWidth(92)
            self.navigation.addButton(button, index)
            side.addWidget(button)
            if widget is self.connection:
                scroll = QScrollArea()
                scroll.setFrameShape(QFrame.Shape.NoFrame)
                scroll.setWidgetResizable(True)
                scroll.setWidget(widget)
                self.pages.addWidget(scroll)
            else:
                # 測定タブと結果の数値表・詳細はそれぞれ独自にスクロールする。
                # 外側にも可変スクロールを置くと、長いパスの折返しと図の高さが
                # 互いに再レイアウトを要求し、Qtのリサイズが終わらない場合がある。
                self.pages.addWidget(widget)
        self.navigation.idClicked.connect(self._navigate)
        side.addSpacing(12)
        self.tip_title = QLabel()
        self.field_tip = QLabel()
        for label, name in ((self.tip_title, "tipTitle"), (self.field_tip, "fieldTip")):
            label.setObjectName(name)
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            side.addWidget(label)
        sidebar.setMinimumWidth(self.fontMetrics().horizontalAdvance("あ" * 12) + 24)
        side.addStretch()
        help_button = QPushButton("設定ヘルプ")
        help_button.clicked.connect(self._help)
        side.addWidget(help_button)
        shell.addWidget(sidebar)
        content = QVBoxLayout()
        content.setContentsMargins(16, 12, 16, 12)
        header = QHBoxLayout()
        header.addWidget(self.title)
        header.addStretch()
        header.addWidget(self.route)
        content.addLayout(header)
        content.addWidget(self.pages, 1)
        footer = QHBoxLayout()
        footer.addWidget(self.notice, 1)
        footer.addWidget(self.stop)
        content.addLayout(footer)
        shell.addLayout(content, 1)

    def _navigate(self, index: int) -> None:
        button = self.navigation.button(index)
        self.pages.setCurrentIndex(index)
        button.setChecked(True)
        self.title.setText(button.text())
        self._show_tip("")

    def _focus_changed(self, previous: QWidget | None, current: QWidget | None) -> None:
        if current is not None and current.window() == self:
            self._show_tip(help_topic(current))

    def _show_tip(self, key: str) -> None:
        entry = guide_topics().get(key)
        if entry and entry.summary:
            title = entry.title.partition("（")[0]
            body = entry.summary[0]
        else:
            title = "設定のヒント"
            body = "項目を選ぶと、ここに説明が出ます。「?」か F1 で詳しく読めます。"
        self.tip_title.setText(f'<p style="line-height:130%">{escape(title)}</p>')
        self.field_tip.setText(f'<p style="line-height:145%">{escape(body)}</p>')

    def _help(self) -> None:
        focus = QApplication.focusWidget()
        show_help(focus or self, help_topic(focus))

    def _connection_changed(self) -> None:
        self.measurement.invalidate_connection()
        self.measurement.set_sample_rate(self.connection.sample_rate())
        self.route.setText(self.connection.route_summary())
        problem = self._update_preparation()
        if self._active is None and self.pages.currentIndex() == 0:
            self.notice.setText(
                problem
                or "「接続テスト」で設定を確認するか、「測定」で信号と保存先を選んでください。"
            )

    def _update_preparation(self) -> str:
        # 保存済みの機器一覧と入力値だけで判定する。接続テストを自動実行しない。
        problem = ""
        try:
            self.connection.request_settings()
        except (ValueError, TypeError, OverflowError) as error:
            problem = str(error)
        self.measurement.preparation.set_connection(problem, self.connection.test_summary)
        return problem

    def _request(self, kind: str, make_payload: Callable[[], dict]) -> None:
        if self._active:
            return
        try:
            payload = make_payload()
        except (ValueError, TypeError, OSError) as error:
            self.notice.setText(str(error))
        else:
            self._start(kind, payload)

    def _check(self, probe: bool) -> None:
        self._request(
            "check",
            lambda: {
                **self.connection.request_settings(require_clock=probe),
                "probe_duplex": probe,
            },
        )

    def _monitor(self, repeat: bool) -> None:
        def settings() -> dict:
            # 無音の入力確認には、励振・校正・保存先の設定は要らない。
            connection = self.connection.request_settings()
            if repeat:
                rate = connection["selection"]["sample_rate_hz"]
                connection.update(self.measurement.excitation_parameters(rate))
            return {**connection, "repeat": repeat}

        self._request("monitor", settings)

    def _capture(self, kind: str) -> None:
        def settings() -> dict:
            connection = self.connection.request_settings()
            rate = connection["selection"]["sample_rate_hz"]
            measurement = self.measurement.parameters(kind, rate)
            reference = measurement["reference"]
            if reference and (statement := reference.pop("clock_evidence", None)):
                # 校正時の申告文を画面で読み、今回の接続にも該当すると確認した場合。
                # ドライバ・機器・chなど実際の選択値は引き続き現在の接続から渡す。
                connection["selection"]["clock_evidence"] = statement
            return {**connection, **measurement}

        self._request(kind, settings)

    def _review_calibration(self, report: dict) -> None:
        # 結果を見ただけでは次の測定条件を変えない。ここでは候補を示すだけで、
        # 適用には測定画面で同じ接続の継続を明示する必要がある。
        doc = report["document"]
        bundle = doc.get("result_bundle")
        self.measurement.set_calibration(
            {
                **doc,
                "calibration_bundle_path": str(Path(report["path"]) / bundle["path"])
                if bundle
                else None,
            }
        )
        self.measurement.tabs.setCurrentIndex(2)
        self._navigate(1)

    def open_session(self, path: str) -> None:
        self._source_warnings = []
        self._start("open", {"path": path})

    def _start(self, kind: str, payload: dict) -> None:
        if self._active or self._closing:
            return
        if kind == "open":
            self._open_path = payload["path"]
        self._active = kind
        if kind in _CAPTURE:
            self.measurement.clear_level()
        self._stopping = False
        self._busy(True)
        if kind == "monitor":
            self.measurement.monitor.begin(payload["repeat"])
        else:
            self.notice.setText(_OPERATIONS[kind])
        try:
            self.runner.start(kind, payload)
        except (ValueError, RuntimeError, OSError) as error:
            self._failed(kind, str(error))

    def _busy(self, busy: bool) -> None:
        self.connection.set_busy(busy)
        self.measurement.set_busy(busy, monitoring=self._active == "monitor")
        self.results.set_busy(busy)
        self.stop.setEnabled(busy and self._active in _STOPPABLE and not self._stopping)

    def _progress(self, event: dict) -> None:
        if self._stopping or self._active is None:
            return
        if self._active == "monitor":
            if event.get("phase") == "monitor_startup":
                self.measurement.monitor.preparing(event["stage"])
            elif event.get("phase") == "monitor":
                self.measurement.monitor.update_levels(event)
            return
        stage = _PHASES.get(event.get("phase"), _OPERATIONS[self._active])
        trial = event.get("trial")
        if trial is not None:
            stage = f"試行 {trial} / {event['planned_trials']}　{stage}"
        self.notice.setText(stage)

    def _cancel(self) -> None:
        if self._active in _STOPPABLE and not self._stopping:
            self._stopping = True
            self.stop.setEnabled(False)
            if self._active == "monitor":
                self.measurement.monitor.stopping()
                self.notice.setText("モニターを停止し、機器の解放を待っています。")
            else:
                self.notice.setText(
                    "停止を要求しました。取得済みのデータの保存と終了処理を待っています。"
                )
            self.runner.cancel()

    def _idle(self) -> None:
        self._active = None
        self._busy(False)
        if self._closing:
            QTimer.singleShot(0, self.close)

    def _finished(self, kind: str, report: dict) -> None:
        self._idle()
        if self._closing:
            return
        if kind == "inventory":
            self.connection.set_inventory(AudioInventory.from_dict(report))
            self.notice.setText(self.connection.inventory_status.text())
        elif kind == "check":
            self.connection.set_check_result(report)
            self._update_preparation()
            self.notice.setText(
                "接続確認が終了しました。「接続確認」欄に各操作の結果を表示しました。"
            )
        elif kind == "inspect_excitation":
            self.measurement.set_excitation(report)
            self.notice.setText("保存済みの測定信号の条件を読み込みました。")
        elif kind == "open":
            self.results.show_result({**report, "source_warnings": self._source_warnings})
            doc = report["document"]
            status = {"completed": "完了", "cancelled": "中断", "failed": "失敗"}.get(
                doc["status"], doc["status"]
            )
            warnings = doc.get("warnings") or doc.get("bundle_warnings") or self._source_warnings
            attention = "　警告あり" if warnings else ""
            self.notice.setText(f"実行状態：{status}{attention}　読込済み：{report['path']}")
        elif kind == "spectrum":
            try:
                self.results.show_spectrum(report)
            except ValueError as error:
                # 表示後に同じパスが別のセッションへ交換された場合は元の図を保持する。
                self.notice.setText(f"{error} セッションを開き直してください。")
            else:
                self.notice.setText(
                    "全長IRから振幅と位相を計算しました。表示する測定量を選べます。"
                )
        elif kind == "monitor":
            self.measurement.monitor.finish(report)
            self.notice.setText("レベルモニターを停止しました。録音は保存していません。")
        elif kind in _CAPTURE:
            self._capture_finished(kind, report)

    def _capture_finished(self, kind: str, report: dict) -> None:
        if kind == "calibrate":
            self.measurement.set_calibration(report)
        else:
            self.measurement.set_level(report)
        # 校正の不成立・録再の中断・WAVのみ失敗も、保存されたセッションへ進める。
        if any("audio catalog changed" in reason for reason in report.get("reasons", [])):
            self.connection.inventory_failed("録再時にデバイス一覧が変わりました。")
        if kind != "level_check":
            self._navigate(2)
        self._source_warnings = report.get("source_warnings", [])
        self._start("open", {"path": report["path"]})

    def _failed(self, kind: str, message: str) -> None:
        self._idle()
        if self._closing:
            return
        if kind == "inventory" or "audio catalog changed" in message:
            self.connection.inventory_failed(message)
        elif kind == "check":
            self.connection.check_failed(message)
            self._update_preparation()
        if kind == "open":
            self.results.open_failed(self._open_path, message)
        elif kind == "monitor":
            self.measurement.monitor.finish(error=message)
        self.notice.setText(f"{_OPERATIONS[kind]}：{message}")

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._active is None:
            event.accept()
            return
        event.ignore()
        if self._closing:
            return
        if self._active in _CAPTURE:
            answer = QMessageBox.question(
                self,
                "実行中の測定",
                "停止を要求し、取得済みデータの保存が終わったらPyRIRを閉じますか？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._closing = True
        if self._active is None:
            # 確認ダイアログの表示中にも、ワーカーは終了できる。
            QTimer.singleShot(0, self.close)
        elif self._active in _STOPPABLE:
            self._cancel()
        else:
            self.notice.setText("現在の処理が終わったらPyRIRを閉じます。")
