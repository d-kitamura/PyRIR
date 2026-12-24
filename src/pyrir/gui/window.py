"""画面とジョブの接続。録再・保存・読込の成否は既存APIの結果から表示する。"""

from collections.abc import Callable
from html import escape
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pyrir.audio_devices import AudioInventory

from ._activity import Activity, failure_hint
from ._display_loader import DisplayLoader
from ._guide_route import navigate
from ._guide_topics import guide_topics
from ._result_messages import state_text
from ._session_header import SessionHeader
from .common import attach_help, brand_icon, brand_widget, help_topic, show_help
from .connection import ConnectionPage
from .history import HistoryPanel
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
    "history": "測定データ一覧を取得中",
    "monitor": "レベルモニター",
    "level_check": "レベル確認（1回）",
    "measure": "音響測定",
    "calibrate": "I/O遅延測定",
}
# 通知は段階単位。取得後の保存を含む区間では進捗率や残り時間を推測しない。
_PHASES = {
    "design_inverse": "逆フィルタを準備中",
    "acquire": "再生・録音と保存を実行中",
    "level_summary": "録音レベルを集計中",
    "quality_diagnostics": "録音の品質を確認中",
    "analyze": "インパルス応答を計算し、結果を保存中",
    "save_delay_analysis": "I/O遅延測定時の設定を確認し、結果を保存中",
    "assess_initial": "最初の5回の結果を確認中",
    "save_initial": "初回の結果を保存中",
    "additional_trials": "追加の5回を準備中",
}

# アプリが音声ドライバの出力バッファに書き込んだ区間を示す。
# 物理端子から音が出たことや、ケーブルで入力に戻ったことまでは分からない。
_CALIBRATION_OUTPUT = {
    "pre": "録音中　スイープ前の無音を送っています。",
    "sweep": "録音中　機器にスイープ信号を送っています。",
    "post": "スイープ送信済み　音を出さずに録音を続けています。",
    "done": "信号の送信を終えました。機器の終了処理と録音の保存を待っています。",
}


class _RouteLabel(QLabel):
    """タイトル横の残り幅で接続情報を示し、名称の長さで画面幅を広げない。"""

    def __init__(self):
        super().__init__()
        self._full = self._compact = "接続未選択"
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setProperty("muted", True)
        self.setAccessibleName("現在の接続")
        self.set_route(self._full, self._compact)

    def set_route(self, full: str, compact: str) -> None:
        self._full, self._compact = full, compact
        self.setAccessibleDescription(full)
        # ドライバ名に含まれる記号をツールチップでHTMLとして解釈させない。
        self.setToolTip(f"<qt>{escape(full)}</qt>")
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._fit()

    def _fit(self):
        metrics = self.fontMetrics()
        width = self.contentsRect().width()
        if metrics.horizontalAdvance(self._full) <= width:
            self.setText(self._full)
        else:
            # さらに狭いときも末尾の入出力ch・Hzをできるだけ残す。
            self.setText(metrics.elidedText(self._compact, Qt.TextElideMode.ElideLeft, width))


