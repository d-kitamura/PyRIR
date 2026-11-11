"""P4.1: 列挙・形式照会・未開始openを、実機と独立したbackendで検査する。

表示名や形式照会だけから共有クロック・録再の成功を推測させない。
PortAudioへの実引数、別々の失敗、未開始とcloseを独立に記録して照合する。
"""

import copy
import json
import math
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from pyrir import audio_devices as audio


class _PortAudioError(Exception):
    pass


class _Stream:
    def __init__(self, backend, arguments):
        self.backend = backend
        self.arguments = arguments
        self.closed = False

    @property
    def active(self):
        self.backend.events.append("active")
        if self.backend.property_failure == "active":
            raise _PortAudioError("active query failed", -9999)
        return self.backend.active

    @property
    def samplerate(self):
        self.backend.events.append("samplerate")
        if self.backend.property_failure == "samplerate":
            raise _PortAudioError("sample rate query failed", -9999)
        return self.backend.reported_rate

    @property
    def latency(self):
        self.backend.events.append("latency")
        if self.backend.property_failure == "latency":
            raise _PortAudioError("latency query failed", -9999)
        return self.backend.reported_latency

    def close(self):
        self.backend.events.append("close")
        self.closed = True
        if self.backend.close_failure:
            raise _PortAudioError("close failed", -9999)

    def __enter__(self):
        pytest.fail("sounddevice context manager would start the stream")

    def __exit__(self, *args):
        pytest.fail("stream context manager must not be used")

    def start(self):
        pytest.fail("P4.1 must not start a stream")

    def stop(self):
        pytest.fail("P4.1 did not start a stream")

    def read(self, *args):
        pytest.fail("P4.1 must not record")

    def write(self, *args):
        pytest.fail("P4.1 must not play")


def _device(index, name, hostapi, inputs, outputs):
    return {
        "index": index,
        "name": name,
        "hostapi": hostapi,
        "max_input_channels": inputs,
        "max_output_channels": outputs,
        "default_samplerate": 48000.0,
        "default_low_input_latency": 0.01,
        "default_low_output_latency": 0.01,
        "default_high_input_latency": 0.1,
        "default_high_output_latency": 0.1,
    }


class _Backend:
    __version__ = "0.5.6"
    PortAudioError = _PortAudioError

    def __init__(self):
        self.devices = [
            _device(0, "Synthetic ASIO", 0, 8, 4),
            _device(1, "Synthetic ASIO", 0, 8, 4),
            _device(2, "Synthetic interface input", 1, 8, 0),
            _device(3, "Synthetic interface output", 1, 0, 4),
            _device(4, "Synthetic MME", 2, 2, 2),
            _device(5, "Synthetic DirectSound", 3, 2, 2),
        ]
        self.hostapis = [
            {
                "name": "ASIO",
                "devices": [0, 1],
                "default_input_device": 0,
                "default_output_device": 0,
            },
            {
                "name": "Windows WASAPI",
                "devices": [2, 3],
                "default_input_device": 2,
                "default_output_device": 3,
            },
            {"name": "MME", "devices": [4], "default_input_device": 4, "default_output_device": 4},
            {
                "name": "Windows DirectSound",
                "devices": [5],
                "default_input_device": 5,
                "default_output_device": 5,
            },
        ]
        self.input_calls = []
        self.output_calls = []
        self.stream_calls = []
        self.events = []
        self.input_failure = False
        self.output_failure = False
        self.open_failure = False
        self.close_failure = False
        self.property_failure = None
        self.active = False
        self.reported_rate = 48000.0
        self.reported_latency = (0.02, 0.03)
        self.streams = []

    def query_devices(self, device=None, kind=None):
        assert kind is None
        return copy.deepcopy(self.devices if device is None else self.devices[device])

    def query_hostapis(self, index=None):
        return copy.deepcopy(self.hostapis if index is None else self.hostapis[index])

    def get_portaudio_version(self):
        return 190700, "PortAudio V19.7.0 synthetic test build"

    def check_input_settings(self, **arguments):
        self.input_calls.append(arguments)
        if self.input_failure:
            raise _PortAudioError("unsupported input sample rate", -9997)

    def check_output_settings(self, **arguments):
        self.output_calls.append(arguments)
        if self.output_failure:
            raise _PortAudioError("unsupported output sample rate", -9997)

    def AsioSettings(self, *, channel_selectors):
        return SimpleNamespace(kind="asio", channel_selectors=tuple(channel_selectors))

    def WasapiSettings(self, *, exclusive=False, auto_convert=False, explicit_sample_format=False):
        return SimpleNamespace(
            kind="wasapi",
            exclusive=exclusive,
            auto_convert=auto_convert,
            explicit_sample_format=explicit_sample_format,
        )

    def Stream(self, **arguments):
        self.events.append("open")
        self.stream_calls.append(arguments)
        if self.open_failure:
            raise _PortAudioError("duplex combination unavailable", -9993)
        stream = _Stream(self, arguments)
        self.streams.append(stream)
        return stream

    def play(self, *args, **kwargs):
        pytest.fail("P4.1 must not play")

    def rec(self, *args, **kwargs):
        pytest.fail("P4.1 must not record")


