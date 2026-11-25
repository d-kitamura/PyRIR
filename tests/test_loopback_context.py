"""取得の識別・申告を校正へ渡し、条件差を見落とさないことを検査する。"""

import hashlib
import json
import subprocess
import sys
from dataclasses import FrozenInstanceError, asdict, replace

import numpy as np
import pytest

from pyrir._acquisition_models import AcquisitionConfig, AcquisitionResult, CallbackRecord
from pyrir._audio_models import (
    AudioDeviceInfo,
    AudioInventory,
    AudioSelection,
    AudioTransport,
    HostApiInfo,
)
from pyrir._loopback_context import (
    LoopbackSetup,
    build_loopback_context,
    configuration_for_request,
    validate_recording_context,
)
from pyrir.audio_devices import _transport
from pyrir.calibration import REQUIRED_CONFIGURATION_KEYS, REQUIRED_PATH_KEYS
from pyrir.config import MeasurementConfig
from pyrir.storage import StoredExcitation, load_bundle, save_bundle


@pytest.fixture
def setup():
    return LoopbackSetup(
        driver="Declared USB Driver",
        driver_version="1.2.3",
        driver_buffer="512 samples / Standard",
        input_mode="LINE input 1",
        input_gain="−8 dB",
        output_gain="0 dB",
        dsp="all processing bypassed; input monitor sends off",
        connection_id="bench-connection-01",
    )


