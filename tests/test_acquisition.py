"""P4.2の録再境界を、物理機器を使わず独立した入力列と故障で検査する。

疑似ドライバは入力を標本番号から作り、callbackへ渡した出力を回収する。
取得コードと同じ算法で期待列を作らず、端数・経路・中断・終了通知を検証する。
"""

import copy
import json
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from pyrir import acquisition
from pyrir import audio_devices as audio
from pyrir.acquisition import AcquisitionConfig, AcquisitionControl, acquire
from pyrir.config import MeasurementConfig
from pyrir.storage import StoredExcitation


class _PortAudioError(Exception):
    pass


class _CallbackStop(Exception):
    pass


class _CallbackAbort(Exception):
    pass


class _Flags:
    def __init__(self, *names):
        for name in (
            "input_underflow",
            "input_overflow",
            "output_underflow",
            "output_overflow",
            "priming_output",
        ):
            setattr(self, name, name in names)

    def __bool__(self):
        return any(vars(self).values())


def _device(index, name, host, inputs, outputs):
    return {
        "index": index,
        "name": name,
        "hostapi": host,
        "max_input_channels": inputs,
        "max_output_channels": outputs,
        "default_samplerate": 48_000.0,
        "default_low_input_latency": 0.01,
        "default_low_output_latency": 0.02,
        "default_high_input_latency": 0.1,
        "default_high_output_latency": 0.2,
    }


class _Stream:
    def __init__(self, backend, arguments):
        self.backend = backend
        self.arguments = arguments
        self.running = False
        self.started = False
        self.closed = False
        self.outputs = []
        self.callback_signals = []
        self.unhandled_callback_errors = []

    def _property(self, name, value):
        failure = self.backend.property_failure
        if failure == name or (
            failure == "active_after_start" and name == "active" and self.started
        ):
            raise _PortAudioError(f"{name} query failed", -9999)
        return value

    @property
    def samplerate(self):
        return self._property("samplerate", self.backend.reported_rate)

    @property
    def latency(self):
        return self._property("latency", self.backend.reported_latency)

    @property
    def active(self):
        return self._property("active", self.running)

    @property
    def stopped(self):
        return not self.started

    def start(self):
        self.backend.events.append("start")
        self.started = True
        self.running = True
        if self.backend.start_failure:
            raise _PortAudioError("start failed", -9999)
        if self.backend.keyboard_interrupt:
            raise KeyboardInterrupt
        offset = 0
        for index, frames in enumerate(self.backend.blocks):
            if self.backend.before_callback is not None:
                self.backend.before_callback(index, self)
            inputs, outputs = self.arguments["channels"]
            # 各chに別の値を置き、選択ch以外の混入を検出する。
            indata = (
                np.arange(offset, offset + frames, dtype=np.float32)[:, None] / 64
                + np.arange(inputs, dtype=np.float32)[None, :] / 8
            )
            if index in self.backend.input_mutations:
                self.backend.input_mutations[index](indata)
            outdata = np.full((frames, outputs), np.nan, dtype=np.float32)
            timing = self.backend.times(index, offset)
            status = self.backend.flags.get(index, _Flags())
            signal = None
            try:
                self.arguments["callback"](indata, outdata, frames, timing, status)
            except _CallbackStop:
                signal = "stop"
            except _CallbackAbort:
                signal = "abort"
            except BaseException as exc:
                # 実ドライバもcallback例外を呼出し元へ再送出しない。
                self.unhandled_callback_errors.append(exc)
                signal = "unhandled"
            finally:
                self.outputs.append(outdata.copy())
                indata.fill(-123)
                outdata.fill(-456)
            offset += frames
            if signal is not None:
                self.callback_signals.append(signal)
                if signal == "stop" and self.backend.hold_drain:
                    return self
                self.running = False
                if self.backend.before_finish is not None:
                    self.backend.before_finish()
                if self.backend.deliver_finished:
                    self.backend.events.append("finished")
                    self.arguments["finished_callback"]()
                return self
        self.running = self.backend.keep_active
        if self.backend.finish_without_stop:
            self.running = False
            self.backend.events.append("finished")
            self.arguments["finished_callback"]()
        return self

    def stop(self, *, ignore_errors):
        assert ignore_errors is False
        self.backend.events.append("stop")
        self.running = False
        if self.backend.cleanup_interrupt == "stop":
            raise KeyboardInterrupt
        if self.backend.stop_failure:
            raise _PortAudioError("stop failed", -9999)

    def abort(self, *, ignore_errors):
        assert ignore_errors is False
        self.backend.events.append("abort")
        self.running = False
        if self.backend.cleanup_interrupt == "abort":
            raise KeyboardInterrupt
        if self.backend.abort_failure:
            raise _PortAudioError("abort failed", -9999)

    def close(self, *, ignore_errors):
        assert ignore_errors is False
        self.backend.events.append("close")
        self.closed = True
        if self.backend.cleanup_interrupt == "close":
            raise KeyboardInterrupt
        if self.backend.close_failure:
            raise _PortAudioError("close failed", -9999)

    def __enter__(self):
        pytest.fail("explicit lifecycle must not use a context manager")

    def __exit__(self, *args):
        pytest.fail("explicit lifecycle must not use a context manager")


