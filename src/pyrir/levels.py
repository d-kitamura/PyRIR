"""録再後に全区間のデジタル振幅を要約する。音圧やSNRは推定しない。

前後無音・DCを含む実配列をそのまま集計する。ピークの基準は振幅1、RMSも
同じ基準1で20 log10を取る（正弦波のRMSを0 dBへ合わせる補正はしない）。
ゼロの対数は数学的には−∞だが、厳密JSONにはnullとstate="zero"で記録する。
"""

from __future__ import annotations

import math

import numpy as np


def signal_levels(samples: np.ndarray | None) -> dict:
    """全標本のpeak/RMSを返す。未取得・空・非有限・全ゼロを区別する。

    録音にNaN/Infがあれば、有限な部分だけを採用した要約は作らない。
    float64へ変換して最大振幅で割ってから二乗し、大きな有限値の二乗の
    overflowを避ける。RMSのdBはlog領域で計算するため、極小値の線形RMSが
    float64でゼロへ丸められても、全ゼロ入力とは混同しない。

    この関数自体は閾値判定・ゲイン変更・波形修正を行わない。再生側で
    計画励振を渡した結果は、DACが実際に全信号を出したという証明ではない。
    """
    result = {
        "state": "missing",
        "sample_count": 0,
        "finite_count": 0,
        "nonfinite_count": 0,
        "peak_fs": None,
        "rms_fs": None,
        "peak_dbfs": None,
        "rms_dbfs": None,
        "rms_underflow": False,
    }
    if samples is None:
        return result
    if type(samples) is not np.ndarray:
        raise TypeError("samples must be a plain NumPy ndarray or None")
    if samples.ndim != 1 or samples.dtype.kind != "f" or samples.dtype.itemsize not in (4, 8):
        raise ValueError("samples must be a one-dimensional float32/float64 array")
    result["sample_count"] = samples.size
    if samples.size == 0:
        result["state"] = "empty"
        return result
    finite_count = int(np.count_nonzero(np.isfinite(samples)))
    result["finite_count"] = finite_count
    result["nonfinite_count"] = samples.size - finite_count
    if finite_count != samples.size:
        result["state"] = "nonfinite"
        return result
    values = samples.astype(np.float64, copy=False)
    peak = float(np.max(np.abs(values)))
    result["peak_fs"] = peak
    if peak == 0:
        result.update(state="zero", rms_fs=0.0)
        return result
    normalized_power = float(np.mean((values / peak) ** 2, dtype=np.float64))
    # 最大値で割った列には必ず絶対値1の標本があり、正の平均二乗が得られる。
    # mathの積で、numpyのseterr設定に影響されず最終丸めのunderflowを記録する。
    rms = peak * math.sqrt(normalized_power)
    peak_dbfs = 20 * math.log10(peak)
    result.update(
        state="finite",
        rms_fs=rms,
        peak_dbfs=peak_dbfs,
        rms_dbfs=peak_dbfs + 10 * math.log10(normalized_power),
        rms_underflow=rms == 0,
    )
    return result
