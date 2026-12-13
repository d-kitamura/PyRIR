"""準備済みの有限長励振を同じstreamで録再する取得層。

開始はacquireを明示的に呼んだ場合だけ行う。IR推定・校正・平均は上位層で扱う。
途中の入力、callbackの取得順、失敗とcleanupの結果を保持する。
"""

from __future__ import annotations

import json
import math
import time
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from threading import Event

import numpy as np

from pyrir import audio_devices
from pyrir._acquisition_callback import _CallbackState
from pyrir._acquisition_models import (
    AcquisitionConfig,
    AcquisitionControl,
    AcquisitionError,
    AcquisitionResult,
    CallbackRecord,
    _trace_budget,
    _validate_repetitions,
)
from pyrir._audio_models import (
    AudioBackendError,
    AudioConfigurationError,
    AudioInventory,
    AudioSelection,
)
from pyrir._storage_models import StoredExcitation
from pyrir.config import _finite_real

__all__ = [
    "AcquisitionConfig",
    "AcquisitionControl",
    "AcquisitionError",
    "AcquisitionResult",
    "CallbackRecord",
    "acquire",
]

_POLL_INTERVAL_S = 0.01


def _utc_now():
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _validate_excitation_layout(excitation, selection):
    """測定とモニターで同じ実波形を扱う。長さやレートの自動補正はしない。"""
    if selection.sample_rate_hz != excitation.measurement_config.sample_rate_hz:
        raise AudioConfigurationError("selection sample rate differs from excitation sample rate")
    counts = excitation.measurement_config.sample_counts()
    if excitation.sample_counts != counts:
        raise ValueError("excitation sample_counts differ from measurement_config")
    samples = excitation.samples
    if (
        type(samples) is not np.ndarray
        or samples.dtype != np.dtype(np.float32)
        or samples.ndim != 1
        or samples.size != counts.total_samples
        or samples.size == 0
    ):
        raise ValueError(
            "excitation must be native float32 with exactly the configured sample count"
        )


def _excitation_snapshot(excitation):
    # 元オブジェクトのreadonly属性を呼出し側が解除しても、再生中の参照と
    # 保存される励振が異ならないよう、実行ごとの独立コピーを所有する。
    snapshot = StoredExcitation(
        excitation.samples,
        excitation.measurement_config,
        excitation.source,
        excitation.sample_counts,
    )
    # 外部配列の検査とcopyの間の変更も、再生を開始する前に検出する。
    if not np.all(np.isfinite(snapshot.samples)) or np.any(np.abs(snapshot.samples) > 1):
        raise ValueError("excitation changed to nonfinite/out-of-range samples while copying")
    return snapshot


def _open_stream(backend, selection, transport, extras, callback, finished_callback):
    """有限録再とモニターのデジタル信号経路・開き方を共通にする。"""
    return backend.Stream(
        device=(selection.input_device, selection.output_device),
        channels=(transport.input_stream_channels, transport.output_stream_channels),
        samplerate=selection.sample_rate_hz,
        dtype="float32",
        extra_settings=extras,
        blocksize=transport.blocksize,
        latency=transport.requested_latency,
        callback=callback,
        finished_callback=finished_callback,
        clip_off=transport.clip_off,
        dither_off=transport.dither_off,
        never_drop_input=False,
        prime_output_buffers_using_stream_callback=False,
    )


@dataclass
class _StreamProperties:
    """開始直前に検査する。途中で失敗した場合も取得済みの報告値を残す。"""

    reported_rate: float | None = None
    input_latency: float | None = None
    output_latency: float | None = None

    def read(self, stream, expected_rate):
        active = stream.active
        if type(active) is not bool or active:
            raise AudioBackendError("stream must be inactive before explicit start")
        self.reported_rate = _finite_real("reported samplerate", stream.samplerate)
        if self.reported_rate != expected_rate:
            raise AudioBackendError("stream reports a different samplerate than requested")
        latency = stream.latency
        if not isinstance(latency, (tuple, list)) or len(latency) != 2:
            raise AudioBackendError("stream latency must report both directions")
        self.input_latency = _finite_real("reported input latency", latency[0])
        self.output_latency = _finite_real("reported output latency", latency[1])
        if self.input_latency < 0 or self.output_latency < 0:
            raise AudioBackendError("stream reports a negative latency")