@pytest.fixture
def backend(monkeypatch):
    instance = _Backend()
    monkeypatch.setattr(audio, "_load_sounddevice", lambda **kwargs: instance)
    return instance


@pytest.fixture
def inventory(backend):
    return audio.discover_audio_devices()


def _selection(**changes):
    fields = {
        "host_api": 0,
        "input_device": 0,
        "output_device": 0,
        "input_channel": 1,
        "output_channel": 1,
    }
    return audio.AudioSelection(**(fields | changes))


def _wasapi(**changes):
    return _selection(
        **(
            {
                "host_api": 1,
                "input_device": 2,
                "output_device": 3,
                "wasapi_mode": "exclusive",
            }
            | changes
        )
    )


def test_discovery_does_not_check_formats_or_open_streams(backend, inventory):
    report = inventory.to_dict()
    assert len(report["devices"]) == 6
    assert len(report["hostapis"]) == 4
    assert report["asio_available"] is True
    assert not backend.input_calls and not backend.output_calls and not backend.stream_calls
    json.dumps(report, allow_nan=False)


def test_inventory_roundtrip_and_same_catalog_have_stable_fingerprint(backend, inventory):
    restored = audio.AudioInventory.from_dict(json.loads(json.dumps(inventory.to_dict())))
    assert restored.to_dict() == inventory.to_dict()
    again = audio.discover_audio_devices()
    assert again.catalog_fingerprint == inventory.catalog_fingerprint


@pytest.mark.parametrize(
    "field,value",
    [
        ("host_api", True),
        ("host_api", -1),
        ("host_api", 0.5),
        ("input_device", -1),
        ("output_device", True),
        ("input_channel", 0),
        ("input_channel", 1.5),
        ("output_channel", False),
        ("sample_rate_hz", 0),
        ("sample_rate_hz", math.nan),
        ("sample_rate_hz", math.inf),
        ("sample_rate_hz", True),
        ("input_stream_channels", 0),
        ("output_stream_channels", 1.5),
        ("wasapi_mode", "automatic"),
        ("clock_evidence", ""),
        ("clock_evidence", "   "),
    ],
)
def test_invalid_selection_values_are_rejected_before_backend(field, value):
    with pytest.raises((TypeError, ValueError)):
        _selection(**{field: value})


def test_device_and_channel_selection_are_required():
    with pytest.raises(TypeError):
        audio.AudioSelection()
    with pytest.raises(TypeError):
        audio.AudioSelection(host_api=0, input_device=0, output_device=0)


@pytest.mark.parametrize(
    "changes",
    [
        {"host_api": 99},
        {"input_device": 99},
        {"output_device": 99},
        {"input_channel": 9},
        {"output_channel": 5},
        {"host_api": 1},
        {"output_device": 3},
        {"output_device": 1},
        {"wasapi_mode": "exclusive"},
        {"input_stream_channels": 2},
    ],
)
def test_invalid_routes_never_reach_format_or_stream_calls(backend, inventory, changes):
    with pytest.raises(audio.AudioConfigurationError):
        audio.check_audio_configuration(inventory, _selection(**changes))
    assert not backend.input_calls and not backend.output_calls and not backend.stream_calls


