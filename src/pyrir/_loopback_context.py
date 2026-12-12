"""録再の観測値と利用者申告を、校正の比較用contextへ接続する。

機器一覧から取得できないドライバ設定・DSPは明示的に受け取り、ゲインは任意の記録とする。
文字列の一致は物理構成の証明ではなく、同名機器の再接続も検出できない。
このモジュールは音声backendを初期化せず、録再の状態や波形を変更しない。
"""

import json
import math
from dataclasses import asdict, dataclass, fields

from pyrir._acquisition_models import REPETITIONS_FLAG, AcquisitionConfig, AcquisitionResult
from pyrir._audio_models import AudioInventory, AudioSelection, AudioTransport
from pyrir._storage_io import (
    MAX_MANIFEST_BYTES,
    _depth_before_parse,
    _json_constant,
    _json_float,
    _pairs,
)
from pyrir.calibration import OPTIONAL_GAIN_KEYS, AcquisitionContext
from pyrir.storage import Recording

__all__ = [
    "LoopbackSetup",
    "build_loopback_context",
    "configuration_for_request",
    "validate_recording_context",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class LoopbackSetup:
    """自動照会できない設定の申告。入出力ゲインは独立に省略できる。

    ゲインを残す場合は単位を含めた機器の表示をそのまま記録する。
    省略・Noneは未申告であり、0 dBや以前と同じ設定を意味しない。
    driver_bufferはドライバ画面の設定で、callbackの実frame数とは別である。
    connection_idは一つの接続状態を利用者が識別する名前。機器再接続・
    再起動後は新しい値を使う。ソフトが接続継続を確認した意味ではない。
    """

    driver: str
    driver_version: str
    driver_buffer: str
    input_mode: str
    input_gain: str | None = None
    output_gain: str | None = None
    dsp: str
    connection_id: str

    def __post_init__(self) -> None:
        for item in fields(self):
            value = getattr(self, item.name)
            if value is None and item.name in OPTIONAL_GAIN_KEYS:
                continue
            if type(value) is not str:
                raise TypeError(f"{item.name} must be a string")
            if not value.strip():
                raise ValueError(f"{item.name} must not be empty")

    def to_dict(self) -> dict[str, str]:
        """未申告のゲインを省き、申告済みの文字列を正確に保存する。"""
        return {key: value for key, value in asdict(self).items() if value is not None}

    @classmethod
    def from_dict(cls, data: dict, *, require_gains: bool = False) -> "LoopbackSetup":
        """旧索引の読込時は、当時必須だったゲインの欠落・nullも検出する。"""
        if type(data) is not dict:
            raise TypeError("loopback setup must be a dictionary")
        known = {item.name for item in fields(cls)}
        required = known.difference(OPTIONAL_GAIN_KEYS)
        missing = required - data.keys()
        if missing:
            raise ValueError(f"missing required loopback setup fields: {sorted(missing)}")
        if extra := data.keys() - known:
            raise ValueError(f"unknown loopback setup fields: {extra}")
        if require_gains and any(data.get(key) is None for key in OPTIONAL_GAIN_KEYS):
            raise ValueError("legacy loopback setup requires both gain declarations")
        return cls(**data)


def _json_snapshot(value: object) -> str:
    """contextは文字列snapshotなので、複数値は決定的なJSONへまとめる。"""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def configuration_for_request(
    inventory: AudioInventory,
    selection: AudioSelection,
    config: AcquisitionConfig,
    setup: LoopbackSetup,
    transport: AudioTransport,
) -> dict[str, str]:
    """音出し前にも取得できる比較条件を、従来と同じ文字列へ写す。

    reported_timingは実streamからの報告なので、この事前snapshotへ含めない。
    取得結果やstream識別子を仮造せず、呼出し側が明示したtransportを保持する。
    transportの再推定、機器の照会、設定の変更は行わない。
    """
    for name, value, cls in (
        ("inventory", inventory, AudioInventory),
        ("selection", selection, AudioSelection),
        ("config", config, AcquisitionConfig),
        ("setup", setup, LoopbackSetup),
        ("transport", transport, AudioTransport),
    ):
        if type(value) is not cls:
            raise TypeError(f"{name} must be {cls.__name__}")
    try:
        host = inventory.hostapis[selection.host_api]
        input_device = inventory.devices[selection.input_device]
        output_device = inventory.devices[selection.output_device]
    except IndexError as error:
        raise ValueError(
            "selected host API/device is absent from the acquisition inventory"
        ) from error
    if input_device.host_api != host.index or output_device.host_api != host.index:
        raise ValueError("selected devices do not belong to the selected host API")

    # 選択機器の記述だけを照合する。Windows既定出力など非選択機器の変更を
    # 物理的な同一性判定に転用しない。一覧の有効性確認は取得層の責務である。
    return {
        "os": inventory.platform,
        "driver": setup.driver,
        "driver_version": setup.driver_version,
        "audio_library": "sounddevice/PortAudio",
        "audio_library_version": _json_snapshot(
            {
                "sounddevice": inventory.sounddevice_version,
                "portaudio": inventory.portaudio_version,
                "portaudio_text": inventory.portaudio_version_text,
            }
        ),
        "host_api": _json_snapshot({"index": host.index, "name": host.name}),
        "host_mode": _json_snapshot({"wasapi_mode": selection.wasapi_mode}),
        "device": _json_snapshot({"input": asdict(input_device), "output": asdict(output_device)}),
        "input_channel": str(selection.input_channel),
        "output_channel": str(selection.output_channel),
        "buffer": _json_snapshot(
            {
                "driver_setting_declared": setup.driver_buffer,
                "requested_blocksize": config.blocksize,
                "requested_latency": config.latency,
            }
        ),
        "lifecycle": "independent-open-start-stop-close-v1",
        "clock": _json_snapshot(
            {
                "evidence_declared": selection.clock_evidence,
                "physical_clock_verified": False,
            }
        ),
        "conversion": _json_snapshot(asdict(transport)),
        "connection_id": setup.connection_id,
        "sample_rate_hz": _json_snapshot(selection.sample_rate_hz),
        "context_method": "loopback-acquisition-context-v1",
    }


def build_loopback_context(
    result: AcquisitionResult, setup: LoopbackSetup, *, block_id: str
) -> AcquisitionContext:
    """独立した取得の識別・設定を既存の校正contextへ写す。

    取得失敗・中断でもcontextを構成できるが、取得状態をvalidへ変えない。
    時刻・stream ID・callback回数・部分取得長は構成の一致条件に含めない。
    実callback長は原診断に保持し、driver bufferを推定する材料にはしない。
    restart_verifiedは常にFalseで、特定機器の過去の実績を自動適用しない。

    戻り値はRecording.acquisition["context"]へオブジェクトのまま渡せる。
    保存codecが既存schemaのinline値へ変換するため、辞書化は不要である。
    """
    if type(result) is not AcquisitionResult:
        raise TypeError("result must be an AcquisitionResult")
    configuration = configuration_for_request(
        result.inventory, result.selection, result.config, setup, result.transport
    )
    return _context_for_observation(
        configuration,
        setup,
        block_id=block_id,
        stream_id=result.stream_id,
        sample_rate=result.reported_sample_rate_hz,
        input_latency=result.reported_input_latency_s,
        output_latency=result.reported_output_latency_s,
    )


def _context_for_observation(
    configuration, setup, *, block_id, stream_id, sample_rate, input_latency, output_latency
):
    """事前条件へ、その取得が実際に報告した値だけを加える。"""
    configuration = dict(configuration)
    configuration["reported_timing"] = _json_snapshot(
        {
            "sample_rate_hz": sample_rate,
            "input_latency_s": input_latency,
            "output_latency_s": output_latency,
        }
    )
    path = {"input_mode": setup.input_mode, "dsp": setup.dsp}
    for name in OPTIONAL_GAIN_KEYS:
        if (gain := getattr(setup, name)) is not None:
            path[name] = gain
    return AcquisitionContext(
        block_id=block_id,
        stream_id=stream_id,
        configuration=tuple(configuration.items()),
        path=tuple(path.items()),
        restart_verified=False,
    )


def _diagnostic_model(document: dict, key: str, cls):
    """保存した全フィールドを要求し、欠落値を現在の既定値で補わない。"""
    values = document[key]
    if type(values) is not dict or set(values) != {item.name for item in fields(cls)}:
        raise ValueError(f"acquisition diagnostic {key} has incomplete or unknown fields")
    return cls(**values)


def validate_recording_context(
    recording: Recording, setup: LoopbackSetup, *, block_id: str
) -> None:
    """保存済みcontextを、その原録音の取得診断と利用者申告へ照合する。

    実際のinventory/selection/config/transportと報告時刻から再構成し、選択校正の
    値で未観測の条件を埋めない。取得結果・録音配列・streamは新しく作らない。
    現在の要求設定との一致やcallbackの成立性は、それぞれの呼出し側が検査する。
    """
    if type(recording) is not Recording:
        raise TypeError("recording must be Recording")
    if type(setup) is not LoopbackSetup:
        raise TypeError("setup must be LoopbackSetup")
    try:
        payload = recording.acquisition["flags"]["pyrir_acquisition_v1"]
        if type(payload) is not str:
            raise ValueError("acquisition diagnostic must be a JSON string")
        if len(payload.encode("utf-8")) > MAX_MANIFEST_BYTES:
            raise ValueError("acquisition diagnostic exceeds the manifest size limit")
        _depth_before_parse(payload)
        document = json.loads(
            payload,
            object_pairs_hook=_pairs,
            parse_float=_json_float,
            parse_constant=_json_constant,
        )
        repeated = REPETITIONS_FLAG in recording.acquisition["flags"]
        if (
            type(document) is not dict
            or document.get("format") != "pyrir-acquisition"
            or document.get("schema_version") != ("1.1.0" if repeated else "1.0.0")
        ):
            raise ValueError("unsupported acquisition diagnostic format/version")
        inventory = AudioInventory.from_dict(document["inventory"])
        selection = _diagnostic_model(document, "selection", AudioSelection)
        config = _diagnostic_model(document, "config", AcquisitionConfig)
        transport = _diagnostic_model(document, "transport", AudioTransport)
        reported = tuple(
            document[key]
            for key in (
                "reported_sample_rate_hz",
                "reported_input_latency_s",
                "reported_output_latency_s",
            )
        )
        if any(
            value is not None and (type(value) not in (int, float) or not math.isfinite(value))
            for value in reported
        ):
            raise ValueError("invalid reported acquisition timing")
        expected = _context_for_observation(
            configuration_for_request(inventory, selection, config, setup, transport),
            setup,
            block_id=block_id,
            stream_id=document["stream_id"],
            sample_rate=reported[0],
            input_latency=reported[1],
            output_latency=reported[2],
        )
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError, UnicodeError) as error:
        raise ValueError(f"cannot verify recording context: {error}") from error
    if recording.acquisition["context"] != expected:
        raise ValueError("recording context differs from its acquisition diagnostic or setup")
