"""録再を呼ばず、実際の画面から科学設定・音を出す前の状態を検査する。"""

from dataclasses import asdict, replace
from pathlib import Path

import pytest
from PySide6.QtWidgets import QPushButton

from pyrir.audio_devices import check_audio_configuration
from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.gui.common import help_topic
from pyrir.gui.measurement import MeasurementPage
from tests.test_audio_devices import _selection, _wasapi
from tests.test_audio_devices import backend as backend
from tests.test_audio_devices import inventory as inventory


@pytest.fixture
def page(qapp, tmp_path):
    widget = MeasurementPage()
    widget.directory.setText(str(tmp_path))
    yield widget
    widget.close()


def declare_setup(page):
    for key in ("driver", "driver_version", "driver_buffer", "input_mode", "dsp", "connection_id"):
        page.setup_fields[key].setText("記録 " + key)


def test_default_measurement_without_reference_or_level_check(page):
    report = page.parameters("measure", 48_000)
    # 画面の初期値だけを変え、APIや既存の保存信号は従来の設定を使える。
    assert MeasurementConfig().sweep_duration_s == 10
    assert report["measurement"] == asdict(MeasurementConfig(sweep_duration_s=5))
    assert report["inverse"] == asdict(InverseConfig())
    assert report["excitation_source"] is None
    assert report["reference"] is report["setup"] is None
    assert report["wav"] and report["ir_wav_format"] == "full"
    assert report["repetitions"] == 5 and not page.preparation.sweep_plan.isHidden()
    assert not Path(report["destination"]).exists()
    assert report["destination"] in page.path_label.text()
    assert "50 秒" in page.duration.text()
    assert page.overview.time_bar.repetitions == 5
    assert page.overview.time_bar.total_seconds == 50
    assert not page.method.model().item(1).isEnabled()
    assert not page.wav_mode.model().item(2).isEnabled()
    assert "事前測定が必要" in page.wav_description.text()


def test_reset_restores_only_sweep_and_count_without_output(page, tmp_path):
    kinds = []
    page.start_requested.connect(kinds.append)
    page.name.setText("教室A")
    page.sweep["sweep_duration_s"].setText("12.5")
    page.sweep["output_level_dbfs"].setText("-30")
    page.sweep_repetitions.setText("1")
    page.sweep["fade_in_s"].setText("0.15")
    page.placement.setText("マイク中央")
    page.wav.setChecked(False)
    page.memory.setText("2")
    page.repetitions.setText("3")
    assert not page.preparation.safety.isHidden() and "音が出ます" in page.preparation.safety.text()
    page.reset_sweep.click()
    assert page.sweep["output_level_dbfs"].unit.text() == "dBFS"
    assert page.sweep["output_level_dbfs"].text() == "-20"
    assert page.sweep_repetitions.text() == "5" and page.total.text() == "50 秒"
    assert page.parameters("measure", 48000)["measurement"] == asdict(
        MeasurementConfig(sweep_duration_s=5)
    )
    assert page.directory.text() == str(tmp_path) and page.calibration_name.text() == "教室A"
    assert page.placement.text() == "マイク中央" and not page.wav.isChecked()
    assert page.memory.text() == "2" and page.repetitions.text() == "3"
    assert not kinds and not list(tmp_path.iterdir())


