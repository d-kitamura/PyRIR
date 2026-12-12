"""音声デバイスの列挙・設定照会と、明示した未開始の全二重open確認。

音を出す・録音する・streamを開始する操作は提供しない。形式照会の成功、
全二重openの成功、実際の録再、物理クロックの確認を別々に記録する。
sounddevice/PortAudioは関数を呼んだときだけ初期化し、数値コアと分離する。
"""

from __future__ import annotations

import importlib
import os
import platform
import sys
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from types import ModuleType

from pyrir._audio_models import (
    AudioBackendError,
    AudioCheckResult,
    AudioConfigurationError,
    AudioDeviceInfo,
    AudioInventory,
    AudioOperationCheck,
    AudioSelection,
    AudioTransport,
    DuplexProbe,
    HostApiInfo,
    _bool,
)
from pyrir.config import _finite_real

__all__ = [
    "AudioBackendError",
    "AudioCheckResult",
    "AudioConfigurationError",
    "AudioDeviceInfo",
    "AudioInventory",
    "AudioOperationCheck",
    "AudioSelection",
    "AudioTransport",
    "DuplexProbe",
    "HostApiInfo",
    "check_audio_configuration",
    "discover_audio_devices",
]

_loaded_module: ModuleType | None = None
_asio_at_load: bool | None = None


def _load_sounddevice(*, enable_asio: bool = False):
    """ASIOの要求は最初のimport前のみ。既存のPortAudioをreloadしない。"""
    global _loaded_module, _asio_at_load
    _bool("enable_asio", enable_asio)
    if enable_asio and sys.platform != "win32":
        raise AudioConfigurationError("enable_asio is available only on Windows")
    existing = sys.modules.get("sounddevice")
    if enable_asio and existing is not None:
        # 自分で読み込んだ時点の設定は保持する。別ライブラリが先にimport
        # した場合は、ASIOが実際に列挙されるときだけ既存初期化を利用する。
        known_enabled = existing is _loaded_module and _asio_at_load is True
        if not known_enabled:
            try:
                known_enabled = any(
                    "asio" in host["name"].casefold() for host in existing.query_hostapis()
                )
            except Exception as exc:
                raise AudioBackendError(
                    "cannot verify the already initialized audio backend"
                ) from exc
        if not known_enabled:
            raise AudioBackendError(
                "sounddevice is already initialized without available ASIO; restart Python "
                "and enable ASIO before its first import"
            )
    if enable_asio:
        # sounddevice 0.5.6は値ではなく環境変数の存在を見る。既存値'0'も
        # 有効化要求なので、False指定時にも利用者の環境変数を削除しない。
        os.environ.setdefault("SD_ENABLE_ASIO", "1")
    requested = "SD_ENABLE_ASIO" in os.environ
    try:
        module = importlib.import_module("sounddevice")
    except Exception as exc:
        raise AudioBackendError(
            "sounddevice/PortAudio could not be loaded; install requirements-audio.lock "
            "(or pyrir[audio]). On Linux, the PortAudio shared library is also required. "
            f"Original error: {type(exc).__name__}: {exc}"
        ) from exc
    if module is not _loaded_module:
        _loaded_module, _asio_at_load = module, requested if existing is None else None
    return module


def _inventory(backend) -> AudioInventory:
    """公開APIの報告値を記録する。対応レート一覧や実ドライバ版は推定しない。"""
    try:
        raw_hosts = backend.query_hostapis()
        raw_devices = backend.query_devices()
        version_number, version_text = backend.get_portaudio_version()
        hosts = tuple(
            HostApiInfo(
                index=index,
                name=host["name"],
                device_indices=tuple(host["devices"]),
                default_input_device=host["default_input_device"],
                default_output_device=host["default_output_device"],
            )
            for index, host in enumerate(raw_hosts)
        )
        devices = tuple(
            AudioDeviceInfo(
                index=index,
                name=device["name"],
                host_api=device["hostapi"],
                host_api_name=hosts[device["hostapi"]].name,
                max_input_channels=device["max_input_channels"],
                max_output_channels=device["max_output_channels"],
                default_sample_rate_hz=device["default_samplerate"],
                default_low_input_latency_s=device["default_low_input_latency"],
                default_high_input_latency_s=device["default_high_input_latency"],
                default_low_output_latency_s=device["default_low_output_latency"],
                default_high_output_latency_s=device["default_high_output_latency"],
            )
            for index, device in enumerate(raw_devices)
        )
        try:
            pyrir_version = version("pyrir")
        except PackageNotFoundError:
            pyrir_version = None
        return AudioInventory(
            collected_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            sounddevice_version=backend.__version__,
            portaudio_version=version_number,
            portaudio_version_text=version_text,
            platform=platform.platform(),
            asio_requested="SD_ENABLE_ASIO" in os.environ,
            asio_requested_at_load=_asio_at_load if backend is _loaded_module else None,
            asio_available=any("asio" in host.name.casefold() for host in hosts),
            hostapis=hosts,
            devices=devices,
            python_version=platform.python_version(),
            python_implementation=platform.python_implementation(),
            machine=platform.machine() or None,
            pyrir_version=pyrir_version,
        )
    except Exception as exc:
        raise AudioBackendError(f"audio enumeration failed: {type(exc).__name__}: {exc}") from exc