def _validate_request(
    excitation, inventory, selection, config, control, enable_asio, repetitions=1
):
    """機器へ触れる前に、型・実波形・選択・管理領域の予算を検査する。"""
    for value, cls, name in (
        (excitation, StoredExcitation, "excitation"),
        (inventory, AudioInventory, "inventory"),
        (selection, AudioSelection, "selection"),
        (config, AcquisitionConfig, "config"),
        (control, AcquisitionControl, "control"),
    ):
        if type(value) is not cls:
            raise TypeError(f"{name} must be {cls.__name__}")
    if type(enable_asio) is not bool:
        raise TypeError("enable_asio must be a bool")
    if selection.clock_evidence is None:
        raise AudioConfigurationError(
            "acquisition requires declared same-interface/common-clock evidence"
        )
    _validate_excitation_layout(excitation, selection)
    samples = excitation.samples
    total_samples = samples.size * _validate_repetitions(repetitions)
    # 予算を増やしても、連続した1本の配列のbyte数はnp.intpを超えられない。
    # 巨大な整数をメッセージ用に10進変換する前に、実行不能な要求を退ける。
    if total_samples > np.iinfo(np.intp).max // samples.itemsize:
        raise MemoryError("acquisition managed bytes exceed the maximum array size")
    if config.blocksize:
        required_callbacks = (total_samples + config.blocksize - 1) // config.blocksize
        if required_callbacks > config.max_callback_records:
            raise ValueError(
                "max_callback_records is too small for the requested fixed blocksize "
                f"and planned length; at least {required_callbacks} records are required"
            )
    # コピー・取得列・結果列と、callback traceの後処理を含む管理領域の
    # 保守的な見積り。PortAudio／OSのネイティブ領域やRSSの上限ではない。
    required_bytes = total_samples * 16 + config.max_callback_records * 4096
    if required_bytes > config.memory_budget_bytes:
        raise MemoryError(
            f"acquisition requires an estimated {required_bytes} managed bytes; "
            f"budget is {config.memory_budget_bytes}"
        )
    if not np.all(np.isfinite(samples)) or np.any(np.abs(samples) > 1):
        raise ValueError("excitation must contain finite samples in [-1, 1] FS")
    # callback traceは既存Recordingの文字列snapshotへJSONとして保存する。
    # manifest上限16 MiBへ収まらない設定を、録再が終わってから発見しない。
    # 二重JSONの既知metadataの実サイズ、callback診断の記録形式ごとの見積り、
    # その他のrecord等4 MiBを見込む。任意長のnative例外文までは保証しない。
    metadata = {
        "inventory": inventory.to_dict(),
        "selection": selection.to_dict(),
        "config": config.to_dict(),
        "measurement": asdict(excitation.measurement_config),
    }
    metadata_json = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
    metadata_bytes = len(json.dumps(metadata_json, ensure_ascii=True).encode("utf-8"))
    estimated_manifest = 4 * 2**20 + metadata_bytes + _trace_budget(config, repetitions)
    if estimated_manifest > 16 * 2**20:
        raise MemoryError(
            f"acquisition trace metadata requires an estimated {estimated_manifest} bytes; "
            "manifest limit is 16777216 bytes; reduce max_callback_records"
        )
    timeout = config.timeout_s
    if timeout is None:
        timeout = total_samples / selection.sample_rate_hz + 10.0
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("effective acquisition timeout must be finite and positive")
    transport = replace(
        audio_devices._transport(inventory, selection),
        blocksize=config.blocksize,
        requested_latency=config.latency,
    )
    return transport, float(timeout)