class _Backend:
    __version__ = "0.5.6"
    PortAudioError = _PortAudioError
    CallbackStop = _CallbackStop
    CallbackAbort = _CallbackAbort

    def __init__(self):
        self.devices = [
            _device(0, "Synthetic ASIO", 0, 4, 4),
            _device(1, "Synthetic WASAPI input", 1, 4, 0),
            _device(2, "Synthetic WASAPI output", 1, 0, 4),
        ]
        self.hostapis = [
            {"name": "ASIO", "devices": [0], "default_input_device": 0, "default_output_device": 0},
            {
                "name": "Windows WASAPI",
                "devices": [1, 2],
                "default_input_device": 1,
                "default_output_device": 2,
            },
        ]
        self.blocks = [3, 4, 8]
        self.events = []
        self.streams = []
        self.stream_calls = []
        self.input_calls = []
        self.output_calls = []
        self.input_failure = False
        self.output_failure = False
        self.open_failure = False
        self.start_failure = False
        self.keyboard_interrupt = False
        self.cleanup_interrupt = None
        self.stop_failure = False
        self.abort_failure = False
        self.close_failure = False
        self.property_failure = None
        self.reported_rate = 48_000.0
        self.reported_latency = (0.02, 0.03)
        self.flags = {}
        self.before_callback = None
        self.before_finish = None
        self.input_mutations = {}
        self.keep_active = False
        self.deliver_finished = True
        self.hold_drain = False
        self.finish_without_stop = False

    def times(self, index, offset):
        return SimpleNamespace(
            inputBufferAdcTime=10.0 + offset / 48_000,
            outputBufferDacTime=10.05 + offset / 48_000,
            currentTime=10.02 + offset / 48_000,
        )

    def query_devices(self):
        return copy.deepcopy(self.devices)

    def query_hostapis(self):
        return copy.deepcopy(self.hostapis)

    def get_portaudio_version(self):
        return 1246976, "PortAudio synthetic acquisition test"

    def check_input_settings(self, **arguments):
        self.input_calls.append(arguments)
        if self.input_failure:
            raise _PortAudioError("input format unavailable", -9997)

    def check_output_settings(self, **arguments):
        self.output_calls.append(arguments)
        if self.output_failure:
            raise _PortAudioError("output format unavailable", -9997)

    def AsioSettings(self, *, channel_selectors):
        return SimpleNamespace(channel_selectors=tuple(channel_selectors))

    def WasapiSettings(self, **arguments):
        return SimpleNamespace(**arguments)

    def Stream(self, **arguments):
        self.events.append("open")
        self.stream_calls.append(arguments)
        if self.open_failure:
            raise _PortAudioError("open failed", -9999)
        stream = _Stream(self, arguments)
        self.streams.append(stream)
        return stream


