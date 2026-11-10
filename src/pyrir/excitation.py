"""通常ESSの励振生成。機器へ渡す前後無音込みのfloat32配列を作る。

位相・フェード・標本時刻は docs/sweep-inverse-spec.md §2–4 に従う。
R01/R04の連続位相を離散時刻で評価し、SSSの長さ調整は行わない。
録再や逆処理は行わず、出力の参照化には arrays.excitation_reference を使う。
"""

import math
import sys

import numpy as np
from numpy.typing import NDArray

from pyrir.config import MeasurementConfig


def _phase_radians(config: MeasurementConfig, sweep_samples: int) -> NDArray[np.float64]:
    """整数化したT=Ns/fsの位相を、終端Tを含めずfloat64で評価する。"""
    # log1pは狭い周波数比でもlog(1+δ)の桁落ちを抑える。
    relative_bandwidth = (
        config.stop_frequency_hz - config.start_frequency_hz
    ) / config.start_frequency_hz
    log_ratio = math.log1p(relative_bandwidth)
    start_cycles_per_sample = config.start_frequency_hz / config.sample_rate_hz
    if not math.isfinite(log_ratio) or log_ratio <= 0:
        raise ValueError("frequency ratio cannot be represented for float64 phase generation")
    # この中間値が非正規化数だと、失った有効桁が後の指数項で増幅される。
    # 極端な設定を別の帯域・精度へ黙って変更せず、明示的に停止する。
    if start_cycles_per_sample < np.finfo(np.float64).tiny:
        raise ValueError("start_frequency_hz / sample_rate_hz is too small for float64 phase")

    # 2π flo L expm1(t/L)、L=(Ns/fs)/log(r)を無次元量で評価する。
    # 元の要求秒数や、f(t_n)を単に足し合わせた近似位相は使わない。
    phase_scale = math.tau * start_cycles_per_sample * (sweep_samples / log_ratio)
    last_argument = ((sweep_samples - 1) / sweep_samples) * log_ratio
    try:
        last_phase = phase_scale * math.expm1(last_argument)
    except OverflowError as exc:
        raise ValueError("sweep phase exceeds the float64 intermediate range") from exc
    if not math.isfinite(phase_scale) or not math.isfinite(last_phase):
        raise ValueError("sweep phase cannot be represented as finite float64 values")

    phase = np.arange(sweep_samples, dtype=np.float64)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            phase /= sweep_samples
            phase *= log_ratio
            np.expm1(phase, out=phase)
            phase *= phase_scale
    except FloatingPointError as exc:
        raise ValueError("sweep phase cannot be evaluated in float64") from exc
    return phase


def _fade_in_weights(samples: int) -> NDArray[np.float64]:
    """0から1までのsin²フェード。samples>=2は設定側で検査済み。"""
    weights = np.arange(samples, dtype=np.float64)
    weights /= samples - 1
    weights *= math.pi / 2
    np.sin(weights, out=weights)
    np.square(weights, out=weights)
    return weights


def generate_excitation(config: MeasurementConfig) -> NDArray[np.float32]:
    """設定から前無音＋ESS＋後無音の実出力波形を生成する。

    戻り値は形状(Npre+Ns+Npost,)の独立したC連続・native float32配列。
    位相・sin・sin²フェード・公称振幅Aはfloat64で計算し、最後に一度
    float32へ丸める。Aは上限であり、実peak/RMSをAへ正規化しない。
    フェード区間は有音区間の内側にあり、最終標本の時刻は(Ns−1)/fs。

    参照xは返した波形をexcitation_referenceへ渡して作る。参照を作った
    後に出力波形を書き換えると両者が一致しなくなるため、出力に使う値を
    確定してから参照化する。機器内の変換や実際のDAC出力の保証ではない。

    型の不適合はTypeError、位相の表現範囲外・float32化後の全ゼロ等は
    ValueError。配列のbyte数上限やメモリ確保失敗はMemoryErrorとする。
    メモリ不足時に短縮・低精度化しない。巨大な設定の実行可能性や任意の
    設定での位相精度を保証せず、確認した条件は実装ガイドへ記録する。
    """
    if not isinstance(config, MeasurementConfig):
        raise TypeError("config must be a MeasurementConfig")
    counts = config.sample_counts()
    # 標本数の検査とは別に、配列のbyte数とfloat64整数添字の表現を確認。
    # これは実メモリ容量の保証ではなく、OSの確保失敗もそのまま伝える。
    if counts.total_samples > sys.maxsize // 4 or counts.sweep_samples > sys.maxsize // 8:
        raise MemoryError("excitation array byte count exceeds the platform limit")
    if counts.sweep_samples > 2**53:
        raise ValueError("sweep sample indices exceed exact float64 integer representation")

    sweep = _phase_radians(config, counts.sweep_samples)
    np.sin(sweep, out=sweep)
    # フェードの重なりは禁止済み。out側は同じ包絡を逆順で掛ける。
    with np.errstate(under="ignore"):
        if counts.fade_in_samples:
            sweep[: counts.fade_in_samples] *= _fade_in_weights(counts.fade_in_samples)
        if counts.fade_out_samples:
            sweep[-counts.fade_out_samples :] *= _fade_in_weights(counts.fade_out_samples)[::-1]
        sweep *= config.amplitude

        output = np.zeros(counts.total_samples, dtype=np.float32)
        start = counts.pre_silence_samples
        # この代入が唯一のfloat32量子化。前後の無音を含む全長を保持する。
        output[start : start + counts.sweep_samples] = sweep

    # 二乗和を使わず、微小な非ゼロfloat32値のエネルギーを過小評価しない。
    if not np.any(output != 0):
        raise ValueError("generated float32 excitation must contain a nonzero sample")
    return output
