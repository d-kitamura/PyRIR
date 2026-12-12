"""連続レベルモニターの開始要求と、別プロセスでの集計・停止・再開を確認する。"""

import os
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from pyrir.acquisition import AcquisitionConfig, AcquisitionControl
from pyrir.gui.runner import JobRunner
from pyrir.gui.worker import _error_message, run_job
from pyrir.storage import load_bundle, save_bundle
from tests.test_acquisition import setup as setup
from tests.test_gui_worker import _qt_job


def _connection(setup):
    _, inventory, selection, _ = setup
    return {
        "inventory": inventory.to_dict(),
        "selection": selection.to_dict(),
        "enable_asio": False,
        "acquisition": asdict(AcquisitionConfig()),
    }


def _startup(*stages):
    return [{"phase": "monitor_startup", "stage": stage} for stage in stages]


def test_monitor_requires_explicit_mode_and_respects_early_cancel(setup):
    backend, _, _, source = setup
    payload = {**_connection(setup), "measurement": asdict(source.measurement_config)}
    # 非空の文字列や数値を真偽値に変換すると、意図せず音が出る。
    for mode in ({}, {"repeat": "false"}, {"repeat": 1}):
        with pytest.raises((TypeError, ValueError)):
            run_job("monitor", {**payload, **mode}, AcquisitionControl(), pytest.fail)
    control = AcquisitionControl()
    control.cancel()
    report = run_job("monitor", {**payload, "repeat": True}, control, pytest.fail)
    assert report["frames"] == 0 and report["input"]["state"] == "missing"
    assert not backend.stream_calls


def test_cancel_while_preparing_signal_skips_loading_and_opening(setup):
    backend, *_ = setup
    control = AcquisitionControl()
    events = []

    def cancel(event):
        events.append(event)
        control.cancel()

    # 信号の設定をあえて渡さず、停止後に読込みへ進んでいないことも調べる。
    report = run_job("monitor", {**_connection(setup), "repeat": True}, control, cancel)
    assert events == _startup("signal")
    assert not backend.input_calls and not backend.stream_calls and report["frames"] == 0


def test_monitor_preserves_start_error_if_cleanup_also_fails(setup):
    backend, *_ = setup
    backend.start_failure = backend.abort_failure = backend.close_failure = True
    events = []
    with pytest.raises(backend.PortAudioError) as caught:
        run_job(
            "monitor", {**_connection(setup), "repeat": False}, AcquisitionControl(), events.append
        )
    assert events == _startup("devices", "open", "start")
    message = _error_message(caught.value)
    assert (
        message.index("start failed")
        < message.index("abort failed")
        < message.index("close failed")
    )


def test_monitor_rechecks_and_repeats_the_reviewed_samples(setup, tmp_path):
    backend, _, _, source = setup
    saved = save_bundle(tmp_path / "保存済み信号", [source], wav=False)
    request = {"bundle": str(saved.path), "record_id": load_bundle(saved.path).manifest["roots"][0]}
    reviewed = run_job("inspect_excitation", request, AcquisitionControl(), pytest.fail)
    payload = {**_connection(setup), "repeat": True, "measurement": reviewed["measurement"]}
    for key in ("bundle_id", "sample_sha256"):
        changed = {**payload, "excitation_source": {**reviewed, key: ""}}
        events = []
        with pytest.raises(ValueError, match="選び直し"):
            run_job("monitor", changed, AcquisitionControl(), events.append)
        assert events == _startup("signal")
    assert not backend.stream_calls

    # この保存信号は同じ条件から生成したスイープと異なる。実際の提出列で確かめる。
    backend.blocks = [2003, 2797]
    backend.keep_active = True
    control = AcquisitionControl()

    def stop_after_first_window(event):
        if event["phase"] == "monitor":
            control.cancel()

    run_job("monitor", {**payload, "excitation_source": reviewed}, control, stop_after_first_window)
    submitted = np.concatenate(backend.streams[0].outputs)[:, 0]
    np.testing.assert_array_equal(submitted, np.tile(source.samples, 480))
    assert backend.streams[0].closed


def test_monitor_qprocess_silence_then_repeat_with_cancel_and_eof(
    qapp, monkeypatch, tmp_path, setup
):
    # 48 kHzの100 ms分を受け取ったら停止を要求する。後続の7標本だけが
    # クリップ候補であり、画面へ通知済みの値と停止時の累計には差がある。
    (tmp_path / "sounddevice.py").write_text(
        # 試験用の _Backend 自身が保存機能を読み込む前に、子プロセスの依存を調べる。
        """import sys
assert "scipy" not in sys.modules
from test_acquisition import _Backend
backend = _Backend()
backend.blocks = [4800, 7]
backend.input_mutations = {0: lambda x: x.fill(0.5), 1: lambda x: x.fill(-1)}
backend.keep_active = True
def __getattr__(name):
    return getattr(backend, name)
""",
        encoding="utf-8",
    )
    search = [str(tmp_path), str(Path(__file__).parent), os.environ.get("PYTHONPATH", "")]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(search))
    runner = JobRunner()
    events = []

    def stop_after_first_window(event):
        events.append(event)
        if event["phase"] == "monitor":
            if event["output"]["state"] == "zero":
                runner.cancel()
            else:
                # 親がいなくなったときと同じEOFでも反復を止める。
                runner._process.closeWriteChannel()

    runner.progress.connect(stop_after_first_window)
    for repeat, output in ((False, "zero"), (True, "finite")):
        events.clear()
        payload = {**_connection(setup), "repeat": repeat}
        if repeat:
            payload.update(measurement=asdict(setup[3].measurement_config), excitation_source=None)
        kind, report = _qt_job(runner, "monitor", payload)
        assert kind == "monitor" and isinstance(report, dict), report
        stages = _startup("devices", "open", "start", "samples")
        assert events[:-1] == (_startup("signal") + stages if repeat else stages)
        first = events[-1]
        assert first["phase"] == "monitor" and first["frames"] == 4800
        assert first["input"]["clip_count"] == 0
        assert first["output"]["state"] == output
        assert report["frames"] == 4807 and report["input"]["clip_count"] == 7