class _AcquisitionRun:
    """制御スレッドの運用状態。返却時に公開の不変結果へ写す。"""

    def __init__(
        self, excitation, inventory, selection, config, control, transport, timeout, repetitions
    ):
        self.excitation = excitation
        self.repetitions = repetitions
        self.inventory = inventory
        self.selection = selection
        self.config = config
        self.control = control
        self.transport = transport
        self.timeout = timeout
        # 実際のfloat32列を前後無音ごと複製する。周期の境界がcallbackの
        # 途中に来ても無音や欠落を挟まず、開始・終了処理は一度だけ行う。
        output = excitation.samples
        if repetitions > 1:
            output = np.tile(output, repetitions)
        self.state = _CallbackState(
            output,
            transport,
            selection.sample_rate_hz,
            config.max_callback_records,
            control,
        )
        self.finished = Event()
        self.finished_when = None
        self.stream_id = str(uuid.uuid4())
        self.start_requested_at = None
        self.start_attempted = False
        self.stream_started = False
        self.outcome = "failed"
        self.reasons = []
        self.errors = []
        self.properties = _StreamProperties()
        self.playback_completed = False

    def finished_callback(self):
        self.finished_when = time.monotonic()
        self.finished.set()

    def error(self, phase, error):
        self.errors.append(AcquisitionError(phase=phase, detail=audio_devices._failure(error)))
        self.reasons.append(f"{phase}_error")
        self.outcome = "failed"

    def requested_end(self):
        if self.control.cancel_requested:
            return "cancelled"
        if self.control.stop_requested:
            return "stopped"
        return None

    def result(self):
        state = self.state
        if state.exception is not None:
            self.error("callback", state.exception)
        for record in range(state.records):
            for index, name in enumerate(
                (
                    "input_underflow",
                    "input_overflow",
                    "output_underflow",
                    "output_overflow",
                )
            ):
                if state.flag_bits[record] & (1 << index):
                    self.reasons.append(name)
        samples = state.recording[: state.captured] if self.start_attempted else None
        if samples is not None and not np.all(np.isfinite(samples)):
            self.reasons.append("nonfinite_input")
            self.outcome = "failed"
        if self.outcome != "completed" and not self.reasons:
            self.reasons.append(self.outcome)
        return AcquisitionResult(
            excitation=self.excitation,
            repetitions=self.repetitions,
            inventory=self.inventory,
            selection=self.selection,
            config=self.config,
            transport=self.transport,
            outcome=self.outcome,
            samples=samples,
            submitted_samples=state.submitted,
            callback_frames=state.total_frames,
            callbacks=state.callback_records(),
            errors=tuple(self.errors),
            reasons=tuple(dict.fromkeys(self.reasons)),
            stream_id=self.stream_id,
            start_requested_at=self.start_requested_at,
            finished_at=_utc_now(),
            start_attempted=self.start_attempted,
            stream_started=self.stream_started,
            playback_completed=self.playback_completed,
            finished_callback_received=self.finished.is_set(),
            effective_timeout_s=self.timeout,
            reported_sample_rate_hz=self.properties.reported_rate,
            reported_input_latency_s=self.properties.input_latency,
            reported_output_latency_s=self.properties.output_latency,
        )

    def wait(self, stream, deadline):
        """callback待ちとdrain待ちだけを制限する。native APIの中断保証ではない。"""
        state = self.state
        waiting_for_inactive = False
        on_submitted = self.control._on_submitted
        last_submitted = 0
        while True:
            if self.control.cancel_requested:
                self.outcome = "cancelled"
                return
            if state.termination not in (None, "completed", "stopped"):
                self.reasons.append(state.termination)
                return
            # 終了通知を先に読む。標本数の読取り直後に終了しても、次の周回で
            # 最後の出力を拾える。進捗通知や通信は音声callbackに持ち込まない。
            finished = self.finished.is_set()
            if on_submitted is not None and (submitted := state.submitted) > last_submitted:
                last_submitted = submitted
                on_submitted(submitted)
                if self.control.cancel_requested:
                    self.outcome = "cancelled"
                    return
            if finished:
                if self.finished_when > deadline:
                    self.outcome = "timed_out"
                    return
                if state.termination not in ("completed", "stopped"):
                    self.reasons.append("unexpected_stream_finish")
                    return
                active = stream.active
                if type(active) is not bool:
                    raise AudioBackendError("stream.active must report a bool")
                # WASAPI等では終了通知が先に届き、その後でactiveが下がる。
                # 通知済みのEvent.wait()は即座に戻るので、再照会は間隔を空ける。
                now = time.monotonic()
                if (active or waiting_for_inactive) and now >= deadline:
                    self.outcome = "timed_out"
                    self.reasons.append("stream_active_after_finished")
                    return
                if active:
                    waiting_for_inactive = True
                    time.sleep(min(_POLL_INTERVAL_S, deadline - now))
                    continue
                self.outcome = "stopped" if self.control.stop_requested else state.termination
                self.playback_completed = True
                return
            now = time.monotonic()
            if now >= deadline:
                self.outcome = "timed_out"
                return
            active = stream.active
            if type(active) is not bool:
                raise AudioBackendError("stream.active must report a bool")
            if not active and state.termination is None:
                self.reasons.append("unexpected_inactive_stream")
                return
            # request_stopはcallback境界でCallbackStopへ変換する。callbackが
            # 来なくなった場合も、無期限に待たず上のdeadlineで終了する。
            self.finished.wait(min(_POLL_INTERVAL_S, deadline - now))


