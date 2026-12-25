"""保存した模擬測定を一覧から開き、非同期の周波数解析と複数比較まで検査する。"""

import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from pyrir.gui import _display_loader, results_data
from pyrir.gui.history import series_style
from pyrir.gui.window import MainWindow
from tests.test_acquisition import setup as setup
from tests.test_gui_workflow import QueuedJob, wait_for_display
from tests.test_measurement import _capture_delayed, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration
from tests.test_measurement_repetitions import _audio_inputs


@pytest.fixture
def sessions(tmp_path, apparatus, saved_calibration, monkeypatch):
    _, selected, setup = saved_calibration
    for name, delay in (("測定01", 8), ("測定02", 6), ("測定03", 4)):
        _capture_delayed(monkeypatch, delay)
        result = _run(
            tmp_path / name,
            apparatus,
            setup=setup.to_dict(),
            calibration_selection=selected,
            wav=False,
        )
        assert result.status == "completed"
    return tmp_path


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    win = MainWindow(QueuedJob())
    win.show()
    win.activateWindow()
    qapp.processEvents()
    yield win
    win.close()
    # 選択から外した測定は表示待ちの件数に含まれない。読込側の終了も待ってから片付ける。
    assert QThreadPool.globalInstance().waitForDone(10_000)
    qapp.processEvents()


def _click(history, name, column=0):
    table = history.table
    for row in range(table.rowCount()):
        if table.item(row, 1).text().splitlines()[0] == name:
            cell = table.visualItemRect(table.item(row, column))
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=cell.center())
            return
    pytest.fail(f"{name} が測定データ一覧にありません。")


