"""測定の選択・再読込と残響解析を実際のQtイベントで照合する。"""

from dataclasses import asdict, replace
from threading import Event

import numpy as np
import pytest
from PySide6.QtCore import QEventLoop, QThreadPool, QTimer
from PySide6.QtWidgets import QTextEdit

from pyrir._decay_models import DEFAULT_BANDS, NoiseDiagnostic
from pyrir.config import MeasurementConfig
from pyrir.gui import _decay_analysis, results_data
from pyrir.gui._decay_details import DecayDetails
from pyrir.gui._decay_view import DecayView
from tests.test_acquisition import setup as setup
from tests.test_gui_decay_plot import _example, _rejected
from tests.test_gui_results import page as page
from tests.test_gui_zoom import _wheel
from tests.test_gui_zoom import measurement as measurement
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration
from tests.test_reverberation import _room


@pytest.fixture
def report(measurement):
    # 保存・検査から読み込んだ模擬測定に、帯域別の回帰が成立する既知の残響を与える。
    report = results_data.read_display(measurement.path)
    config = MeasurementConfig()
    doc = report["document"]
    doc["settings"].update(measurement=asdict(config), delay=None)
    doc["delay_analysis"] = None
    data = _room()
    data.flags.writeable = False
    report["offset_samples"] = 28_000
    report["_zoom"]["ir"] = data
    report["_fft_source"] = replace(report["_fft_source"], measurement=config, budget=2**30)
    report["plots"]["ir"] = results_data._waveform(data, config.sample_rate_hz, 28_000)
    return report


def _wait(view):
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    view.analysis.updated.connect(loop.quit)
    timer.start(20_000)
    while view.pending and timer.isActive():
        loop.exec()
    view.analysis.updated.disconnect(loop.quit)
    assert not view.pending


def test_display_only_on_demand_shared_selection_reasons_and_cache(page, report, qapp, monkeypatch):
    calls = []
    analyze = _decay_analysis.analyze_report

    def track(source):
        calls.append(source["path"])
        return analyze(source)

    monkeypatch.setattr(_decay_analysis, "analyze_report", track)
    bad = {**report, "path": "B", "document": {**report["document"], "result_verified": False}}
    page.resize(1024, 800)
    page.show()
    page.show_results([(0, report), (1, bad)], report)
    view = page.decay
    assert page.tabs.indexOf(view) == 2 and page.tabs.tabText(2) == "残響時間"
    assert not calls
    page.tabs.setCurrentWidget(view)
    _wait(view)
    assert calls == [report["path"], "B"]
    assert view.table.rowCount() == 14
    assert view.table.currentRow() == 6 and view.table.currentColumn() == 3
    assert view.table.item(6, 3).text().startswith("1.")
    assert "R²" in view.note.text()
    assert view.table.item(6, 4).text() == "—"
    view.table.setCurrentCell(7, 2)
    assert view.source.currentText() == "B" and not view.inspect.isEnabled()
    assert "検査済み" in view.note.text()
    view.table.setCurrentCell(4, 2)
    assert view.band.currentData() == 500 and view.interval.currentData() == 20
    view.diagnostics.click()
    assert "区間パワー" in view.figure.axes[0].get_ylabel()
    view.canvas.draw()
    axes = view.figure.axes[0]
    _wheel(qapp, view.canvas, axes.transData.transform((0.5, -20)))
    assert view.zoom.active
    view.source.setCurrentIndex(1)
    assert not view.figure.axes and not view.zoom.active
    view.source.setCurrentIndex(0)
    assert not view.zoom.active and view.figure.axes
    view.diagnostics.click()
    view.band.setCurrentIndex(view.band.findData(0))
    assert "条件を比較" in view.note.text()
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("magnitude"))
    assert page.tabs.indexOf(view) == -1 and view.table.rowCount() == 0
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("ir"))
    page.tabs.setCurrentWidget(view)
    page.show_results([(0, report)], report)
    qapp.processEvents()
    assert view.source.isHidden() and view.table.rowCount() == 7
    assert not view.pending and calls == [report["path"], "B"]
    assert view.analysis.entries[0].result.bands[3].curve.fits[1].time_s == pytest.approx(
        1, abs=0.1
    )
    assert not report["_zoom"]["ir"].flags.writeable
    page.clear()
    assert not view.analysis.entries and not view.figure.axes