def test_asio_uses_one_stream_channel_and_zero_based_selectors(backend, inventory):
    result = audio.check_audio_configuration(
        inventory, _selection(input_channel=7, output_channel=3)
    )
    assert result.status == "passed"
    for call, device, selector in (
        (backend.input_calls[0], 0, 6),
        (backend.output_calls[0], 0, 2),
    ):
        assert call["device"] == device
        assert call["channels"] == 1
        assert call["dtype"] == "float32"
        assert call["samplerate"] == 48000
        assert call["extra_settings"].channel_selectors == (selector,)
    assert not backend.stream_calls


def test_duplicate_display_names_are_selected_only_by_current_id(backend, inventory):
    assert backend.devices[0]["name"] == backend.devices[1]["name"]
    result = audio.check_audio_configuration(inventory, _selection(input_device=1, output_device=1))
    assert result.status == "passed"
    assert backend.input_calls[0]["device"] == backend.output_calls[0]["device"] == 1


def test_wasapi_requires_explicit_shared_or_exclusive(backend, inventory):
    with pytest.raises(audio.AudioConfigurationError):
        audio.check_audio_configuration(inventory, _wasapi(wasapi_mode=None))
    assert not backend.input_calls and not backend.output_calls


@pytest.mark.parametrize("mode,exclusive", [("shared", False), ("exclusive", True)])
def test_wasapi_passes_explicit_mode_without_automatic_rate_conversion(
    backend,
    inventory,
    mode,
    exclusive,
):
    result = audio.check_audio_configuration(inventory, _wasapi(wasapi_mode=mode))
    assert result.status == "passed"
    for call in (backend.input_calls[0], backend.output_calls[0]):
        settings = call["extra_settings"]
        assert settings.exclusive is exclusive
        assert settings.auto_convert is False
        assert settings.explicit_sample_format is False


def test_non_asio_channel_selection_opens_the_real_prefix(backend, inventory):
    result = audio.check_audio_configuration(inventory, _wasapi(input_channel=5, output_channel=3))
    assert result.status == "passed"
    assert backend.input_calls[0]["channels"] == 5
    assert backend.output_calls[0]["channels"] == 3


def test_explicit_transport_width_does_not_change_selected_measurement_channels(backend, inventory):
    selection = _wasapi(input_channel=3, input_stream_channels=8, output_stream_channels=2)
    result = audio.check_audio_configuration(inventory, selection)
    assert result.status == "passed"
    assert backend.input_calls[0]["channels"] == 8
    assert backend.output_calls[0]["channels"] == 2
    assert selection.input_channel == 3 and selection.output_channel == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"input_channel": 3, "input_stream_channels": 2},
        {"input_stream_channels": 9},
        {"output_stream_channels": 5},
        {"input_device": 3},
        {"output_device": 2},
    ],
)
def test_invalid_transport_width_or_direction_is_rejected(backend, inventory, changes):
    with pytest.raises(audio.AudioConfigurationError):
        audio.check_audio_configuration(inventory, _wasapi(**changes))
    assert not backend.input_calls and not backend.output_calls


@pytest.mark.parametrize("host,device", [(2, 4), (3, 5)])
def test_legacy_host_compatibility_candidates_are_not_silently_discarded(
    backend,
    inventory,
    host,
    device,
):
    result = audio.check_audio_configuration(
        inventory, _selection(host_api=host, input_device=device, output_device=device)
    )
    assert result.status == "passed"
    assert backend.input_calls[0]["device"] == device


@pytest.mark.parametrize("side", ["input", "output"])
def test_individual_format_failure_is_reported_without_retry_or_open(backend, inventory, side):
    setattr(backend, f"{side}_failure", True)
    result = audio.check_audio_configuration(inventory, _selection())
    assert result.status == "failed"
    assert len(backend.input_calls) == len(backend.output_calls) == 1
    assert not backend.stream_calls
    serialized = json.dumps(result.to_dict(), allow_nan=False)
    assert f"unsupported {side} sample rate" in serialized
    assert "-9997" in serialized