def test_delay_shortcuts_and_disclosures_do_not_start_a_recording(page, qapp):
    kinds = []
    page.start_requested.connect(kinds.append)
    page.phase_requested.connect(lambda: kinds.append("phase"))
    page.resize(1050, 645)
    page.show()
    assert [page.tabs.tabText(i) for i in range(3)] == [
        "測定条件",
        "レベルモニター",
        "I/O遅延の測定",
    ]
    page.reference_state.click()
    qapp.processEvents()
    assert page.tabs.currentIndex() == 2 and page.actions.isHidden()
    page.set_channels(2, 3)
    assert page.loopback_diagram.renderer().isValid()
    assert "LINE OUT 3からLINE IN 2" in page.loopback_diagram.accessibleName()
    page.set_channels(None, None)
    assert "LINE OUTからLINE IN" in page.loopback_diagram.accessibleName()
    assert not page.search_start.isVisible() and not page.block.isVisible()
    page.search_toggle.click()
    page.reference_toggle.click()
    assert page.search_start.isVisible() and page.block.isVisible()
    page.block.setText("保存済みのID")
    page.reference_toggle.click()
    assert not page.block.isVisible() and page.block.text() == "保存済みのID"
    page.saved_phase.click()
    page.back_to_setup.click()
    assert page.tabs.currentIndex() == 0 and page.actions.isVisible()
    assert kinds == ["phase"]


def test_delay_history_keeps_current_values_until_the_new_result_is_checked(page, tmp_path):
    opened = []
    page.review_requested.connect(opened.append)
    paths = [str(tmp_path / name) for name in ("午後", "午前")]
    rows = [{"path": path, "session_id": f"block{i}"} for i, path in enumerate(paths)]
    result = {
        "status": "completed",
        "calibration": {"status": "stable_provisional", "range_samples": 0, "delay_s": 0.03},
        "calibration_record_id": "r_000001",
        "calibration_bundle_path": str(tmp_path / "午後" / "result"),
        "block_id": "block0",
    }
    page.set_calibration(result, just_measured=True)
    page.set_delay_history(rows)
    history = page.delay_history
    assert not opened and history.currentData() == paths[0]
    history.setCurrentIndex(1)
    history.activated.emit(1)
    assert opened == paths[1:]
    assert history.currentData() == paths[0] and page.use_reference.isChecked()
    page.set_calibration(
        {
            **result,
            "block_id": "block1",
            "calibration_bundle_path": str(tmp_path / "午前" / "result"),
        }
    )
    assert history.currentData() == paths[1] and not page.use_reference.isChecked()
    page.ref_id.setText("r_000002")
    assert history.currentIndex() == -1 and page.calibration_median.text() == "—"
    page.set_delay_history([])
    assert history.isHidden() and opened == paths[1:]


@pytest.mark.parametrize("count, seconds", [(2, 20), (3, 30), (5, 50), (7, 70), (12, 120)])
def test_repetition_plan_is_independent_of_calibration_and_one_shot_checks(page, count, seconds):
    declare_setup(page)
    chooser = page.sweep_repetitions
    assert help_topic(chooser) == "p57"
    assert chooser.text() == "5"
    page.repetitions.setText("4")
    page.set_level(
        {
            "levels": {"input": {"state": "finite", "peak_dbfs": -9, "rms_dbfs": -20}},
            "acquisition_status": "valid",
        }
    )
    signal = page.monitor_signal.text()
    chooser.setText(str(count))
    assert page.parameters("measure", 48000)["repetitions"] == count
    assert page.parameters("calibrate", 48000)["repetitions"] == 4
    assert "repetitions" not in page.parameters("level_check", 48000)
    assert "repetitions" not in page.excitation_parameters(48000)
    assert page.monitor_signal.text() == signal and "10 秒／回" in signal
    assert "-9.00 dBFS" in page.preparation.level.text()
    assert f"10 秒 × {count}回 ＝ {seconds} 秒" in page.duration.text()
    assert page.overview.time_bar.repetitions == count
    assert page.overview.time_bar.total_seconds == seconds
    plan = page.preparation.sweep_plan
    assert not plan.isHidden() and f"{count}回" in plan.text()
    assert f"合計 {seconds} 秒" in plan.text() and "レベル確認は1回" in plan.text()
    page.sweep["post_silence_s"].setText("-1")
    assert plan.isHidden() and not plan.text()
    page.sweep["post_silence_s"].setText("2")
    assert f"合計 {8 * count} 秒" in plan.text()
    assert page.overview.time_bar.total_seconds == 8 * count
    chooser.setText("1")
    assert plan.isHidden() and not plan.text() and "8 秒" in page.duration.text()
    assert page.overview.time_bar.repetitions == 1 and page.overview.time_bar.total_seconds == 8


