"""P7.2a。物理ドライバを使わず、既知の列と擬似録再の実出力で検証する。"""

import json
import math
from dataclasses import replace

import numpy as np
import pytest

from pyrir.acquisition import AcquisitionConfig, AcquisitionControl
from pyrir.audio_devices import AudioBackendError, AudioConfigurationError
from pyrir.monitor import monitor_levels
from pyrir.storage import StoredExcitation
from tests.test_acquisition import _Flags
from tests.test_acquisition import setup as setup


def _supply(backend, samples, blocks):
    """擬似ドライバがcallback終了直後にバッファを上書きする条件で入力を渡す。"""
    assert sum(blocks) == samples.size
    backend.blocks = blocks
    backend.keep_active = True
    offset = 0
    for index, frames in enumerate(blocks):
        part = samples[offset : offset + frames]
        backend.input_mutations[index] = lambda data, x=part: np.copyto(data[:, 0], x)
        offset += frames


@pytest.mark.parametrize("repeat", [False, True])
def test_asio_ch1_checks_catalog_but_opens_only_the_monitor_stream(setup, repeat):
    backend, inventory, selection, excitation = setup
    # 学校の構成に合わせたch 1のselectorは0。未指定（None）と区別する。
    selection = replace(selection, input_channel=1, output_channel=1)
    _supply(backend, np.zeros(4800, dtype=np.float32), [4800])
    control = AcquisitionControl()
    monitor_levels(
        inventory,
        selection,
        excitation=excitation if repeat else None,
        control=control,
        progress=lambda _: control.cancel(),
    )
    assert backend.events == ["open", "start", "abort", "close"]
    (args,) = backend.stream_calls
    assert args["device"] == (0, 0) and args["channels"] == (1, 1)
    assert [s.channel_selectors for s in args["extra_settings"]] == [(0,), (0,)]
    assert not backend.input_calls and not backend.output_calls
    submitted = backend.streams[0].outputs[0][:, 0]
    expected = np.tile(excitation.samples, 480) if repeat else np.zeros(4800)
    np.testing.assert_array_equal(submitted, expected)

    # 直前に開けても、同じ番号の機器が変わっていれば次の開始を拒否する。
    backend.devices[0]["name"] = "changed"
    with pytest.raises(AudioConfigurationError, match="catalog changed"):
        monitor_levels(inventory, selection, progress=pytest.fail)
    assert len(backend.stream_calls) == 1


def test_silent_output_and_levels_across_variable_blocks_with_tail(setup):
    backend, inventory, selection, _ = setup
    samples = np.zeros(4 * 4800 + 3, dtype=np.float32)
    samples[:4800] = -0.5
    samples[4800:9600] = np.tile([0, 0.5, 0, -0.5], 1200)
    samples[14399] = -1
    samples[-3:] = [1.25, 0, 0]
    _supply(backend, samples, [133, 9471, 3, 9596])
    control = AcquisitionControl()
    events = []

    def receive(event):
        events.append(event)
        if len(events) == 4:
            control.cancel()

    result = monitor_levels(
        inventory,
        selection,
        control=control,
        progress=receive,
        config=AcquisitionConfig(latency=0.08),
    )
    assert [event["frames"] for event in events] == [4800, 9600, 14400, 19200]
    assert result["frames"] == 19203
    assert all(event["phase"] == "monitor" for event in events)
    dc, sine, impulse, silent = [event["input"] for event in events]
    assert dc["peak_dbfs"] == dc["rms_dbfs"] == pytest.approx(-6.0205999133)
    assert sine["peak_dbfs"] == dc["peak_dbfs"]
    assert sine["rms_dbfs"] == pytest.approx(-9.0308998699)
    assert impulse["peak_dbfs"] == 0 and impulse["clip_count"] == 1
    assert impulse["rms_dbfs"] == pytest.approx(-10 * math.log10(4800))
    assert silent == {
        "state": "zero",
        "peak_dbfs": None,
        "rms_dbfs": None,
        "max_peak_dbfs": 0,
        "clip_count": 1,
    }
    assert result["input"]["max_peak_dbfs"] == pytest.approx(20 * math.log10(1.25))
    assert result["input"]["rms_dbfs"] == pytest.approx(20 * math.log10(1.25 / math.sqrt(3)))
    assert result["input"]["clip_count"] == 2
    assert all(event["output"]["state"] == "zero" for event in [*events, result])
    assert result["output"]["max_peak_dbfs"] is None
    json.dumps([*events, result], allow_nan=False)
    assert backend.events == ["open", "start", "abort", "close"]
    assert not np.any(np.concatenate(backend.streams[0].outputs))
    args = backend.stream_calls[0]
    assert args["channels"] == (1, 1) and args["latency"] == 0.08
    assert args["extra_settings"][0].channel_selectors == (1,)
    assert args["extra_settings"][1].channel_selectors == (2,)


