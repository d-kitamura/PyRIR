"""GUI→測定・校正の引渡しと、別プロセスでの停止・保存完了通知を検証する。"""

import os
import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QEventLoop, QTimer

import pyrir.gui.runner as runner_module
from pyrir import audio_devices
from pyrir.acquisition import AcquisitionConfig, AcquisitionControl
from pyrir.gui.connection import ConnectionPage
from pyrir.gui.runner import JobRunner
from pyrir.gui.worker import run_job
from pyrir.loopback import load_loopback_session
from pyrir.measurement import load_measurement_session
from pyrir.storage import load_bundle, save_bundle
from tests.test_acquisition import _Backend, _CallbackStop, _Flags, _Stream
from tests.test_loopback import _install_capture as loopback_capture
from tests.test_measurement import _capture_delayed, _install_capture
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def _payload(apparatus, destination):
    source, inventory, selection = apparatus[:3]
    return {
        "inventory": inventory.to_dict(),
        "selection": selection.to_dict(),
        "acquisition": asdict(AcquisitionConfig()),
        "enable_asio": True,
        "measurement": asdict(source.measurement_config),
        "wav": False,
        "ir_wav_format": "full",
        "setup": None,
        "bounded": False,
        "destination": str(destination),
    }


def _run(kind, settings):
    return run_job(kind, settings, AcquisitionControl(), lambda event: None)


def test_generated_level_saved_excitation_explicitly_reused(monkeypatch, tmp_path, apparatus):
    captures = _install_capture(monkeypatch)
    level = _run("level_check", _payload(apparatus, tmp_path / "level"))
    assert level["status"] == "completed" and level["levels"]["input"]["state"] == "finite"
    source_path = tmp_path / "level" / "raw"
    source = load_bundle(source_path)
    record_id = next(
        key for key, value in source.records.items() if value is source.roots[0].excitation
    )
    selection = _run("inspect_excitation", {"bundle": str(source_path), "record_id": record_id})
    assert selection["bundle_id"] == source.bundle_id
    assert selection["output_peak_dbfs"] == level["levels"]["output"]["peak_dbfs"]
    settings = _payload(apparatus, tmp_path / "measurement")
    settings.update(excitation_source=selection, wav=True, ir_wav_format="lag_zero")
    report = _run("measure", settings)
    assert report["response_computed"] and report["source_warnings"] == []
    document = load_measurement_session(report["path"])
    assert document["settings"]["ir_wav_format"] == "lag_zero"
    assert document["excitation_provenance"]["source_record_id"] == record_id
    assert captures[1].excitation.samples.tobytes() == captures[0].excitation.samples.tobytes()

    # 同じパスや同じIDだけでは、選択後に変化した条件／波形を鳴らさない。
    for key in ("bundle_id", "sample_sha256"):
        settings.update(
            destination=str(tmp_path / "unused"), excitation_source={**selection, key: ""}
        )
        with pytest.raises(ValueError, match="選び直し"):
            _run("level_check", settings)
    assert len(captures) == 2 and not (tmp_path / "unused").exists()


def test_worker_uses_precisely_the_selected_calibration(
    monkeypatch, tmp_path, apparatus, saved_calibration
):
    calibration, selected, setup = saved_calibration
    captures = _capture_delayed(monkeypatch, 8)
    settings = _payload(apparatus, tmp_path / "音響測定")
    settings.update(
        setup=setup.to_dict(),
        reference={
            "bundle": str(calibration.calibration_bundle_path),
            "record_id": selected.record_id,
            "continue_block_id": selected.continue_block_id,
        },
        delay={"search_start_s": -0.01, "search_stop_s": 0.04},
    )
    report = _run("measure", settings)
    assert report["status"] == "completed" and len(captures) == 1
    assert report["calibration_selection"]["record_id"] == selected.record_id
    assert report["delay_analysis"]["residual_delay_samples"] == pytest.approx(5, abs=1e-8)
    assert load_measurement_session(report["path"])["settings"]["delay"] == settings["delay"]


def test_worker_runs_bounded_and_preserves_all_trials(monkeypatch, tmp_path, apparatus):
    captures = loopback_capture(monkeypatch)
    payload = _payload(apparatus, tmp_path / "bounded")
    payload.update(
        setup=dict(
            driver="synthetic",
            driver_version="1",
            driver_buffer="64",
            input_mode="line",
            dsp="off",
            connection_id="test",
        ),
        bounded=True,
    )
    report = _run("calibrate", payload)
    assert report["status"] == "completed" and report["block_id"]
    assert len(captures) == report["attempted_trials"] == 5
    assert report["bounded"]["assessment_record_id"]
    assert len(load_loopback_session(report["path"])["attempts"]) == 5