def acquire(
    excitation: StoredExcitation,
    inventory: AudioInventory,
    selection: AudioSelection,
    *,
    config: AcquisitionConfig | None = None,
    control: AcquisitionControl | None = None,
    enable_asio: bool = False,
    repetitions: int = 1,
) -> AcquisitionResult:
    """実float32励振を指定回数再生し、同じ総長の入力を取得する。

    既定は1回。反復しても開くstreamは1つで、excitationは常に1周期分、
    取得結果のsamplesは平均前の連続列。診断容量・待機期限は全体に適用する。

    API呼出しは録再を開始する。全chの出力をゼロにし、明示した1chだけに
    励振を出す。cancelはabort、request_stopはcallback境界で正常停止し、
    どちらも通常の測定成功とはしない。部分列を無音で補って成功にしない。

    型・設定・資源・古い一覧は開始前の例外。open/start/callback/cleanup
    等の運用エラーはAcquisitionResultへ保存する。タイムアウトはcallback
    待ちとdrain待ちに適用し、ハングしたnativeドライバ呼出しの強制中断を
    保証しない。PortAudioはこの関数の呼出し時だけ遅延読込みする。
    """
    config = AcquisitionConfig() if config is None else config
    control = AcquisitionControl() if control is None else control
    repetitions = _validate_repetitions(repetitions)
    transport, timeout = _validate_request(
        excitation, inventory, selection, config, control, enable_asio, repetitions
    )
    snapshot = _excitation_snapshot(excitation)
    run = _AcquisitionRun(
        snapshot, inventory, selection, config, control, transport, timeout, repetitions
    )
    requested = run.requested_end()
    if requested is not None:
        run.outcome = requested
        return run.result()
    try:
        check = audio_devices.check_audio_configuration(
            inventory, selection, enable_asio=enable_asio
        )
        run.inventory = check.inventory
        for direction in ("input", "output"):
            operation = getattr(check, f"individual_{direction}")
            if operation.status != "passed":
                run.errors.append(AcquisitionError(phase=f"check_{direction}", detail=operation))
                run.reasons.append(f"check_{direction}_failed")
        if run.errors:
            return run.result()
        backend = audio_devices._load_sounddevice(enable_asio=enable_asio)
        extras = audio_devices._extra_settings(backend, run.inventory, selection, transport)
        run.state.backend = backend
    except AudioConfigurationError:
        raise
    except Exception as exc:
        run.error("prepare", exc)
        return run.result()

    stream = None
    phase = "open"
    try:
        requested = run.requested_end()
        if requested is not None:
            run.outcome = requested
        else:
            stream = _open_stream(
                backend, selection, transport, extras, run.state, run.finished_callback
            )
            phase = "properties"
            run.properties.read(stream, selection.sample_rate_hz)
            requested = run.requested_end()
            if requested is not None:
                run.outcome = requested
            else:
                phase = "start"
                run.start_requested_at = _utc_now()
                run.start_attempted = True
                deadline = time.monotonic() + timeout
                stream.start()
                run.stream_started = True
                phase = "wait"
                run.wait(stream, deadline)
    except KeyboardInterrupt:
        control.cancel()
        run.outcome = "cancelled"
        run.reasons.append("keyboard_interrupt")
    except Exception as exc:
        run.error(phase, exc)
    finally:
        if stream is not None:
            try:
                if run.start_attempted:
                    normal = run.outcome in ("completed", "stopped") and run.playback_completed
                    if not normal:
                        # abort/close自体が失敗しても、次のcallbackに励振を
                        # 出し続けさせない。要求は取得結果のoutcomeと別に保持。
                        control.cancel()
                    try:
                        if normal:
                            # 自然終了後のinactiveとstoppedの関係はhost APIによる。
                            # WASAPIで停止済みのstreamを再度stopするとエラーになる。
                            stopped = stream.stopped
                            if type(stopped) is not bool:
                                raise AudioBackendError("stream.stopped must report a bool")
                            if not stopped:
                                stream.stop(ignore_errors=False)
                        else:
                            stream.abort(ignore_errors=False)
                    except (Exception, KeyboardInterrupt) as exc:
                        control.cancel()
                        run.error("stop" if normal else "abort", exc)
                        if normal:
                            try:
                                stream.abort(ignore_errors=False)
                            except (Exception, KeyboardInterrupt) as abort_error:
                                run.error("abort", abort_error)
            finally:
                # cleanup中のCtrl+Cでもcloseを試み、後始末の失敗を捨てない。
                try:
                    stream.close(ignore_errors=False)
                except (Exception, KeyboardInterrupt) as exc:
                    control.cancel()
                    run.error("close", exc)
    return run.result()
