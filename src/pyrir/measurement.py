"""1回の音響録再を原保存・全長IRへ接続する。校正を自動適用しない。

レベル確認も同じ実励振を一度再生する。違いは逆フィルタ設計とIR解析を
行わない点であり、短縮スイープ・連続メーター・自動ゲイン操作ではない。
機器名や物理経路に依存せず、取得状態と品質警告を分けて保存する。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import uuid4

from pyrir._measurement_session import (
    FORMAT,
    SCHEMA_VERSION,
    SETUP_FLAG,
    load_measurement_session,
    setup_snapshot,
)
from pyrir._storage_io import _directory_chain
from pyrir.acquisition import AcquisitionConfig, AcquisitionControl, _validate_request, acquire
from pyrir.audio_devices import AudioInventory, AudioSelection
from pyrir.config import InverseConfig
from pyrir.inverse import ImpulseResponse, design_inverse, estimate_impulse_response
from pyrir.levels import signal_levels
from pyrir.loopback import _atomic_index, _bundle_warnings, _failure, _manifest_roots, _now
from pyrir.quality import assess_recording_quality
from pyrir.storage import (
    OperationFailure,
    Recording,
    RecordMetadata,
    StorageResourceError,
    StoredExcitation,
    _destination,
    _provenance,
    save_bundle,
)

__all__ = ["MeasurementRunResult", "run_measurement", "load_measurement_session"]


def _failure_summary(failure: OperationFailure | None) -> dict | None:
    if failure is None:
        return None
    return {
        "operation": failure.operation,
        "error_type": failure.error_type,
        "message": failure.message,
    }


@dataclass(frozen=True, slots=True)
class MeasurementRunResult:
    """運用の終了状態と、取得・解析・保存それぞれの結果を区別する。"""

    path: Path
    status: str
    mode: str
    session_id: str
    attempted: bool
    outcome: str | None
    recording: Recording | None
    response: ImpulseResponse | None
    failure: OperationFailure | None
    raw_bundle_path: Path | None
    raw_bundle_id: str | None
    raw_record_id: str | None
    result_bundle_path: Path | None
    result_bundle_id: str | None
    response_record_id: str | None
    levels: dict
    reasons: tuple[str, ...]
    warnings: tuple[dict, ...]
    quality_diagnostics: dict | None = None

    def to_dict(self) -> dict:
        raw = self.recording
        diagnostic = (
            None if raw is None else json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
        )
        return {
            "path": str(self.path),
            "status": self.status,
            "mode": self.mode,
            "session_id": self.session_id,
            "attempted": self.attempted,
            "outcome": self.outcome,
            "acquisition_status": None if raw is None else raw.acquisition["status"],
            "stream_id": None if diagnostic is None else diagnostic["stream_id"],
            "captured_samples": 0 if raw is None or raw.samples is None else raw.samples.size,
            "response_computed": self.response is not None,
            "response_record_id": self.response_record_id,
            "raw_bundle": None
            if self.raw_bundle_path is None
            else {"path": "raw", "bundle_id": self.raw_bundle_id, "record_id": self.raw_record_id},
            "result_bundle": None
            if self.result_bundle_path is None
            else {
                "path": "result",
                "bundle_id": self.result_bundle_id,
                "response_record_id": self.response_record_id,
            },
            "levels": deepcopy(self.levels),
            "quality": [] if raw is None else list(raw.quality),
            "quality_diagnostics": deepcopy(self.quality_diagnostics),
            "failure": _failure_summary(self.failure),
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
        }


def _metadata_budget(excitation, inventory, selection, config, setup_json, provenance):
    """取得層と同じ原保存見積りへ追加の文字列snapshotの量を含める。"""
    metadata = {
        "inventory": inventory.to_dict(),
        "selection": selection.to_dict(),
        "config": config.to_dict(),
        "measurement": asdict(excitation.measurement_config),
    }
    embedded = json.dumps(
        json.dumps(metadata, ensure_ascii=False, allow_nan=False), ensure_ascii=True
    )
    extra = json.dumps(
        {SETUP_FLAG: setup_json, "excitation_provenance": provenance},
        ensure_ascii=True,
        allow_nan=False,
    )
    estimated = (
        4 * 2**20
        + len(embedded.encode("utf-8"))
        + 2 * len(extra.encode("utf-8"))
        + config.max_callback_records * 1024
    )
    if estimated > 16 * 2**20:
        raise StorageResourceError(
            "acquisition diagnostic/setup metadata exceeds the estimated 16 MiB raw manifest budget"
        )


def run_measurement(
    destination,
    excitation: StoredExcitation,
    inventory: AudioInventory,
    selection: AudioSelection,
    *,
    mode: str = "measure",
    setup: dict[str, str] | None = None,
    acquisition_config: AcquisitionConfig | None = None,
    inverse_config: InverseConfig | None = None,
    enable_asio: bool = False,
    wav: bool = True,
    ir_wav_format: str = "full",
    control: AcquisitionControl | None = None,
    progress: Callable[[dict], None] | None = None,
    excitation_provenance: dict | None = None,
) -> MeasurementRunResult:
    """実励振を1回だけ録再する。失敗後の再試行や校正適用は行わない。

    measureは音出し前にqを設計し、原録音を保存してから全長IRを計算する。
    level_checkは逆設計・IRを作らず、全取得区間の振幅と固定の品質診断を要約する。
    有限で有効な取得のclip候補・全ゼロは警告として残し、IRも保持する。
    中断・欠損・非有限の取得から通常のIRは作らない。
    品質診断は原録音を変更せず、末尾応答の収束・SNR・取得の有効性を認定しない。

    新規sessionを予約した後の運用失敗は失敗正本と索引に残す。索引自体の
    I/O失敗や2度目の割込みは例外となり得る。予算はRSS全体の保証ではない。
    """
    if type(mode) is not str or mode not in ("measure", "level_check"):
        raise ValueError("mode must be measure or level_check")
    if type(ir_wav_format) is not str or ir_wav_format not in ("full", "lag_zero"):
        raise ValueError("ir_wav_format must be full or lag_zero")
    if mode == "level_check" and (inverse_config is not None or ir_wav_format != "full"):
        raise ValueError("level_check does not accept inverse settings or an IR WAV format")
    if mode == "measure":
        inverse_config = InverseConfig() if inverse_config is None else inverse_config
        if type(inverse_config) is not InverseConfig:
            raise TypeError("inverse_config must be InverseConfig")
    acquisition_config = AcquisitionConfig() if acquisition_config is None else acquisition_config
    control = AcquisitionControl() if control is None else control
    if progress is not None and not callable(progress):
        raise TypeError("progress must be callable or None")
    setup, setup_json = setup_snapshot(setup)
    provenance = deepcopy(excitation_provenance)
    if provenance is not None:
        _provenance(provenance)
    _validate_request(excitation, inventory, selection, acquisition_config, control, enable_asio)
    _metadata_budget(excitation, inventory, selection, acquisition_config, setup_json, provenance)
    path = _destination(destination, wav, ir_wav_format)
    _directory_chain(path.parent)
    excitation = StoredExcitation(
        excitation.samples,
        excitation.measurement_config,
        excitation.source,
        excitation.sample_counts,
    )
    levels = {"output": signal_levels(excitation.samples), "input": signal_levels(None)}
    roots, bindings = [excitation], []
    metadata = [] if provenance is None else [RecordMetadata(excitation, provenance)]
    session_id, created_at = str(uuid4()), _now()
    status, phase = "running", "preflight"
    attempted, outcome = False, None
    raw = response = failure = quality_diagnostics = None
    raw_path = raw_id = raw_record_id = result_path = result_id = response_id = None
    retained_bytes = 16 * excitation.samples.size
    reasons, warnings = [], []
    if levels["output"]["state"] == "zero":
        warnings.append(
            {
                "code": "zero_output_signal",
                "severity": "warning",
                "message": "計画励振の全標本がゼロです。",
            }
        )
    path.mkdir()

    def checkpoint():
        result = MeasurementRunResult(
            path,
            status,
            mode,
            session_id,
            attempted,
            outcome,
            raw,
            response,
            failure,
            raw_path,
            raw_id,
            raw_record_id,
            result_path,
            result_id,
            response_id,
            levels,
            tuple(reasons),
            tuple(warnings),
            quality_diagnostics,
        )
        document = result.to_dict()
        document.pop("path")
        document.update(
            format=FORMAT,
            schema_version=SCHEMA_VERSION,
            created_at=created_at,
            updated_at=_now(),
            phase=phase,
            setup=setup,
            excitation_provenance=provenance,
            planned_retained_array_bytes=retained_bytes,
            settings={
                "measurement": asdict(excitation.measurement_config),
                "acquisition": asdict(acquisition_config),
                "inverse": None if inverse_config is None else asdict(inverse_config),
                "selection": selection.to_dict(),
                "wav": wav,
                "ir_wav_format": ir_wav_format,
            },
        )
        _atomic_index(path, document)
        return result

    def check_control():
        if control.cancel_requested or control.stop_requested:
            raise KeyboardInterrupt("measurement cancelled")

    def notify(*, honor_control=True):
        if honor_control:
            check_control()
        if progress is not None:
            progress({"phase": phase, "mode": mode, "path": str(path)})
        if honor_control:
            check_control()

    checkpoint()
    try:
        check_control()
        design = None
        if mode == "measure":
            phase = "design_inverse"
            checkpoint()
            notify()
            design = design_inverse(
                excitation.samples,
                excitation.measurement_config,
                inverse_config,
                recording_samples=excitation.samples.size,
            )
            roots.append(design)
            # raw/解析用コピーと全長zを保持する量。各演算の一時領域は別に検査する。
            retained_bytes = (
                32 * excitation.samples.size
                + 8 * (excitation.samples.size + design.coefficients.size - 1)
                + sum(
                    array.nbytes
                    for array in (
                        excitation.samples,
                        design.excitation,
                        design.coefficients,
                        design.effective_kernel,
                    )
                )
            )
            if retained_bytes > inverse_config.memory_budget_bytes:
                raise StorageResourceError(
                    "planned measurement retained arrays exceed inverse memory budget"
                )
        phase = "acquire"
        checkpoint()
        notify()
        attempted = True
        checkpoint()
        captured = acquire(
            excitation,
            inventory,
            selection,
            config=acquisition_config,
            control=control,
            enable_asio=enable_asio,
        )
        raw = captured.to_recording()
        outcome = captured.outcome
        levels["input"] = None
        # 原保存が失敗しても、resultへ救済する原録音の品質通知を失わない。
        warnings.extend(deepcopy(raw.quality))
        roots.insert(0, raw)
        if provenance is not None:
            metadata.append(RecordMetadata(raw.excitation, provenance))
        # 機材申告はcontextへ推定変換しない。P5.3の校正適合判定とは別のsnapshot。
        flags = dict(raw.acquisition["flags"], **{SETUP_FLAG: setup_json})
        raw = replace(raw, acquisition=dict(raw.acquisition, flags=flags, context=None))
        roots[0] = raw
        phase = "save_raw"
        saved = save_bundle(
            path / "raw",
            (raw,),
            wav=wav,
            metadata=() if provenance is None else (RecordMetadata(raw.excitation, provenance),),
        )
        raw_path, raw_id, raw_record_id = (
            saved.path,
            saved.bundle_id,
            _manifest_roots(saved.path)[0],
        )
        warnings.extend(_bundle_warnings(saved))
        checkpoint()
        phase = "level_summary"
        # rawを安全に保存してから要約する。予期しない要約例外は未計算をnullで示す。
        levels["input"] = None
        # 取得中のcancel後も、保存できた部分録音の診断は残す。progress自身の
        # 例外や再度のKeyboardInterruptは従来どおり失敗/中断として保持する。
        notify(honor_control=False)
        levels["input"] = signal_levels(raw.samples)
        if levels["input"]["state"] == "zero":
            warnings.append(
                {
                    "code": "zero_input_signal",
                    "severity": "warning",
                    "message": "録音の全標本がゼロです。接続・経路・レベルを確認してください。",
                }
            )
        phase = "quality_diagnostics"
        checkpoint()
        notify(honor_control=False)
        quality_diagnostics = assess_recording_quality(raw)
        warnings.extend(deepcopy(quality_diagnostics["warnings"]))
        phase = "validate_acquisition"
        if captured.status != "valid":
            if outcome in ("cancelled", "stopped"):
                raise KeyboardInterrupt("; ".join(captured.reasons) or f"acquisition {outcome}")
            raise ValueError("invalid acquisition: " + "; ".join(raw.acquisition["reasons"]))
        if levels["input"]["state"] not in ("finite", "zero"):
            raise ValueError("valid acquisition requires a finite nonempty recording")
        check_control()
        if mode == "measure":
            phase = "analyze"
            checkpoint()
            notify()
            response = estimate_impulse_response(raw.samples, design)
            analyzed = Recording(
                samples=response.recording,
                acquired_samples=raw.samples,
                sample_rate_hz=raw.sample_rate_hz,
                excitation=raw.excitation,
                acquisition=raw.acquisition,
                quality=raw.quality,
            )
            bindings.append((response, analyzed))
            roots.insert(0, response)
            check_control()
    except (Exception, KeyboardInterrupt) as error:
        status = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
        control.cancel()
        failure = _failure(phase, error, inputs=tuple(roots))
        roots.append(failure)
        reasons.append(f"{phase}: {type(error).__name__}: {str(error) or 'cancelled'}")
    phase = "save_result"
    checkpoint()
    try:
        saved = save_bundle(
            path / "result",
            tuple(roots),
            wav=wav,
            ir_wav_format=ir_wav_format,
            recording_sources=tuple(bindings),
            metadata=tuple(metadata),
            notes=f"P5.1 {mode}; original acquisition checkpoint is retained separately in raw.",
        )
        result_path, result_id = saved.path, saved.bundle_id
        if response is not None:
            response_id = _manifest_roots(saved.path)[0]
        warnings.extend(_bundle_warnings(saved))
        if status == "running":
            status = "completed"
    except (Exception, KeyboardInterrupt) as error:
        if status != "cancelled":
            status = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
        if failure is None:
            failure = _failure(phase, error, inputs=tuple(roots))
        reasons.append(f"save_result: {type(error).__name__}: {str(error) or 'cancelled'}")
        if getattr(error, "staging_path", None) is not None:
            reasons.append(f"staging_path: {error.staging_path}")
    phase = "finished"
    return checkpoint()
