"""有限録再のcallback。配列と診断領域は開始前に確保する。

callbackではファイルI/O・解析・PortAudioの制御APIを呼ばない。ADC/DAC
時刻の精度を仮定せず、標本の取得順と提出順をそのまま残す。
"""

from __future__ import annotations

import math

import numpy as np

from pyrir._acquisition_models import CallbackRecord

_FLAG_NAMES = (
    "input_underflow",
    "input_overflow",
    "output_underflow",
    "output_overflow",
    "priming_output",
)
_TIME_NAMES = ("inputBufferAdcTime", "outputBufferDacTime", "currentTime")
_TIME_ISSUES = ("unavailable", "nonfinite", "zero", "discontinuous")


class _CallbackState:
    """一つのstreamに属する可変状態。制御スレッドは終了後に配列を読む。

    trace容量を超えた場合は黙って古い診断を捨てず、取得を無効として止める。
    停止／中断が観測されたcallbackの出力も、常に最初に全chを無音にする。
    """

    def __init__(self, output, transport, sample_rate_hz, capacity, control):
        self.output = output
        self.transport = transport
        self.sample_rate_hz = sample_rate_hz
        self.control = control
        self.capacity = capacity
        self.recording = np.empty(output.size, dtype=np.float32)
        # offset, frames, captured offset/count, submitted offset/count。
        self.counts = np.zeros((capacity, 6), dtype=np.int64)
        self.times = np.full((capacity, 3), np.nan, dtype=np.float64)
        self.flag_bits = np.zeros(capacity, dtype=np.uint8)
        self.time_issue_bits = np.zeros(capacity, dtype=np.uint16)
        self.records = 0
        self.captured = 0
        self.submitted = 0
        self.total_frames = 0
        self.termination = None
        self.exception = None
        self.backend = None

    def _times(self, time_info, row, frames):
        """時刻の異常は診断だけに残す。音声の欠損flagとは別の情報。"""
        for column, name in enumerate(_TIME_NAMES):
            shift = column * len(_TIME_ISSUES)
            try:
                raw = getattr(time_info, name)
                if isinstance(raw, bool):
                    raise TypeError("boolean timestamp")
                value = float(raw)
            except Exception:
                self.time_issue_bits[row] |= 1 << shift
                continue
            if not math.isfinite(value):
                self.time_issue_bits[row] |= 2 << shift
                continue
            self.times[row, column] = value
            if value == 0:
                self.time_issue_bits[row] |= 4 << shift
            if row:
                previous = float(self.times[row - 1, column])
                if not math.isfinite(previous):
                    continue
                if column < 2:
                    # 極端なAPI時刻の差でもNumPyのoverflow警告を音声取得
                    # 失敗へ変えない。Python floatの差がinfなら不連続診断。
                    expected = previous + int(self.counts[row - 1, 1]) / self.sample_rate_hz
                    discontinuous = abs(value - expected) > max(1 / self.sample_rate_hz, 1e-9)
                else:
                    # callback実行間隔は可変なので、currentTimeは逆行だけを記録。
                    discontinuous = value < previous
                if discontinuous:
                    self.time_issue_bits[row] |= 8 << shift

    def __call__(self, indata, outdata, frames, time_info, status):
        backend = self.backend
        row = None
        try:
            # PortAudioが渡す出力メモリは未初期化。部分block・未選択ch・
            # 異常終了のすべてで、前回の値を再送しない。
            outdata.fill(0)
            if isinstance(frames, bool) or not isinstance(frames, (int, np.integer)) or frames <= 0:
                raise ValueError("callback frames must be a positive integer")
            if self.records == self.capacity:
                self.total_frames += int(frames)
                self.termination = "trace_capacity_exceeded"
                raise backend.CallbackAbort
            row = self.records
            self.counts[row] = (
                self.total_frames,
                frames,
                self.captured,
                0,
                self.submitted,
                0,
            )
            self.total_frames += int(frames)
            self._times(time_info, row, frames)
            bits = 0
            for index, name in enumerate(_FLAG_NAMES):
                if getattr(status, name):
                    bits |= 1 << index
            self.flag_bits[row] = bits

            for buffer, channels, name in (
                (indata, self.transport.input_stream_channels, "input"),
                (outdata, self.transport.output_stream_channels, "output"),
            ):
                if (
                    type(buffer) is not np.ndarray
                    or buffer.dtype != np.dtype(np.float32)
                    or buffer.shape != (frames, channels)
                ):
                    raise ValueError(f"unexpected {name} callback buffer shape or dtype")
            if self.control.cancel_requested:
                self.termination = "cancelled"
                raise backend.CallbackAbort
            if self.control.stop_requested:
                self.termination = "stopped"
                raise backend.CallbackStop
            if bits & (1 << 4):
                # callbackによるprimeは明示的にoff。想定外のprime入力を
                # 実ADC取得列としてカウントせず、条件不成立として残す。
                self.termination = "unexpected_priming_output"
                raise backend.CallbackAbort

            count = min(frames, self.output.size - self.captured)
            if count:
                start = self.captured
                self.recording[start : start + count] = indata[
                    :count, self.transport.input_buffer_channel
                ]
                self.captured += count
                self.counts[row, 3] = count
            if bits:
                # flagの位置・欠落量を推測して穴埋めしない。返された入力は
                # 原データとして保持し、このblockの励振は提出せずabortする。
                self.termination = "audio_dropout"
                raise backend.CallbackAbort

            count = min(frames, self.output.size - self.submitted)
            if count:
                start = self.submitted
                outdata[:count, self.transport.output_buffer_channel] = self.output[
                    start : start + count
                ]
                self.submitted += count
                self.counts[row, 5] = count
            if self.captured == self.output.size and self.submitted == self.output.size:
                # CallbackStopは出力をdrainする。成功確定は制御側がfinished
                # 通知と非active状態を確認し、stop/closeした後に行う。
                self.termination = "completed"
                raise backend.CallbackStop
        except (backend.CallbackStop, backend.CallbackAbort):
            raise
        except BaseException as exc:
            # sounddeviceはcallback例外を呼出し元へ再送出しないため保存する。
            # 例外文字列化やJSON化は制御スレッドで行う。
            self.exception = exc
            self.termination = "callback_error"
            try:
                outdata.fill(0)
            except BaseException:
                pass
            raise backend.CallbackAbort from None
        finally:
            if row is not None:
                # native cleanupが失敗してcallbackがまだ終了中でも、制御側が
                # 未完成のtrace行を既存の完成行として読まないよう最後に公開。
                self.records = row + 1

    def callback_records(self):
        """stream終了後に、事前確保した診断値を公開の不変値へ変換する。"""
        records = []
        for row in range(self.records):
            offset, frames, captured, copied, submitted, sent = map(int, self.counts[row])
            times = tuple(
                float(value) if math.isfinite(value) else None for value in self.times[row]
            )
            flags = tuple(
                name for index, name in enumerate(_FLAG_NAMES) if self.flag_bits[row] & (1 << index)
            )
            issues = tuple(
                f"{name}:{issue}"
                for column, name in enumerate(_TIME_NAMES)
                for bit, issue in enumerate(_TIME_ISSUES)
                if self.time_issue_bits[row] & (1 << (column * len(_TIME_ISSUES) + bit))
            )
            records.append(
                CallbackRecord(
                    sequence=row,
                    sample_offset=offset,
                    frames=frames,
                    captured_offset=captured,
                    captured_frames=copied,
                    submitted_offset=submitted,
                    submitted_frames=sent,
                    input_buffer_adc_time=times[0],
                    output_buffer_dac_time=times[1],
                    current_time=times[2],
                    flags=flags,
                    timing_issues=issues,
                )
            )
        return tuple(records)
