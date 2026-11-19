"""保存境界の値と診断。数値コアの結果を保存時に再計算しないための容器。

結果dataclassが持たない生録音の取得情報・励振条件・失敗を明示的に渡す。
取得日時や機器の品質を配列から推測せず、不明は不明のまま保持する。
"""

import math
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from pyrir.config import MeasurementConfig, SampleCounts, _finite_real


class StorageError(ValueError):
    """保存形式・参照・数値関係が不正。部分的な成功オブジェクトは返さない。"""


class StorageWriteError(OSError):
    """正本を完成できなかった。残っている一時保存先を診断へ含める。"""

    def __init__(self, message: str, *, staging_path: Path | None = None):
        self.staging_path = staging_path
        super().__init__(message)


class StorageResourceError(MemoryError):
    """読込用の資源予算・構造上限を超えた。数値精度は下げて回避しない。"""


def _owned_samples(value: np.ndarray, name: str) -> np.ndarray:
    if type(value) is not np.ndarray:
        raise TypeError(f"{name} must be a plain NumPy ndarray, without a mask/subclass")
    if value.ndim != 1 or value.dtype.kind != "f" or value.dtype.itemsize not in (4, 8):
        raise ValueError(f"{name} must be a one-dimensional float32/float64 array")
    # 生録音には失敗した取得の空列・NaNもあり得る。取得状態との整合は
    # codec/分野検証で判定し、このコピーで値やNaN payloadを修復しない。
    result = np.array(value, copy=True, order="C")
    result.flags.writeable = False
    return result


def unknown_acquisition(*, not_acquired: bool = False) -> dict[str, Any]:
    """数値配列だけから、実機の取得成功・元dtype・測定日時を作り出さない。"""
    return {
        "status": "unknown",
        "completion": "not_started" if not_acquired else "unknown",
        "expected_samples": None,
        "captured_at": None,
        "source_dtype": None,
        "encoding": None,
        "context": None,
        "reasons": ["samples were not acquired"] if not_acquired else [],
        "flags": {},
    }


@dataclass(frozen=True, slots=True)
class StoredExcitation:
    """実際のfloat32励振と、その生成条件。理想式から再生成しない。"""

    samples: np.ndarray
    measurement_config: MeasurementConfig
    source: str = "provided"
    sample_counts: SampleCounts | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.measurement_config, MeasurementConfig):
            raise TypeError("measurement_config must be a MeasurementConfig")
        samples = _owned_samples(self.samples, "samples")
        if samples.dtype.itemsize != 4:
            raise ValueError("stored excitation must contain actual float32 output")
        if self.source not in ("provided", "recovered_from_design"):
            raise ValueError("unknown excitation source")
        counts = self.sample_counts
        if counts is None:
            counts = self.measurement_config.sample_counts()
        if not isinstance(counts, SampleCounts):
            raise TypeError("sample_counts must be SampleCounts")
        object.__setattr__(self, "samples", samples)
        object.__setattr__(self, "sample_counts", counts)