@pytest.mark.parametrize("invalid", ["", "-1", "0", "2.7", "1e2", "1_0", "x", "9" * 100])
def test_invalid_measurement_count_clears_plan_and_only_blocks_measurement(page, invalid):
    declare_setup(page)
    page.sweep_repetitions.setText("2")
    assert "20 秒" in page.duration.text()
    page.sweep_repetitions.setText(invalid)
    assert "スイープ回数" in page.preparation.issue.text()
    assert page.preparation.sweep_plan.isHidden() and not page.preparation.sweep_plan.text()
    assert "20 秒" not in page.duration.text()
    assert page.overview.time_bar.isHidden() and not page.overview.band_label.isHidden()
    with pytest.raises(ValueError, match="スイープ回数"):
        page.parameters("measure", 48000)
    assert "repetitions" not in page.parameters("level_check", 48000)
    assert page.parameters("calibrate", 48000)["repetitions"] == int(page.repetitions.text())
    page.sweep_repetitions.setText("４")
    assert page.parameters("measure", 48000)["repetitions"] == 4
    assert page.preparation.issue.isHidden() and "40 秒" in page.duration.text()
    assert not page.overview.time_bar.isHidden() and page.overview.time_bar.total_seconds == 40


def test_repeated_duration_uses_rounded_samples_of_each_cycle(page):
    # 各回の前後の無音を丸めると合計1標本、スイープは3標本。5回なら20標本。
    page.sweep_repetitions.setText("5")
    for field, value in (
        ("pre_silence_s", 0.75 / 48000),
        ("post_silence_s", 0.49 / 48000),
        ("fade_in_s", 0),
        ("fade_out_s", 0),
        ("sweep_duration_s", 3.25 / 48000),
    ):
        page.sweep[field].setText(str(value))
    assert f"{20 / 48000:g} 秒" in page.duration.text()
    assert f"{20 / 48000:g} 秒" in page.preparation.sweep_plan.text()
    assert page.overview.time_bar.total_seconds == pytest.approx(20 / 48000)


def test_new_destination_and_separate_actions(page):
    kinds = []
    page.start_requested.connect(kinds.append)
    page.level.click()
    page.measure.click()
    page.calibrate.click()
    assert kinds == ["level_check", "measure", "calibrate"]
    page.wav_mode.setCurrentIndex(1)
    assert page.parameters("level_check", 48000)["ir_wav_format"] == "full"
    report = page.parameters("measure", 48000)
    assert report["ir_wav_format"] == "lag_zero"
    path = Path(report["destination"])
    path.mkdir()
    page.set_busy(True)
    assert not page.level.isEnabled() and not page.name.isEnabled()
    page.set_busy(False)
    assert page.level.isEnabled()
    assert Path(page.parameters("measure", 48000)["destination"]) != path
    page.name.setText("../unrelated")
    with pytest.raises(ValueError, match="名前"):
        page.parameters("measure", 48000)


def test_setup_examples_and_loopback_help_never_fill_the_form(page):
    assert all(entry.placeholderText() and not entry.text() for entry in page.setup_fields.values())
    buttons = page.findChildren(QPushButton)
    help_buttons = [b for b in buttons if b.property("helpButton") and help_topic(b) == "loopback"]
    assert len(help_buttons) == 1
    assert help_topic(page.calibrate) == "calibrate"
    assert page.parameters("measure", 48_000)["setup"] is None


def test_checked_asio_display_name_is_an_editable_suggestion(page, inventory):
    report = check_audio_configuration(inventory, _selection()).to_dict()
    page.set_connection_check(report)
    driver = page.setup_fields["driver"]
    assert not driver.isReadOnly() and driver.text() == "Synthetic ASIO"
    assert page.parameters("measure", 48_000)["setup"] == {"driver": "Synthetic ASIO"}
    # 空欄のまま測定できるが、PortAudioの版やブロック長から値は推測しない。
    setup = page.parameters("calibrate", 48_000)["setup"]
    assert setup["driver"] == driver.text()
    assert setup["driver_version"] == setup["driver_buffer"] == "未記録"
    page.invalidate_connection()
    assert not driver.text()
    page.set_connection_check(report)
    page.set_connection_check(dict(report, status="failed"))
    assert not driver.text()


