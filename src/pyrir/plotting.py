"""時間波形と帯域内周波数応答の静的な診断図。

Matplotlibは任意のplot依存で、数値コアからは読み込まない。このモジュールを
明示して使う場合だけ必要となる。Figureを返すだけで、表示・保存・デバイス
選択は行わない。窓処理の影響や位相の未定義点を描画で隠さない。
"""

import numpy as np

try:
    from matplotlib.figure import Figure
except ModuleNotFoundError as exc:
    if exc.name == "matplotlib":
        raise ImportError(
            "Plotting requires the optional Matplotlib dependency; install pyrir[plot]."
        ) from exc
    raise

from pyrir.analysis import FrequencyResponse
from pyrir.config import _finite_real
from pyrir.correction import CorrectedFrequencyResponse, DelayCorrection
from pyrir.windowing import IRView


def _processing_label(view: IRView | DelayCorrection) -> str:
    """元の逆設計の合格を、窓処理後の精度保証として表示しない。"""
    if isinstance(view, DelayCorrection):
        qualifier = "; path differs" if view.compatibility.path_difference else ""
        label = f"Provisional loopback correction{qualifier}; {_processing_label(view.view)}"
        if view.assessment is not None:
            # 図だけを共有しても、どの試行の中央値を使い、開始位置に差があったか伝える。
            selected = len(view.assessment.representative_trial_ids)
            total = len(view.calibration.trials)
            label += f"\nRepresentative delay ({selected}/{total} trials, observed start variation)"
        return label
    return "Derived IR (cropped/windowed)" if view.is_modified else "Full unprocessed IR"


def plot_time_response(view: IRView | DelayCorrection) -> Figure:
    """既知Dと切り出し位置を反映した秒軸で、相対IR係数を描く。

    ピーク位置への移動、振幅正規化、間引きを行わず、viewの全標本を使う。
    負のラグも保持する。Figure.savefig等による保存は呼出し側で指定する。
    """
    if not isinstance(view, (IRView, DelayCorrection)):
        raise TypeError("view must be an IRView or DelayCorrection")
    figure = Figure(figsize=(9, 4), layout="constrained")
    axes = figure.subplots()
    axes.plot(view.times_s, view.samples)
    axes.set_xlabel(
        "Time after provisional loopback correction [s]"
        if isinstance(view, DelayCorrection)
        else "Time relative to analysis origin [s]"
    )
    axes.set_ylabel("Relative IR coefficient")
    axes.set_title(_processing_label(view))
    axes.grid(True, alpha=0.3)
    return figure


def plot_frequency_response(
    response: FrequencyResponse | CorrectedFrequencyResponse, *, db_floor: float = -120.0
) -> Figure:
    """指定された評価帯域内の振幅とwrapped位相を描く。

    振幅の単位は20log10(abs(H))、基準1のdBで、dBFSやSPLではない。
    db_floorは描画だけの下限。零の−∞を含め下限へ描くが、元の複素応答・
    dB列・位相判定は変更しない。位相の未定義点はNaNで線を途切れさせる。
    評価帯域マスクは設計時の指定帯域で、SNRや窓処理後の精度保証ではない。

    周波数は対数軸を使う。帯域内にFFT標本がなければValueErrorとして、
    空の図を有効な周波数応答として返さない。unwrapや平滑化は行わない。
    """
    if not isinstance(response, (FrequencyResponse, CorrectedFrequencyResponse)):
        raise TypeError("response must be a FrequencyResponse or CorrectedFrequencyResponse")
    floor = _finite_real("db_floor", db_floor)
    band = response.passband_mask
    if not np.any(band):
        raise ValueError("no FFT frequency samples lie in the passband; increase fft_length")

    frequencies = response.frequencies_hz[band]
    magnitude = np.maximum(response.magnitude_db[band], floor)
    phase = np.where(response.phase_defined[band], response.phase_rad[band], np.nan)
    figure = Figure(figsize=(9, 6), layout="constrained")
    magnitude_axes, phase_axes = figure.subplots(2, 1, sharex=True)
    magnitude_axes.semilogx(frequencies, magnitude)
    magnitude_axes.set_ylabel("Magnitude [dB re 1]")
    view = (
        response.correction if isinstance(response, CorrectedFrequencyResponse) else response.view
    )
    magnitude_axes.set_title(f"{_processing_label(view)}; display floor {floor:g} dB")
    phase_axes.semilogx(frequencies, phase)
    phase_axes.set_xlabel("Frequency [Hz]")
    phase_axes.set_ylabel("Wrapped phase [rad]")
    for axes in (magnitude_axes, phase_axes):
        axes.grid(True, which="both", alpha=0.3)
    return figure
