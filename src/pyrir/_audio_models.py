"""機器照会の値。PortAudioの列挙と、物理的な同一機器・同期の証明を分ける。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime

from pyrir.config import _finite_real, _integer


class AudioBackendError(RuntimeError):
    """音声ライブラリの導入・初期化・列挙を完了できなかった。"""


class AudioConfigurationError(ValueError):
    """明示した機器・チャンネル・モード・列挙の対応が成立しない。"""


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _bool(name: str, value: object) -> bool:
    if type(value) is not bool:
        raise TypeError(f"{name} must be a bool")
    return value


def _exact_keys(value: object, expected: set[str], name: str) -> dict:
    if type(value) is not dict or set(value) != expected:
        raise ValueError(f"{name} must contain exactly {sorted(expected)}")
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class AudioSelection:
    """1入力・1出力の測定候補。IDは0始まり、端子選択chは1始まり。

    clock_evidenceは利用者の接続・仕様確認の申告であり、ソフトウェアの
    実測証明ではない。未記入でも個別形式の照会までは実施できる。
    """

    host_api: int
    input_device: int
    output_device: int
    input_channel: int
    output_channel: int
    sample_rate_hz: float = 48_000.0
    wasapi_mode: str | None = None
    input_stream_channels: int | None = None
    output_stream_channels: int | None = None
    clock_evidence: str | None = None

    def __post_init__(self) -> None:
        for name in ("host_api", "input_device", "output_device"):
            object.__setattr__(self, name, _integer(name, getattr(self, name), minimum=0))
        for name in ("input_channel", "output_channel"):
            object.__setattr__(self, name, _integer(name, getattr(self, name), minimum=1))
        for name in ("input_stream_channels", "output_stream_channels"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _integer(name, value, minimum=1))
        rate = _finite_real("sample_rate_hz", self.sample_rate_hz)
        if rate <= 0:
            raise ValueError("sample_rate_hz must be positive")
        object.__setattr__(self, "sample_rate_hz", rate)
        if self.wasapi_mode not in (None, "shared", "exclusive"):
            raise ValueError("wasapi_mode must be shared, exclusive, or None")
        if self.clock_evidence is not None:
            _text("clock_evidence", self.clock_evidence)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True, kw_only=True)
class HostApiInfo:
    index: int
    name: str
    device_indices: tuple[int, ...]
    default_input_device: int
    default_output_device: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "index", _integer("host API index", self.index, minimum=0))
        _text("host API name", self.name)
        if type(self.device_indices) is not tuple:
            raise TypeError("device_indices must be a tuple")
        indices = tuple(
            _integer("host API device index", index, minimum=0) for index in self.device_indices
        )
        object.__setattr__(self, "device_indices", indices)
        if len(set(self.device_indices)) != len(self.device_indices):
            raise ValueError("host API device indices must be unique")
        for name in ("default_input_device", "default_output_device"):
            object.__setattr__(self, name, _integer(name, getattr(self, name), minimum=-1))


@dataclass(frozen=True, slots=True, kw_only=True)
class AudioDeviceInfo:
    index: int
    name: str
    host_api: int
    host_api_name: str
    max_input_channels: int
    max_output_channels: int
    default_sample_rate_hz: float
    default_low_input_latency_s: float
    default_high_input_latency_s: float
    default_low_output_latency_s: float
    default_high_output_latency_s: float
    # 公開のPortAudio列挙から取得できない情報を表示名等で埋めない。
    driver_name: None = None
    driver_version: None = None
    physical_channel_names: None = None
    physical_clock: None = None

    def __post_init__(self) -> None:
        for name in ("index", "host_api", "max_input_channels", "max_output_channels"):
            object.__setattr__(self, name, _integer(name, getattr(self, name), minimum=0))
        _text("device name", self.name)
        _text("host_api_name", self.host_api_name)
        for name in (
            "default_sample_rate_hz",
            "default_low_input_latency_s",
            "default_high_input_latency_s",
            "default_low_output_latency_s",
            "default_high_output_latency_s",
        ):
            value = _finite_real(name, getattr(self, name))
            if value < 0:
                raise ValueError(f"{name} must be nonnegative")
            object.__setattr__(self, name, value)
        for name in ("driver_name", "driver_version", "physical_channel_names", "physical_clock"):
            if getattr(self, name) is not None:
                raise ValueError(f"{name} is unavailable from the public enumeration API")


_INVENTORY_FORMAT = "pyrir-audio-inventory"
_INVENTORY_SCHEMA = "1.0.0"


@dataclass(frozen=True, slots=True, kw_only=True)
class AudioInventory:
    """ある列挙時点の記述。fingerprintは物理的な一意IDではない。"""

    collected_at: str
    sounddevice_version: str
    portaudio_version: int
    portaudio_version_text: str
    platform: str
    asio_requested: bool
    asio_available: bool
    hostapis: tuple[HostApiInfo, ...]
    devices: tuple[AudioDeviceInfo, ...]
    python_version: str | None = None
    python_implementation: str | None = None
    machine: str | None = None
    pyrir_version: str | None = None
    # asio_requestedは現在の環境変数の存在。初期化後の変更をDLL選択へ
    # 遡及させないため、把握できる場合だけ最初のimport時点も区別する。
    asio_requested_at_load: bool | None = None
    format: str = _INVENTORY_FORMAT
    schema_version: str = _INVENTORY_SCHEMA
    catalog_fingerprint: str = field(init=False)

    def __post_init__(self) -> None:
        if self.format != _INVENTORY_FORMAT or self.schema_version != _INVENTORY_SCHEMA:
            raise ValueError("unsupported audio inventory format/schema")
        if (
            not isinstance(self.collected_at, str)
            or re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", self.collected_at)
            is None
        ):
            raise ValueError("collected_at must be a UTC timestamp ending in Z")
        datetime.fromisoformat(self.collected_at[:-1] + "+00:00")
        for name in ("sounddevice_version", "portaudio_version_text", "platform"):
            _text(name, getattr(self, name))
        for name in ("python_version", "python_implementation", "machine", "pyrir_version"):
            if getattr(self, name) is not None:
                _text(name, getattr(self, name))
        object.__setattr__(
            self,
            "portaudio_version",
            _integer("portaudio_version", self.portaudio_version, minimum=0),
        )
        _bool("asio_requested", self.asio_requested)
        _bool("asio_available", self.asio_available)
        if self.asio_requested_at_load is not None:
            _bool("asio_requested_at_load", self.asio_requested_at_load)
        for name, expected in (("hostapis", HostApiInfo), ("devices", AudioDeviceInfo)):
            values = getattr(self, name)
            if type(values) is not tuple or any(type(item) is not expected for item in values):
                raise TypeError(f"{name} must be a tuple of {expected.__name__}")
            if [item.index for item in values] != list(range(len(values))):
                raise ValueError(f"{name} indices must be contiguous enumeration indices")
        for device in self.devices:
            if device.host_api >= len(self.hostapis):
                raise ValueError("device references an unknown host API")
            host = self.hostapis[device.host_api]
            if device.host_api_name != host.name or device.index not in host.device_indices:
                raise ValueError("device and host API descriptors disagree")
        for host in self.hostapis:
            expected = tuple(
                device.index for device in self.devices if device.host_api == host.index
            )
            if set(expected) != set(host.device_indices):
                raise ValueError("host API device indices disagree with devices")
            for name, direction in (
                ("default_input_device", "input"),
                ("default_output_device", "output"),
            ):
                index = getattr(host, name)
                if index == -1:
                    continue
                if index not in host.device_indices:
                    raise ValueError("host API default references another host API")
                if getattr(self.devices[index], f"max_{direction}_channels") < 1:
                    raise ValueError("host API default lacks the requested direction")
        if self.asio_available != any("asio" in host.name.casefold() for host in self.hostapis):
            raise ValueError("asio_available disagrees with the enumerated host APIs")
        catalog = {
            "hostapis": [asdict(host) for host in self.hostapis],
            "devices": [asdict(device) for device in self.devices],
        }
        payload = json.dumps(catalog, sort_keys=True, separators=(",", ":"), allow_nan=False)
        object.__setattr__(
            self, "catalog_fingerprint", hashlib.sha256(payload.encode()).hexdigest()
        )

    def to_dict(self) -> dict:
        # JSONの配列を明示し、Pythonのtupleを外部契約へ持ち出さない。
        return json.loads(json.dumps(asdict(self), allow_nan=False))

    @classmethod
    def from_dict(cls, data: dict) -> AudioInventory:
        """既知形式だけを復元する。外部文字列からモジュールや型をimportしない。"""
        _exact_keys(data, {item.name for item in fields(cls)}, "audio inventory")
        if type(data["hostapis"]) is not list or type(data["devices"]) is not list:
            raise TypeError("inventory hostapis/devices must be JSON arrays")
        hosts = []
        for item in data["hostapis"]:
            values = dict(_exact_keys(item, {f.name for f in fields(HostApiInfo)}, "host API"))
            if type(values["device_indices"]) is not list:
                raise TypeError("device_indices must be a JSON array")
            values["device_indices"] = tuple(values["device_indices"])
            hosts.append(HostApiInfo(**values))
        devices = tuple(
            AudioDeviceInfo(
                **_exact_keys(item, {f.name for f in fields(AudioDeviceInfo)}, "device")
            )
            for item in data["devices"]
        )
        arguments = {key: value for key, value in data.items() if key != "catalog_fingerprint"}
        arguments.update(hostapis=tuple(hosts), devices=devices)
        result = cls(**arguments)
        if data["catalog_fingerprint"] != result.catalog_fingerprint:
            raise ValueError("audio inventory fingerprint does not match its descriptors")
        return result


@dataclass(frozen=True, slots=True)
class AudioOperationCheck:
    status: str
    error_type: str | None = None
    message: str | None = None
    portaudio_error_code: int | None = None
    host_error_info: tuple[int, int, str] | None = None


@dataclass(frozen=True, slots=True)
class DuplexProbe:
    status: str
    error: AudioOperationCheck | None = None
    close_error: AudioOperationCheck | None = None
    reported_sample_rate_hz: float | None = None
    reported_input_latency_s: float | None = None
    reported_output_latency_s: float | None = None
    active: bool | None = None
    stream_started: bool = False


@dataclass(frozen=True, slots=True)
class AudioTransport:
    input_stream_channels: int
    output_stream_channels: int
    input_buffer_channel: int
    output_buffer_channel: int
    input_asio_selector: int | None
    output_asio_selector: int | None
    dtype: str = "float32"
    blocksize: int = 0
    requested_latency: str | float = "high"
    wasapi_auto_convert: bool = False
    wasapi_explicit_sample_format: bool = False
    clip_off: bool = True
    dither_off: bool = True


@dataclass(frozen=True, slots=True)
class AudioCheckResult:
    inventory: AudioInventory
    selection: AudioSelection
    transport: AudioTransport
    individual_input: AudioOperationCheck
    individual_output: AudioOperationCheck
    duplex_probe: DuplexProbe
    physical_clock_verified: bool = False
    streaming_verified: bool = False

    @property
    def status(self) -> str:
        passed = self.individual_input.status == self.individual_output.status == "passed"
        return (
            "passed"
            if passed and self.duplex_probe.status in ("not_requested", "passed")
            else "failed"
        )

    @property
    def clock_status(self) -> str:
        return "declared" if self.selection.clock_evidence is not None else "unknown"

    def to_dict(self) -> dict:
        data = asdict(self)
        data.update(
            format="pyrir-audio-check",
            schema_version="1.0.0",
            status=self.status,
            clock_status=self.clock_status,
        )
        return json.loads(json.dumps(data, allow_nan=False))