def test_details_zoom_and_reset_keep_the_actual_start_and_signal(page, report, qapp):
    report["document"]["quality_diagnostics"]["clipping"].update(
        state="available", count=12, first_index=0, longest_run=12
    )
    page.show_results([(0, report)], report)
    view = page.decay
    page.tabs.setCurrentWidget(view)
    _wait(view)
    assert "クリップ候補が12標本" in view.explanation.text()
    assert view.verdict.text() == "※ 要確認"
    view.inspect.click()
    dialog = view.findChild(DecayDetails)
    graph = dialog.graph
    explanation = dialog.findChild(QTextEdit).toPlainText()
    assert "赤い破線を0秒" in explanation
    assert explanation.index("選択中　T30") < explanation.index("※ 録音にクリップ候補")
    assert explanation.index("※ 録音にクリップ候補") < explanation.index("回帰区間")
    qapp.processEvents()
    graph.canvas.draw()
    axes = graph.figure.axes[0]
    assert "I/O遅延を含む" in axes.get_xlabel()
    wave, marker = axes.lines
    x = np.array(wave.get_xdata())
    start = (2000 - 48) / 48_000
    np.testing.assert_allclose(marker.get_xdata(), start)
    _wheel(qapp, graph.canvas, axes.transData.transform((start, 0)))
    assert graph.zoom.active and len(wave.get_xdata()) < len(x)
    graph.reset_zoom.click()
    np.testing.assert_allclose(wave.get_xdata(), x)
    np.testing.assert_allclose(marker.get_xdata(), start)
    dialog.close()


def test_reload_during_calculation_discards_previous_result_and_unused_queue(
    page, report, monkeypatch
):
    started, release = Event(), Event()
    calls = []

    def delayed(source):
        calls.append(id(source))
        if source is report:
            started.set()
            assert release.wait(10)
            return original(source)
        raise MemoryError

    # 同じパスでも新しい読込に古い結果を渡さない。Bは順番が来る前に解除する。
    original = _decay_analysis.analyze_report
    monkeypatch.setattr(_decay_analysis, "analyze_report", delayed)
    view = page.decay
    view.select([(0, report), (1, dict(report))], report, True)
    later = dict(report)
    try:
        assert started.wait(5)
        view.clear()
        view.select([(0, later)], later, True)
    finally:
        release.set()
    _wait(view)
    assert QThreadPool.globalInstance().waitForDone(5000)
    assert calls == [id(report), id(later)]
    assert "メモリ" in view.note.text()
    assert not view.figure.axes and not view.inspect.isEnabled()


def test_diagnostics_retains_the_reason_for_each_selected_interval(page, report, qapp):
    # 減衰後に雑音が約6 dB増す例。T60の回帰下端は測定できる範囲を超える。
    data = _room()
    data[-48_000:] *= 2
    data.flags.writeable = False
    report["_zoom"]["ir"] = data
    page.show_results([(0, report)], report)
    view = page.decay
    page.tabs.setCurrentWidget(view)
    _wait(view)
    view.diagnostics.click()
    view.table.setCurrentCell(3, 4)
    assert "薄緑の帯" in view.note.text()
    assert "T60　—" in view.note.text() and "−65 dB" in view.note.text()
    assert "−65 dB" in view.table.item(3, 4).toolTip()
    view.diagnostics.click()
    assert "オレンジの破線" in view.note.text()
    view.diagnostics.click()
    view.table.setCurrentCell(3, 2)
    assert "※" in view.table.item(3, 2).text()
    assert "時間の差" in view.table.item(3, 2).toolTip()
    assert "T60　—" not in view.note.text()
    view.diagnostics.click()
    assert "R²" in view.note.text() and view.verdict.text() == "※ 要確認"