def test_manual_driver_survives_rechecks_and_invalidation(page, inventory):
    report = check_audio_configuration(inventory, _selection()).to_dict()
    page.set_connection_check(report)
    driver = page.setup_fields["driver"]
    driver.setText("実際のドライバ名")
    page.set_connection_check(report)
    page.set_connection_check(None)
    page.invalidate_connection()
    page.set_connection_check(report)
    assert driver.text() == "実際のドライバ名"


def test_wasapi_device_name_is_not_a_driver(page, inventory):
    report = check_audio_configuration(inventory, _wasapi()).to_dict()
    page.set_connection_check(report)
    assert all(not field.text() for field in page.setup_fields.values())
    assert page.parameters("calibrate", 48_000)["setup"]["driver"] == "未記録"


def test_partial_setup_keeps_notes_and_limits_automatic_id_to_current_connection(page):
    page.setup_fields["driver_buffer"].setText("256サンプル")
    page.setup_fields["input_gain"].setText("9時")
    page.setup_fields["dsp"].setText("  ")
    setup = page.parameters("calibrate", 48000)["setup"]
    assert setup["driver_buffer"] == "256サンプル" and setup["input_gain"] == "9時"
    assert (
        setup["driver"]
        == setup["driver_version"]
        == setup["dsp"]
        == setup["input_mode"]
        == "未記録"
    )
    assert "output_gain" not in setup
    assert setup["connection_id"].startswith("未記録・自動識別 ")
    assert not page.setup_fields["connection_id"].text()
    assert page.parameters("calibrate", 48000)["setup"] == setup
    for kind in ("level_check", "measure"):
        assert page.parameters(kind, 48000)["setup"] == {
            "driver_buffer": "256サンプル",
            "input_gain": "9時",
        }
    page.invalidate_connection()
    assert page.parameters("calibrate", 48000)["setup"]["connection_id"] != setup["connection_id"]
    page.setup_fields["connection_id"].setText("特別教室-1")
    assert page.parameters("calibrate", 48000)["setup"]["connection_id"] == "特別教室-1"


def test_bounded_default_and_optional_gain(page):
    declare_setup(page)
    page.repetitions.setText("3")
    first = page.parameters("calibrate", 48000)
    assert not first["bounded"] and first["repetitions"] == 3
    assert "output_gain" not in first["setup"] and "input_gain" not in first["setup"]
    page.setup_fields["input_gain"].setText("−8（表示値）")
    page.bounded.setChecked(True)
    assert not page.repetitions.isEnabled() and page.repetitions.text() == "5"
    bounded = page.parameters("calibrate", 48000)
    assert bounded["bounded"] and bounded["repetitions"] == 5
    assert bounded["setup"]["input_gain"] == "−8（表示値）"
    page.bounded.setChecked(False)
    assert page.parameters("calibrate", 48000)["repetitions"] == 3