@pytest.fixture
def setup(monkeypatch):
    backend = _Backend()
    monkeypatch.setattr(audio, "_load_sounddevice", lambda *, enable_asio=False: backend)
    inventory = audio.discover_audio_devices()
    selection = audio.AudioSelection(
        host_api=0,
        input_device=0,
        output_device=0,
        input_channel=2,
        output_channel=3,
        clock_evidence="one synthetic interface and clock",
    )
    config = MeasurementConfig(
        sweep_duration_s=10 / 48_000,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=0,
        fade_out_s=0,
    )
    waveform = np.array([0, 1, -2, 3, -4, 5, -6, 7, -8, 0], dtype=np.float32) / 16
    waveform[-1] = -0.0
    excitation = StoredExcitation(waveform, config)
    return backend, inventory, selection, excitation


def _run(setup, **kwargs):
    backend, inventory, selection, excitation = setup
    return acquire(excitation, inventory, selection, **kwargs)


def test_variable_blocks_preserve_selected_samples_and_pad_only_output(setup):
    backend, _, _, excitation = setup
    result = _run(setup)
    assert result.outcome == "completed"
    assert result.status == "valid"
    np.testing.assert_array_equal(result.samples, np.arange(10, dtype=np.float32) / 64)
    output = np.concatenate(backend.streams[0].outputs)[:, 0]
    np.testing.assert_array_equal(output[:10].view(np.uint32), excitation.samples.view(np.uint32))
    np.testing.assert_array_equal(output[10:], np.zeros(5, dtype=np.float32))
    assert result.samples.dtype == np.float32
    assert not result.samples.flags.writeable
    assert result.submitted_samples == 10
    assert result.callback_frames == 15
    assert [record.frames for record in result.callbacks] == [3, 4, 8]
    assert [record.captured_frames for record in result.callbacks] == [3, 4, 3]
    assert [record.sample_offset for record in result.callbacks] == [0, 3, 7]
    assert result.playback_completed and result.finished_callback_received
    assert result.stream_started and result.start_attempted
    assert not result.errors
    assert backend.events == ["open", "start", "finished", "stop", "close"]
    assert not backend.streams[0].unhandled_callback_errors


def test_playback_and_result_own_a_snapshot_even_if_caller_reenables_writes(setup):
    backend, _, _, excitation = setup
    original = excitation.samples.copy()

    def change_callers_array(index, stream):
        if index == 1:
            excitation.samples.flags.writeable = True
            excitation.samples[4:] = 0.75

    backend.before_callback = change_callers_array
    result = _run(setup)
    output = np.concatenate(backend.streams[0].outputs)[:10, 0]
    np.testing.assert_array_equal(output.view(np.uint32), original.view(np.uint32))
    np.testing.assert_array_equal(
        result.excitation.samples.view(np.uint32), original.view(np.uint32)
    )
    assert not np.shares_memory(result.excitation.samples, excitation.samples)


def test_asio_selectors_and_global_stream_options_are_explicit(setup):
    backend, _, _, _ = setup
    _run(setup, config=AcquisitionConfig(blocksize=128, latency=0.08))
    arguments = backend.stream_calls[0]
    assert arguments["channels"] == (1, 1)
    assert arguments["device"] == (0, 0)
    assert arguments["extra_settings"][0].channel_selectors == (1,)
    assert arguments["extra_settings"][1].channel_selectors == (2,)
    assert arguments["blocksize"] == 128 and arguments["latency"] == 0.08
    assert arguments["dtype"] == "float32"
    assert arguments["clip_off"] is True and arguments["dither_off"] is True
    assert arguments["never_drop_input"] is False
    assert arguments["prime_output_buffers_using_stream_callback"] is False


def test_non_asio_selected_channel_and_all_other_outputs_are_zero(setup):
    backend, inventory, _, excitation = setup
    selection = audio.AudioSelection(
        host_api=1,
        input_device=1,
        output_device=2,
        input_channel=3,
        output_channel=2,
        input_stream_channels=4,
        output_stream_channels=4,
        wasapi_mode="exclusive",
        clock_evidence="one synthetic interface and clock",
    )
    result = acquire(excitation, inventory, selection)
    assert result.outcome == "completed"
    np.testing.assert_array_equal(result.samples, np.arange(10, dtype=np.float32) / 64 + 0.25)
    output = np.concatenate(backend.streams[0].outputs)
    np.testing.assert_array_equal(output[:10, 1], excitation.samples)
    np.testing.assert_array_equal(output[:, [0, 2, 3]], np.zeros((15, 3), dtype=np.float32))
    assert backend.stream_calls[0]["extra_settings"][0].exclusive is True