def test_failed_crossing_explains_the_same_points_in_plot_and_details(page, report, monkeypatch):
    diagnostic = NoiseDiagnostic(
        candidate_s=1.013,
        noise_power=10**-7.1,
        interval_s=(1.1, 1.9),
        point_indices=(11, 17),
        detail="候補より後に強い点があります。",
    )
    example = _rejected(diagnostic)
    shallow = replace(diagnostic, point_indices=(), detail="確認区間の低下幅は8 dBです。")
    bands = (
        _example(band_hz=125).bands[0],
        replace(_rejected(shallow).bands[0], band_hz=250),
        *(replace(example.bands[0], band_hz=hz) for hz in DEFAULT_BANDS[2:]),
    )
    monkeypatch.setattr(_decay_analysis, "analyze_report", lambda _: replace(example, bands=bands))
    page.show_results([(0, report)], report)
    view = page.decay
    page.tabs.setCurrentWidget(view)
    _wait(view)
    assert "未補正" in view.note.text() and "雑音を確認" in view.note.text()
    assert view.table.item(3, 5).text() == "算出不可"
    assert view.table.item(0, 5).text() == "一部算出"
    view.diagnostics.click()
    assert "1.013000 秒（不採用）" in view.note.text()
    assert "強い点 2か所" in view.note.text()
    view.inspect.click()
    dialog = view.findChild(DecayDetails)
    text = dialog.findChild(QTextEdit).toPlainText()
    dialog.close()
    assert diagnostic.detail in text and text.count("交点を確定できません。") == 1
    assert "1.013000 秒（不採用）" in text and "1.100000 ～ 1.900000 秒" in text
    assert "1.150000 秒" in text and "+20.00 dB" in text
    assert "1.750000 秒" in text and "+21.00 dB" in text
    view.table.setCurrentCell(1, 2)
    assert shallow.detail in view.note.text() and "強い点" not in view.note.text()


def _show_analysis(page, monkeypatch, result):
    # 判定を固定して表・グラフ・詳細の連動だけを確認する。詳細には開始点の波形が要る。
    report = {"path": "A", "plots": {"ir": {"x": [0, 0.01, 1], "y": [0, 1, 0]}}}
    monkeypatch.setattr(_decay_analysis, "analyze_report", lambda _: result)
    view = page.decay
    view.select([(0, report)], report, True)
    _wait(view)
    return view


@pytest.mark.parametrize("retry_interval", [None, (0.38, 0.56)])
def test_failed_low_band_retry_explained_on_graph_table_and_details(
    page, monkeypatch, retry_interval
):
    diagnostic = NoiseDiagnostic(
        candidate_s=0.467871,
        noise_power=1e-7,
        interval_s=(0.25, 0.4),
        detail="確認区間の直線の低下幅は9.97 dBで、必要な10 dBに届きません。",
        retry_detail="低音の減り方を確認できる点が足りません。",
        retry_interval_s=retry_interval,
    )
    example = _rejected(diagnostic)
    bands = tuple(
        replace(example.bands[0], band_hz=hz) if hz == 250 else _example(band_hz=hz).bands[0]
        for hz in DEFAULT_BANDS
    )
    view = _show_analysis(page, monkeypatch, replace(example, bands=bands))
    view.table.setCurrentCell(1, 3)
    assert "未補正" in view.note.text() and "再推定" in view.note.text()
    view.diagnostics.click()
    view.inspect.click()
    dialog = view.findChild(DecayDetails)
    text = dialog.findChild(QTextEdit).toPlainText()
    dialog.close()
    for description in [
        view.note.text(),
        text,
        *(view.table.item(1, i).toolTip() for i in range(2, 6)),
    ]:
        assert "通常　" + diagnostic.detail in description
        assert "低域の再推定　" + diagnostic.retry_detail in description
        assert description.count("0.467871 秒（不採用）") == 1
    assert "通常の区間　0.250000 ～ 0.400000 秒" in text
    assert ("再推定の区間　0.380000 ～ 0.560000 秒" in text) == bool(retry_interval)
    assert ("紫の斜線" in text) == bool(retry_interval)
    assert "通常の交点候補" in view.note.text()
    assert len(view.figure.axes[0].patches) == (2 if retry_interval else 1)
    view.table.setCurrentCell(3, 3)
    assert "再推定" not in view.note.text()
    assert not view.figure.axes[0].patches


