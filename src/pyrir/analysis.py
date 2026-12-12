"""有限IRの時間原点を保持した周波数応答。表示用の尺度を明示する。

H(f)=Σ v[m] exp(-j 2π f (a+m)/fs)、aは派生IRの先頭の整数ラグ。
これは有限帯域の推定IRの応答で、実効カーネルや帯域関数で再除算しない。
元の逆設計の合格判定は、切出し・窓処理後の応答には自動適用されない。
"""

import sys
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray
from scipy import fft

from pyrir.arrays import Float64Array, _check_float_samples
from pyrir.config import MeasurementConfig, SpectrumConfig, _finite_real, _integer
from pyrir.windowing import IRView


@dataclass(frozen=True, slots=True)
class FrequencyResponse:
    """一側の複素応答と表示データ。全配列は新規生成・読取専用。

    frequencies_hzはDCからNyquist以下までで、偶数FFT長のときNyquistを含む。
    valuesに片側振幅の2倍やFFT長による除算は加えない。magnitude_dbは
    単位ゲイン1に対する20log10(abs(values))で、厳密な零は-inf。
    phase_radはwrapped位相で、phase_defined=Falseの点はNaNとする。
    passband_maskは設計上の評価帯域を示し、SNRや処理後の精度を保証しない。
    """

    view: IRView
    config: SpectrumConfig
    frequencies_hz: Float64Array
    values: NDArray[np.complex128]
    magnitude_db: Float64Array
    phase_rad: Float64Array
    phase_defined: NDArray[np.bool_]
    passband_mask: NDArray[np.bool_]
    fft_length: int
    estimated_workspace_bytes: int

    @property
    def frequency_spacing_hz(self) -> float:
        """FFT格子の間隔。情報としての周波数分解能とは区別する。"""
        return self.view.sample_rate_hz / self.fft_length


class _SpectrumArrays(NamedTuple):
    """全長・切り出しに共通の数値結果。元の逆フィルタや校正用配列を参照しない。"""

    frequencies_hz: Float64Array
    values: NDArray[np.complex128]
    magnitude_db: Float64Array
    phase_rad: Float64Array
    phase_defined: NDArray[np.bool_]
    passband_mask: NDArray[np.bool_]
    fft_length: int
    estimated_workspace_bytes: int


class SpectrumMemoryError(MemoryError):
    """周波数解析の事前作業量見積もりが、設定された予算を超えた。"""

    def __init__(self, estimated_workspace_bytes: int, memory_budget_bytes: int) -> None:
        self.estimated_workspace_bytes = estimated_workspace_bytes
        self.memory_budget_bytes = memory_budget_bytes
        super().__init__(
            f"spectrum requires an estimated {estimated_workspace_bytes} bytes, "
            f"exceeding memory_budget_bytes={memory_budget_bytes}"
        )


def frequency_response(view: IRView, config: SpectrumConfig | None = None) -> FrequencyResponse:
    """派生IRを有限和の周波数応答として評価し、原点・尺度を保持する。

    FFT長Pは全配列長以上。Noneはnext_fast_len(N, real=True)を使い、
    明示値がNより短ければ拒否する。ゼロ埋めは格子を細かくするだけで、
    時間分解能・録音長・物理的な帯域を増やす処理ではない。

    元の整数ラグaを使って作業配列の(a+m)%Pへ標本を配置する。これにより
    exp(-jωa)FFT(v)を格子上で評価でき、大きい位相の乗算誤差を避ける。
    負のラグの剰余配置はFFT計算上の規約で、元IRをピーク整列する操作ではない。

    作業見積もり96P+32N byteをP16の予算と比較してから確保する。
    不正入力・非有限算術はTypeError/ValueError、資源不足はMemoryError。
    定義されない表示値の-inf/NaNは明示した出力規約で、非有限入力は拒否する。
    """
    if not isinstance(view, IRView):
        raise TypeError("view must be an IRView")
    if config is None:
        config = SpectrumConfig()
    if not isinstance(config, SpectrumConfig):
        raise TypeError("config must be a SpectrumConfig")
    _check_float_samples(view.samples, "view.samples")
    first_lag = _integer("first_lag_samples", view.first_lag_samples, minimum=-sys.maxsize)
    if first_lag > sys.maxsize or view.stop_lag_samples - first_lag != view.samples.size:
        raise ValueError("IRView lag interval must match its sample count")
    design = view.source.design
    arrays = _frequency_response_arrays(
        view.samples,
        first_lag,
        design.measurement_config,
        design.inverse_config.memory_budget_bytes,
        config,
    )
    return FrequencyResponse(view, config, *arrays)


def _frequency_response_arrays(
    samples: Float64Array,
    first_lag: int,
    measurement: MeasurementConfig,
    budget: int,
    config: SpectrumConfig,
) -> _SpectrumArrays:
    """検査済みの解析条件を使い、切り出した列でも元の整数ラグでFFTを評価する。"""
    size = samples.size
    sample_rate = _finite_real("sample_rate_hz", measurement.sample_rate_hz)
    if sample_rate <= 0:
        raise ValueError("sample_rate_hz must be positive")

    length = fft.next_fast_len(size, real=True) if config.fft_length is None else config.fft_length
    if length < size:
        raise ValueError("fft_length must be at least the retained IR sample count")
    if length > sys.maxsize // 8 or length // 2 + 1 > sys.maxsize // 16:
        raise MemoryError("spectrum arrays exceed the platform byte limit")
    estimated = 96 * length + 32 * size
    if estimated > budget:
        raise SpectrumMemoryError(estimated, budget)

    # 有限列はP以下なので剰余配置は一対一で、標本を重ねて加算することはない。
    work = np.zeros(length, dtype=np.float64)
    shift = first_lag % length
    first_part = min(size, length - shift)
    work[shift : shift + first_part] = samples[:first_part]
    work[: size - first_part] = samples[first_part:]
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            values = fft.rfft(work, n=length)
            if not np.all(np.isfinite(values)):
                raise ValueError("frequency response FFT produced nonfinite values")
            magnitude = np.abs(values)
            if not np.all(np.isfinite(magnitude)):
                raise ValueError("frequency response magnitude must be finite")
            frequencies = fft.rfftfreq(length) * sample_rate
            if not np.all(np.isfinite(frequencies)):
                raise ValueError("frequency axis must be finite")
            # dB表示の零は数学上-inf。見やすさのための下限は描画時だけ指定する。
            magnitude_db = np.full(magnitude.shape, -np.inf, dtype=np.float64)
            np.log10(magnitude, out=magnitude_db, where=magnitude > 0)
            magnitude_db *= 20
            phase_defined = magnitude > config.phase_min_magnitude
            phase = np.full(magnitude.shape, np.nan, dtype=np.float64)
            phase[phase_defined] = np.angle(values[phase_defined])
    except FloatingPointError as exc:
        raise ValueError("frequency response cannot be evaluated in float64") from exc

    passband = (frequencies >= measurement.passband_start_hz) & (
        frequencies <= measurement.passband_stop_hz
    )
    for array in (frequencies, values, magnitude_db, phase, phase_defined, passband):
        array.setflags(write=False)
    return _SpectrumArrays(
        frequencies,
        values,
        magnitude_db,
        phase,
        phase_defined,
        passband,
        length,
        estimated,
    )