def test_probe_requires_clock_declaration_before_open(backend, inventory):
    with pytest.raises(audio.AudioConfigurationError):
        audio.check_audio_configuration(inventory, _selection(), probe_duplex=True)
    assert not backend.stream_calls


def test_successful_probe_never_starts_and_always_closes(backend, inventory):
    result = audio.check_audio_configuration(
        inventory,
        _selection(clock_evidence="same physical synthetic interface"),
        probe_duplex=True,
    )
    assert result.status == "passed"
    assert len(backend.stream_calls) == 1
    assert backend.streams[0].closed
    assert backend.events[0] == "open" and backend.events[-1] == "close"
    assert backend.events.count("close") == 1
    arguments = backend.stream_calls[0]
    assert arguments["device"] == (0, 0)
    assert arguments["channels"] == (1, 1)
    assert arguments["samplerate"] == 48000
    assert arguments["blocksize"] == 0
    assert arguments["latency"] == "high"
    assert arguments["clip_off"] is True and arguments["dither_off"] is True
    report = result.to_dict()
    assert report["physical_clock_verified"] is False
    assert report["streaming_verified"] is False
    assert report["clock_status"] == "declared"
    json.dumps(report, allow_nan=False)


def test_unknown_clock_can_be_reported_by_individual_checks(backend, inventory):
    result = audio.check_audio_configuration(inventory, _selection())
    assert result.status == "passed"
    report = result.to_dict()
    assert report["clock_status"] == "unknown"
    assert report["physical_clock_verified"] is False
    assert report["streaming_verified"] is False
    assert not backend.stream_calls


def test_individual_success_does_not_hide_duplex_failure(backend, inventory):
    backend.open_failure = True
    result = audio.check_audio_configuration(
        inventory,
        _selection(clock_evidence="one interface"),
        probe_duplex=True,
    )
    assert result.status == "failed"
    assert len(backend.input_calls) == len(backend.output_calls) == 1
    assert len(backend.stream_calls) == 1
    assert "duplex combination unavailable" in json.dumps(result.to_dict())


@pytest.mark.parametrize("property_name", ["active", "samplerate", "latency"])
def test_probe_property_failure_still_closes_stream(backend, inventory, property_name):
    backend.property_failure = property_name
    result = audio.check_audio_configuration(
        inventory,
        _selection(clock_evidence="one interface"),
        probe_duplex=True,
    )
    assert result.status == "failed"
    assert backend.streams[0].closed
    assert backend.events.count("close") == 1


def test_probe_close_failure_cannot_be_reported_as_passed(backend, inventory):
    backend.close_failure = True
    result = audio.check_audio_configuration(
        inventory,
        _selection(clock_evidence="one interface"),
        probe_duplex=True,
    )
    assert result.status == "failed"
    assert "close failed" in json.dumps(result.to_dict())


def test_active_stream_is_a_failed_probe(backend, inventory):
    backend.active = True
    result = audio.check_audio_configuration(
        inventory,
        _selection(clock_evidence="one interface"),
        probe_duplex=True,
    )
    assert result.status == "failed"
    assert backend.streams[0].closed


def test_failed_individual_check_does_not_attempt_requested_duplex(backend, inventory):
    backend.input_failure = True
    result = audio.check_audio_configuration(
        inventory,
        _selection(clock_evidence="one interface"),
        probe_duplex=True,
    )
    assert result.status == "failed"
    assert not backend.stream_calls


def test_changed_catalog_rejects_old_ids_before_any_checks(backend, inventory):
    backend.devices[0]["name"] = "A different interface now owns this ID"
    with pytest.raises(audio.AudioConfigurationError):
        audio.check_audio_configuration(inventory, _selection())
    assert not backend.input_calls and not backend.output_calls and not backend.stream_calls