def _scan(window):
    history = window.history
    assert not history.isVisible()
    QTest.keyClick(window, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    assert (
        history.isVisible()
        and history.choose_button.hasFocus()
        and window.pages.currentIndex() == 2
    )
    history.choose_button.click()
    assert window.runner.requests[-1][0] == "history"
    assert not history.choose_button.isEnabled()
    window.runner.complete()
    assert history.isVisible() and history.choose_button.isEnabled()


def test_three_checked_measurements_share_computed_graphs_and_tables(window, sessions, monkeypatch):
    before = {p: p.read_bytes() for p in sessions.rglob("*") if p.is_file()}
    opened = []
    read = results_data.read_display

    def track(path):
        opened.append(Path(path).name)
        return read(path)

    monkeypatch.setattr(results_data, "read_display", track)
    # 1測定を指定しても、同じ階層の測定・校正はすべて一覧に出る。
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    jobs, page, history = window.runner, window.results, window.history
    _scan(window)
    wait_for_display(window)
    assert opened == ["測定01"] and history.table.rowCount() == 4
    window.navigation.button(1).click()
    QTest.keyClick(window, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    assert history.table.hasFocus() and window.pages.currentIndex() == 2
    assert len(history.checked_rows()) == 1
    assert page.tabs.indexOf(page.conditions) < 0
    assert page.plot_choice.currentData() == "ir"
    assert [page.plot_choice.tabText(i) for i in range(7)] == [
        "残響時間",
        "インパルス応答",
        "振幅応答",
        "位相応答",
        "スペクトログラム",
        "録音信号",
        "測定の詳細",
    ]
    _click(history, "測定03")
    _click(history, "測定02")
    wait_for_display(window)
    assert not window.display.errors
    assert [Path(r["path"]).name for _, r in window.display.selected] == [
        "測定01",
        "測定03",
        "測定02",
    ]
    assert page.tabs.indexOf(page.conditions) >= 0
    page.tabs.setCurrentWidget(page.conditions)
    conditions = page.conditions.table
    assert page.conditions.isVisible() and conditions.rowCount() > 0
    assert [conditions.horizontalHeaderItem(i).text() for i in (1, 2, 3)] == ["A", "B", "C"]
    assert [Path(conditions.item(0, i).text()).name for i in (1, 2, 3)] == [
        "測定01",
        "測定03",
        "測定02",
    ]
    page.tabs.setCurrentIndex(0)
    for kind in ("raw", "ir", "magnitude", "phase"):
        page.plot_choice.setCurrentIndex(page.plot_choice.findData(kind))
        lines = page.figure.axes[0].lines
        assert {line.get_label(): line.get_color() for line in lines} == dict(
            series_style(i) for i in range(3)
        )
    page.phase.toggle.click()
    page.tabs.setCurrentWidget(page.table)
    for index, report in window.display.selected:
        key = series_style(index)[0]
        page.table_source.setCurrentIndex(page.table_source.findData(key))
        assert page.points.series == report["plots"]["phase_corrected"]
    _click(history, "測定01", 1)
    assert page.table_source.currentData() == "A"
    assert page.points.series == window.display.current["plots"]["phase_corrected"]
    page.table_source.setCurrentIndex(page.table_source.findData("C"))
    chosen_series = page.points.series
    assert [kind for kind, _ in jobs.requests] == ["history"]
    assert sorted(opened) == ["測定01", "測定02", "測定03"]
    page.tabs.setCurrentWidget(page.conditions)
    _click(history, "測定03")
    # Bを外すとCがBに変わる。表示中の数値を別の測定にすり替えない。
    assert page.table_source.currentData() == "B" and page.points.series == chosen_series
    _click(history, "測定02")
    assert window.display.pending == 0 and page.tabs.indexOf(page.conditions) < 0
    assert page.tabs.currentIndex() == 0 and len(page.figure.axes[0].lines) == 1
    _click(history, "測定01")
    assert not window.display.selected and not page.figure.axes and page.points.rowCount() == 0
    _click(history, "測定01")
    wait_for_display(window)
    assert opened.count("測定01") == 2  # 選択解除した測定の大きな配列は保持しない。
    previous = window.display.current
    history.refresh_button.click()
    jobs.failed.emit("history", "一覧を取得できませんでした。")
    assert window.display.current is previous and len(page.figure.axes[0].lines) == 1
    assert history.current_entry()["session_id"] == previous["document"]["session_id"]
    assert {p: p.read_bytes() for p in sessions.rglob("*") if p.is_file()} == before


def test_replaced_session_never_contributes_mismatched_data(window, sessions):
    _scan(window)
    wait_for_display(window)
    history, page = window.history, window.results
    first = window.display.current
    other = next(name for name in ("測定01", "測定02") if name != Path(first["path"]).name)
    # 一覧作成後に同じ名前の別の測定に置き換わった。
    (sessions / other).rename(sessions / "退避")
    shutil.copytree(first["path"], sessions / other)
    _click(history, other)
    wait_for_display(window)
    assert window.display.errors[0][0] == str(sessions / other)
    assert "一覧を更新" in window.display.errors[0][1]
    assert "開けません" in window.notice.text()
    assert len(window.display.selected) == 1 and window.display.selected[0][1] is first
    assert page.tabs.indexOf(page.conditions) < 0
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    assert len(page.figure.axes[0].lines) == 1 and page.points.series == first["plots"]["phase"]
    history.refresh_button.click()
    window.runner.complete()
    wait_for_display(window)
    assert not window.display.errors and len(history.checked_rows()) == 1


def test_refresh_and_deselection_discard_in_flight_results(window, sessions, monkeypatch):
    # 処理を任意のタイミングで完了させ、更新の前後でパス・IDが同じ場合も検査する。
    tasks = []
    pool = SimpleNamespace(start=tasks.append)
    monkeypatch.setattr(
        _display_loader, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool)
    )
    _scan(window)
    assert window.display.pending == 1 and len(tasks) == 1
    history = window.history
    history.refresh_button.click()
    window.runner.complete()
    tasks.pop().run()
    assert not window.display.selected and window.display.pending == 1
    tasks.pop().run()
    assert window.display.pending == 0 and len(window.display.selected) == 1
    _click(history, Path(history.current_entry()["path"]).name)
    assert not history.checked_rows()
    _click(history, "測定01")
    _click(history, "測定02")
    _click(history, "測定03")
    assert window.display.pending == 3 and len(tasks) == 1
    _click(history, "測定01")
    _click(history, "測定02")
    tasks.pop().run()
    assert not window.display.selected and window.display.pending == 1
    tasks.pop().run()
    assert not tasks and window.display.pending == 0
    assert Path(window.display.current["path"]) == sessions / "測定03"
    assert len(window.results.figure.axes[0].lines) == 1


def test_repeated_sweeps_contribute_one_average_to_history_and_plot(
    window, tmp_path, setup, apparatus
):
    inputs = _audio_inputs(setup, apparatus)
    signal = inputs[0].samples
    periods = np.tile(np.pad(signal[:-4] / 2, (4, 0)), (3, 1))
    periods[:, 2] = [0, -0.5, 0.25]
    setup[0].blocks = [periods.size]
    setup[0].input_mutations[0] = lambda data: data.__setitem__((slice(None), 0), periods.ravel())
    result = _run(tmp_path / "平均", inputs, repetitions=3, wav=False)
    assert result.status == "completed"
    _scan(window)
    wait_for_display(window)
    assert window.history.table.rowCount() == 1
    assert "3回平均" in window.history.table.item(0, 1).text()
    page = window.results
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    assert len(page.figure.axes[0].lines) == 1
    np.testing.assert_allclose(page.points.series["y"], periods.mean(axis=0, dtype=np.float64))
    assert "平均" in page.plot_note.text()


def test_seven_runs_entered_in_gui_reach_one_stream_and_one_saved_result(
    window, setup, apparatus, tmp_path
):
    """回数欄から録再API、一覧への自動追加、平均波形の表示までつなぐ。"""
    excitation, inventory, _ = _audio_inputs(setup, apparatus)
    backend = setup[0]
    con = window.connection
    con.enable_asio = inventory.asio_requested
    con.set_inventory(inventory)
    con.host.setCurrentIndex(0)
    for endpoint in (con.input, con.output):
        endpoint.device.setCurrentIndex(0)
        endpoint.channel.setCurrentIndex(endpoint.channel.findData(1))
    config = excitation.measurement_config
    con.rate.setEditText(str(config.sample_rate_hz))
    window.navigation.button(1).click()
    page = window.measurement
    for name, field in page.sweep.items():
        field.setText(str(getattr(config, name)))
    page.directory.setText(str(tmp_path))
    page.name.setText("模擬測定7回")
    page.sweep_repetitions.setText("7")
    periods = np.tile(excitation.samples, (7, 1))
    periods[:, 3] = np.arange(7) / 32
    backend.blocks = [periods.size]
    backend.input_mutations[0] = lambda data: data.__setitem__((slice(None), 0), periods.ravel())
    page.measure.click()
    jobs = window.runner
    kind, payload = jobs.requests[-1]
    assert kind == "measure" and payload["repetitions"] == 7
    assert payload["acquisition"]["max_callback_records"] == 30000
    measured = jobs.complete()
    assert measured["status"] == "completed" and measured["repetitions"] == 7
    assert len(backend.streams) == 1
    jobs.complete()
    wait_for_display(window)
    assert window.history.table.rowCount() == 1
    assert "7回平均" in window.results.details.toPlainText()
    assert "平均する前の全録音" in window.results.details.toPlainText()
    window.results.plot_choice.setCurrentIndex(window.results.plot_choice.findData("raw"))
    np.testing.assert_array_equal(
        window.results.points.series["y"], periods.mean(axis=0, dtype=np.float64)
    )


def _checked_names(panel):
    return [
        panel.table.item(i, 1).text().splitlines()[0]
        for i in range(panel.table.rowCount())
        if panel.table.item(i, 0).checkState() == Qt.CheckState.Checked
    ]


def test_spectrogram_shows_only_a_and_restores_comparison_order(window, sessions, monkeypatch):
    from tests.test_gui_spectrogram import _wait

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    _scan(window)
    wait_for_display(window)
    history, page = window.history, window.results
    for name in ("測定03", "測定02"):
        _click(history, name)
    wait_for_display(window)
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    view = page.spectrogram
    previous = history.checked_rows()
    current = history.current_entry()
    reports = [r for _, r in window.display.selected]
    assert [Path(r["path"]).name for r in reports] == ["測定01", "測定03", "測定02"]
    assert current == previous[2]
    for destination in (page.graph, page.table, page.details, page.conditions):
        page.tabs.setCurrentWidget(view)
        _wait(view)
        assert page.table_source.isHidden()
        assert _checked_names(history) == ["測定01"]
        assert history.checked_rows() == [previous[0]] and history.current_entry() == previous[0]
        assert window.display.current is reports[0] and view._samples is reports[0]["_zoom"]["raw"]
        assert "測定01" in page.details.toPlainText()
        _click(history, "測定01")
        assert _checked_names(history) == ["測定01"]
        _click(history, "測定02", 1)
        assert _checked_names(history) == ["測定02"]
        _click(history, "測定03")
        page.map_source.setCurrentIndex(page.map_source.findData("ir"))
        _wait(view)
        assert _checked_names(history) == ["測定03"]
        assert view._samples is reports[1]["_zoom"]["ir"]
        page.map_source.setCurrentIndex(page.map_source.findData("raw"))
        page.tabs.setCurrentWidget(destination)
        assert page.tabs.currentWidget() is destination
        assert history.checked_rows() == previous and history.current_entry() == current
        assert sorted(_checked_names(history)) == ["測定01", "測定02", "測定03"]
        assert [r is reports[i] for i, r in window.display.selected] == [True] * 3
        assert window.display.pending == 0 and len(page.figure.axes[0].lines) == 3
        assert page.table_source.isVisible() == (destination is page.table)
    # 振幅・位相は親タブの選択でスペクトログラム自体が消える。
    for index in (2, 3):
        page.tabs.setCurrentWidget(view)
        page.plot_choice.setCurrentIndex(index)
        assert page.plot_choice.currentIndex() == index
        assert page.tabs.currentWidget() is page.graph
        assert history.checked_rows() == previous and history.current_entry() == current
        assert len(page.figure.axes[0].lines) == 3
        page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    page.tabs.setCurrentWidget(view)
    window.navigation.button(1).click()
    assert history.checked_rows() == previous and history.current_entry() == current
    assert not page.spectrogram.isVisible()


def test_temporary_spectrogram_choice_outside_comparison_and_while_reading(
    window, sessions, monkeypatch
):
    from tests.test_gui_spectrogram import _wait

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    _scan(window)
    wait_for_display(window)
    history, page = window.history, window.results
    view = page.spectrogram
    page.tabs.setCurrentWidget(view)
    _click(history, "測定02")
    wait_for_display(window)
    _wait(view)
    assert view._report is window.display.current
    page.tabs.setCurrentWidget(page.graph)
    assert _checked_names(history) == ["測定02"]  # 元が1件なら移動先を維持
    _click(history, "測定01")
    wait_for_display(window)
    previous = history.checked_rows()
    for interrupt in (False, True):
        page.tabs.setCurrentWidget(view)
        _click(history, "測定03", 1)
        if not interrupt:
            wait_for_display(window)
            _wait(view)
            assert _checked_names(history) == ["測定03"] and page.tabs.currentWidget() is view
        page.tabs.setCurrentWidget(page.table)
        wait_for_display(window)
        assert page.tabs.currentWidget() is page.table
        assert history.checked_rows() == previous
        assert history.current_entry() == previous[-1]
        assert not window.display.pending and window.display.errors == []