@pytest.fixture
def calibration_stream(monkeypatch, tmp_path, apparatus):
    """開始時点では未送信。制御側の状態照会ごとに1ブロックだけ進める。"""
    source = apparatus[0]
    backend = _Backend()
    backend.reported_rate = 1024
    backend.blocks = []
    backend.keep_active = True
    monkeypatch.setattr(audio_devices, "_load_sounddevice", lambda **kw: backend)
    # 前無音8標本、スイープ256標本、後無音16標本の境界とその直後を調べる。
    boundaries = (0, 8, 9, 144, 264, 265, 278, 280)

    def active(stream):
        if not stream.running:
            return False
        index = len(stream.outputs)
        first, end = boundaries[index : index + 2]
        data = source.samples[first:end, None].copy()
        out = np.empty_like(data)
        timing = backend.times(index, first * 48_000 / backend.reported_rate)
        try:
            stream.arguments["callback"](data, out, len(out), timing, _Flags())
        except _CallbackStop:
            stream.running = False
            stream.arguments["finished_callback"]()
        stream.outputs.append(out)
        return stream.running

    monkeypatch.setattr(_Stream, "active", property(active))
    payload = _payload(apparatus, tmp_path / "loopback")
    payload.update(
        inventory=audio_devices.discover_audio_devices(enable_asio=True).to_dict(),
        setup=dict(
            driver="synthetic",
            driver_version="1",
            driver_buffer="64",
            input_mode="line",
            dsp="off",
            connection_id="test",
        ),
        repetitions=2,
    )
    return backend, payload


def test_calibration_reports_only_submitted_stages_once_per_trial(calibration_stream, apparatus):
    backend, payload = calibration_stream
    control = AcquisitionControl()
    output = []

    def progress(event):
        if event["phase"] == "calibration_output":
            submitted = sum(map(len, backend.streams[-1].outputs))
            output.append((event["trial"], event["planned_trials"], event["stage"], submitted))

    report = run_job("calibrate", payload, control, progress)
    assert report["status"] == "completed"
    assert output == [
        (trial, 2, stage, count)
        for trial in (1, 2)
        for stage, count in (("pre", 8), ("sweep", 9), ("post", 265), ("done", 280))
    ]
    assert control._on_submitted is None
    for stream in backend.streams:
        np.testing.assert_array_equal(np.concatenate(stream.outputs)[:, 0], apparatus[0].samples)


@pytest.mark.parametrize("status", ["cancelled", "failed"])
def test_calibration_output_interrupt_preserves_partial_recording(calibration_stream, status):
    backend, payload = calibration_stream
    control = AcquisitionControl()

    def progress(event):
        if event.get("stage") == "sweep":
            if status == "failed":
                raise RuntimeError("progress observer failed")
            control.cancel()  # GUIとの通信が切れたときの処理

    report = run_job("calibrate", payload, control, progress)
    assert report["status"] == status and report["attempted_trials"] == 1
    assert backend.events[-2:] == ["abort", "close"]
    assert control._on_submitted is None
    raw = load_bundle(Path(report["path"]) / "trial-001").roots[0]
    assert raw.samples.size == 9


def test_calibration_start_failure_does_not_report_output(calibration_stream):
    backend, payload = calibration_stream
    backend.start_failure = True
    events = []
    report = run_job("calibrate", payload, AcquisitionControl(), events.append)
    assert report["status"] == "failed"
    assert any(event["phase"] == "acquire" for event in events)
    assert all(event["phase"] != "calibration_output" for event in events)


def _qt_job(runner, kind, payload, *, cancel=False):
    loop = QEventLoop()
    terminal = []
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)

    def done(name, data):
        assert not runner.is_busy and runner.kind is None
        terminal.append((name, data))
        loop.quit()

    runner.succeeded.connect(done)
    runner.failed.connect(done)
    try:
        runner.start(kind, payload)
        if cancel:
            with pytest.raises(RuntimeError, match="終了"):
                runner.start(kind, payload)
            runner.cancel()
        timeout.start(30_000)
        loop.exec()
        assert len(terminal) == 1, "worker did not exit with a single terminal signal"
        return terminal[0]
    finally:
        timeout.stop()
        runner.succeeded.disconnect(done)
        runner.failed.disconnect(done)


def test_worker_qprocess_inspect_error_and_reuse(qapp, tmp_path, apparatus):
    folder = tmp_path / "保存信号"
    saved = save_bundle(folder, [apparatus[0]], wav=False)
    record_id = load_bundle(saved.path).manifest["roots"][0]
    runner = JobRunner()
    request = {"bundle": str(folder), "record_id": "no-such-record"}
    kind, message = _qt_job(runner, "inspect_excitation", request)
    assert kind == "inspect_excitation" and "must identify" in message
    _, data = _qt_job(runner, "inspect_excitation", {**request, "record_id": record_id})
    assert data["record_id"] == record_id and data["source_warnings"] == []


