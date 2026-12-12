"""P1で定義した設定・単位・標本数の規約。波形生成や機器の制御は行わない。

既定値の根拠は docs/measurement-spec.md、丸めとフェードの条件は
docs/sweep-inverse-spec.md を参照する。設定の成立と実機の対応は別である。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, fields
from numbers import Integral, Real


def _parse_sweep_repetitions(text: str) -> int:
    """GUIとCLIで、十進数字で入力した本測定の回数を同じ規則で読む。"""
    text = text.strip()
    # intだけでは「1_0」も10回になる。全角数字は受け付け、区切りや小数は拒む。
    try:
        count = int(text) if text.isdecimal() else 0
        # 実際に取得できるかは1回の標本数やメモリ予算も含めて取得前に検査する。
        if count > sys.maxsize:
            raise ValueError
    except ValueError as error:
        raise ValueError("本測定のスイープ回数が大きすぎます。") from error
    if count < 1:
        raise ValueError("「本測定のスイープ回数」に1以上の整数を入力してください。")
    return count


def _finite_real(name: str, value: Real) -> float:
    """文字列や真偽値を数値として受理せず、有限なPython floatへ揃える。"""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number, excluding bool")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be representable as a finite float") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _integer(name: str, value: Integral, *, minimum: int) -> int:
    """整数の設定を検査する。5.0を黙って5へ切り詰めることはしない。"""
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{name} must be an integer, excluding bool")
    result = int(value)
    if result < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return result


def _sample_count(name: str, seconds: float, sample_rate_hz: float) -> int:
    """非負の秒数を半標本切上げで丸める。配列の確保は行わない。"""
    product = seconds * sample_rate_hz
    if not math.isfinite(product):
        raise ValueError(f"{name} produces a nonfinite sample count")
    # floor(t fs + 1/2)を整数部と小数部で評価する。大きな整数付近で
    # +0.5自体がfloatの丸めにより1へ化けることを避け、偶数丸めも使わない。
    whole = math.floor(product)
    count = whole + int(product - whole >= 0.5)
    if count > sys.maxsize:
        raise ValueError(f"{name} exceeds the platform sample-index limit")
    return count


@dataclass(frozen=True, slots=True, kw_only=True)
class SampleCounts:
    """整数化後の長さ[sample]。要求した秒数はMeasurementConfig側に保持する。

    sys.maxsizeは配列添字の表現上限であり、この長さのメモリを確保できる
    という保証ではない。逆処理の作業メモリ評価は別工程で行う。
    """

    sweep_samples: int
    pre_silence_samples: int
    post_silence_samples: int
    fade_in_samples: int
    fade_out_samples: int

    def __post_init__(self) -> None:
        for field in fields(self):
            count = _integer(field.name, getattr(self, field.name), minimum=0)
            if count > sys.maxsize:
                raise ValueError(f"{field.name} exceeds the platform sample-index limit")
            object.__setattr__(self, field.name, count)
        if self.sweep_samples < 2:
            raise ValueError("sweep_samples must be at least 2")
        if self.fade_in_samples == 1 or self.fade_out_samples == 1:
            raise ValueError("fade lengths must be zero or at least 2 samples")
        if self.fade_in_samples + self.fade_out_samples > self.sweep_samples:
            raise ValueError("combined fade lengths must not exceed sweep_samples")
        if self.total_samples > sys.maxsize:
            raise ValueError("total_samples exceeds the platform sample-index limit")

    @property
    def total_samples(self) -> int:
        """前無音＋有音スイープ＋後無音。フェードは有音区間の内側にある。"""
        return self.pre_silence_samples + self.sweep_samples + self.post_silence_samples


@dataclass(frozen=True, slots=True, kw_only=True)
class MeasurementConfig:
    """通常ESSと取得区間の設定。周波数はHz、時間は秒、レベルはpeak dBFS。

    各時間は要求値として保持する。実際の区間長はsample_counts()の整数を
    sample_rate_hzで割って得る。変更はdataclasses.replace等で新しい設定を
    作成し、帯域・フェードを含む条件を再検査する。
    """

    sample_rate_hz: float = 48_000.0
    start_frequency_hz: float = 20.0
    stop_frequency_hz: float = 20_000.0
    passband_start_hz: float = 25.0
    passband_stop_hz: float = 18_000.0
    sweep_duration_s: float = 10.0
    pre_silence_s: float = 1.0
    post_silence_s: float = 4.0
    output_level_dbfs: float = -20.0
    fade_in_s: float = 0.01
    fade_out_s: float = 0.01

    def __post_init__(self) -> None:
        for field in fields(self):
            value = _finite_real(field.name, getattr(self, field.name))
            object.__setattr__(self, field.name, value)
        if self.sample_rate_hz <= 0:
            raise ValueError("sample_rate_hz must be positive")
        if not (
            0
            < self.start_frequency_hz
            < self.passband_start_hz
            < self.passband_stop_hz
            < self.stop_frequency_hz
            < self.sample_rate_hz / 2
        ):
            raise ValueError(
                "frequencies must satisfy 0 < start < passband_start < "
                "passband_stop < stop < sample_rate_hz / 2"
            )
        for name in (
            "sweep_duration_s",
            "pre_silence_s",
            "post_silence_s",
            "fade_in_s",
            "fade_out_s",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be nonnegative")
        if self.output_level_dbfs > 0:
            raise ValueError("output_level_dbfs must not exceed 0 dBFS")
        if self.amplitude == 0:
            raise ValueError("output_level_dbfs underflows to zero amplitude")
        # 元の秒数で成立していても、丸め後の1標本フェード等は不正になる。
        self.sample_counts()

    @property
    def amplitude(self) -> float:
        """量子化前の公称振幅上限A。生成後のpeakを1へ正規化する値ではない。"""
        return 10.0 ** (self.output_level_dbfs / 20.0)

    def sample_counts(self) -> SampleCounts:
        """要求秒数から検査済み整数長を返す。波形や録音配列は生成しない。"""
        return SampleCounts(
            sweep_samples=_sample_count(
                "sweep_duration_s", self.sweep_duration_s, self.sample_rate_hz
            ),
            pre_silence_samples=_sample_count(
                "pre_silence_s", self.pre_silence_s, self.sample_rate_hz
            ),
            post_silence_samples=_sample_count(
                "post_silence_s", self.post_silence_s, self.sample_rate_hz
            ),
            fade_in_samples=_sample_count("fade_in_s", self.fade_in_s, self.sample_rate_hz),
            fade_out_samples=_sample_count("fade_out_s", self.fade_out_s, self.sample_rate_hz),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class InverseConfig:
    """逆設計・適用の設定。αは無次元、作業メモリ予算はbyte（1 GiB=2**30 byte）。

    αからλを計算するには実励振が必要。M・G・Dの決定や資源見積もりは
    この設定クラスで実装せず、inverseモジュールが数値基準とともに扱う。
    予算はκとIRの線形畳み込み、派生IR・周波数解析でも、実配列長と
    各操作の作業見積もりに対して確認する。全係数の遅延推定と座標・位相の
    補正にも適用する。プロセス全体のRSS上限ではない。
    """

    regularization_alpha: float = 1e-8
    memory_budget_bytes: int = 4 * 2**30

    def __post_init__(self) -> None:
        alpha = _finite_real("regularization_alpha", self.regularization_alpha)
        if alpha <= 0:
            raise ValueError("regularization_alpha must be positive")
        budget = _integer("memory_budget_bytes", self.memory_budget_bytes, minimum=1)
        object.__setattr__(self, "regularization_alpha", alpha)
        object.__setattr__(self, "memory_budget_bytes", budget)


@dataclass(frozen=True, slots=True, kw_only=True)
class DelayConfig:
    """未補正配列ラグでの探索範囲[s]。電気側と音響側に別の設定を持てる。

    範囲の指定は直接音の判定ではない。全長IRとの閉区間の交差と候補の
    成立条件はpyrir.delayで検査する。ここでは秒数を標本へ丸めない。
    """

    search_start_s: float = -0.1
    search_stop_s: float = 1.0

    def __post_init__(self) -> None:
        start = _finite_real("search_start_s", self.search_start_s)
        stop = _finite_real("search_stop_s", self.search_stop_s)
        if start >= stop:
            raise ValueError("search_start_s must be less than search_stop_s")
        object.__setattr__(self, "search_start_s", start)
        object.__setattr__(self, "search_stop_s", stop)


@dataclass(frozen=True, slots=True, kw_only=True)
class CalibrationConfig:
    """音響測定前の電気ループバック回数。D016-Aの初期手順は5回・暫定補正。

    正整数を設定できるが、5回未満は反復安定性評価の回数不足になる。
    この設定だけで校正の成立や安定性を認定せず、事後取得も追加しない。
    """

    repetitions: int = 5

    def __post_init__(self) -> None:
        count = _integer("repetitions", self.repetitions, minimum=1)
        object.__setattr__(self, "repetitions", count)


@dataclass(frozen=True, slots=True, kw_only=True)
class IRWindowConfig:
    """未補正IRの整数ラグによる派生解析。既定は全長・矩形窓。

    範囲は[start_lag_samples, stop_lag_samples)で、Noneは原IRの端。
    単位はsampleで、逆処理の既知Dを除いた座標を使う。秒の暗黙丸めや
    ピークへの整列は行わない。窓は対称Tukey、taper_alphaは両端を合わせた
    テーパー区間の割合（0は矩形、1はHann）。実配列との範囲検査は適用時。
    """

    start_lag_samples: int | None = None
    stop_lag_samples: int | None = None
    taper_alpha: float = 0.0

    def __post_init__(self) -> None:
        for name in ("start_lag_samples", "stop_lag_samples"):
            value = getattr(self, name)
            if value is not None:
                lag = _integer(name, value, minimum=-sys.maxsize)
                if lag > sys.maxsize:
                    raise ValueError(f"{name} exceeds the platform sample-index limit")
                object.__setattr__(self, name, lag)
        if (
            self.start_lag_samples is not None
            and self.stop_lag_samples is not None
            and self.start_lag_samples >= self.stop_lag_samples
        ):
            raise ValueError("start_lag_samples must be less than stop_lag_samples")
        alpha = _finite_real("taper_alpha", self.taper_alpha)
        if not 0 <= alpha <= 1:
            raise ValueError("taper_alpha must lie within [0, 1]")
        object.__setattr__(self, "taper_alpha", alpha)


@dataclass(frozen=True, slots=True, kw_only=True)
class SpectrumConfig:
    """派生IRの周波数表示用設定。有限列の尺度と時間原点を維持する。

    fft_length=Noneは全IR長以上のnext_fast_lenを選ぶ。ゼロ埋めは周波数
    格子を細かくするだけで、失われた時間情報や物理的分解能を追加しない。
    phase_min_magnitudeは単位ゲイン1を基準とする非負の線形振幅閾値。
    既定0は厳密な零のみ位相未定義とし、SNRに基づく自動判定はしない。
    """

    fft_length: int | None = None
    phase_min_magnitude: float = 0.0

    def __post_init__(self) -> None:
        if self.fft_length is not None:
            length = _integer("fft_length", self.fft_length, minimum=1)
            if length > sys.maxsize:
                raise ValueError("fft_length exceeds the platform sample-index limit")
            object.__setattr__(self, "fft_length", length)
        minimum = _finite_real("phase_min_magnitude", self.phase_min_magnitude)
        if minimum < 0:
            raise ValueError("phase_min_magnitude must be nonnegative")
        object.__setattr__(self, "phase_min_magnitude", minimum)