@pytest.fixture
def result():
    hosts = tuple(
        HostApiInfo(
            index=index,
            name=name,
            device_indices=(2 * index, 2 * index + 1),
            default_input_device=2 * index,
            default_output_device=2 * index,
        )
        for index, name in enumerate(("ASIO", "Windows WASAPI"))
    )
    devices = tuple(
        AudioDeviceInfo(
            index=index,
            name=f"Test interface {index}",
            host_api=index // 2,
            host_api_name=hosts[index // 2].name,
            max_input_channels=4,
            max_output_channels=4,
            default_sample_rate_hz=48000,
            default_low_input_latency_s=0.005,
            default_high_input_latency_s=0.02,
            default_low_output_latency_s=0.005,
            default_high_output_latency_s=0.02,
        )
        for index in range(4)
    )
    inventory = AudioInventory(
        collected_at="2026-11-17T00:00:00Z",
        sounddevice_version="0.5.6",
        portaudio_version=1246976,
        portaudio_version_text="PortAudio V19.7.0",
        platform="Windows 11 synthetic",
        asio_requested=True,
        asio_available=True,
        hostapis=hosts,
        devices=devices,
    )
    config = MeasurementConfig(
        sweep_duration_s=64 / 48000,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=0,
        fade_out_s=0,
    )
    excitation = StoredExcitation(np.linspace(-0.1, 0.1, 64, dtype=np.float32), config)
    callbacks = tuple(
        CallbackRecord(
            sequence=index,
            sample_offset=32 * index,
            frames=32,
            captured_offset=32 * index,
            captured_frames=32,
            submitted_offset=32 * index,
            submitted_frames=32,
            input_buffer_adc_time=1 + 32 * index / 48000,
            output_buffer_dac_time=1.02 + 32 * index / 48000,
            current_time=1.01 + 32 * index / 48000,
        )
        for index in range(2)
    )
    return AcquisitionResult(
        excitation=excitation,
        inventory=inventory,
        selection=AudioSelection(
            host_api=0,
            input_device=0,
            output_device=0,
            input_channel=1,
            output_channel=1,
            clock_evidence="One interface declared by the operator",
        ),
        config=AcquisitionConfig(),
        transport=AudioTransport(
            input_stream_channels=1,
            output_stream_channels=1,
            input_buffer_channel=0,
            output_buffer_channel=0,
            input_asio_selector=0,
            output_asio_selector=0,
        ),
        outcome="completed",
        samples=np.full(64, 0.02, dtype=np.float32),
        submitted_samples=64,
        callback_frames=64,
        callbacks=callbacks,
        errors=(),
        reasons=(),
        stream_id="stream-01",
        start_requested_at="2026-11-17T00:01:00Z",
        finished_at="2026-11-17T00:01:01Z",
        start_attempted=True,
        stream_started=True,
        playback_completed=True,
        finished_callback_received=True,
        effective_timeout_s=10.1,
        reported_sample_rate_hz=48000,
        reported_input_latency_s=0.01,
        reported_output_latency_s=0.02,
    )


def test_setup_is_explicit_immutable_and_round_trips(setup):
    data = setup.to_dict()
    assert LoopbackSetup.from_dict(data) == setup
    data["driver"] = "changed outside"
    assert setup.driver == "Declared USB Driver"
    with pytest.raises(FrozenInstanceError):
        setup.driver = "changed"


@pytest.mark.parametrize("field", LoopbackSetup.__dataclass_fields__)
@pytest.mark.parametrize("invalid", [1, True, [], {}, "", " \t\n"])
def test_setup_rejects_nontext_or_empty_declarations(setup, field, invalid):
    with pytest.raises((TypeError, ValueError)):
        replace(setup, **{field: invalid})


@pytest.mark.parametrize(
    "field", ["driver", "driver_version", "driver_buffer", "input_mode", "dsp", "connection_id"]
)
def test_required_setup_field_rejects_missing_and_null(setup, field):
    values = setup.to_dict()
    del values[field]
    with pytest.raises(ValueError, match=field):
        LoopbackSetup.from_dict(values)
    with pytest.raises(TypeError, match=field):
        LoopbackSetup.from_dict({**values, field: None})


@pytest.mark.parametrize(
    "unreported", [("input_gain",), ("output_gain",), ("input_gain", "output_gain")]
)
def test_optional_gain_does_not_become_a_path_declaration(result, setup, unreported):
    supplied = setup.to_dict()
    for field in unreported:
        del supplied[field]
    typed = LoopbackSetup(**supplied)
    for payload in (supplied, {**supplied, **dict.fromkeys(unreported)}):
        assert LoopbackSetup.from_dict(payload) == typed
        with pytest.raises(ValueError, match="legacy"):
            LoopbackSetup.from_dict(payload, require_gains=True)
    assert typed.to_dict() == supplied
    context = build_loopback_context(result, typed, block_id="block-01")
    path = dict(context.path)
    assert path == {
        key: value
        for key, value in supplied.items()
        if key in {"input_mode", "dsp", "input_gain", "output_gain"}
    }
    raw = result.to_recording()
    raw = replace(raw, acquisition={**raw.acquisition, "context": context})
    validate_recording_context(raw, typed, block_id="block-01")


@pytest.mark.parametrize("change", ["missing", "extra", "list"])
def test_setup_mapping_has_exact_keys(setup, change):
    values = setup.to_dict()
    if change == "missing":
        del values["driver"]
    elif change == "extra":
        values["unrecognized"] = "not ignored"
    else:
        values = list(values.items())
    with pytest.raises((TypeError, ValueError)):
        LoopbackSetup.from_dict(values)


def test_context_preserves_declared_and_observed_sources(result, setup):
    context = build_loopback_context(result, setup, block_id="block-01")
    configuration, path = dict(context.configuration), dict(context.path)
    assert set(REQUIRED_CONFIGURATION_KEYS) <= configuration.keys()
    assert set(REQUIRED_PATH_KEYS) | {"input_gain", "output_gain"} == path.keys()
    assert context.stream_id == result.stream_id
    assert context.block_id == "block-01"
    assert context.restart_verified is False
    assert configuration["driver"] == setup.driver
    assert configuration["driver_version"] == setup.driver_version
    assert result.inventory.devices[0].driver_version is None
    buffer = json.loads(configuration["buffer"])
    assert buffer["driver_setting_declared"] == "512 samples / Standard"
    assert buffer["requested_blocksize"] == 0
    assert buffer["requested_latency"] == "high"
    assert path["input_gain"] == "−8 dB"
    assert json.loads(configuration["clock"])["physical_clock_verified"] is False


def test_request_snapshot_excludes_only_actual_reported_timing(result, setup):
    snapshot = configuration_for_request(
        result.inventory, result.selection, result.config, setup, result.transport
    )
    context = build_loopback_context(result, setup, block_id="block-01")
    expected = dict(context.configuration)
    del expected["reported_timing"]
    assert snapshot == expected
    assert "reported_timing" not in snapshot
    snapshot["driver"] = "mutated returned dictionary"
    assert dict(context.configuration)["driver"] == setup.driver


def test_extraction_preserves_legacy_canonical_context_bytes(result, setup):
    # 抽出前のP4.4実装と、この明示したfixtureから採取した固定snapshot。
    # フィールドの意味は隣接テストで検査し、ここでは文字列化の変更も検出する。
    context = build_loopback_context(result, setup, block_id="block-01")
    encoded = json.dumps(
        asdict(context), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    assert hashlib.sha256(encoded).hexdigest() == (
        "beb07a6ed5ee754128c270426d619f108c792a158ae363b492314922a2a5692a"
    )


def test_request_snapshot_uses_explicit_transport_without_filling_reported_values(result, setup):
    transport = replace(result.transport, blocksize=64, requested_latency="low")
    snapshot = configuration_for_request(
        result.inventory, result.selection, result.config, setup, transport
    )
    conversion = json.loads(snapshot["conversion"])
    assert conversion["blocksize"] == 64
    assert conversion["requested_latency"] == "low"
    assert json.loads(snapshot["buffer"])["requested_blocksize"] == result.config.blocksize
    assert not any("reported" in name for name in snapshot)


@pytest.mark.parametrize("position", range(5))
def test_request_snapshot_rejects_nonmodel_arguments(result, setup, position):
    arguments = [result.inventory, result.selection, result.config, setup, result.transport]
    arguments[position] = object()
    with pytest.raises(TypeError):
        configuration_for_request(*arguments)


def test_only_stream_and_time_change_keeps_comparison_configuration(result, setup):
    old = build_loopback_context(result, setup, block_id="block-01")
    changed = replace(
        result,
        inventory=replace(result.inventory, collected_at="2026-11-17T01:00:00Z"),
        stream_id="stream-02",
        start_requested_at="2026-11-17T01:00:00Z",
        finished_at="2026-11-17T01:00:01Z",
    )
    new = build_loopback_context(changed, setup, block_id="block-01")
    assert new.configuration == old.configuration
    assert new.path == old.path
    assert new.stream_id != old.stream_id


def test_observed_callback_sizes_do_not_replace_declared_driver_buffer(result, setup):
    old = build_loopback_context(result, setup, block_id="block-01")
    callbacks = tuple(
        replace(
            result.callbacks[0],
            sequence=index,
            sample_offset=16 * index,
            frames=16,
            captured_offset=16 * index,
            captured_frames=16,
            submitted_offset=16 * index,
            submitted_frames=16,
        )
        for index in range(4)
    )
    changed = build_loopback_context(
        replace(result, callbacks=callbacks), setup, block_id="block-01"
    )
    assert changed.configuration == old.configuration
    assert json.loads(dict(changed.configuration)["buffer"])["driver_setting_declared"] == (
        "512 samples / Standard"
    )


def test_unselected_device_or_os_default_is_not_a_physical_identity_claim(result, setup):
    old = build_loopback_context(result, setup, block_id="block-01")
    devices = list(result.inventory.devices)
    devices[1] = replace(devices[1], name="different unused device")
    hosts = list(result.inventory.hostapis)
    hosts[0] = replace(hosts[0], default_output_device=1)
    inventory = replace(result.inventory, devices=tuple(devices), hostapis=tuple(hosts))
    changed = build_loopback_context(
        replace(result, inventory=inventory), setup, block_id="block-01"
    )
    assert inventory.catalog_fingerprint != result.inventory.catalog_fingerprint
    assert changed.configuration == old.configuration


@pytest.mark.parametrize("field", ["driver", "driver_version", "driver_buffer", "connection_id"])
def test_declared_configuration_changes_are_detectable(result, setup, field):
    old = build_loopback_context(result, setup, block_id="block-01")
    changed = build_loopback_context(
        result, replace(setup, **{field: "changed"}), block_id="block-01"
    )
    assert changed.configuration != old.configuration
    assert changed.path == old.path


@pytest.mark.parametrize("field", ["input_mode", "input_gain", "output_gain", "dsp"])
def test_path_change_remains_a_path_difference(result, setup, field):
    old = build_loopback_context(result, setup, block_id="block-01")
    changed = build_loopback_context(
        result, replace(setup, **{field: "changed"}), block_id="block-01"
    )
    assert changed.configuration == old.configuration
    assert changed.path != old.path


@pytest.mark.parametrize(
    "selection_change",
    [
        {"input_device": 1, "output_device": 1},
        {"input_channel": 2},
        {"output_channel": 2},
        {"host_api": 1, "input_device": 2, "output_device": 2, "wasapi_mode": "shared"},
        {"host_api": 1, "input_device": 2, "output_device": 2, "wasapi_mode": "exclusive"},
        {"clock_evidence": "changed declaration"},
    ],
)
def test_selected_device_mode_channel_or_clock_changes(result, setup, selection_change):
    old = build_loopback_context(result, setup, block_id="block-01")
    changed_result = replace(result, selection=replace(result.selection, **selection_change))
    changed = build_loopback_context(changed_result, setup, block_id="block-01")
    assert changed.configuration != old.configuration


def test_wasapi_mode_alone_distinguishes_calibration_requests(result, setup):
    # 同じステレオ端点の左チャンネルを使うと、共有と排他のtransportは同じになる。
    # 他の機器情報に差がなくても、モードを切り替えた校正を区別する必要がある。
    shared = replace(
        result.selection,
        host_api=1,
        input_device=2,
        output_device=3,
        wasapi_mode="shared",
        input_stream_channels=2,
        output_stream_channels=2,
    )
    requests = []
    for selection in (shared, replace(shared, wasapi_mode="exclusive")):
        transport = _transport(result.inventory, selection)
        requests.append(
            configuration_for_request(result.inventory, selection, result.config, setup, transport)
        )
    reference, current = requests
    assert {key for key in reference if reference[key] != current[key]} == {"host_mode"}


@pytest.mark.parametrize(
    "which,changes",
    [
        ("config", {"blocksize": 64}),
        ("config", {"latency": "low"}),
        ("transport", {"input_asio_selector": 1}),
        ("transport", {"output_asio_selector": 1}),
        ("transport", {"dither_off": False}),
        ("inventory", {"platform": "different OS"}),
        ("inventory", {"sounddevice_version": "different version"}),
        ("inventory", {"portaudio_version": 1246977}),
    ],
)
def test_runtime_configuration_changes(result, setup, which, changes):
    old = build_loopback_context(result, setup, block_id="block-01")
    updated = replace(result, **{which: replace(getattr(result, which), **changes)})
    changed = build_loopback_context(updated, setup, block_id="block-01")
    assert changed.configuration != old.configuration


def test_sample_rate_change_is_explicit(result, setup):
    old = build_loopback_context(result, setup, block_id="block-01")
    changed_result = replace(
        result,
        outcome="failed",
        selection=replace(result.selection, sample_rate_hz=44100),
        reported_sample_rate_hz=44100,
        reasons=("declared different rate",),
    )
    changed = build_loopback_context(changed_result, setup, block_id="block-01")
    assert dict(changed.configuration)["sample_rate_hz"] == "44100.0"
    assert changed.configuration != old.configuration


def test_reported_latency_change_does_not_silently_reuse_conditions(result, setup):
    old = build_loopback_context(result, setup, block_id="block-01")
    changed = build_loopback_context(
        replace(result, reported_input_latency_s=0.025), setup, block_id="block-01"
    )
    assert changed.configuration != old.configuration


def test_cancelled_partial_recording_preserves_state_and_context_roundtrip(result, setup, tmp_path):
    cancelled = replace(
        result,
        outcome="cancelled",
        samples=result.samples[:32],
        submitted_samples=32,
        callback_frames=32,
        callbacks=result.callbacks[:1],
        reasons=("keyboard_interrupt",),
        playback_completed=False,
    )
    raw = cancelled.to_recording()
    context = build_loopback_context(cancelled, setup, block_id="block-01")
    assert (
        context.configuration
        == build_loopback_context(result, setup, block_id="block-01").configuration
    )
    assert raw.acquisition["context"] is None
    with_context = replace(raw, acquisition={**raw.acquisition, "context": context})
    save_bundle(tmp_path / "cancelled", (with_context,), wav=False)
    restored = load_bundle(tmp_path / "cancelled").roots[0]
    assert restored.acquisition["status"] == "invalid"
    assert restored.acquisition["completion"] == "partial"
    assert restored.acquisition["reasons"] == ["keyboard_interrupt"]
    assert restored.acquisition["context"] == context
    assert restored.samples.tobytes() == cancelled.samples.tobytes()
    validate_recording_context(restored, setup, block_id="block-01")


def test_not_started_failure_can_be_identified_without_inventing_reported_values(result, setup):
    failed = replace(
        result,
        outcome="failed",
        samples=None,
        submitted_samples=0,
        callback_frames=0,
        callbacks=(),
        reasons=("open_failed",),
        start_requested_at=None,
        start_attempted=False,
        stream_started=False,
        playback_completed=False,
        finished_callback_received=False,
        reported_sample_rate_hz=None,
        reported_input_latency_s=None,
        reported_output_latency_s=None,
    )
    context = build_loopback_context(failed, setup, block_id="block-01")
    assert json.loads(dict(context.configuration)["reported_timing"]) == {
        "sample_rate_hz": None,
        "input_latency_s": None,
        "output_latency_s": None,
    }
    assert failed.status == "invalid"
    assert failed.samples is None
    raw = failed.to_recording()
    raw = replace(raw, acquisition={**raw.acquisition, "context": context})
    validate_recording_context(raw, setup, block_id="block-01")


def test_saved_context_validation_keeps_original_observation_and_arrays(result, setup, tmp_path):
    context = build_loopback_context(result, setup, block_id="block-01")
    raw = result.to_recording()
    raw = replace(raw, acquisition={**raw.acquisition, "context": context})
    save_bundle(tmp_path / "raw", [raw], wav=False)
    restored = load_bundle(tmp_path / "raw").roots[0]
    diagnostic = restored.acquisition["flags"]["pyrir_acquisition_v1"]
    before = restored.samples.tobytes()
    assert validate_recording_context(restored, setup, block_id="block-01") is None
    assert restored.acquisition["flags"]["pyrir_acquisition_v1"] == diagnostic
    assert restored.samples.tobytes() == before
    assert restored.acquisition["context"] == context


@pytest.mark.parametrize(
    "change",
    [
        "context_only",
        "reported",
        "stream",
        "selection",
        "transport",
        "config",
        "inventory",
        "setup",
        "block",
        "restart_verified",
    ],
)
def test_saved_context_cannot_override_actual_diagnostic_or_current_declaration(
    result, setup, change
):
    context = build_loopback_context(result, setup, block_id="block-01")
    raw = result.to_recording()
    diagnostic = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
    block = "block-01"
    if change == "context_only":
        configuration = dict(context.configuration)
        configuration["driver_version"] = "different"
        context = replace(context, configuration=tuple(configuration.items()))
    elif change == "reported":
        diagnostic["reported_input_latency_s"] = 0.025
    elif change == "stream":
        diagnostic["stream_id"] = "another-actual-stream"
    elif change == "selection":
        diagnostic["selection"]["input_channel"] = 2
    elif change == "transport":
        diagnostic["transport"]["input_asio_selector"] = 1
    elif change == "config":
        diagnostic["config"]["blocksize"] = 64
    elif change == "inventory":
        diagnostic["inventory"] = replace(result.inventory, platform="different OS").to_dict()
    elif change == "setup":
        setup = replace(setup, input_gain="changed current gain")
    elif change == "block":
        block = "different-current-block"
    else:
        context = replace(context, restart_verified=True)
    flags = {**raw.acquisition["flags"], "pyrir_acquisition_v1": json.dumps(diagnostic)}
    raw = replace(raw, acquisition={**raw.acquisition, "context": context, "flags": flags})
    with pytest.raises(ValueError, match="context"):
        validate_recording_context(raw, setup, block_id=block)


@pytest.mark.parametrize(
    "damage",
    [
        "absent",
        "duplicate",
        "nan",
        "missing_config",
        "extra_transport",
        "version",
        "nonobject",
        "bad_timing",
        "oversized_timing",
    ],
)
def test_saved_context_requires_strict_complete_diagnostic_fields(result, setup, damage):
    context = build_loopback_context(result, setup, block_id="block-01")
    raw = result.to_recording()
    diagnostic = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
    if damage == "missing_config":
        del diagnostic["config"]["latency"]
    elif damage == "extra_transport":
        diagnostic["transport"]["guessed"] = True
    elif damage == "version":
        diagnostic["schema_version"] = "99.0.0"
    elif damage == "bad_timing":
        diagnostic["reported_input_latency_s"] = "unknown"
    elif damage == "oversized_timing":
        diagnostic["reported_input_latency_s"] = 10**400
    payload = json.dumps(diagnostic)
    if damage == "duplicate":
        payload = '{"stream_id":"shadowed",' + payload[1:]
    elif damage == "nan":
        payload = payload.replace(
            '"reported_input_latency_s": 0.01', '"reported_input_latency_s": NaN'
        )
    elif damage == "nonobject":
        payload = "[]"
    flags = {**raw.acquisition["flags"], "pyrir_acquisition_v1": payload}
    if damage == "absent":
        del flags["pyrir_acquisition_v1"]
    raw = replace(raw, acquisition={**raw.acquisition, "context": context, "flags": flags})
    with pytest.raises(ValueError):
        validate_recording_context(raw, setup, block_id="block-01")


@pytest.mark.parametrize("changes", [{"host_api": 8}, {"input_device": 8}, {"output_device": 2}])
def test_unmatched_selection_is_not_labeled_as_another_device(result, setup, changes):
    changed = replace(result, selection=replace(result.selection, **changes))
    with pytest.raises(ValueError, match="selected"):
        build_loopback_context(changed, setup, block_id="block-01")


@pytest.mark.parametrize("block_id", [None, 1, "", " \n"])
def test_missing_block_identity_is_rejected(result, setup, block_id):
    with pytest.raises((TypeError, ValueError)):
        build_loopback_context(result, setup, block_id=block_id)


def test_nonmodel_arguments_are_rejected(result, setup):
    with pytest.raises(TypeError, match="result"):
        build_loopback_context(object(), setup, block_id="block-01")
    with pytest.raises(TypeError, match="setup"):
        build_loopback_context(result, setup.to_dict(), block_id="block-01")


def test_import_does_not_initialize_audio_backend():
    code = "import sys; import pyrir._loopback_context; assert 'sounddevice' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)