class MainWindow(QMainWindow):
    """録再中にもナビゲーションと停止ボタンを同じ場所に保つ。"""

    def __init__(self, runner: JobRunner | None = None) -> None:
        super().__init__()
        self.setWindowTitle("PyRIR")
        self.setWindowIcon(brand_icon())
        self.resize(1280, 800)
        self.runner = runner if runner is not None else JobRunner(self)
        self._active: str | None = None
        self._open_path = ""
        self._delay_ids: dict[str, str] = {}
        self._review_id = None
        self._awaiting_phase = False
        self.display = DisplayLoader(self)
        self._display_warnings = {}
        self._source_warnings: list = []
        self._stopping = False
        self._closing = False
        self.connection = ConnectionPage()
        self.measurement = MeasurementPage()
        self.results = ResultsPage()
        self.history = HistoryPanel(self)
        self.pages = QStackedWidget()
        self.title = QLabel()
        self.title.setObjectName("pageTitle")
        self.route = _RouteLabel()
        self.activity = Activity()
        attach_help(self.activity.details_button, "error-details")
        self.notice = self.activity.notice
        self.activity.message(
            "「デバイス情報を更新」から始めます。保存済みの測定は「結果」で開けます。"
        )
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
        self.connection.measurement_requested.connect(lambda: self._navigate(1))
        self.measurement.phase_requested.connect(self._saved_phase)
        self.results.expand_requested.connect(self._toggle_expanded)
        self.measurement.start_requested.connect(self._capture)
        self.measurement.monitor.start_requested.connect(self._monitor)
        self.measurement.monitor.stop_requested.connect(self._cancel)
        self.measurement.monitor.notice_changed.connect(self.activity.message)
        self.measurement.inspect_excitation_requested.connect(
            lambda source: self._start("inspect_excitation", source)
        )
        self.history.scan_requested.connect(self._scan_history)
        self.history.selection_changed.connect(self.display.select)
        self.history.delays_changed.connect(self._delay_sources)
        self.measurement.review_requested.connect(self._request_review)
        self.results.phase.target_chosen.connect(self.history.focus_checked)
        self.results.gate.target_chosen.connect(self.history.focus_checked)
        self.history.details_requested.connect(self.results.leave_single)
        self.results.single_mode_changed.connect(self._single_mode_changed)
        self.display.changed.connect(self._display_changed)
        self.results.calibration_requested.connect(self._review_calibration)
        self.runner.progress.connect(self._progress)
        self.runner.succeeded.connect(self._finished)
        self.runner.failed.connect(self._failed)
        for key, callback in (
            ("F1", self._help),
            ("Escape", self._escape),
            ("Ctrl+H", self._show_history),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(callback)
        # タブ間を矢印で移ると、フォーカスは同じタブバーに残る。
        for bar in (
            self.measurement.tabs.tabBar(),
            self.results.plot_choice,
            self.results.tabs.tabBar(),
        ):
            bar.currentChanged.connect(self._tab_changed)
        QApplication.instance().focusChanged.connect(self._focus_changed)
        self._navigate(0)
        self._update_preparation()

    def _build_layout(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        shell = QVBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.expanded = False
        self.toolbar = QFrame()
        self.toolbar.setObjectName("navigationBar")
        self._nav_layout = nav = QHBoxLayout(self.toolbar)
        nav.setContentsMargins(24, 0, 22, 0)
        nav.setSpacing(0)
        nav.addWidget(brand_widget())
        nav.addSpacing(38)
        self.navigation = QButtonGroup(self)
        for index, (name, widget) in enumerate(
            (
                ("connection", self.connection),
                ("measurement", self.measurement),
                ("results", self.results),
            )
        ):
            topic = name + "-page"
            icon = ("connect", "measure", "results")[index]
            button = QPushButton(QIcon(f"pyrir:{icon}.svg"), guide_topics()[topic].title)
            attach_help(button, topic)
            button.setProperty("nav", True)
            button.setCheckable(True)
            button.setIconSize(QSize(19, 19))
            button.setMinimumWidth(120)
            button.setMinimumHeight(58)
            self.navigation.addButton(button, index)
            nav.addWidget(button)
            self.pages.addWidget(widget)
        self.navigation.idClicked.connect(self._navigate)
        nav.addStretch()
        hints = QPushButton("ヒント")
        hints.setCheckable(True)
        hints.setProperty("nav", True)
        hints.setToolTip("選択中の項目の説明を表示します")
        nav.addWidget(hints)
        self.help_button = QPushButton(QIcon("pyrir:help.svg"), "ヘルプ　F1")
        self.help_button.setProperty("nav", True)
        self.help_button.clicked.connect(self._help)
        nav.addWidget(self.help_button)
        shell.addWidget(self.toolbar)
        self.hints = QFrame()
        hint_row = QHBoxLayout(self.hints)
        hint_row.setContentsMargins(24, 4, 24, 4)
        self.tip_title = QLabel()
        self.field_tip = QLabel()
        for label, name in ((self.tip_title, "tipTitle"), (self.field_tip, "fieldTip")):
            label.setObjectName(name)
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hint_row.addWidget(self.tip_title, 1)
        hint_row.addWidget(self.field_tip, 4)
        self.hints.hide()
        hints.toggled.connect(self.hints.setVisible)
        shell.addWidget(self.hints)

        self.header = QWidget()
        self.header.setMinimumHeight(41)
        header = QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(14)
        header.addWidget(self.title)
        self.caption = QLabel("マイクとスピーカーをつないだ機器を選びます。")
        self.caption.setProperty("muted", True)
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.caption, 1)
        header.addWidget(self.route, 1)
        self.connection.refresh.setIcon(QIcon("pyrir:sync.svg"))
        header.addWidget(self.connection.refresh)
        self.session_header = SessionHeader(self.history, self.results)
        header.addWidget(self.session_header, 1)
        self._content = content = QVBoxLayout()
        content.setContentsMargins(20, 10, 20, 10)
        content.setSpacing(8)
        content.addWidget(self.header)
        content.addWidget(self.pages, 1)
        footer = QHBoxLayout()
        footer.addWidget(self.activity, 1)
        footer.addWidget(self.stop)
        content.addLayout(footer)
        body = QWidget()
        body.setLayout(content)
        self.workspace = QSplitter(Qt.Orientation.Horizontal)
        self.workspace.setChildrenCollapsible(False)
        self.workspace.setHandleWidth(4)
        self.workspace.addWidget(self.history)
        self.workspace.addWidget(body)
        self.workspace.setStretchFactor(0, 0)
        self.workspace.setStretchFactor(1, 1)
        self.workspace.setSizes([250, 960])
        shell.addWidget(self.workspace, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 広い画面で左右に余白を設け、幅が限られるときはグラフや入力欄を優先する。
        margin = min(50, max(12, (self.width() - 1110) // 5))
        self._nav_layout.setContentsMargins(margin - 4, 0, margin, 0)
        self._content.setContentsMargins(margin, 12 if self.height() >= 750 else 8, margin, 10)

    def _navigate(self, index: int) -> None:
        if self.expanded:
            self._toggle_expanded()
        if index != 2:
            self.results.leave_single()
        button = self.navigation.button(index)
        # 一覧を併設する「結果」では、隠れた測定ボタン列の最小幅を加算しない。
        # 右側の幅は結果の見出しとスクロール可能な表示領域に合わせる。
        self.pages.setSizePolicy(
            QSizePolicy.Policy.Ignored if index == 2 else QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Preferred,
        )
        self.pages.setCurrentIndex(index)
        if QApplication.focusWidget() in self.navigation.buttons():
            button.setFocus()
        button.setChecked(True)
        self.title.setText(button.text())
        self._awaiting_phase = False
        self._show_route()
        self.connection.refresh.setVisible(index == 0)
        self.session_header.setVisible(index == 2)
        self.history.setVisible(index == 2 and self.session_header.list_button.isChecked())
        self._update_footer()
        self._show_tip(help_topic(button))

    def _toggle_expanded(self):
        # 図を広げても処理中の停止ボタンとエラー表示は残す。
        self.expanded = not self.expanded
        self.toolbar.setVisible(not self.expanded)
        self.header.setVisible(not self.expanded)
        self.history.setVisible(not self.expanded and self.session_header.list_button.isChecked())
        self.results.set_expanded(self.expanded)

    def _escape(self):
        if self._active in _STOPPABLE:
            self._cancel()
        elif self.expanded:
            self._toggle_expanded()

    def _show_route(self):
        page = self.pages.currentIndex()
        intro = page == 0 and self.connection.host.currentData() is None
        self.caption.setVisible(intro)
        self.route.setVisible(page != 2 and not intro)

    def _saved_phase(self):
        self._navigate(2)
        if not self.results.open_view("phase"):
            self.session_header.set_open(True)
            self.history.focus_list()
            self._awaiting_phase = True
            self.activity.message(
                "一覧から位相応答を確認したいRIRを選んでください。", important=True
            )
        else:
            self.results.tabs.setCurrentWidget(self.results.graph)

    def _update_footer(self) -> None:
        # 閲覧時は下端まで結果に使う。別画面から移動しても、録再中は停止できる。
        results = self.pages.currentWidget() is self.results
        self.stop.setVisible(not results or self._active in _STOPPABLE)
        self.activity.set_quiet(results and self._active is None)

    def _tab_changed(self) -> None:
        focused = QApplication.focusWidget()
        if focused is self.sender():
            self._show_tip(help_topic(focused))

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

    def open_topic(self, key: str):
        navigate(self, key)

    def _help(self) -> None:
        focus = QApplication.focusWidget()
        topic = help_topic(focus)
        if not topic:
            topic = (
                "connection-page",
                help_topic(self.measurement.tabs.tabBar()),
                self.results.current_topic(),
            )[self.pages.currentIndex()]
        show_help(focus or self, topic)

    def _connection_changed(self) -> None:
        self.measurement.invalidate_connection()
        self.measurement.set_channels(
            self.connection.input.channel.currentData(),
            self.connection.output.channel.currentData(),
        )
        self.measurement.set_sample_rate(self.connection.sample_rate())
        self.route.set_route(
            self.connection.route_summary(), self.connection.route_summary(compact=True)
        )
        self._show_route()
        problem = self._update_preparation()
        if self._active is None and self.pages.currentIndex() == 0:
            self.activity.message(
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
        self.measurement.set_connection_status(problem, self.connection.test_summary)
        return problem

    def _request(self, kind: str, make_payload: Callable[[], dict]) -> None:
        if self._active:
            return
        try:
            payload = make_payload()
        except (ValueError, TypeError, OSError, OverflowError) as error:
            message = str(error)
            hint = failure_hint(kind, message)
            if kind == "calibrate":
                self.measurement.calibration_feedback.blocked(hint)
                self.measurement.reveal_calibration_feedback()
                title = f"I/O遅延測定を開始できません。{hint}"
                if hint == message:
                    self.activity.message(title)
                else:
                    self.activity.problem(title, message)
                return
            if hint == message:
                self.activity.message(hint)
            else:
                self.activity.problem(hint, message)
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
            # 無音の入力確認には、励振・I/O遅延測定・保存先の設定は要らない。
            connection = self.connection.request_settings()
            if repeat:
                rate = connection["selection"]["sample_rate_hz"]
                connection.update(self.measurement.excitation_parameters(rate))
            return {**connection, "repeat": repeat}

        self._request("monitor", settings)

    def _capture(self, kind: str) -> None:
        def settings() -> dict:
            try:
                connection = self.connection.request_settings()
            except ValueError as error:
                if kind == "calibrate":
                    raise ValueError(f"「接続」画面　{error}") from error
                raise
            rate = connection["selection"]["sample_rate_hz"]
            measurement = self.measurement.parameters(kind, rate)
            if kind == "measure" and (count := measurement["repetitions"]) > 1:
                # 複数周期を1ストリームで録音する。1回15秒・48kHz・128標本で
                # 約5625回の通知が必要。実際の上限とメモリ予算は録再前に検査する。
                connection["acquisition"]["max_callback_records"] = min(30000, 6000 * count)
            reference = measurement["reference"]
            if reference and (statement := reference.pop("clock_evidence", None)):
                # I/O遅延測定時の申告文を画面で読み、今回の接続にも該当すると確認した場合。
                # ドライバ・機器・chなど実際の選択値は引き続き現在の接続から渡す。
                connection["selection"]["clock_evidence"] = statement
            return {**connection, **measurement}

        self._request(kind, settings)

    def _delay_sources(self, rows: list[dict]):
        self._delay_ids = {row["path"]: row["session_id"] for row in rows}
        self.results.phase.set_sources(rows)
        self.measurement.set_delay_history(rows)

    def _request_review(self, path: str):
        if self._active or self._closing or path not in self._delay_ids:
            return
        self._review_id = self._delay_ids[path]
        self._start("open", {"path": path})

    def _review_calibration(self, report: dict) -> None:
        # 選択中の結果を再確認した場合だけ選択を保つ。別の結果は候補として示す。
        doc = report["document"]
        bundle = doc.get("result_bundle")
        self._navigate(1)
        self.measurement.review_calibration(
            {
                **doc,
                "calibration_bundle_path": str(Path(report["path"]) / bundle["path"])
                if bundle
                else None,
            }
        )

    def open_session(self, path: str) -> None:
        self._source_warnings = []
        self._start("open", {"path": path})

    def _show_history(self) -> None:
        if not self._closing and not self._active:
            self._navigate(2)
            self.session_header.set_open(True)
            self.history.focus_list()

    def _scan_history(self, path):
        if self._active or self._closing:
            return
        self._start("history", {"path": path})

    def _single_mode_changed(self, single):
        self.display.keep_comparison(single)
        self.history.set_single(single)
        if not single and self.results.waiting_for_single:
            # 単独の測定で読込待ち・失敗・振幅なしのまま抜けても、通常表示に戻す。
            self._display_changed()

    def _display_changed(self):
        if self._closing:
            return
        chosen = self.display.selected
        current = self.display.current
        errors = self.display.errors
        for _, report in chosen:
            warnings = self._display_warnings.get(report["document"].get("session_id"))
            if warnings:
                report["source_warnings"] = warnings
        if chosen:
            if self.results.comparing and "magnitude" not in chosen[0][1]["plots"]:
                self.results.show_single_message(
                    "この測定には比較できる全長の振幅応答がありません。"
                )
            else:
                self.results.show_results(chosen, current)
                if self._awaiting_phase and self.results.open_view("phase"):
                    self._awaiting_phase = False
                    self.results.tabs.setCurrentWidget(self.results.graph)
        elif self.results.single_mode:
            self.results.show_single_message(
                "測定を開けません。一覧で別の測定を選んでください。"
                if errors
                else "測定を読み込んでいます…"
            )
        elif errors:
            self.results.open_failed(errors[0][0], "左の一覧を更新し、保存内容を確認してください。")
        else:
            self.results.clear(loading=bool(self.display.pending))
        # 表示計算が終わる前に録再を始めても、停止ボタンや取得の通知を変えない。
        if self._active:
            return
        if self.display.pending:
            self.activity.message(
                f"保存結果を検査し、振幅・位相を計算中　残り {self.display.pending} 件",
                important=True,
            )
        elif errors:
            self.activity.problem(
                f"{len(errors)}件を開けませんでした。一覧を更新して保存内容を確認してください。",
                "\n\n".join(f"{path}\n{msg}" for path, msg in errors),
            )
        else:
            self.activity.message(
                "" if chosen else "「測定データ一覧」から表示する結果を選んでください。"
            )

    def _start(self, kind: str, payload: dict) -> None:
        if self._active or self._closing:
            return
        if kind == "open":
            self._open_path = payload["path"]
        if self.expanded:
            self._toggle_expanded()
        self._active = kind
        self.activity.start()
        if kind in _CAPTURE:
            self.measurement.clear_level()
        self._stopping = False
        self._busy(True)
        if kind == "monitor":
            self.measurement.monitor.begin(payload["repeat"])
        elif kind == "calibrate":
            self.measurement.clear_calibration()
            self._calibration_progress("準備中　保存先と測定信号を確認しています。")
            self.measurement.reveal_calibration_feedback()
        else:
            stage = "　準備中" if kind in _CAPTURE else ""
            self.activity.message(_OPERATIONS[kind] + stage)
        try:
            self.runner.start(kind, payload)
        except (ValueError, RuntimeError, OSError) as error:
            self._failed(kind, str(error))

    def _busy(self, busy: bool) -> None:
        self.connection.set_busy(busy)
        self.measurement.set_busy(busy, monitoring=self._active == "monitor")
        self.results.set_busy(busy)
        self.history.set_busy(busy)
        self.session_header.target.setEnabled(not busy)
        self.session_header.compare.setEnabled(not busy)
        self.stop.setEnabled(busy and self._active in _STOPPABLE and not self._stopping)
        self._update_footer()

    def _calibration_progress(self, stage: str):
        self.measurement.calibration_feedback.progress(stage)
        self.activity.message(f"I/O遅延測定　{stage}")

    def _progress(self, event: dict) -> None:
        if self._stopping or self._active is None:
            return
        if self._active == "monitor":
            if event.get("phase") == "monitor_startup":
                self.measurement.monitor.preparing(event["stage"])
            elif event.get("phase") == "monitor":
                self.measurement.monitor.update_levels(event)
            return
        operation = _OPERATIONS[self._active]
        stage = _PHASES.get(event.get("phase"), "")
        trial = event.get("trial")
        if self._active == "calibrate":
            if event.get("phase") == "acquire":
                # 機器の確認や接続に数秒かかることがある。ここではまだ出力前。
                stage = "再生・録音の準備中　機器に接続しています。"
            elif event.get("phase") == "calibration_output":
                stage = _CALIBRATION_OUTPUT[event["stage"]]
            if trial is not None:
                stage = f"{trial} / {event['planned_trials']} 回　{stage}"
            self._calibration_progress(stage)
            return
        if trial is not None:
            stage = f"試行 {trial} / {event['planned_trials']}　{stage}"
        self.activity.message(f"{operation}　{stage}".rstrip())

    def _cancel(self) -> None:
        if self._active in _STOPPABLE and not self._stopping:
            self._stopping = True
            self.stop.setEnabled(False)
            if self._active == "monitor":
                self.measurement.monitor.stopping()
                self.activity.message("モニターを停止し、機器との接続を閉じています。")
            elif self._active == "calibrate":
                self._calibration_progress("停止中　機器の終了処理と録音の保存を待っています。")
            else:
                self.activity.message("停止中です。ここまでの録音を保存してから終了します。")
            self.runner.cancel()

    def _idle(self) -> None:
        self.activity.finish()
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
            self.activity.message(self.connection.inventory_status.text())
        elif kind == "check":
            self.connection.set_check_result(report)
            self.measurement.set_connection_check(report)
            self._update_preparation()
            # 操作が完了しても、形式の照会や機器の解放が成功したとは限らない。
            if any(
                report[key]["status"] == "failed"
                for key in ("individual_input", "individual_output", "duplex_probe")
            ):
                self.activity.problem(
                    "接続テストに失敗しました。入出力の選択とサンプルレートを確認してください。",
                    self.connection.check_status.text(),
                )
            else:
                self.activity.message(self.connection.test_summary)
        elif kind == "inspect_excitation":
            self.measurement.set_excitation(report)
            self.activity.message("保存済みの測定信号の条件を読み込みました。")
        elif kind == "history":
            # 読めない場所を指定しても、それまでの履歴と表示の対応を失わない。
            self.results.leave_single()
            self.display.clear()
            self.results.clear()
            self._display_warnings.clear()
            self.activity.message(
                f"測定データ一覧に{len(report['entries'])}件の記録を読み込みました。"
                + report["notice"]
            )
            self.history.show_history(report)
        elif kind == "open" and self._review_id is not None:
            # 測定画面での履歴確認。閲覧中のRIRと比較順は変更しない。
            expected, self._review_id = self._review_id, None
            doc = report["document"]
            if (
                report["kind"] == "calibrate"
                and doc.get("calibration_verified")
                and doc.get("block_id") == expected
                and Path(report["path"]) == Path(self._open_path)
            ):
                self._review_calibration(report)
                self.activity.message("I/O遅延測定の結果を読み込みました。")
            else:
                self.activity.problem(
                    "I/O遅延測定の結果を確認できません。一覧を更新してください。", self._open_path
                )
        elif kind == "open":
            self.results.leave_single()
            self.display.clear()
            if self._source_warnings and "session_id" in report["document"]:
                self._display_warnings[report["document"]["session_id"]] = self._source_warnings
            self.display.seed(report)
            self.history.add_result(report)
            doc = report["document"]
            status = state_text(doc["status"])
            warnings = doc.get("warnings") or doc.get("bundle_warnings") or self._source_warnings
            attention = "　警告あり" if warnings else ""
            # 長いパスは「測定の詳細」で全文を確認できる。
            note = f"保存結果を開きました。実行状態　{status}{attention}"
            if warnings or doc["status"] != "completed":
                note += "。「結果」の「測定の詳細」を確認してください。"
            if not self.display.pending:
                self.activity.message(note)
        elif kind == "monitor":
            self.measurement.monitor.finish(report)
            self.activity.message("レベルモニターを停止しました。録音は保存していません。")
        elif kind in _CAPTURE:
            self._capture_finished(kind, report)

    def _capture_finished(self, kind: str, report: dict) -> None:
        if kind == "calibrate":
            self.measurement.review_calibration(report, just_measured=True)
        else:
            self.measurement.set_level(report)
        # I/O遅延測定の不成立・録再の中断・WAVのみ失敗も、保存されたセッションへ進める。
        if any("audio catalog changed" in reason for reason in report.get("reasons", [])):
            self.connection.inventory_failed("録音・再生時にデバイス一覧が変わりました。")
        # I/O遅延測定は手順4でそのままRIR測定への反映を選べるようにする。
        if kind == "measure":
            self._navigate(2)
            self.session_header.set_open(False)
        self._source_warnings = report.get("source_warnings", [])
        self._start("open", {"path": report["path"]})

    def _failed(self, kind: str, message: str) -> None:
        self._idle()
        if self._closing:
            return
        hint = failure_hint(kind, message)
        if kind == "inventory" or (
            (kind == "check" or kind in _STOPPABLE) and "audio catalog changed" in message
        ):
            self.connection.inventory_failed(hint)
        elif kind == "check":
            self.connection.check_failed(hint)
            self.measurement.set_connection_check(None)
            self._update_preparation()
        if kind == "history":
            self.history.scan_failed(hint)
        elif kind == "open" and self._review_id is not None:
            self._review_id = None
            message = f"{self._open_path}\n{message}"
        elif kind == "open":
            self.results.leave_single()
            self.display.clear()
            self.results.open_failed(self._open_path, hint)
            self.session_header.set_open(True)
            message = f"{self._open_path}\n{message}"
        elif kind == "monitor":
            self.measurement.monitor.finish(error=hint)
        if kind == "calibrate":
            self.measurement.calibration_feedback.failed(hint)
        self.activity.problem(hint, message)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._active is None:
            self._closing = True
            self.display.clear()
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
            self.activity.message("現在の処理が終わったらPyRIRを閉じます。")