def test_default_rate_is_not_a_list_of_supported_rates(backend, inventory):
    result = audio.check_audio_configuration(inventory, _selection(sample_rate_hz=44100))
    assert result.status == "passed"
    assert backend.input_calls[0]["samplerate"] == 44100
    assert backend.output_calls[0]["samplerate"] == 44100
    assert backend.devices[0]["default_samplerate"] == 48000


def test_audio_module_import_does_not_initialize_optional_backend():
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import pyrir.audio_devices; assert 'sounddevice' not in sys.modules",
        ],
        capture_output=True,
        encoding="utf-8",
        env=environment,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_public_enumeration_leaves_unknown_driver_and_physical_information_unknown(inventory):
    for device in inventory.to_dict()["devices"]:
        for name in ("driver_name", "driver_version", "physical_channel_names", "physical_clock"):
            assert device[name] is None
    assert inventory.portaudio_version == 190700
    assert inventory.portaudio_version_text != inventory.devices[0].driver_version


@pytest.mark.parametrize(
    "mutation",
    [
        lambda data: data.update(schema_version="99.0.0"),
        lambda data: data.update(format="other-audio-inventory"),
        lambda data: data.update(catalog_fingerprint="0" * 64),
        lambda data: data.update(unrecognized=True),
        lambda data: data.update(asio_available=False),
        lambda data: data.update(asio_requested=1),
        lambda data: data.update(collected_at="not-a-timestamp"),
        lambda data: data["devices"][0].update(max_input_channels=True),
        lambda data: data["devices"][0].update(default_sample_rate_hz=math.nan),
        lambda data: data["devices"][0].update(driver_version="guessed from PortAudio"),
        lambda data: data["devices"][0].update(host_api=99),
        lambda data: data["hostapis"][0].update(default_input_device=3),
    ],
)
def test_inventory_rejects_invalid_or_tampered_saved_descriptors(inventory, mutation):
    data = inventory.to_dict()
    mutation(data)
    with pytest.raises((TypeError, ValueError)):
        audio.AudioInventory.from_dict(data)


def test_report_preserves_distinct_checks_and_transport_mapping(backend, inventory):
    result = audio.check_audio_configuration(
        inventory,
        _wasapi(input_channel=3, output_channel=2, input_stream_channels=8),
    )
    assert result.individual_input.status == "passed"
    assert result.individual_output.status == "passed"
    assert result.duplex_probe.status == "not_requested"
    assert result.transport.input_stream_channels == 8
    assert result.transport.output_stream_channels == 2
    assert result.transport.input_buffer_channel == 2
    assert result.transport.output_buffer_channel == 1
    assert result.transport.input_asio_selector is None
    assert result.transport.output_asio_selector is None


def test_asio_probe_uses_selected_physical_channel_with_one_application_channel(backend, inventory):
    result = audio.check_audio_configuration(
        inventory,
        _selection(input_channel=8, output_channel=4, clock_evidence="same interface"),
        probe_duplex=True,
    )
    assert result.status == "passed"
    assert result.transport.input_stream_channels == result.transport.output_stream_channels == 1
    assert result.transport.input_buffer_channel == result.transport.output_buffer_channel == 0
    assert result.transport.input_asio_selector == 7
    assert result.transport.output_asio_selector == 3
    settings = backend.stream_calls[0]["extra_settings"]
    assert settings[0].channel_selectors == (7,)
    assert settings[1].channel_selectors == (3,)
    assert result.duplex_probe.reported_sample_rate_hz == 48000
    assert result.duplex_probe.reported_input_latency_s == 0.02
    assert result.duplex_probe.reported_output_latency_s == 0.03
    assert result.duplex_probe.stream_started is False


@pytest.mark.parametrize(
    "rate,latencies",
    [
        (math.nan, (0.02, 0.03)),
        (math.inf, (0.02, 0.03)),
        (48000, (math.inf, 0.03)),
        (48000, (-0.01, 0.03)),
    ],
)
def test_invalid_reported_properties_fail_without_nonfinite_json(
    backend,
    inventory,
    rate,
    latencies,
):
    backend.reported_rate = rate
    backend.reported_latency = latencies
    result = audio.check_audio_configuration(
        inventory,
        _selection(clock_evidence="same interface"),
        probe_duplex=True,
    )
    assert result.status == "failed"
    assert backend.streams[0].closed
    json.dumps(result.to_dict(), allow_nan=False)


