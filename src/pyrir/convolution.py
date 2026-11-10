"""有限実数列の完全な線形畳み込み。尺度と全長を保持する。

docs/sweep-inverse-spec.md §6のz=y*q、κ=x*qを計算する共通処理。
逆フィルタの設計時スペクトルは再利用せず、今回の全長に足りるFFT長で
両入力を変換する。ここではIRの時間原点変更や校正補正は行わない。
"""

import sys
from dataclasses import dataclass

import numpy as np
from scipy.fft import irfft, next_fast_len, rfft

from pyrir.arrays import Float64Array, _check_float_samples, to_analysis_samples
from pyrir.config import _integer

_MAX_ARRAY_BYTES = sys.maxsize


@dataclass(frozen=True, slots=True)
class ConvolutionResult:
    """全長の計算結果と、選択したFFT長・作業領域の事前見積もり。

    samplesは独立した読取専用float64配列。fft_lengthはNa+Nb−1以上で、
    厳密な零入力を短絡した場合も、通常経路で使う予定長を記録する。
    estimated_workspace_bytesは安全余裕付きの見積もりで、実RSSの上界や
    OSの空きメモリの保証ではない。
    """

    samples: Float64Array
    fft_length: int
    estimated_workspace_bytes: int


class ConvolutionMemoryError(MemoryError):
    """畳み込みの作業領域見積もりが、指定された予算を超えた。"""

    def __init__(self, estimated_workspace_bytes: int, memory_budget_bytes: int) -> None:
        self.estimated_workspace_bytes = estimated_workspace_bytes
        self.memory_budget_bytes = memory_budget_bytes
        super().__init__(
            f"convolution requires an estimated {estimated_workspace_bytes} bytes, "
            f"exceeding memory_budget_bytes={memory_budget_bytes}"
        )


def linear_convolution(
    signal: np.ndarray,
    kernel: np.ndarray,
    *,
    memory_budget_bytes: int = 4 * 2**30,
) -> ConvolutionResult:
    """有限な1次元float32/64列を畳み込み、Na+Nb−1標本をすべて返す。

    scipy.fftの通常のDFT/IFFT規約を使い、fs・FFT長の追加係数、peak/RMS
    正規化、DC除去、時間整列、IR窓を加えない。1 FSを超える値も保持する。
    入力を独立したfloat64へコピーするため、非連続・読取専用配列も扱える。

    P=next_fast_len(Na+Nb−1, real=True)とし、作業見積もりを
    64 P + 32(Na+Nb+Nout) byteとする。配列の表現上限・予算をfloat64コピーや
    FFTの前に検査する。予算超過はConvolutionMemoryError、確保失敗は元の
    MemoryErrorを伝え、短縮・分割・低精度化へ黙って切り替えない。

    型不適合はTypeError、形状・非有限値・算術の非有限化はValueError。
    いずれかが厳密な零列なら全長の厳密な零列を返し、FFTは実行しない。
    成功は有限配列の計算が成立したことを示し、録音尾部や取得状態の妥当性を
    判定したものではない。
    """
    budget = _integer("memory_budget_bytes", memory_budget_bytes, minimum=1)
    _check_float_samples(signal, "signal")
    _check_float_samples(kernel, "kernel")
    output_samples = signal.size + kernel.size - 1
    if output_samples > _MAX_ARRAY_BYTES // 8:
        raise MemoryError("convolution output exceeds the platform array byte limit")
    fft_length = next_fast_len(output_samples, real=True)
    # rfftの半スペクトルはcomplex128。実列のbyte数だけでは端点分を落とす。
    if fft_length > _MAX_ARRAY_BYTES // 8 or fft_length // 2 + 1 > _MAX_ARRAY_BYTES // 16:
        raise MemoryError("convolution FFT exceeds the platform array byte limit")
    estimate = 64 * fft_length + 32 * (signal.size + kernel.size + output_samples)
    if estimate > budget:
        raise ConvolutionMemoryError(estimate, budget)

    signal64 = to_analysis_samples(signal, name="signal")
    kernel64 = to_analysis_samples(kernel, name="kernel")
    if not np.any(signal64 != 0) or not np.any(kernel64 != 0):
        samples = np.zeros(output_samples, dtype=np.float64)
    else:
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
                spectrum = rfft(signal64, n=fft_length)
                kernel_spectrum = rfft(kernel64, n=fft_length)
                # FFT内部の非有限化はNumPyのerrstateだけでは捕捉できない。
                if not np.all(np.isfinite(spectrum)) or not np.all(np.isfinite(kernel_spectrum)):
                    raise ValueError("convolution FFT produced nonfinite values")
                spectrum *= kernel_spectrum
                if not np.all(np.isfinite(spectrum)):
                    raise ValueError("convolution spectrum product is nonfinite")
                transformed = irfft(spectrum, n=fft_length)
                if not np.all(np.isfinite(transformed)):
                    raise ValueError("convolution inverse FFT produced nonfinite values")
                # FFT用の余分なゼロ領域だけを除き、完全な線形畳み込みを保持する。
                samples = np.array(transformed[:output_samples], dtype=np.float64, copy=True)
        except FloatingPointError as exc:
            raise ValueError(
                "convolution cannot be evaluated with finite float64 arithmetic"
            ) from exc

    samples.flags.writeable = False
    return ConvolutionResult(samples, fft_length, estimate)