@pytest.mark.parametrize(
    ("status", "candidate", "eligible"),
    [
        ("stable_provisional", False, "r_000001"),
        ("insufficient_count", False, "r_000001"),
        ("unstable", True, "r_000002"),
        ("unstable", False, None),
    ],
)
def test_only_stable_new_loopback_is_selected_and_reconnection_clears_selection(
    page, status, candidate, eligible
):
    spread = 1.01 if status == "unstable" else 0.01
    assessment = {
        "status": "representative_candidate" if candidate else "rejected",
        "representative_trial_ids": list(range(9)) if candidate else [],
    }
    page.set_calibration(
        {
            "status": "completed",
            "calibration": {"status": status, "range_samples": spread},
            "calibration_bundle_path": "cal/result",
            "attempted_trials": 10,
            "calibration_record_id": "r_000001",
            "block_id": "block01",
            "bounded": {"assessment": assessment, "assessment_record_id": "r_000002"},
        },
        just_measured=True,
    )
    auto = status == "stable_provisional"
    assert page.use_reference.isChecked() is auto
    assert (page.parameters("measure", 48000)["reference"] is not None) is auto
    assert page.ref_id.text() == (eligible or "")
    verdict = {
        "stable_provisional": "安定",
        "insufficient_count": "回数不足",
        "unstable": "不安定",
    }[status]
    assert page.calibration_status.text() == verdict
    assert page.calibration_spread.text() == f"{spread} サンプル"
    assert ("参照する" if auto else "参照しない") in page.reference_state.text()
    if candidate:
        assert "9/10" in page.calibration_note.text()
    if eligible:
        declare_setup(page)
        page.use_reference.setChecked(True)
        assert "未選択" not in page.calibration_status.text()
        assert (
            "参照する" in page.reference_state.text()
            and "適用済み" not in page.reference_state.text()
        )
        assert page.parameters("measure", 48000)["reference"] == {
            "bundle": "cal/result",
            "record_id": eligible,
            "continue_block_id": "block01",
        }
        assert page.parameters("level_check", 48000)["reference"] is None
        assert not page.wav_mode.model().item(2).isEnabled()
        page.invalidate_connection()
        assert not page.use_reference.isChecked() and not page.block.text()
        assert page.calibration_spread.text() == "—" and "9/10" not in page.calibration_note.text()
        assert "参照しない" in page.reference_state.text()
        assert page.parameters("measure", 48000)["reference"] is None


def test_reviewed_excitation_uses_stored_settings_only(page, tmp_path):
    page.sweep["output_level_dbfs"].setText("-24")
    page.sweep_repetitions.setText("3")
    page.source_mode.setCurrentIndex(1)
    assert page.preparation.sweep_plan.isHidden()
    assert (
        page.sweep["output_level_dbfs"].isReadOnly() and not page.sweep["output_level_dbfs"].text()
    )
    page.source_id.setText("r_000002")
    page.source_bundle.setText(str(tmp_path))
    with pytest.raises(ValueError, match="保存済みの測定信号"):
        page.parameters("measure", 48000)
    inspected = []
    page.inspect_excitation_requested.connect(inspected.append)
    page.inspect.click()
    assert inspected == [{"bundle": str(tmp_path), "record_id": "r_000002"}]
    config = replace(MeasurementConfig(), output_level_dbfs=-36)
    report = {
        **inspected[0],
        "measurement": asdict(config),
        "bundle_id": "b",
        "sample_sha256": "abc",
        "output_peak_dbfs": -37.25,
    }
    page.set_excitation(report)
    assert not page.reset_sweep.isEnabled()
    page.reset_sweep.click()
    assert "−37.25" in page.source_summary.text().replace("-", "−")
    assert float(page.sweep["output_level_dbfs"].text()) == -36
    result = page.parameters("measure", 48000)
    assert result["repetitions"] == 3 and "45 秒" in page.duration.text()
    assert page.overview.time_bar.total_seconds == 45
    assert "保存済み" in page.duration.text() and "-36 dBFS" in page.duration.text()
    assert result["measurement"] == asdict(config)
    assert result["excitation_source"] == {**inspected[0], "bundle_id": "b", "sample_sha256": "abc"}
    with pytest.raises(ValueError, match="接続設定"):
        page.parameters("measure", 44100)
    page.source_id.setText("r_000003")
    page.set_excitation(report)
    with pytest.raises(ValueError, match="保存済みの測定信号"):
        page.parameters("measure", 48000)
    page.source_mode.setCurrentIndex(0)
    assert page.sweep["output_level_dbfs"].text() == "-24"
    assert page.overview.time_bar.total_seconds == 30