def test_clip_threshold_uses_float32_and_counts_samples_in_both_directions(setup):
    backend, inventory, selection, _ = setup
    boundary = np.float32(10 ** (-0.1 / 20))
    below = np.nextafter(boundary, np.float32(0))
    samples = np.zeros(9600, dtype=np.float32)
    samples[4797:4803] = [below, boundary, -boundary, 1, -1, -below]
    _supply(backend, samples, [4799, 4801])
    control = AcquisitionControl()
    counts = []

    def receive(event):
        counts.append(event["input"]["clip_count"])
        # 通知先が辞書を書き換えても内部の累計に影響を与えない。
        event["input"]["clip_count"] = -1
        if len(counts) == 2:
            control.request_stop()

    report = monitor_levels(inventory, selection, control=control, progress=receive)
    assert counts == [2, 4] and report["input"]["clip_count"] == 4
    assert backend.events[-2:] == ["stop", "close"]


def test_repeat_owns_waveform_and_uses_selected_wasapi_channels_only(setup):
    backend, inventory, selection, original = setup
    selection = replace(
        selection,
        host_api=1,
        input_device=1,
        output_device=2,
        input_stream_channels=4,
        output_stream_channels=4,
        wasapi_mode="exclusive",
    )
    # 7標本の実励振で窓と周期をずらす。前無音1・後無音2も周期に含める。
    values = np.array([0, 1, -0.25, -1, 0.125, 0, 0], dtype=np.float32)
    config = replace(
        original.measurement_config,
        sweep_duration_s=4 / 48000,
        pre_silence_s=1 / 48000,
        post_silence_s=2 / 48000,
    )
    excitation = StoredExcitation(values, config)
    backend.blocks = [3, 5029, 4568]
    backend.keep_active = True

    def change_original(index, stream):
        if index == 1:
            excitation.samples.flags.writeable = True
            excitation.samples.fill(0)

    def input_channels(data):
        data.fill(np.nan)
        data[:, 1] = 0.25

    backend.before_callback = change_original
    backend.input_mutations = dict.fromkeys(range(3), input_channels)
    control = AcquisitionControl()
    events = []

    def receive(event):
        events.append(event)
        if len(events) == 2:
            control.cancel()

    report = monitor_levels(
        inventory, selection, excitation=excitation, control=control, progress=receive
    )
    assert len(backend.input_calls) == len(backend.output_calls) == 1
    sent = np.concatenate(backend.streams[0].outputs)
    assert not sent[:, [0, 1, 3]].any()
    expected = np.resize(values, 9600)
    np.testing.assert_array_equal(sent[:, 2], expected)
    assert report["input"]["rms_dbfs"] == pytest.approx(-12.0411998266)
    assert report["input"]["clip_count"] == 0
    for index, event in enumerate(events):
        window = expected[index * 4800 : (index + 1) * 4800]
        assert event["output"]["peak_dbfs"] == 0
        assert event["output"]["rms_dbfs"] == pytest.approx(10 * math.log10(window @ window / 4800))
        assert event["output"]["clip_count"] == np.count_nonzero(
            np.abs(expected[: event["frames"]]) == 1
        )