@pytest.mark.parametrize(
    "flag", ["input_underflow", "input_overflow", "output_underflow", "output_overflow"]
)
def test_each_dropout_flag_invalidates_and_retains_observed_prefix(setup, flag):
    backend, _, _, _ = setup
    backend.flags[1] = _Flags(flag)
    result = _run(setup)
    assert result.outcome == "failed" and result.status == "invalid"
    assert flag in result.callbacks[-1].flags
    assert len(result.samples) == 7
    np.testing.assert_array_equal(result.samples, np.arange(7, dtype=np.float32) / 64)
    assert not result.playback_completed
    assert "abort" in backend.events and backend.events[-1] == "close"


def test_unexpected_priming_is_not_counted_as_valid_audio(setup):
    backend, _, _, _ = setup
    backend.flags[0] = _Flags("priming_output")
    result = _run(setup)
    assert result.status == "invalid"
    assert "priming_output" in result.callbacks[0].flags
    assert not result.playback_completed


@pytest.mark.parametrize("kind", ["missing", "zero", "nonfinite", "backwards"])
def test_bad_api_time_is_diagnostic_without_invalidating_audio(setup, kind):
    backend, _, _, _ = setup
    if kind == "missing":
        backend.times = lambda index, offset: SimpleNamespace()
    elif kind == "zero":
        backend.times = lambda index, offset: SimpleNamespace(
            inputBufferAdcTime=0.0, outputBufferDacTime=0.0, currentTime=0.0
        )
    elif kind == "nonfinite":
        backend.times = lambda index, offset: SimpleNamespace(
            inputBufferAdcTime=float("nan"), outputBufferDacTime=float("inf"), currentTime=None
        )
    else:
        backend.times = lambda index, offset: SimpleNamespace(
            inputBufferAdcTime=10.0 - index,
            outputBufferDacTime=10.05 - index,
            currentTime=10.02 - index,
        )
    result = _run(setup)
    assert result.outcome == "completed" and result.status == "valid"
    assert any(record.timing_issues for record in result.callbacks)
    json.dumps(result.to_dict(), allow_nan=False)


@pytest.mark.parametrize("method,outcome", [("cancel", "cancelled"), ("request_stop", "stopped")])
def test_control_before_acquire_does_not_open_or_start(setup, method, outcome):
    backend, _, _, _ = setup
    control = AcquisitionControl()
    getattr(control, method)()
    result = _run(setup, control=control)
    assert result.outcome == outcome
    assert result.samples is None
    assert not result.start_attempted and not result.stream_started
    assert not backend.stream_calls


@pytest.mark.parametrize("method,outcome", [("cancel", "cancelled"), ("request_stop", "stopped")])
def test_control_during_capture_never_reports_success(setup, method, outcome):
    backend, _, _, _ = setup
    control = AcquisitionControl()
    backend.before_callback = lambda index, stream: (
        getattr(control, method)() if index == 1 else None
    )
    result = _run(setup, control=control)
    assert result.outcome == outcome and result.status == "invalid"
    assert 0 < len(result.samples) < 10
    assert result.submitted_samples < 10
    assert backend.events[-1] == "close"
    assert not backend.streams[0].unhandled_callback_errors
    if method == "cancel":
        assert "abort" in backend.events and not result.playback_completed
    else:
        assert "stop" in backend.events and "finished" in backend.events


def test_empty_early_inactive_is_failed_without_fabricated_samples(setup):
    backend, _, _, _ = setup
    backend.blocks = []
    result = _run(setup)
    assert result.outcome == "failed"
    assert result.samples is not None and result.samples.shape == (0,)
    assert not result.playback_completed
    assert backend.events[-1] == "close"


def test_finished_without_full_capture_is_failed(setup):
    backend, _, _, _ = setup
    backend.blocks = [3]
    backend.finish_without_stop = True
    result = _run(setup)
    assert result.outcome == "failed"
    assert result.samples.size == 3
    assert result.submitted_samples == 3