def test_empty_enumeration_is_not_fabricated_as_a_missing_dependency(backend):
    backend.devices = []
    backend.hostapis = [
        {
            "name": "Windows WASAPI",
            "devices": [],
            "default_input_device": -1,
            "default_output_device": -1,
        }
    ]
    found = audio.discover_audio_devices()
    assert found.devices == ()
    assert found.asio_available is False
    with pytest.raises(audio.AudioConfigurationError):
        audio.check_audio_configuration(found, _selection())
    assert not backend.input_calls and not backend.stream_calls


def test_portaudio_and_host_error_details_are_preserved(backend, inventory):
    def failed(**arguments):
        raise _PortAudioError("host refused format", -9999, (1, 87, "native invalid parameter"))

    backend.check_input_settings = failed
    result = audio.check_audio_configuration(inventory, _selection())
    error = result.individual_input
    assert error.status == "failed"
    assert error.portaudio_error_code == -9999
    assert error.host_error_info == (1, 87, "native invalid parameter")
    assert result.individual_output.status == "passed"
    json.dumps(result.to_dict(), allow_nan=False)


def test_changed_reported_rate_is_not_silently_accepted(backend, inventory):
    backend.reported_rate = 44100
    result = audio.check_audio_configuration(
        inventory,
        _selection(clock_evidence="same interface"),
        probe_duplex=True,
    )
    assert result.status == "failed"
    assert result.selection.sample_rate_hz == 48000
    assert result.duplex_probe.reported_sample_rate_hz == 44100
    assert backend.streams[0].closed
    assert len(backend.stream_calls) == 1


def test_backend_dependency_load_failure_is_actionable(monkeypatch):
    def unavailable(name):
        assert name == "sounddevice"
        raise ModuleNotFoundError("sounddevice is not installed")

    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, "sounddevice", raising=False)
        patch.setattr(audio.importlib, "import_module", unavailable)
        with pytest.raises(audio.AudioBackendError, match="requirements-audio.lock"):
            audio.discover_audio_devices()


def test_asio_request_is_set_before_first_import(monkeypatch):
    backend = _Backend()
    observations = []

    def initialize(name):
        assert name == "sounddevice"
        observations.append(os.environ.get("SD_ENABLE_ASIO"))
        sys.modules[name] = backend
        return backend

    with monkeypatch.context() as patch:
        patch.setattr(audio.sys, "platform", "win32")
        # import副作用で追加されるキーも、元は存在しなかった場合まで復元する。
        patch.setitem(sys.modules, "sounddevice", None)
        patch.setenv("SD_ENABLE_ASIO", "temporary-test-value")
        patch.delenv("SD_ENABLE_ASIO")
        patch.setattr(audio, "_loaded_module", None)
        patch.setattr(audio, "_asio_at_load", None)
        patch.setattr(audio.importlib, "import_module", initialize)
        assert audio._load_sounddevice(enable_asio=True) is backend
        assert observations == ["1"]
        assert audio._load_sounddevice(enable_asio=True) is backend
        assert observations == ["1", "1"]


def test_asio_environment_zero_is_still_a_request_and_is_not_deleted(monkeypatch):
    backend = _Backend()
    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, "sounddevice", raising=False)
        patch.setenv("SD_ENABLE_ASIO", "0")
        patch.setattr(audio, "_loaded_module", None)
        patch.setattr(audio, "_asio_at_load", None)
        patch.setattr(audio.importlib, "import_module", lambda name: backend)
        inventory = audio.discover_audio_devices(enable_asio=False)
        assert inventory.asio_requested is True
        assert os.environ["SD_ENABLE_ASIO"] == "0"


