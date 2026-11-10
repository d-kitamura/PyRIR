"""逆FIR設計・評価で共有する内部の周波数計算。

公開API側で入力・資源を検査してから呼ぶ。FFTの設計点と、有限係数列の
直接DTFTを分け、位相原点・DFTの尺度を明示する。P1.2 §5–7を参照。
"""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import fft

from pyrir.arrays import Float64Array
from pyrir.config import MeasurementConfig

_DTFT_BLOCK_SIZE = 65_536
_IMAGINARY_RESIDUAL_LIMIT = 1e-12


@dataclass(frozen=True, slots=True)
class Candidate:
    """全係数を保持した候補。設計の受入判定は別のグリッド評価で行う。"""

    coefficients: Float64Array
    imaginary_residual_ratio: float


def target_band(frequencies_hz: Float64Array, config: MeasurementConfig) -> Float64Array:
    """Hzの絶対値に対する実・偶対称の帯域関数B。形状と順序を保つ。"""
    frequencies = np.abs(frequencies_hz)
    low = config.start_frequency_hz
    high = config.stop_frequency_hz
    pass_low = config.passband_start_hz
    pass_high = config.passband_stop_hz
    band = np.zeros_like(frequencies, dtype=np.float64)
    band[(frequencies >= pass_low) & (frequencies <= pass_high)] = 1.0

    rising = (frequencies > low) & (frequencies < pass_low)
    argument = (frequencies[rising] - low) / (pass_low - low)
    band[rising] = np.sin((math.pi / 2) * argument) ** 2
    falling = (frequencies > pass_high) & (frequencies < high)
    argument = (frequencies[falling] - pass_high) / (high - pass_high)
    band[falling] = np.cos((math.pi / 2) * argument) ** 2
    return band


def direct_dtft(
    samples: Float64Array,
    frequencies_hz: Float64Array,
    sample_rate_hz: float,
    *,
    origin_samples: int = 0,
) -> NDArray[np.complex128]:
    """有限和Σ samples[n] exp(−j2πf(n−origin)/fs)を直接評価する。

    FFTのビン補間ではない。ブロック内の実部・虚部をNumPyのpairwise sum、
    ブロック間をmath.fsumで加える。原点を指数の内部で差し引くため、
    逆FIRの既知Dを除くときに大きい位相を後から掛け直さずに済む。
    添字・値・周波数の妥当性と作業メモリは呼出し側で確認済みとする。
    """
    result = np.empty(frequencies_hz.shape, dtype=np.complex128)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            for index, frequency in enumerate(frequencies_hz):
                real_blocks = []
                imaginary_blocks = []
                angular_frequency = math.tau * (float(frequency) / sample_rate_hz)
                for start in range(0, samples.size, _DTFT_BLOCK_SIZE):
                    stop = min(start + _DTFT_BLOCK_SIZE, samples.size)
                    angle = np.arange(start, stop, dtype=np.float64)
                    angle -= origin_samples
                    angle *= angular_frequency
                    block = samples[start:stop]
                    real_blocks.append(float(np.sum(block * np.cos(angle))))
                    imaginary_blocks.append(float(np.sum(-block * np.sin(angle))))
                result[index] = complex(math.fsum(real_blocks), math.fsum(imaginary_blocks))
    except (FloatingPointError, OverflowError) as exc:
        raise ValueError("direct DTFT cannot be evaluated as finite complex128 values") from exc
    if not np.all(np.isfinite(result)):
        raise ValueError("direct DTFT must contain only finite values")
    return result


def design_candidate(
    x: Float64Array,
    config: MeasurementConfig,
    regularization_lambda: float,
    fft_length: int,
) -> Candidate:
    """一つのMについて有限逆FIRを生成し、虚部残差を確認する。

    q=roll(IFFT(B conj(X)/(|X|²+λ)), D)、D=M/2。
    実数入力と実・偶対称のBから共役対称なスペクトルになるが、.realで
    異常を隠さないよう複素IFFTを計算する。係数の窓掛け・正規化はしない。
    これは候補の生成であり、設計ビンだけで有限FIRの精度を認定しない。
    """
    if not math.isfinite(regularization_lambda) or regularization_lambda <= 0:
        raise ValueError("regularization_lambda must be finite and positive")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            spectrum = fft.fft(x, n=fft_length)
            denominator = np.abs(spectrum) ** 2
            denominator += regularization_lambda
            # 正規化周波数へfsを掛けると、極端なfsで1/fsが0/Infになる
            # 不要な中間値を避けられる。値域は常に[-fs/2, fs/2]内。
            band = target_band(fft.fftfreq(fft_length) * config.sample_rate_hz, config)
            np.conjugate(spectrum, out=spectrum)
            spectrum *= band
            spectrum /= denominator
            if not np.all(np.isfinite(spectrum)):
                raise ValueError("inverse spectrum must contain only finite values")
            impulse = fft.ifft(spectrum, overwrite_x=True)
    except FloatingPointError as exc:
        raise ValueError("inverse spectrum cannot be evaluated in float64") from exc
    if not np.all(np.isfinite(impulse)):
        raise ValueError("inverse impulse response must contain only finite values")

    scale = max(1.0, float(np.max(np.abs(impulse.real))))
    residual = float(np.max(np.abs(impulse.imag))) / scale
    if residual > _IMAGINARY_RESIDUAL_LIMIT:
        raise ValueError("inverse impulse response has a non-negligible imaginary residual")
    # rollは係数の設計位置を決めるだけ。後の適用は全長の線形畳み込みとする。
    coefficients = np.roll(impulse.real, fft_length // 2, axis=0)
    return Candidate(coefficients=coefficients, imaginary_residual_ratio=residual)