@pytest.mark.parametrize("disable_asio", [False, True], ids=["default", "standard-library"])
def test_gui_audio_library_selection_reaches_new_process(qapp, tmp_path, monkeypatch, disable_asio):
    if disable_asio:
        monkeypatch.setenv("PYRIR_GUI_DISABLE_ASIO", "1")
    else:
        monkeypatch.delenv("PYRIR_GUI_DISABLE_ASIO", raising=False)
    # Windowsの標準DLLを選ぶ場合、値 "0" の継承でもASIO版が選ばれてしまう。
    if sys.platform == "win32":
        monkeypatch.setenv("SD_ENABLE_ASIO", "0")
    else:
        monkeypatch.delenv("SD_ENABLE_ASIO", raising=False)
    inherited = os.environ.get("SD_ENABLE_ASIO")
    # 機器を開かず、sounddeviceの最初のimport時点の設定を列挙結果で確かめる。
    (tmp_path / "sounddevice.py").write_text(
        "import os\n"
        "__version__ = 'test-' + os.getenv('SD_ENABLE_ASIO', 'absent')\n"
        "def query_hostapis(): return []\n"
        "def query_devices(): return []\n"
        "def get_portaudio_version(): return 190700, 'test'\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(tmp_path), os.getenv("PYTHONPATH", "")]))
    page = ConnectionPage()
    try:
        expected = sys.platform == "win32" and not disable_asio
        assert page.enable_asio is expected
        _, inventory = _qt_job(JobRunner(), "inventory", {"enable_asio": page.enable_asio})
        assert inventory["asio_requested_at_load"] is expected
        assert inventory["sounddevice_version"] == ("test-1" if expected else "test-absent")
        assert os.environ.get("SD_ENABLE_ASIO") == inherited
    finally:
        page.close()
        page.deleteLater()


def test_qprocess_cancel_before_start_saves_cancelled_without_audio(qapp, tmp_path, apparatus):
    runner = JobRunner()
    kind, data = _qt_job(runner, "measure", _payload(apparatus, tmp_path / "中断"), cancel=True)
    assert kind == "measure" and data["status"] == "cancelled"
    assert Path(data["path"]).is_dir() and not data["attempted"]
    assert load_measurement_session(data["path"])["status"] == "cancelled"


def test_qprocess_failed_to_start_returns_idle(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(runner_module, "_worker_program", lambda: str(tmp_path / "absent"))
    runner = JobRunner()
    kind, message = _qt_job(runner, "inventory", {"enable_asio": False})
    assert kind == "inventory" and "起動できません" in message


def test_qprocess_refresh_and_cancel_live_partial_stream(qapp, monkeypatch, tmp_path, apparatus):
    # 子プロセスでも既存の模擬PortAudioを使う。実機に依存せず、実行中のpipe通知、
    # callback済みの部分録音、原保存後にだけ届く終了通知までを通す。
    marker = tmp_path / "started"
    device_name = tmp_path / "device.txt"
    device_name.write_text("テスト機器A", encoding="utf-8")
    (tmp_path / "sounddevice.py").write_text(
        """from pathlib import Path
from test_acquisition import _Backend
backend = _Backend()
backend.keep_active = True
backend.reported_rate = 1024.0
backend.devices[0]["name"] = Path(__file__).with_name("device.txt").read_text(encoding="utf-8")
def before_callback(index, stream):
    if index == 2:
        Path(__file__).with_name("started").touch()
backend.before_callback = before_callback
def __getattr__(name):
    return getattr(backend, name)
""",
        encoding="utf-8",
    )
    search = [str(tmp_path), str(Path(__file__).parent), os.environ.get("PYTHONPATH", "")]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(search))
    runner = JobRunner()
    _, inventory = _qt_job(runner, "inventory", {"enable_asio": False})
    assert inventory["devices"][0]["name"] == "テスト機器A"
    settings = {
        **_payload(apparatus, tmp_path / "partial"),
        "inventory": inventory,
        "enable_asio": False,
    }
    _, checks = _qt_job(runner, "check", {**settings, "probe_duplex": False})
    assert checks["individual_input"]["status"] == checks["individual_output"]["status"] == "passed"
    watch = QTimer()
    watch.timeout.connect(lambda: runner.cancel() if marker.is_file() else None)
    watch.start(10)
    phases = []
    runner.progress.connect(lambda event: phases.append(event["phase"]))
    try:
        kind, report = _qt_job(runner, "measure", settings)
    finally:
        watch.stop()
    assert kind == "measure" and report["status"] == "cancelled", report
    assert "acquire" in phases and marker.is_file()
    assert report["captured_samples"] == 15 and not report["response_computed"]
    assert load_measurement_session(report["path"])["raw_bundle"]["record_id"]

    device_name.write_text("テスト機器B", encoding="utf-8")
    _, changed = _qt_job(runner, "inventory", {"enable_asio": False})
    assert changed["devices"][0]["name"] == "テスト機器B"
    assert changed["catalog_fingerprint"] != inventory["catalog_fingerprint"]
    _, error = _qt_job(runner, "check", {**settings, "probe_duplex": False})
    assert "audio catalog changed" in error


def test_destination_errors_do_not_start_or_overwrite(monkeypatch, apparatus, tmp_path):
    captures = _install_capture(monkeypatch)
    reserved = tmp_path / "existing"
    reserved.mkdir()
    marker = reserved / "data"
    marker.write_bytes(b"preserved")
    with pytest.raises(FileExistsError, match="新しいセッション名"):
        _run("measure", _payload(apparatus, reserved))
    with pytest.raises(FileNotFoundError, match="親フォルダ"):
        _run("level_check", _payload(apparatus, tmp_path / "absent" / "capture"))
    assert marker.read_bytes() == b"preserved" and captures == []