@dataclass(frozen=True, slots=True)
class Recording:
    """録音だけでも保存できる境界。未取得・部分取得と成功解析を区別する。

    acquisitionの全キーは保存仕様§5参照。省略時は取得不明となる。
    samples=Noneは未取得を示す。元取得列が別に残る場合だけacquired_samplesへ渡す。
    """

    samples: np.ndarray | None
    sample_rate_hz: float
    excitation: StoredExcitation | None = None
    acquired_samples: np.ndarray | None = None
    acquisition: dict[str, Any] | None = None
    quality: tuple[dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        fs = _finite_real("sample_rate_hz", self.sample_rate_hz)
        if fs <= 0:
            raise ValueError("sample_rate_hz must be positive")
        if self.excitation is not None and not isinstance(self.excitation, StoredExcitation):
            raise TypeError("excitation must be StoredExcitation or None")
        for name in ("samples", "acquired_samples"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _owned_samples(value, name))
        acquisition = self.acquisition
        if acquisition is None:
            acquisition = unknown_acquisition(not_acquired=self.samples is None)
        if not isinstance(acquisition, dict):
            raise TypeError("acquisition must be a dictionary")
        if not isinstance(self.quality, (tuple, list)):
            raise TypeError("quality must be a sequence of quality dictionaries")
        object.__setattr__(self, "sample_rate_hz", fs)
        object.__setattr__(self, "acquisition", deepcopy(acquisition))
        object.__setattr__(self, "quality", tuple(deepcopy(self.quality)))


@dataclass(frozen=True, slots=True)
class OperationFailure:
    """失敗の値を保存する。例外の実行可能なオブジェクトは直列化しない。"""

    operation: str
    error_type: str
    message: str
    inputs: tuple[object, ...] = ()
    requested_settings: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_exception(
        cls,
        operation: str,
        error: Exception,
        *,
        inputs: tuple[object, ...] = (),
        requested_settings: dict[str, Any] | None = None,
    ) -> "OperationFailure":
        """既知の数値例外の全試行・資源・適合性を取り込み、未知情報は補わない。"""
        from pyrir.correction import CorrectionError
        from pyrir.inverse import InverseDesignError, InverseResourceError

        if not isinstance(error, Exception):
            raise TypeError("error must be an Exception")
        diagnostics: dict[str, Any] = {}
        if isinstance(error, (InverseDesignError, InverseResourceError)):
            diagnostics.update(
                attempts=error.attempts,
                method_version="finite-regularized-fir-v1",
                acceptance_criteria_version="inverse-acceptance-v1",
            )
        if isinstance(error, InverseResourceError):
            diagnostics.update(required_bytes=error.required_bytes, budget_bytes=error.budget_bytes)
        if isinstance(error, CorrectionError):
            diagnostics["compatibility"] = error.compatibility
        # 各モジュールで共有している資源例外の公開属性だけを取り込む。
        from pyrir.analysis import SpectrumMemoryError
        from pyrir.convolution import ConvolutionMemoryError
        from pyrir.correction import CorrectionMemoryError
        from pyrir.delay import DelayMemoryError
        from pyrir.windowing import WindowingMemoryError

        if isinstance(
            error,
            (
                SpectrumMemoryError,
                ConvolutionMemoryError,
                CorrectionMemoryError,
                DelayMemoryError,
                WindowingMemoryError,
            ),
        ):
            diagnostics.update(
                estimated_workspace_bytes=error.estimated_workspace_bytes,
                memory_budget_bytes=error.memory_budget_bytes,
            )
        return cls(
            operation=operation,
            error_type=type(error).__name__,
            message=str(error),
            inputs=tuple(inputs),
            requested_settings={} if requested_settings is None else deepcopy(requested_settings),
            diagnostics=diagnostics,
        )


def _analysis_json(value: object, name: str, *, depth: int = 0) -> object:
    """再解析の設定・比較は有限なJSON値だけ。実行可能な診断型は含めない。"""
    if depth > 32:
        raise ValueError(f"{name}: JSON nesting/cycle exceeds 32 levels")
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise ValueError(f"{name}: JSON object keys must be strings")
        return {
            key: _analysis_json(item, f"{name}.{key}", depth=depth + 1)
            for key, item in value.items()
        }
    if type(value) is list:
        return [
            _analysis_json(item, f"{name}[{index}]", depth=depth + 1)
            for index, item in enumerate(value)
        ]
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError(f"{name}: expected a finite JSON value")


@dataclass(frozen=True, slots=True)
class AnalysisRun:
    """再解析1回の入力・出力・失敗と比較記録。元結果を置換しない。

    failureがある場合も、そこまでに完成したoutputsを保存できる。
    比較不能な指標はnull（None）と理由で記録し、NaNをJSONへ流さない。
    """

    operation: Literal["reuse_inverse", "redesign_inverse"]
    inputs: tuple[object, ...]
    outputs: tuple[object, ...]
    failure: OperationFailure | None
    settings: dict[str, Any]
    comparisons: dict[str, Any]
    method_version: str = "offline-reanalysis-v1"

    def __post_init__(self) -> None:
        if self.operation not in ("reuse_inverse", "redesign_inverse"):
            raise ValueError("unknown analysis operation")
        if self.method_version != "offline-reanalysis-v1":
            raise ValueError("unsupported analysis method version")
        if type(self.inputs) is not tuple or not self.inputs:
            raise ValueError("analysis inputs must be a nonempty tuple")
        if type(self.outputs) is not tuple:
            raise ValueError("analysis outputs must be a tuple")
        if self.failure is not None and type(self.failure) is not OperationFailure:
            raise ValueError("analysis failure must be OperationFailure or None")
        if self.failure is None and not self.outputs:
            raise ValueError("successful analysis must contain outputs")
        for name in ("settings", "comparisons"):
            value = getattr(self, name)
            if type(value) is not dict:
                raise ValueError(f"analysis {name} must be a JSON object")
            object.__setattr__(self, name, _analysis_json(value, name))

    @property
    def status(self) -> str:
        return "failed" if self.failure is not None else "success"


@dataclass(frozen=True, slots=True)
class RecordMetadata:
    """呼出し側が知っている処理時の出自。resultのidentityに対応付ける。"""

    result: object
    provenance: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StorageWarning:
    """正本の成功と分けて知らせる交換用artifactの診断。"""

    artifact_id: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class StorageSizeEstimate:
    """書込み前の容量見積り。filesystemのブロックや他プロセスは含まない。"""

    npy_bytes: int
    wav_bytes: int
    manifest_reserve_bytes: int
    available_bytes: int

    @property
    def total_bytes(self) -> int:
        return self.npy_bytes + self.wav_bytes + self.manifest_reserve_bytes


@dataclass(frozen=True, slots=True)
class SaveResult:
    """返却された時点で正本は完成済み。WAVの成否は別に確認する。"""

    path: Path
    bundle_id: str
    artifacts: tuple[dict[str, Any], ...]
    warnings: tuple[StorageWarning, ...]
    size_estimate: StorageSizeEstimate
    # 派生保存の追加rootも、巨大bundleを再読込せず正確なIDで案内する。
    root_ids: tuple[str, ...] = ()

    @property
    def all_wavs_written(self) -> bool:
        return all(artifact["status"] == "written" for artifact in self.artifacts)


@dataclass(frozen=True, slots=True)
class LoadedBundle:
    """検査済み正本と元manifest。読込だけでは数値解析をやり直さない。"""

    path: Path
    manifest: dict[str, Any]
    records: Mapping[str, object]
    roots: tuple[object, ...]
    warnings: tuple[StorageWarning, ...]
    arrays: Mapping[str, np.ndarray] = field(default_factory=dict, repr=False)

    @property
    def bundle_id(self) -> str:
        return self.manifest["bundle_id"]

    @property
    def artifacts(self) -> tuple[dict[str, Any], ...]:
        return tuple(self.manifest["artifacts"])


@dataclass(frozen=True, slots=True)
class WavFormatChoice:
    """GUI/CLI共通の保存形式と理由付きの利用可否。画面自体はP7で作る。"""

    value: str
    label: str
    available: bool
    help_text: str
    reason: str | None = None