def discover_audio_devices(*, enable_asio: bool = False) -> AudioInventory:
    """現在の公開列挙を返す。空の一覧も実測未検証の正常な照会結果。

    PortAudioは初期化時点の一覧を保持する場合がある。再接続後には新しい
    Pythonプロセスで列挙し直す。同名・同仕様の機器を一意に識別はできない。
    """
    return _inventory(_load_sounddevice(enable_asio=enable_asio))


def _transport(inventory: AudioInventory, selection: AudioSelection) -> AudioTransport:
    if selection.host_api >= len(inventory.hostapis):
        raise AudioConfigurationError("selected host API index is absent; enumerate again")
    host = inventory.hostapis[selection.host_api]
    asio = "asio" in host.name.casefold()
    wasapi = "wasapi" in host.name.casefold()
    if wasapi and selection.wasapi_mode is None:
        raise AudioConfigurationError("WASAPI requires explicit shared or exclusive mode")
    if not wasapi and selection.wasapi_mode is not None:
        raise AudioConfigurationError("wasapi_mode cannot be used with another host API")
    if asio and selection.input_device != selection.output_device:
        raise AudioConfigurationError("ASIO input and output must use the same device entry")
    counts = []
    for direction in ("input", "output"):
        index = getattr(selection, f"{direction}_device")
        if index >= len(inventory.devices):
            raise AudioConfigurationError(f"selected {direction} device is absent; enumerate again")
        device = inventory.devices[index]
        if device.host_api != selection.host_api:
            raise AudioConfigurationError("input and output must use the selected same host API")
        selected_channel = getattr(selection, f"{direction}_channel")
        maximum = getattr(device, f"max_{direction}_channels")
        if selected_channel > maximum:
            raise AudioConfigurationError(f"selected {direction} channel exceeds reported maximum")
        explicit_count = getattr(selection, f"{direction}_stream_channels")
        if asio:
            if explicit_count not in (None, 1):
                raise AudioConfigurationError("ASIO uses one application channel per selector")
            count = 1
        else:
            count = selected_channel if explicit_count is None else explicit_count
            if count < selected_channel or count > maximum:
                raise AudioConfigurationError(
                    f"{direction} stream channels must include the selected channel"
                )
        counts.append(count)
    return AudioTransport(
        input_stream_channels=counts[0],
        output_stream_channels=counts[1],
        input_buffer_channel=0 if asio else selection.input_channel - 1,
        output_buffer_channel=0 if asio else selection.output_channel - 1,
        input_asio_selector=selection.input_channel - 1 if asio else None,
        output_asio_selector=selection.output_channel - 1 if asio else None,
    )


def _extra_settings(backend, inventory, selection, transport):
    host = inventory.hostapis[selection.host_api].name.casefold()
    if "asio" in host:
        # selectorの個数と開くアプリch数を必ず一致させる。公開APIの警告に
        # 従い、無効な配列長をネイティブドライバへ渡さない。
        return (
            backend.AsioSettings(channel_selectors=[transport.input_asio_selector]),
            backend.AsioSettings(channel_selectors=[transport.output_asio_selector]),
        )
    if "wasapi" in host:
        return tuple(
            backend.WasapiSettings(
                exclusive=selection.wasapi_mode == "exclusive",
                auto_convert=False,
                explicit_sample_format=False,
            )
            for _ in range(2)
        )
    return None, None


def _failure(error: Exception) -> AudioOperationCheck:
    # PortAudioErrorのargsは(message, code, optional host_error_info)という
    # 公開診断。任意のオブジェクトはJSONへ流さず、既知の素朴な型だけ残す。
    code = None
    host = None
    if len(error.args) > 1 and type(error.args[1]) is int:
        code = error.args[1]
    if len(error.args) > 2:
        item = error.args[2]
        if (
            isinstance(item, (tuple, list))
            and len(item) == 3
            and type(item[0]) is int
            and type(item[1]) is int
            and type(item[2]) is str
        ):
            host = tuple(item)
    return AudioOperationCheck("failed", type(error).__name__, str(error), code, host)


def _individual_check(function, **arguments) -> AudioOperationCheck:
    try:
        function(**arguments)
    except Exception as exc:
        return _failure(exc)
    return AudioOperationCheck("passed")


def _inactive_probe_callback(indata, outdata, frames, time, status) -> None:
    # 正常な未開始openでは呼ばれない。誤って開始する経路を実装せず、
    # callback方式のopen条件だけを将来の録再と同じ形で照会する。
    outdata.fill(0)


