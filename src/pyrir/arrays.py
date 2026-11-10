"""単一チャンネルの数値コアへ渡す配列の規約。

P1.2のx/y/q/zは1次元の実数列で、解析ではfloat64を使う。
本モジュールは形状と値を検査してコピーするだけで、録再・正規化・IR推定は行わない。
"""

import numpy as np
from numpy.typing import NDArray

Float64Array = NDArray[np.float64]


def _check_float_samples(samples: np.ndarray, name: str) -> None:
    """データの意味を黙って変える型変換やチャンネルの平坦化を拒否する。"""
    # MaskedArray等の付加情報を捨てない。境界のアダプターが明示的に扱う。
    if type(samples) is not np.ndarray:
        raise TypeError(f"{name} must be a plain numpy.ndarray")
    if samples.dtype.kind != "f" or samples.dtype.itemsize not in (4, 8):
        raise TypeError(f"{name} must contain float32 or float64 samples")
    if samples.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional (one channel)")
    if samples.size == 0:
        raise ValueError(f"{name} must not be empty")
    if not np.all(np.isfinite(samples)):
        raise ValueError(f"{name} must contain only finite samples")


def to_analysis_samples(samples: np.ndarray, *, name: str = "samples") -> Float64Array:
    """有限なfloat32/64列を、独立したC連続のfloat64配列へコピーする。

    入力は素のnumpy.ndarray、形状は(N,)、N>0とする。多チャンネル録音の
    (N, channels)からの選択は取得層で明示し、この関数はflattenしない。
    integer PCMのFSへの換算も保存・取得層の責務であり、暗黙には行わない。

    32/64 bit浮動小数点ならbyte orderは問わず、出力はnative float64になる。
    読取専用・非連続の入力も許容するが、出力と入力のメモリは共有しない。
    零列やabs(value)>1もそのまま保持する。生録音のクリッピング候補は
    後続の診断で扱い、ここで飽和値の切捨て・正規化・DC減算をしない。
    x/yのFS値、q/zの尺度等は呼び出し側が区別し、単位を変換しない。

    不適合な型はTypeError、形状・空列・非有限値はValueErrorとする。
    """
    _check_float_samples(samples, name)
    return np.array(samples, dtype=np.float64, order="C", copy=True)


def excitation_reference(output_samples: np.ndarray) -> Float64Array:
    """実際に出力へ渡すfloat32列を、逆処理のfloat64参照xとしてコピーする。

    理想波形をfloat64のまま逆処理へ渡さず、出力形式へ量子化した後の値を
    正確に昇格する。出力信号は非空・有限・1次元で、abs(value)<=1かつ
    非ゼロであることを要求する。前後のゼロ、符号、振幅、長さを保持する。
    この確認は機器内の変換や実際のDAC波形を測定したという意味ではない。
    """
    _check_float_samples(output_samples, "output_samples")
    if output_samples.dtype.itemsize != 4:
        raise TypeError("output_samples must contain the actual float32 output samples")
    if np.any(np.abs(output_samples) > 1):
        raise ValueError("output_samples must lie within [-1, 1] FS")
    # 二乗和のunderflowで微小な非ゼロ列を誤って無音としない。
    if not np.any(output_samples != 0):
        raise ValueError("output_samples must contain a nonzero excitation")
    return np.array(output_samples, dtype=np.float64, order="C", copy=True)
