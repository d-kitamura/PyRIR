"""録再の観測値と利用者申告を、校正の比較用contextへ接続する。

機器一覧から取得できないドライバ設定・ゲイン・DSPは明示的に受け取る。
文字列の一致は物理構成の証明ではなく、同名機器の再接続も検出できない。
このモジュールは音声backendを初期化せず、録再の状態や波形を変更しない。
"""

import json
from dataclasses import asdict, dataclass, fields

from pyrir._acquisition_models import AcquisitionResult
from pyrir.calibration import AcquisitionContext

__all__ = ["LoopbackSetup", "build_loopback_context"]


@dataclass(frozen=True, slots=True, kw_only=True)
class LoopbackSetup:
    """自動照会できない設定の申告。省略・推測・自動的な既定値補完はしない。

    ゲインは単位も含む文字列とし、機器固有の表示をソフトが変換しない。
    driver_bufferはドライバ画面の設定で、callbackの実frame数とは別である。
    connection_idは一つの接続状態を利用者が識別する名前。機器再接続・
    再起動後は新しい値を使う。ソフトが接続継続を確認した意味ではない。
    """

    driver: str
    driver_version: str
    driver_buffer: str
    input_mode: str
    input_gain: str
    output_gain: str
    dsp: str
    connection_id: str

    def __post_init__(self) -> None:
        for item in fields(self):
            value = getattr(self, item.name)
            if type(value) is not str:
                raise TypeError(f"{item.name} must be a string")
            if not value.strip():
                raise ValueError(f"{item.name} must not be empty")

    def to_dict(self) -> dict[str, str]:
        """申告をそのままコピーする。単位・大小文字・空白を正規化しない。"""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "LoopbackSetup":
        """既知の全フィールドだけを受理する。JSONの重複キーは読込側で拒否する。"""
        expected = {item.name for item in fields(cls)}
        if type(data) is not dict:
            raise TypeError("loopback setup must be a dictionary")
        if set(data) != expected:
            raise ValueError(f"loopback setup must contain exactly {sorted(expected)}")
        return cls(**data)


def _json_snapshot(value: object) -> str:
    """contextは文字列snapshotなので、複数値は決定的なJSONへまとめる。"""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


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
    if type(setup) is not LoopbackSetup:
        raise TypeError("setup must be a LoopbackSetup")
    inventory, selection = result.inventory, result.selection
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
    configuration = {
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
                "requested_blocksize": result.config.blocksize,
                "requested_latency": result.config.latency,
            }
        ),
        "lifecycle": "independent-open-start-stop-close-v1",
        "clock": _json_snapshot(
            {
                "evidence_declared": selection.clock_evidence,
                "physical_clock_verified": False,
            }
        ),
        "conversion": _json_snapshot(asdict(result.transport)),
        "connection_id": setup.connection_id,
        "sample_rate_hz": _json_snapshot(selection.sample_rate_hz),
        "reported_timing": _json_snapshot(
            {
                "sample_rate_hz": result.reported_sample_rate_hz,
                "input_latency_s": result.reported_input_latency_s,
                "output_latency_s": result.reported_output_latency_s,
            }
        ),
        "context_method": "loopback-acquisition-context-v1",
    }
    path = {
        "input_mode": setup.input_mode,
        "input_gain": setup.input_gain,
        "output_gain": setup.output_gain,
        "dsp": setup.dsp,
    }
    return AcquisitionContext(
        block_id=block_id,
        stream_id=result.stream_id,
        configuration=tuple(configuration.items()),
        path=tuple(path.items()),
        restart_verified=False,
    )
