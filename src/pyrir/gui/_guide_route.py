"""ヘルプの項目から該当する画面へ案内する。測定の実行や値の変更は行わない。"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLineEdit, QScrollArea, QWidget

_STREAM = {"p37", "p38", "p43", "p44", "bit-depth"}
_ADVANCED = {
    "p08",
    "p09",
    "p10",
    "p11",
    "p15",
    "p16",
    "p30",
    "p33",
    "p48",
    "inspect-excitation",
    "signal-folder",
    "signal-id",
}
_NOTES = {
    "driver-name",
    "driver-version",
    "driver-buffer",
    "input-mode",
    "dsp-settings",
    "input-gain",
    "output-gain",
    "p50",
}
_REFERENCE = {"calibration-folder", "calibration-id", "calibration-clock", "p53"}
_HISTORY = {"history", "history-refresh", "open-result", "compare"}
_GROUPS = {
    "接続": _STREAM
    | {
        "start",
        "connection-page",
        "refresh",
        "reset",
        "check",
        "p01",
        "p12",
        "wasapi-mode",
        "p13",
        "output-device",
        "p14",
        "output-channel",
        "stream-settings",
        "p39",
        "p40",
        "p41",
    },
    "測定条件": _ADVANCED
    | {
        "measurement-page",
        "conditions",
        "advanced",
        "level-check",
        "measure",
        "excitation-method",
        "p02",
        "p03",
        "p04",
        "p05",
        "p06",
        "p07",
        "p57",
        "p29",
        "session-name",
        "destination",
    },
    "レベルモニター": {"p56", "monitor", "monitor-repeat", "monitor-stop"},
    "I/O遅延の測定": _NOTES
    | _REFERENCE
    | {
        "delay",
        "loopback",
        "calibrate",
        "calibration-parent",
        "calibration-name",
        "p17",
        "p19",
        "p20",
        "p21",
        "p49",
        "p54",
        "p55",
    },
    "結果": _HISTORY | {"results-page", "plot", "zoom-reset"},
    "残響時間": {
        "p61",
        "decay-band",
        "decay-interval",
        "decay-source",
        "decay-table",
        "decay-start",
        "decay-noise",
        "decay-trials",
    },
    "スペクトログラム": {
        "p58",
        "spec-fft",
        "spec-shift",
        "spec-window",
        "spec-axis",
        "color-auto",
        "color-ceiling",
        "color-floor",
    },
    "位相応答": {"phase", "phase-delay", "phase-target", "p22"},
    "振幅応答": {"spectrum", "p60", "gate-compare"},
    "インパルス応答": {
        "impulse",
        "waveform",
        "p59",
        "gate-target",
        "gate-start",
        "gate-stop",
        "gate-reset",
        "gate-zoom",
    },
    "録音信号": {"recording"},
    "測定の詳細": {"result-details", "review-calibration"},
    "条件を比較": {"compare-conditions", "compare-filter", "compare-value"},
    "数値表": {"numeric-table", "table-source"},
}
DESTINATIONS = {key: title for title, keys in _GROUPS.items() for key in keys}
_VIEWS = {
    "位相応答": "phase",
    "振幅応答": "magnitude",
    "インパルス応答": "ir",
    "録音信号": "raw",
    "測定の詳細": "details",
    "条件を比較": "conditions",
    "残響時間": "decay",
    "スペクトログラム": "spectrogram",
}


def _focus(section, key):
    for field in sorted(section.findChildren(QWidget), key=lambda w: not isinstance(w, QLineEdit)):
        if (
            field.property("pyrirHelp") == key
            and not field.property("helpButton")
            and field.isVisible()
            and field.isEnabled()
            and field.focusPolicy() & Qt.FocusPolicy.TabFocus
        ):
            field.setFocus(Qt.FocusReason.OtherFocusReason)
            if isinstance(section, QScrollArea):
                section.ensureWidgetVisible(field, 10, 50)
            return


def navigate(window, key: str):
    title = DESTINATIONS[key]
    tabs = window.measurement.tabs
    tab = next((i for i in range(tabs.count()) if tabs.tabText(i) == title), None)
    if title == "接続":
        window._navigate(0)
        section = window.connection
        if key in _STREAM:
            section.details_toggle.setChecked(True)
    elif tab is not None:
        window._navigate(1)
        tabs.setCurrentIndex(tab)
        section = tabs.currentWidget()
        page = window.measurement
        for keys, toggle in (
            (_ADVANCED, page.show_details),
            (_NOTES, page.record_toggle),
            (_REFERENCE, page.reference_toggle),
            ({"p19", "p20"}, page.search_toggle),
        ):
            if key in keys:
                toggle.setChecked(True)
    else:
        window._navigate(2)
        section = window.results
        if key in _HISTORY:
            window.session_header.set_open(True)
            window.history.focus_list()
            return
        if title == "数値表" and section.plot_choice.currentData():
            section.tabs.setCurrentWidget(section.table)
        elif title in _VIEWS and section.open_view(_VIEWS[title]):
            if section.tabs.currentWidget() is section.table:
                section.tabs.setCurrentWidget(section.graph)
            if key in ("decay-noise", "decay-interval"):
                section.decay.diagnostics.setChecked(key == "decay-noise")
        elif title != "結果":
            window.session_header.set_open(True)
            window.history.focus_list()
            if not window._active:
                message = (
                    "一覧で複数の測定にチェックを入れてください。"
                    if title == "条件を比較"
                    else f"「{title}」を表示できる測定を一覧から選んでください。"
                )
                window.activity.message(message, important=True)
            return
    # 折り畳み欄やタブの配置が確定してから、該当する入力欄を画面内に収める。
    QTimer.singleShot(0, section, lambda: _focus(section, key))