def test_fresh_result_is_selected_after_clock_and_cleared_on_edit_or_failed_retry(page):
    report = {
        "status": "completed",
        "calibration": {"status": "stable_provisional", "range_samples": 0.000006},
        "calibration_bundle_path": "cal/result",
        "calibration_record_id": "r_000001",
        "block_id": "block01",
        "settings": {"selection": {"clock_evidence": "同じ機器の入出力"}},
    }
    page.set_calibration(report, just_measured=True)
    assert page.use_reference.isChecked() and page.reference_clock.isReadOnly()
    page.set_calibration(report)
    assert page.use_reference.isChecked()
    page.use_reference.click()
    page.set_calibration(report)
    assert not page.use_reference.isChecked()
    for changes in (
        {"block_id": "block02"},
        {"calibration_record_id": "r_000002"},
        {"calibration_bundle_path": "other/result"},
        {"settings": {"selection": {"clock_evidence": "別の記録"}}},
    ):
        page.set_calibration(report, just_measured=True)
        page.set_calibration({**report, **changes})
        assert not page.use_reference.isChecked()
    page.set_calibration(report, just_measured=True)
    page.ref_id.setText("r_000002")
    assert not page.use_reference.isChecked()
    for changes in (
        {"status": "failed"},
        {"status": "cancelled"},
        {"block_id": None},
        {"calibration_record_id": None},
        {"calibration_bundle_path": None},
    ):
        page.set_calibration(report, just_measured=True)
        assert page.use_reference.isChecked()
        page.set_calibration({**report, **changes}, just_measured=True)
        assert not page.use_reference.isChecked() and not page.ref_id.text()


def test_manual_clock_statement_is_bound_to_an_explicit_reference(page):
    declare_setup(page)
    assert page.reference_clock.isHidden()
    page.ref_bundle.setText("cal/result")
    page.ref_id.setText("r_000001")
    page.block.setText("block01")
    assert not page.reference_clock.isHidden() and not page.reference_clock.isReadOnly()
    page.reference_clock.setText("  同じ物理機器の入出力  ")
    page.use_reference.setChecked(True)
    assert (
        page.parameters("measure", 48000)["reference"]["clock_evidence"]
        == page.reference_clock.text()
    )
    for kind in ("level_check", "calibrate"):
        assert page.parameters(kind, 48000)["reference"] is None
    page.reference_clock.setText("別の申告")
    assert not page.use_reference.isChecked()
    assert page.parameters("measure", 48000)["reference"] is None
    page.use_reference.setChecked(True)
    page.ref_id.setText("r_000002")
    assert not page.use_reference.isChecked() and page.reference_clock.text() == ""
    page.reference_clock.setText("元の申告")
    page.invalidate_connection()
    assert page.reference_clock.isHidden() and not page.reference_clock.text()


def test_invalid_duration_and_low_sample_rate_are_visible(page):
    page.sweep["post_silence_s"].setText("-1")
    assert page.sweep["post_silence_s"].text() == "-1"
    with pytest.raises(ValueError, match="再生後の録音時間"):
        page.parameters("level_check", 48000)
    page.sweep["post_silence_s"].setText("2.5")
    assert "42.5 秒" in page.duration.text()
    page.set_sample_rate(32000)
    assert "計算できません" in page.duration.text() and "平坦帯域" in page.preparation.issue.text()
    with pytest.raises(ValueError, match="平坦帯域"):
        page.parameters("level_check", 32000)


def test_levels_distinguish_digital_silence_missing_and_clips(page):
    page.set_level(
        {
            "levels": {
                "input": {"state": "zero"},
                "output": {"state": "finite", "peak_dbfs": -20, "rms_dbfs": -25},
            },
            "quality_diagnostics": {"clipping": {"count": 0}},
            "acquisition_status": "valid",
        }
    )
    summary = page.level_report.text()
    assert "出力予定の信号" in summary and "-20.00 / -25.00" in summary
    assert "全ゼロ" in summary and "0 標本" in summary
    page.set_level({"levels": {"input": None, "output": None}, "quality_diagnostics": None})
    assert "未取得" in page.level_report.text() and "未評価" in page.level_report.text()