def test_cancel_after_last_callback_before_finished_is_not_normal_completion(setup):
    backend, _, _, _ = setup
    control = AcquisitionControl()
    backend.before_finish = control.cancel
    result = _run(setup, control=control)
    assert result.outcome == "cancelled" and result.status == "invalid"
    assert result.samples.size == 10
    assert result.submitted_samples == 10
    assert backend.events[-1] == "close"


@pytest.fixture
def drain_clock(setup, monkeypatch):
    """終了通知のあともactiveなドライバと、実時間を待たない時計を組み合わせる。"""
    backend = setup[0]
    clock = SimpleNamespace(now=0.0, sleeps=[], after_sleep=None)

    def sleep(seconds):
        assert 0 < seconds <= 0.01
        clock.sleeps.append(seconds)
        clock.now += seconds
        if clock.after_sleep is not None:
            clock.after_sleep()

    monkeypatch.setattr(
        acquisition, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep)
    )
    backend.before_finish = lambda: setattr(backend.streams[0], "running", True)
    return clock


def test_finished_notification_can_precede_stream_becoming_inactive(setup, drain_clock):
    backend = setup[0]

    def finish_drain():
        backend.streams[0].running = len(drain_clock.sleeps) < 2

    drain_clock.after_sleep = finish_drain
    result = _run(setup, config=AcquisitionConfig(timeout_s=0.1))
    assert len(drain_clock.sleeps) == 2
    assert result.outcome == "completed" and result.status == "valid"
    assert result.finished_callback_received and result.playback_completed
    np.testing.assert_array_equal(result.samples, np.arange(10, dtype=np.float32) / 64)
    assert result.submitted_samples == 10 and result.callback_frames == 15
    assert not result.reasons and not result.errors
    assert backend.events == ["open", "start", "finished", "stop", "close"]


def test_stream_still_active_after_finished_uses_original_timeout(setup, drain_clock):
    backend = setup[0]
    # 開始時点からの25 msのうち、通知の直前までに既に16 ms経過した条件。
    backend.before_callback = lambda index, stream: setattr(drain_clock, "now", 0.016)
    result = _run(setup, config=AcquisitionConfig(timeout_s=0.025))
    assert drain_clock.sleeps and drain_clock.now == pytest.approx(0.025)
    assert result.outcome == "timed_out" and result.status == "invalid"
    assert "stream_active_after_finished" in result.reasons
    assert result.finished_callback_received and not result.playback_completed
    assert result.samples.size == result.submitted_samples == 10
    assert backend.events == ["open", "start", "finished", "abort", "close"]


def test_inactive_first_observed_after_deadline_is_not_completed(setup, drain_clock):
    backend = setup[0]

    def wake_after_deadline():
        # OSが待機を延ばした間にnative側がinactiveになった時刻は確定できない。
        drain_clock.now += 0.1
        backend.streams[0].running = False

    drain_clock.after_sleep = wake_after_deadline
    result = _run(setup, config=AcquisitionConfig(timeout_s=0.025))
    assert result.outcome == "timed_out" and result.status == "invalid"
    assert result.finished_callback_received and not result.playback_completed
    assert len(drain_clock.sleeps) == 1
    assert backend.events[-2:] == ["abort", "close"]


def test_cancel_while_waiting_for_inactive_after_finished(setup, drain_clock):
    backend = setup[0]
    control = AcquisitionControl()
    drain_clock.after_sleep = control.cancel
    result = _run(setup, control=control, config=AcquisitionConfig(timeout_s=0.1))
    assert result.outcome == "cancelled" and result.status == "invalid"
    assert result.finished_callback_received and not result.playback_completed
    assert result.samples.size == result.submitted_samples == 10
    assert len(drain_clock.sleeps) == 1
    assert backend.events[-2:] == ["abort", "close"]


def test_already_stopped_native_stream_is_closed_without_second_stop(setup, monkeypatch):
    backend = setup[0]
    monkeypatch.setattr(_Stream, "stopped", property(lambda stream: True))
    backend.stop_failure = True
    result = _run(setup)
    assert result.outcome == "completed" and result.status == "valid"
    assert result.finished_callback_received and result.playback_completed
    assert not result.errors
    assert backend.events == ["open", "start", "finished", "close"]