def test_withheld_after_tail_trial_does_not_imply_the_original_did_not_reach_target(
    page, monkeypatch
):
    example = _example()
    band = example.bands[0]
    fits = list(band.curve.fits)
    fits[2] = replace(
        fits[2], reason="時間の差が5%を超えます。", post_energy_pct=81, post_change_pct=7.2
    )
    curve = replace(band.curve, fits=tuple(fits), margin_db=80.0)
    bands = tuple(replace(band, band_hz=hz, curve=curve) for hz in DEFAULT_BANDS)
    view = _show_analysis(page, monkeypatch, replace(example, bands=bands))
    view.table.setCurrentCell(2, 4)
    assert "−65 dBには達しています" in view.note.text()
    assert "7.20%" in view.table.item(2, 4).toolTip()
    view.inspect.click()
    dialog = view.findChild(DecayDetails)
    text = dialog.findChild(QTextEdit).toPlainText()
    dialog.close()
    assert text.index("選択中　T60") < text.index("7.20%") < text.index("T20　")


def test_decay_details_f1_opens_help_for_focused_item(page, report, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from pyrir.gui.guide import GuideDialog, guide_topics

    page.show_results([(0, report)], report)
    view = page.decay
    page.tabs.setCurrentWidget(view)
    _wait(view)
    view.inspect.click()
    dialog = view.findChild(DecayDetails)
    try:
        dialog.activateWindow()
        info = dialog.findChild(QTextEdit)
        info.setFocus()
        qapp.processEvents()
        QTest.keyClick(info, Qt.Key.Key_F1)
        qapp.processEvents()
        guide = dialog.findChild(GuideDialog)
        assert guide_topics()["decay-trials"].title in guide.body.toPlainText()
        QTest.keyClick(guide, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert dialog.isVisible() and info.hasFocus()
    finally:
        dialog.close()


def test_summary_cards_selection_and_zoom_survive_expansion_and_reflow(qapp, monkeypatch):
    bands = tuple(_example(band_hz=hz).bands[0] for hz in DEFAULT_BANDS)
    result = replace(_example(), bands=bands)
    monkeypatch.setattr(_decay_analysis, "analyze_report", lambda _: result)
    report = {"path": "A"}
    view = DecayView()
    view.expand_requested.connect(lambda: view.set_expanded(not view.band_card.isHidden()))
    try:
        view.resize(1268, 510)
        view.show()
        view.select([(0, report)], report, True)
        _wait(view)
        qapp.processEvents()
        assert view.band_card.geometry().right() < view.graph_card.x()
        assert view.table.isColumnHidden(5)
        view.show_verdict.click()
        assert not view.table.isColumnHidden(5)
        view.table.setCurrentCell(2, 2)
        assert view.value.text() == "1.000 秒" and view.verdict.text() == "算出済み"
        assert view.band.currentData() == 500 and view.interval.currentData() == 20
        view.diagnostics.click()
        assert not view.curve.isChecked()
        view.canvas.draw()
        axes = view.figure.axes[0]
        _wheel(qapp, view.canvas, axes.transData.transform((0.5, -20)))
        assert view.zoom.active
        limits = axes.get_xlim()
        view.expand.click()
        qapp.processEvents()
        assert view.band_card.isHidden() and view.expand.text() == "元に戻す"
        assert view.zoom.active and axes.get_xlim() == limits
        view.expand.click()
        view.resize(780, 540)
        qapp.processEvents()
        assert not view.band_card.isHidden()
        assert view.graph_card.geometry().bottom() < view.band_card.y()
        assert view.table.currentRow() == 2 and view.diagnostics.isChecked()
        view.curve.click()
        assert view.curve.isChecked() and not view.diagnostics.isChecked()
        view.interval.setCurrentIndex(view.interval.findData(60))
        assert view.value.text() == "—" and view.verdict.text() == "算出不可"
        assert bands[2].curve.fits[2].reason in view.explanation.text()
        assert view.table.currentColumn() == 4
    finally:
        view.close()
        view.deleteLater()
