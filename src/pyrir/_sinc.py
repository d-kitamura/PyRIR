"""全長有限列のsinc補間を局所座標で評価する内部部品。

整数差mについてsin(π(u−m))=(−1)^m sin(πu)を使う。大きい配列添字を
三角関数へ渡さず、最近傍項を分離して整数付近の相殺を避ける。
"""

import math

import numpy as np


class FiniteSinc:
    """受け取った全係数を使う補間。事前の資源検査は呼出し側の責務。

    valuesは最適化用に共通倍率でスケールされた独立列。元IRを書き換えず、
    打切り・窓・ピーク移動を行わない。anchorの両隣が存在することを要求する。
    """

    def __init__(self, values: np.ndarray, anchor: int) -> None:
        self.values = values
        self.anchor = anchor
        integers = np.arange(values.size, dtype=np.int64) - anchor
        self.offsets = integers.astype(np.float64)
        self.signed = values * np.where(integers % 2 == 0, 1.0, -1.0)

    def value(self, offset: float) -> float:
        nearest = round(offset)
        nearest_index = self.anchor + nearest
        if offset == nearest:
            # sincの整数点での零は三角関数の近似値で代用しない。
            return float(self.values[nearest_index])
        denominator = offset - self.offsets
        denominator[nearest_index] = np.inf
        remainder = np.sum(self.signed / denominator, dtype=np.float64)
        return float(
            self.values[nearest_index] * np.sinc(offset - nearest)
            + math.sin(math.pi * offset) / math.pi * remainder
        )

    def derivative(self, offset: float) -> float:
        nearest = round(offset)
        nearest_index = self.anchor + nearest
        distance = offset - nearest
        if abs(distance) < 1e-3:
            # sinc'のTaylor展開。cos(πv)/v−sin(πv)/(πv²)の相殺を避ける。
            near_derivative = (
                -(math.pi**2) * distance / 3
                + math.pi**4 * distance**3 / 30
                - math.pi**6 * distance**5 / 840
            )
        else:
            near_derivative = math.cos(math.pi * distance) / distance - math.sin(
                math.pi * distance
            ) / (math.pi * distance**2)
        denominator = offset - self.offsets
        denominator[nearest_index] = np.inf
        sine = 0.0 if offset == nearest else math.sin(math.pi * offset)
        reciprocal_sum = np.sum(self.signed / denominator, dtype=np.float64)
        squared_sum = np.sum(self.signed / denominator**2, dtype=np.float64)
        remainder = math.cos(math.pi * offset) * reciprocal_sum - sine / math.pi * squared_sum
        return float(self.values[nearest_index] * near_derivative + remainder)