@pytest.mark.parametrize("mode", ["no_callbacks", "no_finished", "drain_never_finishes"])
def test_wait_timeout_does_not_turn_submitted_audio_into_success(setup, monkeypatch, mode):
    backend, _, _, _ = setup
    if mode == "no_callbacks":
        backend.blocks = []
        backend.keep_active = True
    elif mode == "no_finished":
        backend.deliver_finished = False
    else:
        backend.hold_drain = True
    times = iter(np.arange(1000, dtype=float) * 0.25)
    monkeypatch.setattr(acquisition.time, "monotonic", lambda: next(times))
    result = _run(setup, config=AcquisitionConfig(timeout_s=0.5))
    assert result.outcome in ("timed_out", "failed")
    assert result.status == "invalid" and not result.playback_completed
    assert backend.events[-1] == "close"
    if mode != "no_callbacks":
        assert result.samples.size == 10 and result.submitted_samples == 10


@pytest.mark.parametrize("phase", ["open", "start", "stop", "close"])
def test_native_lifecycle_failure_is_preserved(setup, phase):
    backend, _, _, _ = setup
    setattr(backend, f"{phase}_failure", True)
    result = _run(setup)
    assert result.outcome == "failed" and result.status == "invalid"
    assert any(error.phase == phase for error in result.errors)
    if phase == "open":
        assert result.samples is None and "start" not in backend.events
    else:
        assert backend.events[-1] == "close"
    if phase in ("stop", "close"):
        assert result.samples.size == 10


def test_abort_failure_does_not_prevent_close_and_keeps_cancel_reason(setup):
    backend, _, _, _ = setup
    backend.abort_failure = True
    control = AcquisitionControl()
    backend.before_callback = lambda index, stream: control.cancel() if index == 1 else None
    result = _run(setup, control=control)
    assert result.status == "invalid"
    assert any(error.phase == "abort" for error in result.errors)
    assert backend.events[-1] == "close"
    assert result.samples.size < 10


def test_keyboard_interrupt_returns_cancelled_result_and_closes_stream(setup):
    backend, _, _, _ = setup
    backend.keyboard_interrupt = True
    result = _run(setup)
    assert result.outcome == "cancelled" and result.status == "invalid"
    assert "keyboard_interrupt" in result.reasons
    assert result.samples.size == 0
    assert not result.stream_started
    assert backend.events[-2:] == ["abort", "close"]


def test_stop_abort_and_close_failures_are_all_preserved(setup):
    backend, _, _, _ = setup
    backend.stop_failure = backend.abort_failure = backend.close_failure = True
    control = AcquisitionControl()
    result = _run(setup, control=control)
    assert result.outcome == "failed" and result.status == "invalid"
    assert {error.phase for error in result.errors} >= {"stop", "abort", "close"}
    assert backend.events[-3:] == ["stop", "abort", "close"]
    assert result.samples.size == 10
    # native cleanupに失敗しても、遅れて来たcallbackへ励振を再提出しない。
    assert control.cancel_requested


@pytest.mark.parametrize("phase", ["stop", "abort", "close"])
def test_keyboard_interrupt_during_cleanup_is_retained_and_close_attempted(setup, phase):
    backend, _, _, _ = setup
    backend.cleanup_interrupt = phase
    control = AcquisitionControl()
    if phase == "abort":
        backend.before_callback = lambda index, stream: control.cancel() if index == 1 else None
    result = _run(setup, control=control)
    assert result.status == "invalid"
    assert any(
        error.phase == phase and error.detail.error_type == "KeyboardInterrupt"
        for error in result.errors
    )
    assert backend.events[-1] == "close"
    assert control.cancel_requested


def test_timestamp_getter_failure_is_diagnostic_only(setup):
    backend, _, _, _ = setup

    class UnavailableTimes:
        def __getattr__(self, name):
            raise RuntimeError("timestamp unavailable")

    backend.times = lambda index, offset: UnavailableTimes()
    result = _run(setup)
    assert result.outcome == "completed" and result.status == "valid"
    assert all(record.timing_issues for record in result.callbacks)
    assert all(record.input_buffer_adc_time is None for record in result.callbacks)