def test_placement_note_is_saved_for_acoustic_measurement_and_level_check(page):
    page.placement.setText("マイクはスピーカー正面から25 cm")
    for kind in ("level_check", "measure"):
        assert page.parameters(kind, 48000)["setup"] == {"placement": page.placement.text()}
    declare_setup(page)
    assert "placement" not in page.parameters("calibrate", 48000)["setup"]
    page.ref_bundle.setText("cal/result")
    page.ref_id.setText("r_000001")
    page.block.setText("block")
    page.use_reference.setChecked(True)
    assert "placement" not in page.parameters("measure", 48000)["setup"]
    assert page.parameters("level_check", 48000)["setup"]["placement"] == page.placement.text()


def test_memory_in_gib_never_rounds_up_and_does_not_change_level_check(page, tmp_path):
    assert page.memory.text() == "4" and "GiB" in page.memory.accessibleName()
    for gib, expected in (
        ("4", 4294967296),
        ("1.5", 1610612736),
        ("0.1", 107374182),
        ("0.000000000931322574615478515625", 1),
    ):
        page.memory.setText(gib)
        assert page.preparation.issue.isHidden()
        assert page.parameters("measure", 48000)["inverse"]["memory_budget_bytes"] == expected
    for invalid in ("0", "-2", "0.0000000009", "nan", "inf", "1e1000000", "abc"):
        page.memory.setText(invalid)
        assert "GiB" in page.preparation.issue.text()
        with pytest.raises(ValueError, match="GiB"):
            page.parameters("measure", 48000)
        assert page.parameters("level_check", 48000)["inverse"] is None
    assert not list(tmp_path.iterdir())


def test_preparation_tracks_edits_without_reserving_destination_or_leaving_old_values(
    page, tmp_path
):
    page.name.setText("教室-01")
    page.set_level(
        {
            "levels": {"input": {"state": "finite", "peak_dbfs": -2, "rms_dbfs": -9}},
            "quality_diagnostics": {"clipping": {"count": 4}},
            "acquisition_status": "valid",
        }
    )
    assert "クリップ候補 4 標本" in page.preparation.level.text()
    post = page.sweep["post_silence_s"]
    assert "再生後の録音時間" in post.accessibleName()
    for invalid in ("", "-1", "nan", "inf"):
        post.setText(invalid)
        assert "再生後の録音時間" in page.preparation.issue.text()
        assert page.overview.time_bar.isHidden()
        assert not page.overview.band_label.text()
        assert "未確認" in page.preparation.level.text()
    post.setText("3")
    assert not page.overview.time_bar.isHidden()
    assert "再生後の録音 3 秒" in page.overview.accessibleDescription()
    page.use_reference.setChecked(True)
    assert "I/O遅延測定結果のフォルダ" in page.preparation.issue.text()
    page.use_reference.setChecked(False)
    assert page.preparation.issue.isHidden()
    page.name.setText("../new")
    assert "セッション名" in page.path_label.text()
    page.name.setText("教室-01")
    page.set_busy(True)
    page.set_busy(False)
    assert page.name.text() == "教室-01" and not list(tmp_path.iterdir())


def test_long_path_and_invalid_number_do_not_push_the_controls_offscreen(page):
    page.resize(780, 600)
    page.show()
    previous_width = page.minimumSizeHint().width()
    folder = "room-" + "a" * 180
    page.name.setText(folder)
    page.sweep["sweep_duration_s"].setText("b" * 200)
    assert page.preparation.path.isReadOnly()
    assert page.preparation.path.text().endswith(folder)
    assert page.preparation.path.toolTip() == page.preparation.path.text()
    assert "スイープ時間" in page.preparation.issue.text()
    assert page.minimumSizeHint().width() <= max(780, previous_width)