def test_late_asio_enable_without_available_host_requires_new_process(monkeypatch):
    backend = _Backend()
    backend.hostapis = [{"name": "Windows WASAPI"}]
    with monkeypatch.context() as patch:
        patch.setattr(audio.sys, "platform", "win32")
        patch.setitem(sys.modules, "sounddevice", backend)
        patch.delenv("SD_ENABLE_ASIO", raising=False)
        patch.setattr(audio, "_loaded_module", None)
        patch.setattr(audio, "_asio_at_load", None)
        patch.setattr(
            audio.importlib,
            "import_module",
            lambda name: pytest.fail("late ASIO activation must not reload/import backend"),
        )
        with pytest.raises(audio.AudioBackendError, match="restart Python"):
            audio._load_sounddevice(enable_asio=True)
        assert "SD_ENABLE_ASIO" not in os.environ


def test_asio_flag_is_not_accepted_on_other_platforms(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(audio.sys, "platform", "linux")
        patch.setattr(
            audio.importlib,
            "import_module",
            lambda name: pytest.fail("invalid platform must be rejected before backend import"),
        )
        with pytest.raises(audio.AudioConfigurationError, match="Windows"):
            audio._load_sounddevice(enable_asio=True)


@pytest.mark.parametrize("initial_request", [False, True])
def test_asio_import_time_request_is_not_rewritten_by_later_environment_changes(
    monkeypatch,
    initial_request,
):
    backend = _Backend()

    def initialize(name):
        assert name == "sounddevice"
        sys.modules[name] = backend
        return backend

    with monkeypatch.context() as patch:
        patch.setattr(audio.sys, "platform", "win32")
        patch.setitem(sys.modules, "sounddevice", None)
        patch.setenv("SD_ENABLE_ASIO", "temporary-test-value")
        patch.delenv("SD_ENABLE_ASIO")
        patch.setattr(audio, "_loaded_module", None)
        patch.setattr(audio, "_asio_at_load", None)
        patch.setattr(audio.importlib, "import_module", initialize)
        first = audio.discover_audio_devices(enable_asio=initial_request)
        assert first.asio_requested is initial_request
        assert first.asio_requested_at_load is initial_request
        if initial_request:
            patch.delenv("SD_ENABLE_ASIO")
        else:
            # '0'も存在すれば要求を表す。しかし初回importは既に済んでいる。
            patch.setenv("SD_ENABLE_ASIO", "0")
        later = audio.discover_audio_devices()
        assert later.asio_requested is not initial_request
        assert later.asio_requested_at_load is initial_request
        assert later.catalog_fingerprint == first.catalog_fingerprint
        restored = audio.AudioInventory.from_dict(later.to_dict())
        assert restored.asio_requested == later.asio_requested
        assert restored.asio_requested_at_load == initial_request


def test_external_preimport_cannot_reconstruct_asio_import_time_request(monkeypatch):
    backend = _Backend()
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "sounddevice", backend)
        patch.setenv("SD_ENABLE_ASIO", "1")
        patch.setattr(audio, "_loaded_module", None)
        patch.setattr(audio, "_asio_at_load", None)
        patch.setattr(audio.importlib, "import_module", lambda name: backend)
        inventory = audio.discover_audio_devices()
        assert inventory.asio_requested is True
        assert inventory.asio_available is True
        assert inventory.asio_requested_at_load is None
        assert audio.AudioInventory.from_dict(inventory.to_dict()).asio_requested_at_load is None


def test_discovery_records_runtime_metadata_without_guessing_saved_unknowns(inventory):
    import platform
    from importlib.metadata import version

    expected = {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "machine": platform.machine(),
        "pyrir_version": version("pyrir"),
    }
    for key, value in expected.items():
        assert getattr(inventory, key) == value
    saved = inventory.to_dict()
    for key in expected:
        saved[key] = None
    saved["asio_requested_at_load"] = None
    restored = audio.AudioInventory.from_dict(saved)
    for key in (*expected, "asio_requested_at_load"):
        assert getattr(restored, key) is None
        assert restored.to_dict()[key] is None
    assert restored.catalog_fingerprint == inventory.catalog_fingerprint