def test_extreme_finite_timestamp_discontinuity_does_not_invalidate_audio(setup):
    backend, _, _, _ = setup
    extreme = float(np.finfo(np.float64).max)
    backend.times = lambda index, offset: SimpleNamespace(
        inputBufferAdcTime=extreme if index % 2 == 0 else -extreme,
        outputBufferDacTime=extreme if index % 2 == 0 else -extreme,
        currentTime=extreme if index % 2 == 0 else -extreme,
    )
    result = _run(setup)
    assert result.outcome == "completed" and result.status == "valid"
    assert any(
        "discontinuous" in issue for record in result.callbacks for issue in record.timing_issues
    )
    json.dumps(result.to_dict(), allow_nan=False)


@pytest.mark.parametrize("property_name", ["samplerate", "latency", "active", "active_after_start"])
def test_stream_property_failure_cannot_escape_cleanup(setup, property_name):
    backend, _, _, _ = setup
    backend.property_failure = property_name
    result = _run(setup)
    assert result.status == "invalid" and result.errors
    assert backend.events[-1] == "close"
    if property_name != "active_after_start":
        assert "start" not in backend.events


@pytest.mark.parametrize("rate", [44_100.0, 0.0, -1.0, float("nan"), float("inf")])
def test_reported_rate_mismatch_stops_before_start(setup, rate):
    backend, _, _, _ = setup
    backend.reported_rate = rate
    result = _run(setup)
    assert result.status == "invalid"
    assert "start" not in backend.events and backend.events[-1] == "close"


@pytest.mark.parametrize("latency", [None, 0.1, (0.1,), (-0.1, 0.1), (float("nan"), 0.1)])
def test_invalid_latency_report_stops_before_start(setup, latency):
    backend, _, _, _ = setup
    backend.reported_latency = latency
    result = _run(setup)
    assert result.status == "invalid"
    assert "start" not in backend.events and backend.events[-1] == "close"
    json.dumps(result.to_dict(), allow_nan=False)


def test_callback_capacity_overflow_keeps_prefix_and_fails_explicitly(setup):
    backend, _, _, _ = setup
    result = _run(setup, config=AcquisitionConfig(max_callback_records=1))
    assert result.outcome == "failed" and result.status == "invalid"
    assert len(result.callbacks) == 1
    assert 0 < result.samples.size < 10
    assert not result.playback_completed
    assert backend.events[-1] == "close"


def test_nonfinite_input_is_retained_and_invalidated_without_repair(setup):
    backend, _, _, _ = setup
    backend.input_mutations[1] = lambda data: data.__setitem__((1, 0), np.float32(np.nan))
    result = _run(setup)
    assert result.status == "invalid"
    assert np.isnan(result.samples[4])
    assert result.samples.dtype == np.float32


def test_callback_unexpected_exception_is_recorded_not_silently_lost(setup):
    backend, _, _, _ = setup

    class BrokenFlags:
        @property
        def input_underflow(self):
            raise RuntimeError("broken callback status")

    backend.flags[1] = BrokenFlags()
    result = _run(setup)
    assert result.status == "invalid"
    assert any("broken callback status" in error.detail.message for error in result.errors)
    assert not backend.streams[0].unhandled_callback_errors
    assert backend.events[-1] == "close"
    np.testing.assert_array_equal(backend.streams[0].outputs[-1], 0)


def test_malformed_callback_buffer_is_invalid_and_outputs_silence(setup):
    backend, _, _, _ = setup
    backend.input_mutations[0] = lambda data: data.resize((2, 1), refcheck=False)
    result = _run(setup)
    assert result.status == "invalid" and result.errors
    assert not backend.streams[0].unhandled_callback_errors
    np.testing.assert_array_equal(backend.streams[0].outputs[0], 0)


