"""有限長録再の設定・操作・結果。音声backendをimportしない値の境界。

録音はコールバックから受け取った順序のまま保持する。API時刻や希望遅延で
標本を移動せず、成功・中断・欠損と、物理的な測定品質を区別する。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from threading import Event

import numpy as np

from pyrir._audio_models import (
    AudioInventory,
    AudioOperationCheck,
    AudioSelection,
    AudioTransport,
)
from pyrir._storage_models import Recording, StoredExcitation
from pyrir.config import _finite_real, _integer

_CLIPPING_CANDIDATE_FS = 10 ** (-0.1 / 20)
REPETITIONS_FLAG = "pyrir_repetitions_v1"


def _validate_repetitions(value: int) -> int:
    return _integer("repetitions", value, minimum=1)


def _trace_budget(config: AcquisitionConfig, repetitions: int) -> int:
    # 反復測定では各行のキー名を重複保存しない。時刻、標本位置、
    # 欠損や時刻の診断を含めた1件当たりの保存量を見積もる。
    return config.max_callback_records * (1024 if repetitions == 1 else 384)


@dataclass(frozen=True, slots=True, kw_only=True)
class AcquisitionConfig:
    """取得だけの設定。既定はホスト選択block・安定性を優先するhigh遅延。

    timeout_s=Noneは予定録再時間＋10秒の待機期限。native driver呼出しの
    強制終了は保証しない。memory_budget_bytesは管理配列・診断用の見積予算で、
    OS・driverを含むプロセス全体のRSS上限ではない。
    """

    blocksize: int = 0
    latency: str | float = "high"
    timeout_s: float | None = None
    max_callback_records: int = 10_000
    memory_budget_bytes: int = 256 * 2**20

    def __post_init__(self) -> None:
        for name, minimum in (
            ("blocksize", 0),
            ("max_callback_records", 1),
            ("memory_budget_bytes", 1),
        ):
            object.__setattr__(self, name, _integer(name, getattr(self, name), minimum=minimum))
        if isinstance(self.latency, str):
            if self.latency not in ("low", "high"):
                raise ValueError("latency must be low, high, or positive seconds")
        else:
            latency = _finite_real("latency", self.latency)
            if latency <= 0:
                raise ValueError("latency seconds must be positive")
            object.__setattr__(self, "latency", latency)
        if self.timeout_s is not None:
            timeout = _finite_real("timeout_s", self.timeout_s)
            if timeout <= 0:
                raise ValueError("timeout_s must be positive")
            object.__setattr__(self, "timeout_s", timeout)

    def to_dict(self) -> dict:
        return asdict(self)


class AcquisitionControl:
    """別スレッドからの停止要求。1回の取得ごとに新しく作る。

    request_stopは既に提出した出力をdrainして停止する要求で、所定長の正常
    完了とは別。cancelはabortを要求し、未再生の出力が破棄され得る。
    操作は要求を立てるだけで、呼出しスレッドからPortAudioを操作しない。
    """

    def __init__(self) -> None:
        self._stop = Event()
        self._cancel = Event()
        # GUIの校正中だけ、録再の待機側から出力へ渡した標本数を通知する。
        self._on_submitted: Callable[[int], None] | None = None

    def request_stop(self) -> None:
        self._stop.set()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()

    @property
    def cancel_requested(self) -> bool:
        return self._cancel.is_set()


@dataclass(frozen=True, slots=True)
class CallbackRecord:
    """1 callbackの配列位置と時刻報告。ADC/DACの同時性は認定しない。"""

    sequence: int
    sample_offset: int
    frames: int
    captured_offset: int
    captured_frames: int
    submitted_offset: int
    submitted_frames: int
    input_buffer_adc_time: float | None
    output_buffer_dac_time: float | None
    current_time: float | None
    flags: tuple[str, ...] = ()
    timing_issues: tuple[str, ...] = ()


CALLBACK_COLUMNS = tuple(field.name for field in fields(CallbackRecord))


@dataclass(frozen=True, slots=True)
class AcquisitionError:
    """発生段階を伴う公開backendエラー。例外を実行可能な形で保存しない。"""

    phase: str
    detail: AudioOperationCheck


@dataclass(frozen=True, slots=True, kw_only=True)
class AcquisitionResult:
    """1回の取得結果。失敗時も取得したprefixと予定励振を保持する。

    submitted_samplesはcallbackへ提出した数で、DACの再生済み数ではない。
    samples=Noneはstart前、空列はstart試行後に入力を得られなかった場合。
    完了した取得も共通クロック・SNR・アナログ非飽和の実測保証ではない。
    """

    excitation: StoredExcitation
    inventory: AudioInventory
    selection: AudioSelection
    config: AcquisitionConfig
    transport: AudioTransport
    outcome: str
    samples: np.ndarray | None
    submitted_samples: int
    callback_frames: int
    callbacks: tuple[CallbackRecord, ...]
    errors: tuple[AcquisitionError, ...]
    reasons: tuple[str, ...]
    stream_id: str
    start_requested_at: str | None
    finished_at: str
    start_attempted: bool
    stream_started: bool
    playback_completed: bool
    finished_callback_received: bool
    effective_timeout_s: float
    reported_sample_rate_hz: float | None = None
    reported_input_latency_s: float | None = None
    reported_output_latency_s: float | None = None
    repetitions: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "repetitions", _validate_repetitions(self.repetitions))
        if self.outcome not in ("completed", "stopped", "cancelled", "timed_out", "failed"):
            raise ValueError("unsupported acquisition outcome")
        for name in ("submitted_samples", "callback_frames"):
            object.__setattr__(self, name, _integer(name, getattr(self, name), minimum=0))
        for name in (
            "start_attempted",
            "stream_started",
            "playback_completed",
            "finished_callback_received",
        ):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be a bool")
        if self.stream_started and not self.start_attempted:
            raise ValueError("stream_started requires start_attempted")
        if self.samples is None and self.start_attempted:
            raise ValueError("start_attempted requires a sample array, possibly empty")
        if self.samples is not None and not self.start_attempted:
            raise ValueError("sample array requires start_attempted")
        for name, cls in (("callbacks", CallbackRecord), ("errors", AcquisitionError)):
            if type(getattr(self, name)) is not tuple or any(
                type(item) is not cls for item in getattr(self, name)
            ):
                raise TypeError(f"{name} must be a tuple of {cls.__name__}")
        if self.samples is not None:
            if type(self.samples) is not np.ndarray or self.samples.ndim != 1:
                raise TypeError("samples must be a plain one-dimensional ndarray or None")
            if self.samples.dtype != np.dtype("float32"):
                raise TypeError("acquired samples must have native float32 dtype")
            samples = np.array(self.samples, dtype=np.float32, order="C", copy=True)
            samples.flags.writeable = False
            object.__setattr__(self, "samples", samples)
        expected = self.expected_samples
        if not 0 <= self.submitted_samples <= expected or self.captured_samples > expected:
            raise ValueError("acquisition counters exceed the planned length")
        if self.outcome == "completed" and (
            self.errors
            or self.reasons
            or self.captured_samples != expected
            or self.submitted_samples != expected
            or not self.playback_completed
            or not self.finished_callback_received
            or not self.stream_started
            or self.reported_sample_rate_hz != self.selection.sample_rate_hz
            or self.selection.sample_rate_hz != self.excitation.measurement_config.sample_rate_hz
            or not self.callbacks
            or any(record.flags for record in self.callbacks)
            or sum(record.frames for record in self.callbacks) != self.callback_frames
            or sum(record.captured_frames for record in self.callbacks) != self.captured_samples
            or sum(record.submitted_frames for record in self.callbacks) != self.submitted_samples
            or self.samples is None
            or not np.all(np.isfinite(self.samples))
        ):
            raise ValueError("completed acquisition must be finite, full, drained and error-free")

    @property
    def expected_samples(self) -> int:
        return int(self.excitation.samples.size) * self.repetitions

    @property
    def captured_samples(self) -> int:
        return 0 if self.samples is None else int(self.samples.size)

    @property
    def status(self) -> str:
        return "valid" if self.outcome == "completed" else "invalid"

    @property
    def quality(self) -> tuple[dict, ...]:
        """後処理の品質通知。クリッピング候補だけで取得状態をinvalidへ変えない。"""
        if self.samples is None or not np.any(np.abs(self.samples) >= _CLIPPING_CANDIDATE_FS):
            return ()
        return (
            {
                "code": "input_clipping_candidate",
                "severity": "warning",
                "origin": "software",
                "message": (
                    "録音に−0.1 dBFS以上の値があります。クリッピング候補です。"
                    "アナログ段の非飽和やSNRを保証する検査ではありません。"
                ),
            },
        )

    def to_dict(self) -> dict:
        """配列を含まない診断。録音配列そのものはNPYへ保存する。"""
        report = {
            "format": "pyrir-acquisition",
            "schema_version": "1.0.0",
            "outcome": self.outcome,
            "status": self.status,
            "stream_id": self.stream_id,
            "inventory": self.inventory.to_dict(),
            "selection": self.selection.to_dict(),
            "config": self.config.to_dict(),
            "transport": asdict(self.transport),
            "expected_samples": self.expected_samples,
            "captured_samples": self.captured_samples,
            "submitted_samples": self.submitted_samples,
            "callback_frames": self.callback_frames,
            "callbacks": [asdict(item) for item in self.callbacks],
            "errors": [asdict(item) for item in self.errors],
            "reasons": list(self.reasons),
            "start_requested_at": self.start_requested_at,
            "finished_at": self.finished_at,
            "start_attempted": self.start_attempted,
            "stream_started": self.stream_started,
            "playback_completed": self.playback_completed,
            "finished_callback_received": self.finished_callback_received,
            "effective_timeout_s": self.effective_timeout_s,
            "reported_sample_rate_hz": self.reported_sample_rate_hz,
            "reported_input_latency_s": self.reported_input_latency_s,
            "reported_output_latency_s": self.reported_output_latency_s,
            "clock_status": "declared" if self.selection.clock_evidence else "unknown",
            "physical_clock_verified": False,
            "timing_reference": "unshifted_callback_array_counters",
            "captured_at_definition": "software_start_request_utc_not_adc_time",
        }
        # tupleをJSON配列へ明示変換する。全traceを文字列化して読み直す
        # 余分なコピーは避け、保存する場所でallow_nan=Falseを適用する。
        for record in report["callbacks"]:
            record["flags"] = list(record["flags"])
            record["timing_issues"] = list(record["timing_issues"])
        if self.repetitions > 1:
            # 長い録音でも先頭から末尾まで全件を残す。列名は1回だけ格納し、
            # 値の順序・時間の精度・フラグは単発時と同じにする。
            report.update(
                schema_version="1.1.0",
                repetitions=self.repetitions,
                period_samples=int(self.excitation.samples.size),
                callback_columns=list(CALLBACK_COLUMNS),
                callbacks=[
                    [record[key] for key in CALLBACK_COLUMNS] for record in report["callbacks"]
                ],
            )
        for error in report["errors"]:
            host = error["detail"]["host_error_info"]
            if host is not None:
                error["detail"]["host_error_info"] = list(host)
        return report

    def to_recording(self) -> Recording:
        """既存保存schemaの録音へ変換する。取得結果を再解析・修復しない。

        詳細診断は既存の文字列snapshot flagsの名前付きJSONとして保持する。
        contextは未指定のまま。校正用のゲイン・経路を推測して作らない。
        """
        completion = (
            "not_started"
            if self.samples is None
            else "complete"
            if self.captured_samples == self.expected_samples
            else "partial"
        )
        reasons = list(self.reasons)
        if self.status == "invalid" and not reasons:
            reasons.append(f"acquisition outcome: {self.outcome}")
        flags = {
            "pyrir_acquisition_v1": json.dumps(
                self.to_dict(), ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        }
        if self.repetitions > 1:
            # 品質診断が全callbackを展開せずに励振と取得の長さを照合できるようにする。
            flags[REPETITIONS_FLAG] = str(self.repetitions)
        return Recording(
            samples=self.samples,
            sample_rate_hz=self.selection.sample_rate_hz,
            excitation=self.excitation,
            acquisition={
                "status": self.status,
                "completion": completion,
                "expected_samples": self.expected_samples,
                "captured_at": self.start_requested_at,
                "source_dtype": None if self.samples is None else self.samples.dtype.str,
                "encoding": "float32_fs",
                "context": None,
                "reasons": reasons,
                "flags": flags,
            },
            quality=self.quality,
        )