def test_buffer_wraps_preserve_window_boundaries_and_output_position(setup):
    backend, inventory, selection, excitation = setup
    backend.blocks = [5100]
    backend.keep_active = True
    backend.input_mutations[0] = lambda data: data.fill(0)
    control = AcquisitionControl()
    # 1窓を読むたびに次の進捗分を供給。300標本分が窓の境をまたぐ。
    received = []
    sent = []

    def receive(event):
        received.append(event)
        if len(received) == 32:
            control.cancel()
            return
        callback = backend.stream_calls[0]["callback"]
        block = np.full((4800, 1), len(received) / 32, dtype=np.float32)
        output = np.full_like(block, np.nan)
        callback(block, output, 4800, None, _Flags())
        sent.append(output.copy())
        block.fill(np.nan)
        output.fill(np.nan)

    result = monitor_levels(
        inventory,
        selection,
        excitation=excitation,
        config=AcquisitionConfig(max_callback_records=1),
        control=control,
        progress=receive,
    )
    assert result["frames"] == 32 * 4800 + 300
    assert result["input"]["rms_dbfs"] == pytest.approx(20 * math.log10(31 / 32))
    assert received[0]["input"]["state"] == "zero"
    for i, event in enumerate(received[1:], 1):
        power = (300 * ((i - 1) / 32) ** 2 + 4500 * (i / 32) ** 2) / 4800
        assert event["input"]["rms_dbfs"] == pytest.approx(10 * math.log10(power))
    outputs = np.concatenate([*backend.streams[0].outputs, *sent])
    np.testing.assert_array_equal(outputs[:, 0], np.resize(excitation.samples, result["frames"]))


def test_half_sample_rounds_up_and_fixed_block_can_exceed_ten_windows(setup):
    backend, inventory, selection, _ = setup
    selection = replace(selection, sample_rate_hz=44005)
    backend.reported_rate = 44005.0
    backend.blocks = [11 * 4401]
    backend.keep_active = True
    control = AcquisitionControl()
    reports = []

    def receive(event):
        reports.append(event)
        control.cancel()

    report = monitor_levels(
        inventory,
        selection,
        config=AcquisitionConfig(blocksize=11 * 4401),
        control=control,
        progress=receive,
    )
    assert reports[0]["frames"] == 4401
    assert report["frames"] == 11 * 4401


@pytest.mark.parametrize(
    "cancel_at,operations",
    [
        ("devices", []),
        ("open", []),
        ("start", ["open", "close"]),
        ("samples", ["open", "start", "abort", "close"]),
    ],
)
def test_cancel_during_startup_skips_next_operation_and_releases_stream(
    setup, cancel_at, operations
):
    backend, inventory, selection, excitation = setup
    # 入出力の開始に成功しても、最初のブロックが届く前ならレベルは未取得。
    backend.blocks = []
    backend.keep_active = True
    control = AcquisitionControl()
    stages = []

    def on_startup(stage):
        stages.append(stage)
        if stage == cancel_at:
            control.cancel()

    report = monitor_levels(
        inventory,
        selection,
        excitation=excitation,
        control=control,
        progress=pytest.fail,
        on_startup=on_startup,
    )
    order = ["devices", "open", "start", "samples"]
    assert stages == order[: order.index(cancel_at) + 1]
    assert not backend.input_calls and not backend.output_calls
    assert backend.events == operations
    assert all(stream.closed and not stream.outputs for stream in backend.streams)
    assert (
        report["frames"] == 0 and report["input"]["state"] == report["output"]["state"] == "missing"
    )


def test_cancel_before_or_during_first_callback_yields_missing_without_sound(setup):
    backend, inventory, selection, excitation = setup
    control = AcquisitionControl()
    control.cancel()
    report = monitor_levels(
        inventory, selection, excitation=excitation, control=control, progress=pytest.fail
    )
    assert report["frames"] == 0 and not backend.events
    assert report["input"]["state"] == report["output"]["state"] == "missing"
    control = AcquisitionControl()
    backend.before_callback = lambda *args: control.cancel()
    assert (
        monitor_levels(
            inventory, selection, excitation=excitation, control=control, progress=pytest.fail
        )
        == report
    )
    assert not np.any(np.concatenate(backend.streams[0].outputs))
    assert backend.events[-2:] == ["abort", "close"]


@pytest.mark.parametrize(
    "cause,reason",
    [
        ("overflow", "欠損"),
        ("priming", "欠損"),
        ("nonfinite", "非有限値"),
        ("backlog", "追いつき"),
    ],
)
def test_bad_callback_silences_output_and_aborts_without_overwriting(setup, cause, reason):
    backend, inventory, selection, excitation = setup
    if cause == "overflow":
        backend.flags[1] = _Flags("input_overflow")
    elif cause == "priming":
        backend.flags[1] = _Flags("priming_output")
    elif cause == "nonfinite":
        backend.input_mutations[1] = lambda data: data.fill(np.inf)
    else:
        backend.blocks = [48000, 1]
    with pytest.raises(AudioBackendError, match=reason):
        monitor_levels(inventory, selection, excitation=excitation, progress=pytest.fail)
    assert not backend.streams[0].outputs[-1].any()
    assert not backend.streams[0].unhandled_callback_errors
    assert backend.events[-2:] == ["abort", "close"]


