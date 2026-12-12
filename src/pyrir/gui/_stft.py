"""検査済みの録音・IRから表示用の片側振幅スペクトログラムを求める。"""

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from pyrir.arrays import Float64Array, _check_float_samples
from pyrir.config import _finite_real, _integer

_MAX_COLUMNS = 1200
_MAX_CELLS = 1200 * 4096
_BATCH_FRAMES = 64
_BATCH_SAMPLES = 64 * 4096
_WINDOWS = {"boxcar": np.ones, "hann": np.hanning, "hamming": np.hamming, "blackman": np.blackman}


@dataclass(frozen=True, slots=True)
class Spectrogram:
    """セル境界は秒・Hz、行は正の周波数、列は時間。振幅0は−∞ dBのまま保持する。

    線形軸では0 Hzも表示するため、各時間列の直流成分をdc_dbに分けて保持する。
    """

    time_edges: Float64Array
    frequency_edges: Float64Array
    amplitude_db: Float64Array
    window_size: int
    frames_per_column: int
    dc_db: Float64Array


def default_fft_size(sample_rate_hz: float) -> int:
    """fs/10に最も近い2のべき乗を選ぶ。標本数の差が同じなら小さい方を使う。"""
    try:
        rate = _finite_real("sample_rate_hz", sample_rate_hz)
        if rate <= 0:
            raise ValueError
    except (TypeError, ValueError) as error:
        raise ValueError("サンプルレートを確認してください。") from error
    # FFT長を既定値の1/4にしてもシフト長をその1/8にできるよう、既定値は32以上にする。
    target = max(32, rate / 10)
    lower = 1 << (int(target).bit_length() - 1)
    upper = 2 * lower
    return lower if target - lower <= upper - target else upper


def _frame_amplitudes(
    samples: np.ndarray, window: Float64Array, hop: int, first: int, stop: int
) -> Float64Array:
    """窓の中心を標本番号 i × hop に固定し、必要な範囲だけを切り出す。"""
    size = window.size
    left = first * hop - size // 2
    right = (stop - 1) * hop + size // 2
    segment = samples[max(0, left) : right]
    # 表示範囲を拡大したときも、窓の外側をゼロにするのは信号の両端だけ。
    if left < 0 or right > samples.size:
        segment = np.pad(segment, (max(0, -left), max(0, right - samples.size)))
    frames = sliding_window_view(segment, size)[::hop]
    return np.abs(np.fft.rfft(frames * window))


def spectrogram(
    samples: np.ndarray,
    sample_rate_hz: float,
    offset_samples: int = 0,
    *,
    time_limits: tuple[float, float] | None = None,
    fft_size: int | None = None,
    hop_divisor: int = 4,
    window: str = "hann",
) -> Spectrogram | None:
    """元の標本列でSTFTを求める。表示時間と重なるセルがなければNoneを返す。

    録音開始を0秒とし、IRでは計算上のオフセットを引いて負のラグを保つ。
    FFT長と窓長は同じN標本。シフト長はN / hop_divisor標本とする。
    表示色の上下限や対数軸の目盛は描画側で決める。保存済みの値は変更しない。
    """
    try:
        _check_float_samples(samples, "samples")
    except (TypeError, ValueError) as error:
        raise ValueError("空の波形や欠損を含む波形のスペクトログラムは表示できません。") from error
    try:
        rate = _finite_real("sample_rate_hz", sample_rate_hz)
        offset = _integer("offset_samples", offset_samples, minimum=0)
    except (TypeError, ValueError) as error:
        raise ValueError("サンプルレートまたは時間の基準を確認してください。") from error

    default = default_fft_size(rate)
    try:
        size = default if fft_size is None else _integer("fft_size", fft_size, minimum=8)
        divisor = _integer("hop_divisor", hop_divisor, minimum=2)
        if size not in (default // 4, default // 2, default, default * 2):
            raise ValueError
        if divisor not in (2, 4, 8) or window not in _WINDOWS:
            raise ValueError
    except (TypeError, ValueError) as error:
        raise ValueError("FFT長、シフト長、窓関数を確認してください。") from error
    if size > _BATCH_SAMPLES:
        raise ValueError("FFT長が大きすぎます。より短いFFT長を選んでください。")
    hop = size // divisor
    bins = size // 2  # 直流を除き、ナイキストを含む片側の格子数
    count = (samples.size - 1) // hop + 1

    def edge(i: int) -> float:
        # 内側の境界は隣り合う窓の中心の中点。両端のセルは元の信号の端まで。
        if i == 0:
            index = -0.5
        elif i == count:
            index = samples.size - 0.5
        else:
            index = (i - 0.5) * hop
        return (index - offset) / rate

    first, stop = 0, count
    if time_limits is not None:
        try:
            left, right = (_finite_real("time_limits", t) for t in time_limits)
            if left >= right:
                raise ValueError
        except (TypeError, ValueError) as error:
            raise ValueError("表示する時間の範囲を確認してください。") from error
        # 描画と同じ秒単位の境界で二分探索し、標本へ再換算したときの丸めずれを避ける。
        edges = range(count + 1)
        first = max(0, bisect_right(edges, left, key=edge) - 1)
        stop = min(count, bisect_left(edges, right, key=edge))
        if first >= stop:
            return None

    # 長い信号でも全フレームの複素スペクトルを保持しない。各列で周波数ごとに
    # 最大振幅を残し、拡大時は表示範囲に合わせてより小さなまとまりで計算し直す。
    # 長いFFTでは列数と一括処理数を減らし、正周波数の振幅行列を37.5 MiB以内に保つ。
    columns = min(_MAX_COLUMNS, _MAX_CELLS // bins)
    group = math.ceil((stop - first) / columns)
    starts = range(first, stop, group)
    times = np.array([edge(i) for i in starts] + [edge(stop)])
    peaks = np.zeros((len(starts), bins + 1), dtype=np.float64)
    # N+1点の対称窓から末尾を除くとN点の周期窓になる。窓の和で振幅を補正する。
    weights = _WINDOWS[window](size + 1)[:-1]
    weights /= weights.sum()
    batch = min(_BATCH_FRAMES, _BATCH_SAMPLES // size)
    for begin in range(first, stop, batch):
        end = min(stop, begin + batch)
        amplitudes = _frame_amplitudes(samples, weights, hop, begin, end)
        # FFTの処理単位をまたぐ列でも、既に得た最大振幅を残す。
        for index, frame in enumerate(amplitudes, start=begin - first):
            column = peaks[index // group]
            np.maximum(column, frame, out=column)

    # 負の周波数と対をなす成分だけを2倍にする。直流とナイキスト成分はそのまま。
    peaks[:, 1:-1] *= 2
    with np.errstate(divide="ignore"):
        np.log10(peaks, out=peaks)
    peaks *= 20
    frequencies = (np.arange(bins + 1) + 0.5) * (rate / size)
    frequencies[-1] = rate / 2
    for array in times, frequencies, peaks:
        array.setflags(write=False)
    return Spectrogram(times, frequencies, peaks[:, 1:].T, size, group, dc_db=peaks[:, 0])