@pytest.mark.parametrize(
    "field,value",
    [
        ("blocksize", -1),
        ("blocksize", True),
        ("blocksize", 1.5),
        ("latency", "auto"),
        ("latency", 0),
        ("latency", -0.1),
        ("latency", True),
        ("latency", float("inf")),
        ("timeout_s", 0),
        ("timeout_s", float("nan")),
        ("max_callback_records", 0),
        ("max_callback_records", 1.5),
        ("memory_budget_bytes", 0),
        ("memory_budget_bytes", True),
    ],
)
def test_acquisition_config_rejects_ambiguous_or_invalid_values(field, value):
    with pytest.raises((TypeError, ValueError)):
        AcquisitionConfig(**{field: value})


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), 1.01, -1.01])
def test_invalid_planned_samples_are_rejected_before_open(setup, bad_value):
    backend, inventory, selection, excitation = setup
    samples = excitation.samples.copy()
    samples[4] = bad_value
    invalid = StoredExcitation(samples, excitation.measurement_config)
    with pytest.raises((TypeError, ValueError)):
        acquire(invalid, inventory, selection)
    assert not backend.stream_calls


def test_excitation_length_must_match_declared_measurement(setup):
    backend, inventory, selection, excitation = setup
    invalid = StoredExcitation(excitation.samples[:-1], excitation.measurement_config)
    with pytest.raises((TypeError, ValueError)):
        acquire(invalid, inventory, selection)
    assert not backend.stream_calls


def test_stale_inventory_cannot_open_stream(setup):
    backend, inventory, selection, excitation = setup
    backend.devices[0]["default_samplerate"] = 44_100.0
    with pytest.raises(audio.AudioConfigurationError, match="catalog changed"):
        acquire(excitation, inventory, selection)
    assert not backend.stream_calls


def test_missing_clock_declaration_cannot_open_stream(setup):
    backend, inventory, selection, excitation = setup
    with pytest.raises((TypeError, ValueError), match="clock"):
        acquire(excitation, inventory, replace(selection, clock_evidence=None))
    assert not backend.stream_calls


def test_sample_rate_disagreement_cannot_open_stream(setup):
    backend, inventory, selection, excitation = setup
    with pytest.raises((TypeError, ValueError), match="rate"):
        acquire(excitation, inventory, replace(selection, sample_rate_hz=44_100))
    assert not backend.stream_calls


def test_memory_budget_rejection_happens_before_open(setup):
    backend, _, _, _ = setup
    with pytest.raises(MemoryError):
        _run(setup, config=AcquisitionConfig(memory_budget_bytes=1))
    assert not backend.stream_calls


def test_fixed_block_trace_capacity_is_rejected_before_backend(setup, monkeypatch):
    def forbidden_loader(**kwargs):
        pytest.fail("invalid fixed-block capacity must be rejected before loading audio")

    monkeypatch.setattr(audio, "_load_sounddevice", forbidden_loader)
    with pytest.raises(ValueError, match="max_callback_records"):
        _run(setup, config=AcquisitionConfig(blocksize=1, max_callback_records=9))


@pytest.mark.parametrize("case", ["trace_capacity", "declared_metadata"])
def test_manifest_budget_is_rejected_before_backend(setup, monkeypatch, case):
    _, inventory, selection, excitation = setup

    def forbidden_loader(**kwargs):
        pytest.fail("known oversized diagnostics must be rejected before loading audio")

    monkeypatch.setattr(audio, "_load_sounddevice", forbidden_loader)
    if case == "trace_capacity":
        config = AcquisitionConfig(max_callback_records=13_000)
    else:
        # 非ASCIIの申告はJSONエスケープ後の大きさで見積る。
        selection = replace(selection, clock_evidence="界" * (512 * 1024))
        config = AcquisitionConfig()
    with pytest.raises(MemoryError, match="manifest"):
        acquire(excitation, inventory, selection, config=config)


@pytest.mark.parametrize("which", ["input", "output"])
def test_unsupported_individual_format_does_not_open_stream(setup, which):
    backend, _, _, _ = setup
    setattr(backend, f"{which}_failure", True)
    result = _run(setup)
    assert result.status == "invalid" and result.samples is None
    assert not backend.stream_calls


def test_importing_acquisition_does_not_load_audio_backend():
    source = (
        "import sys; import pyrir.acquisition; "
        "assert 'sounddevice' not in sys.modules; assert '_sounddevice' not in sys.modules"
    )
    completed = subprocess.run([sys.executable, "-I", "-c", source], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