def _probe(backend, selection, transport, extras) -> DuplexProbe:
    stream = None
    error = close_error = None
    rate = input_latency = output_latency = active = None
    try:
        # with Stream()は__enter__でstartするため絶対に使用しない。
        stream = backend.Stream(
            device=(selection.input_device, selection.output_device),
            channels=(transport.input_stream_channels, transport.output_stream_channels),
            samplerate=selection.sample_rate_hz,
            dtype="float32",
            extra_settings=extras,
            blocksize=transport.blocksize,
            latency=transport.requested_latency,
            callback=_inactive_probe_callback,
            clip_off=transport.clip_off,
            dither_off=transport.dither_off,
        )
        active = _bool("reported active", stream.active)
        if active:
            raise AudioBackendError("duplex stream unexpectedly reports active before start")
        rate = _finite_real("reported samplerate", stream.samplerate)
        if rate <= 0:
            raise AudioBackendError("duplex stream reports a nonpositive samplerate")
        if rate != selection.sample_rate_hz:
            raise AudioBackendError("duplex stream reports a different samplerate than requested")
        latency = stream.latency
        if not isinstance(latency, (tuple, list)) or len(latency) != 2:
            raise AudioBackendError("duplex stream latency must report both directions")
        input_latency = _finite_real("reported input latency", latency[0])
        output_latency = _finite_real("reported output latency", latency[1])
        if input_latency < 0 or output_latency < 0:
            raise AudioBackendError("duplex stream reports a negative latency")
    except Exception as exc:
        error = _failure(exc)
    finally:
        if stream is not None:
            try:
                stream.close()
            except Exception as exc:
                close_error = _failure(exc)
    return DuplexProbe(
        "passed" if error is None and close_error is None else "failed",
        error=error,
        close_error=close_error,
        reported_sample_rate_hz=rate,
        reported_input_latency_s=input_latency,
        reported_output_latency_s=output_latency,
        active=active,
    )


def _prepare_device_settings(
    inventory: AudioInventory,
    selection: AudioSelection,
    *,
    enable_asio: bool,
) -> tuple[ModuleType, AudioInventory, AudioTransport, tuple[object, object]]:
    """毎回、機器一覧と選択を照合し、形式照会と実際の接続に共通の設定を作る。"""
    # 保存記述に対する要求不正は、ドライバ照会やopenより先に拒否する。
    transport = _transport(inventory, selection)
    backend = _load_sounddevice(enable_asio=enable_asio)
    current = _inventory(backend)
    if current.catalog_fingerprint != inventory.catalog_fingerprint:
        raise AudioConfigurationError(
            "audio catalog changed; enumerate again and explicitly reselect devices"
        )
    try:
        extras = _extra_settings(backend, current, selection, transport)
    except Exception as exc:
        raise AudioBackendError(f"could not prepare host API settings: {exc}") from exc
    return backend, current, transport, extras


def _check_individual_formats(
    backend, selection: AudioSelection, transport: AudioTransport, extras
) -> tuple[AudioOperationCheck, AudioOperationCheck]:
    """入力単独・出力単独の対応を照会する。同時に開けるかは別に確認する。"""
    input_check = _individual_check(
        backend.check_input_settings,
        device=selection.input_device,
        channels=transport.input_stream_channels,
        dtype="float32",
        samplerate=selection.sample_rate_hz,
        extra_settings=extras[0],
    )
    output_check = _individual_check(
        backend.check_output_settings,
        device=selection.output_device,
        channels=transport.output_stream_channels,
        dtype="float32",
        samplerate=selection.sample_rate_hz,
        extra_settings=extras[1],
    )
    return input_check, output_check


def check_audio_configuration(
    inventory: AudioInventory,
    selection: AudioSelection,
    *,
    probe_duplex: bool = False,
    enable_asio: bool = False,
) -> AudioCheckResult:
    """形式と任意の全二重openを照会する。再生・録音・開始はしない。

    inventoryは直前に保存した列挙記述。現在の記述と不一致なら再選択する。
    fingerprint一致も同名機器の識別・hotplug検知・物理同期の証明ではない。
    open確認には同一機器・共通クロックの利用者申告を要求する。
    """
    if type(inventory) is not AudioInventory or type(selection) is not AudioSelection:
        raise TypeError("inventory and selection must be AudioInventory and AudioSelection")
    _bool("probe_duplex", probe_duplex)
    if probe_duplex and selection.clock_evidence is None:
        raise AudioConfigurationError(
            "duplex probe requires declared same-interface/common-clock evidence"
        )
    backend, current, transport, extras = _prepare_device_settings(
        inventory, selection, enable_asio=enable_asio
    )
    input_check, output_check = _check_individual_formats(backend, selection, transport, extras)
    probe = DuplexProbe("not_requested")
    if probe_duplex:
        probe = DuplexProbe("not_attempted")
        if input_check.status == output_check.status == "passed":
            probe = _probe(backend, selection, transport, extras)
    return AudioCheckResult(current, selection, transport, input_check, output_check, probe)
