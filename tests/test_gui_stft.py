"""表示用STFTの尺度・時間基準・拡大時の復元を、描画に依存せず確かめる。"""

import numpy as np
import pytest

from pyrir.gui import _stft
from pyrir.gui._stft import default_fft_size, spectrogram


@pytest.mark.parametrize(
    "rate, size",
    [
        (100, 32),
        (16000, 2048),
        (44100, 4096),
        (48000, 4096),
        (59000, 4096),  # 対数上の中点を超えても、標本数の差は4096の方が小さい。
        (61440, 4096),
        (61441, 8192),
        (192000, 16384),
    ],
)
def test_default_fft_size_uses_absolute_distance_and_rounds_ties_down(rate, size):
    assert default_fft_size(rate) == size
    assert spectrogram(np.ones(1), rate).window_size == size


@pytest.mark.parametrize("fft_size", [512, 1024, 2048, 4096])
@pytest.mark.parametrize("divisor", [2, 4, 8])
def test_fft_size_and_shift_control_both_grids(fft_size, divisor):
    signal = np.ones(5000)
    rate = 16000
    result = spectrogram(signal, rate, fft_size=fft_size, hop_divisor=divisor)
    hop = fft_size // divisor
    assert result.window_size == fft_size
    assert result.amplitude_db.shape == (fft_size // 2, len(range(0, len(signal), hop)))
    np.testing.assert_allclose(np.diff(result.time_edges[1:-1]), hop / rate)
    np.testing.assert_allclose(np.diff(result.frequency_edges[:-1]), rate / fft_size)


@pytest.mark.parametrize(
    "window, a, b, c",
    [
        ("boxcar", 1, 0, 0),
        ("hann", 0.5, 0.5, 0),
        ("hamming", 0.54, 0.46, 0),
        ("blackman", 0.42, 0.50, 0.08),
    ],
)
def test_all_frames_match_direct_finite_sum_including_both_ends(window, a, b, c):
    # 小さな信号で、FFTと別に元の時刻を使って各周波数の有限和をとる。
    rate, size, offset = 320, 32, 13
    signal = np.random.default_rng(0).standard_normal(74).astype(np.float32)[::2]
    signal.setflags(write=False)
    result = spectrogram(signal, rate, offset, window=window)
    assert result.window_size == size
    assert result.frames_per_column == 1
    np.testing.assert_array_equal(
        result.time_edges, (np.array([-0.5, 4, 12, 20, 28, 36.5]) - offset) / rate
    )
    frequencies = (np.arange(size // 2 + 1) + 0.5) * rate / size
    frequencies[-1] = rate / 2
    np.testing.assert_array_equal(result.frequency_edges, frequencies)
    assert result.amplitude_db.shape == (size // 2, 5)
    assert result.dc_db.shape == (5,)
    for array in result.time_edges, result.frequency_edges, result.amplitude_db, result.dc_db:
        assert not array.flags.writeable

    n = np.arange(len(signal))
    k = np.arange(1, size // 2 + 1)
    basis = np.exp(-2j * np.pi * np.outer(k, n) / size)
    angle = 2 * np.pi * np.arange(size) / size
    weights = a - b * np.cos(angle) + c * np.cos(2 * angle)
    for i, center in enumerate([0, 8, 16, 24, 32]):
        indices = n - center + size // 2
        valid = (0 <= indices) & (indices < size)
        windowed = signal[valid] * weights[indices[valid]]
        expected = np.abs(basis[:, valid] @ windowed) / weights.sum()
        expected[:-1] *= 2
        actual = 10 ** (result.amplitude_db[:, i] / 20)
        np.testing.assert_allclose(actual, expected, atol=1e-13, rtol=0)
        dc = abs(windowed.sum()) / weights.sum()
        assert 10 ** (result.dc_db[i] / 20) == pytest.approx(dc, abs=1e-13)


def test_constant_signal_in_full_rectangular_window_only_occupies_dc():
    result = spectrogram(np.full(4096, -1.0), 48000, window="boxcar")
    # 4096点窓がちょうど信号全体を覆うのは、中心が標本番号2048のフレーム。
    assert result.dc_db[2] == 0
    assert np.isneginf(result.amplitude_db[:, 2]).all()


def test_dc_sine_and_nyquist_keep_their_peak_amplitudes_in_decibels():
    n = np.arange(8192)
    signal = -0.5 + 0.25 * np.sin(2 * np.pi * 3000 * n / 48000) + 0.125 * (-1.0) ** n
    result = spectrogram(signal, 48000)
    assert result.window_size == 4096
    # 3 kHzは4096点FFTの第256格子。DCを除いた配列では行番号255になる。
    interior = result.amplitude_db[:, 2:7]
    np.testing.assert_allclose(result.dc_db[2:7], 20 * np.log10(0.5), atol=1e-11, rtol=0)
    np.testing.assert_allclose(interior[255], 20 * np.log10(0.25), atol=1e-11, rtol=0)
    np.testing.assert_allclose(interior[-1], 20 * np.log10(0.125), atol=1e-11, rtol=0)


@pytest.mark.parametrize("rate, size", [(100, 8), (44100, 4096), (384000, 65536)])
def test_single_sample_at_window_center(rate, size):
    result = spectrogram(np.ones(1), rate, fft_size=size)
    assert result.window_size == size
    np.testing.assert_array_equal(result.time_edges, np.array([-0.5, 0.5]) / rate)
    assert result.frequency_edges[0] == rate / (2 * size)
    assert result.frequency_edges[-1] == rate / 2
    np.testing.assert_allclose(result.amplitude_db[:-1, 0], 20 * np.log10(4 / size))
    assert result.amplitude_db[-1, 0] == pytest.approx(20 * np.log10(2 / size))


def test_silence_and_levels_outside_the_color_scale_are_not_clipped():
    silence = spectrogram(np.zeros(1), 48000)
    assert np.isneginf(silence.amplitude_db).all()
    assert np.isneginf(silence.dc_db).all()
    for value in (1e-10, 1e4):
        result = spectrogram(np.array([value]), 48000)
        assert result.amplitude_db[0, 0] == pytest.approx(20 * np.log10(value / 1024))


def test_overview_keeps_peaks_across_batches_and_zoom_recomputes_only_visible_frames(monkeypatch):
    rate, hop, offset = 375, 8, 127
    signal = np.random.default_rng(1).standard_normal(2402 * hop)
    batches = []
    rfft = np.fft.rfft

    def record_batch(frames, **kwargs):
        batches.append(len(frames))
        return rfft(frames, **kwargs)

    monkeypatch.setattr(np.fft, "rfft", record_batch)
    overview = spectrogram(signal, rate, offset)
    assert overview.frames_per_column == 3
    assert sum(batches) == 2402
    assert max(batches) <= _stft._BATCH_FRAMES
    with monkeypatch.context() as patch:
        # 比較用に集約を切り、元の全フレームを取り出す。
        patch.setattr(_stft, "_MAX_COLUMNS", 2402)
        full = spectrogram(signal, rate, offset)
    expected = np.maximum.reduceat(full.amplitude_db, np.arange(0, 2402, 3), axis=1)
    np.testing.assert_array_equal(overview.amplitude_db, expected)
    np.testing.assert_array_equal(
        overview.dc_db, np.maximum.reduceat(full.dc_db, np.arange(0, 2402, 3))
    )
    edges = full.time_edges
    np.testing.assert_array_equal(overview.time_edges, np.r_[edges[:-1:3], edges[-1]])

    batches.clear()
    zoom = spectrogram(signal, rate, offset, time_limits=(edges[61], edges[72]))
    assert sum(batches) == 11
    assert zoom.frames_per_column == 1
    np.testing.assert_array_equal(zoom.time_edges, edges[61:73])
    np.testing.assert_array_equal(zoom.amplitude_db, full.amplitude_db[:, 61:72])
    np.testing.assert_array_equal(zoom.dc_db, full.dc_db[61:72])


def test_large_fft_bounds_both_display_memory_and_batch_size(monkeypatch):
    # 時間列を3列に絞り、小さなデータでもFFT長に依存する制限を再現する。
    monkeypatch.setattr(_stft, "_MAX_CELLS", 3 * 8192)
    rfft = np.fft.rfft

    def checked_batch(frames):
        assert frames.size <= _stft._BATCH_SAMPLES
        return rfft(frames)

    monkeypatch.setattr(np.fft, "rfft", checked_batch)
    result = spectrogram(np.ones(33 * 4096), 192000)
    assert result.frames_per_column == 11
    assert result.amplitude_db.shape == (8192, 3)


def test_partial_cells_and_empty_time_ranges():
    signal = np.ones(9)
    edges = spectrogram(signal, 375).time_edges
    for limits in [(-1, edges[0]), (edges[-1], 1)]:
        assert spectrogram(signal, 375, time_limits=limits) is None
    zoom = spectrogram(signal, 375, time_limits=(0, 8 / 375))
    np.testing.assert_array_equal(zoom.time_edges, edges[:3])


@pytest.mark.parametrize(
    "signal", [np.array([]), np.zeros((1, 1)), np.array([np.nan]), np.array([np.inf]), np.arange(5)]
)
def test_invalid_signal_is_rejected(signal):
    with pytest.raises(ValueError, match="波形"):
        spectrogram(signal, 48000)


@pytest.mark.parametrize(
    "rate, offset", [(0, 0), (np.inf, 0), (True, 0), (44100, -1), (44100, 0.5)]
)
def test_invalid_time_base_is_rejected(rate, offset):
    with pytest.raises(ValueError, match="サンプルレート"):
        spectrogram(np.ones(1), rate, offset)


@pytest.mark.parametrize("limits", [(0, np.nan), (np.inf, 0), (1, 1), (1, 0), (0,)])
def test_invalid_limits_are_rejected(limits):
    with pytest.raises(ValueError, match="範囲"):
        spectrogram(np.ones(1), 48000, time_limits=limits)


@pytest.mark.parametrize(
    "settings",
    [
        {"fft_size": 512},
        {"fft_size": 4095},
        {"fft_size": 4096.0},
        {"hop_divisor": 3},
        {"hop_divisor": True},
        {"window": "kaiser"},
        {"window": None},
    ],
)
def test_invalid_transform_settings_are_rejected(settings):
    with pytest.raises(ValueError, match="FFT長"):
        spectrogram(np.ones(1), 48000, **settings)


@pytest.mark.parametrize("rate", [0, -1, True, np.inf, np.nan])
def test_invalid_default_rate_is_rejected(rate):
    with pytest.raises(ValueError, match="サンプルレート"):
        default_fft_size(rate)


def test_fft_too_large_for_one_batch_is_rejected_before_allocation():
    with pytest.raises(ValueError, match="大きすぎます"):
        spectrogram(np.ones(1), 5_000_000)