def test_reject_invalid_configuration_and_signal_before_open(setup):
    backend, inventory, selection, excitation = setup
    with pytest.raises(TypeError, match="on_startup"):
        monitor_levels(inventory, selection, progress=pytest.fail, on_startup=False)
    with pytest.raises(AudioConfigurationError, match="共通クロック"):
        monitor_levels(inventory, replace(selection, clock_evidence=None), progress=pytest.fail)
    with pytest.raises(AudioConfigurationError, match="same device"):
        monitor_levels(inventory, replace(selection, output_device=2), progress=pytest.fail)
    with pytest.raises(AudioConfigurationError, match="maximum"):
        monitor_levels(inventory, replace(selection, input_channel=5), progress=pytest.fail)
    with pytest.raises(MemoryError):
        monitor_levels(
            inventory,
            selection,
            config=AcquisitionConfig(memory_budget_bytes=9 * 48000 + 32 * 4800 - 1),
            progress=pytest.fail,
        )
    with pytest.raises(AudioConfigurationError, match="sample rate"):
        monitor_levels(
            inventory,
            replace(selection, sample_rate_hz=44100),
            excitation=excitation,
            progress=pytest.fail,
        )
    invalid = replace(excitation, samples=np.full(10, 1.1, dtype=np.float32))
    with pytest.raises(ValueError, match="out-of-range"):
        monitor_levels(inventory, selection, excitation=invalid, progress=pytest.fail)
    assert not backend.input_calls and not backend.output_calls and not backend.stream_calls


@pytest.mark.parametrize("direction,reason", [("input", "入力形式"), ("output", "出力形式")])
def test_wasapi_still_rejects_individual_format_failures(setup, direction, reason):
    backend, inventory, selection, _ = setup
    selection = replace(
        selection, host_api=1, input_device=1, output_device=2, wasapi_mode="shared"
    )
    setattr(backend, direction + "_failure", True)
    # ASIO対応版で列挙しても、実際に選んだAPIがWASAPIなら個別に形式を確認する。
    with pytest.raises(AudioBackendError, match=reason):
        monitor_levels(inventory, selection, enable_asio=True, progress=pytest.fail)
    assert len(backend.input_calls) == len(backend.output_calls) == 1
    assert not backend.stream_calls


def test_asio_open_error_keeps_driver_message_and_does_not_retry(setup):
    backend, inventory, selection, excitation = setup
    backend.open_failure = True
    with pytest.raises(AudioBackendError, match="接続テスト") as caught:
        monitor_levels(inventory, selection, excitation=excitation, progress=pytest.fail)
    assert "open failed" in str(caught.value)
    assert backend.events == ["open"] and not backend.streams
    assert not backend.input_calls and not backend.output_calls


@pytest.mark.parametrize(
    "cause", ["rate", "start", "inactive", "stall", "samples", "progress", "stop", "abort", "close"]
)
def test_stream_or_observer_failures_propagate_and_close_stream(setup, cause):
    backend, inventory, selection, _ = setup
    backend.blocks = [4800] if cause not in ("stall", "inactive") else []
    backend.keep_active = cause != "inactive"
    control = AcquisitionControl()
    config = AcquisitionConfig()
    if cause == "rate":
        backend.reported_rate = 44100
    elif cause == "stall":
        config = AcquisitionConfig(timeout_s=0.005)
    elif cause in ("start", "stop", "abort", "close"):
        setattr(backend, cause + "_failure", True)

    def on_startup(stage):
        # 入出力開始後に準備通知だけが失敗しても、機器の中断・解放が必要。
        if stage == cause == "samples":
            raise RuntimeError(stage)

    def receive(event):
        if cause == "progress":
            raise RuntimeError("progress")
        if cause == "stop":
            control.request_stop()
        else:
            control.cancel()

    expected = {"rate": "samplerate", "inactive": "予期せず", "stall": "届かない"}.get(cause, cause)
    with pytest.raises((RuntimeError, TimeoutError, backend.PortAudioError), match=expected):
        monitor_levels(
            inventory,
            selection,
            control=control,
            config=config,
            progress=receive,
            on_startup=on_startup,
        )
    assert backend.events[-1] == "close"
    assert ("abort" in backend.events) == (cause != "rate")
    if cause == "rate":
        assert backend.events == ["open", "close"] and not backend.streams[0].outputs
