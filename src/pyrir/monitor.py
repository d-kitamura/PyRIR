"""測定前の連続レベル確認。録音・校正・ファイル保存・画面描画は行わない。

全二重streamの入力と、アプリが同じcallbackで渡した出力を別々に集計する。
ADCとDACでの物理的な同時性や再生完了を示す値ではない。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from threading import Event

import numpy as np

from pyrir import audio_devices
from pyrir._acquisition_models import _CLIPPING_CANDIDATE_FS
from pyrir._audio_models import (
    AudioBackendError,
    AudioConfigurationError,
    AudioInventory,
    AudioSelection,
)
from pyrir._storage_models import StoredExcitation
from pyrir.acquisition import (
    _POLL_INTERVAL_S,
    AcquisitionConfig,
    AcquisitionControl,
    _excitation_snapshot,
    _open_stream,
    _StreamProperties,
    _validate_excitation_layout,
)
from pyrir.config import _sample_count
from pyrir.levels import signal_levels

__all__ = ["monitor_levels"]

_STALL_TIMEOUT_S = 2.0


def _stopping(control: AcquisitionControl) -> bool:
    return control.cancel_requested or control.stop_requested


def _prepare(
    selection: AudioSelection,
    config: AcquisitionConfig,
    excitation: StoredExcitation | None,
) -> tuple[int, int, np.ndarray | None]:
    """10窓分または固定block＋1窓分を循環利用し、時間に比例する確保を避ける。"""
    window = max(1, _sample_count("monitor window", 0.1, selection.sample_rate_hz))
    capacity = window * max(10, (config.blocksize + window - 1) // window + 1)
    if excitation is not None:
        if type(excitation) is not StoredExcitation:
            raise TypeError("excitation must be StoredExcitation or None")
        _validate_excitation_layout(excitation, selection)
    length = 0 if excitation is None else excitation.samples.size
    # 実励振と検査用の配列、入出力float32・検査用bool、1窓の集計作業領域。
    required = 16 * length + 9 * capacity + 32 * window
    if required > config.memory_budget_bytes:
        raise MemoryError(f"モニターに必要な推定メモリ（{required} byte）が予算を超えています。")
    signal = None
    if excitation is not None:
        signal = _excitation_snapshot(excitation).samples
        if length < window:
            # 短い周期でもcallback内のコピー回数を抑える。整数周期だけを複製する。
            signal = np.tile(signal, (window + length - 1) // length)
    return window, capacity, signal


def _summary(samples: np.ndarray | None, previous: dict) -> dict:
    """直近の1窓と、開始からの最大値・クリッピング候補標本数を分ける。"""
    levels = signal_levels(samples)
    maximum = previous.get("max_peak_dbfs")
    peak = levels["peak_dbfs"]
    if peak is not None and (maximum is None or peak > maximum):
        maximum = peak
    count = previous.get("clip_count", 0)
    if samples is not None:
        # 有限録再と同じく、実標本のfloat32で両極性を含めて境界値以上を数える。
        count += int(np.count_nonzero(np.abs(samples) >= np.float32(_CLIPPING_CANDIDATE_FS)))
    return {
        "state": levels["state"],
        "peak_dbfs": peak,
        "rms_dbfs": levels["rms_dbfs"],
        "max_peak_dbfs": maximum,
        "clip_count": count,
    }


def _initial_report() -> dict:
    return {
        "phase": "monitor",
        "frames": 0,
        "input": _summary(None, {}),
        "output": _summary(None, {}),
    }


class _MonitorBuffer:
    """単一書き手・単一読み手。処理待ちの標本を上書きせず、満杯なら停止する。"""

    def __init__(self, window, capacity, signal, transport, control, backend):
        self.window = window
        self.capacity = capacity
        self.signal = signal
        self.transport = transport
        self.control = control
        self.backend = backend
        self.samples = np.empty((2, capacity), dtype=np.float32)
        self.finite = np.empty(capacity, dtype=np.bool_)
        self.written = 0
        self.read = 0
        self.error = None
        self.report = _initial_report()

    def __call__(self, indata, outdata, frames, time_info, status):
        """音声側では待機・レベル計算・進捗通知・機器操作を行わない。"""
        try:
            # 停止通知後、制御側がstreamを止めるまでに来るcallbackも必ず無音。
            outdata.fill(0)
            if _stopping(self.control) or self.error is not None:
                return
            if status:
                raise AudioBackendError("録再に欠損または予期しない初期化信号を検出しました。")
            if isinstance(frames, bool) or not isinstance(frames, (int, np.integer)) or frames <= 0:
                raise AudioBackendError("音声ブロックの長さが不正です。")
            frames = int(frames)
            for data, channels in (
                (indata, self.transport.input_stream_channels),
                (outdata, self.transport.output_stream_channels),
            ):
                if data.shape != (frames, channels) or data.dtype != np.float32:
                    raise AudioBackendError("音声ブロックの形状または型が不正です。")
            if frames > self.capacity - (self.written - self.read):
                raise AudioBackendError("レベルの集計が録再に追いつきませんでした。")
            source = indata[:, self.transport.input_buffer_channel]
            target = outdata[:, self.transport.output_buffer_channel]
            if not np.isfinite(source, out=self.finite[:frames]).all():
                raise AudioBackendError("録音に非有限値（NaN・Inf）が含まれます。")
            if self.signal is not None:
                # 前後無音を含めた実励振全長を周期とする。入力を出力へ返さない。
                offset = 0
                while offset < frames:
                    start = (self.written + offset) % self.signal.size
                    count = min(frames - offset, self.signal.size - start)
                    target[offset : offset + count] = self.signal[start : start + count]
                    offset += count

            offset = 0
            while offset < frames:
                start = (self.written + offset) % self.capacity
                count = min(frames - offset, self.capacity - start)
                self.samples[0, start : start + count] = source[offset : offset + count]
                self.samples[1, start : start + count] = target[offset : offset + count]
                offset += count
            # NumPyのコピー中に制御側が走っても、未完成部分は公開しない。
            self.written += frames
        except BaseException as exc:
            # sounddeviceはcallbackの例外を制御側へ転送しないため自分で渡す。
            self.error = exc
            try:
                outdata.fill(0)
            except BaseException:
                pass
            raise self.backend.CallbackAbort from None

    def check(self) -> None:
        if self.error is not None:
            raise AudioBackendError(
                f"レベルモニターの録再を中断しました。{self.error}"
            ) from self.error

    def consume(self) -> None:
        """容量は窓長の整数倍。停止後の最後の1回だけ端数を許す。"""
        start = self.read % self.capacity
        count = min(self.window, self.written - self.read)
        received, submitted = self.samples[:, start : start + count]
        self.report = {
            "phase": "monitor",
            "frames": self.read + count,
            "input": _summary(received, self.report["input"]),
            "output": _summary(submitted, self.report["output"]),
        }
        # 集計を終えた範囲だけ、次のcallbackによる再利用を許す。
        self.read += count

    def watch(
        self, stream, finished: Event, timeout: float, progress: Callable[[dict], None]
    ) -> None:
        """応答期限は最後の標本到着から測る。モニター全体の実行時間は制限しない。"""
        observed = 0
        deadline = time.monotonic() + timeout
        while not _stopping(self.control):
            self.check()
            if finished.is_set() or stream.active is not True:
                self.check()
                raise AudioBackendError("音声ストリームが予期せず終了しました。")
            now = time.monotonic()
            if self.written != observed:
                observed = self.written
                deadline = now + timeout
            if now >= deadline:
                raise TimeoutError("音声データが届かないためモニターを停止しました。")
            if self.written - self.read >= self.window:
                self.consume()
                progress(deepcopy(self.report))
            else:
                finished.wait(min(_POLL_INTERVAL_S, deadline - now))


def monitor_levels(
    inventory: AudioInventory,
    selection: AudioSelection,
    *,
    excitation: StoredExcitation | None = None,
    config: AcquisitionConfig | None = None,
    enable_asio: bool = False,
    control: AcquisitionControl | None = None,
    progress: Callable[[dict], None],
    on_startup: Callable[[str], None] | None = None,
) -> dict:
    """明示停止まで連続監視する。既定は無音、励振を渡すと選択出力で反復再生する。

    progressは呼出しスレッドで約100 msの非重複窓ごとに呼ぶ。処理を長く止めると
    バッファ不足で監視を中断する。入力と提出出力のpeak/RMSは1 FS基準のdBFS。
    ゼロはstate="zero"、未取得は"missing"とし、対応するdB値はNoneとする。
    on_startupを指定すると同じスレッドで機器確認（devices）、接続（open）、
    入出力開始（start）、初回集計待ち（samples）に入るときに通知する。
    ASIOでは機器一覧を照合した後、実際に使う入出力を同時に開いて形式を確かめる。

    別スレッドやprogressからcontrol.cancel()で即時停止要求、request_stop()で
    提出済み出力の再生を待つ停止要求を出す。終了時は機器を閉じて末尾端数まで
    集計した最終報告を返す。異常時は例外。timeout_s（既定2秒）は標本の途絶に
    対する期限で、ドライバ操作の強制終了を保証しない。callback履歴は作らない。
    """
    config = AcquisitionConfig() if config is None else config
    control = AcquisitionControl() if control is None else control
    for value, cls, name in (
        (inventory, AudioInventory, "inventory"),
        (selection, AudioSelection, "selection"),
        (config, AcquisitionConfig, "config"),
        (control, AcquisitionControl, "control"),
        (enable_asio, bool, "enable_asio"),
    ):
        if type(value) is not cls:
            raise TypeError(f"{name} must be {cls.__name__}")
    if not callable(progress):
        raise TypeError("progress must be callable")
    if on_startup is not None and not callable(on_startup):
        raise TypeError("on_startup must be callable or None")
    if selection.clock_evidence is None:
        raise AudioConfigurationError("同じ機器・共通クロックの入出力を確認してください。")

    def begin_stage(stage: str) -> bool:
        # 通知中にも停止要求が届く。次の機器操作に進む直前に再確認する。
        if on_startup is not None and not _stopping(control):
            on_startup(stage)
        return not _stopping(control)

    window, capacity, signal = _prepare(selection, config, excitation)
    if not begin_stage("devices"):
        return _initial_report()
    backend, _, transport, extras = audio_devices._prepare_device_settings(
        inventory, selection, enable_asio=enable_asio
    )
    # ASIOでは片方向の形式照会ごとにドライバの読込みと解放が起こり得る。
    # 実際に使う全二重ストリームを未開始で開き、報告値を検査してから開始する。
    # ASIO対応DLLで他の方式を使う場合と区別する。ch 1のselectorは0。
    asio = transport.input_asio_selector is not None
    if not asio:
        checks = audio_devices._check_individual_formats(backend, selection, transport, extras)
        for direction, result in zip(("入力", "出力"), checks, strict=True):
            if result.status != "passed":
                raise AudioBackendError(f"{direction}形式の確認に失敗しました。{result.message}")
    transport = replace(transport, blocksize=config.blocksize, requested_latency=config.latency)
    buffer = _MonitorBuffer(window, capacity, signal, transport, control, backend)
    finished = Event()
    if not begin_stage("open"):
        return buffer.report
    try:
        stream = _open_stream(backend, selection, transport, extras, buffer, finished.set)
    except backend.PortAudioError as exc:
        if not asio:
            raise
        raise AudioBackendError(
            "ASIOの入出力を同時に開けませんでした。「接続」画面の「接続テスト」で"
            f"入力と出力を個別に確認してください。\n{exc}"
        ) from exc
    try:
        _StreamProperties().read(stream, selection.sample_rate_hz)
        if begin_stage("start"):
            drained = False
            try:
                stream.start()
                if begin_stage("samples"):
                    buffer.watch(stream, finished, config.timeout_s or _STALL_TIMEOUT_S, progress)
                if not control.cancel_requested:
                    stream.stop(ignore_errors=False)
                    drained = True
            finally:
                if not drained:
                    # 開始や進捗通知に失敗しても、次のcallbackから反復を止める。
                    control.cancel()
                    stream.abort(ignore_errors=False)
    finally:
        stream.close(ignore_errors=False)
    buffer.check()
    while buffer.read < buffer.written:
        buffer.consume()
    return buffer.report
