"""音響録再を原保存・全長IRへ接続する。校正は明示選択したものだけを使う。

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

from pyrir._acquisition_models import _trace_budget, _validate_repetitions
from pyrir._loopback_context import LoopbackSetup, build_loopback_context
from pyrir._measurement_calibration import (
    MeasurementCalibration,
    load_measurement_calibration,
    prepare_measurement_calibration,
    save_measurement_delay,
)
from pyrir._measurement_session import (
    AVERAGED_SCHEMA_VERSION,
    FORMAT,
    SCHEMA_VERSION,
    SETUP_FLAG,
    load_measurement_session,
    retained_array_bytes,
    setup_snapshot,
)
from pyrir._storage_io import _directory_chain
from pyrir._sweep_average import synchronous_average
from pyrir.acquisition import AcquisitionConfig, AcquisitionControl, _validate_request, acquire
from pyrir.audio_devices import AudioInventory, AudioSelection
from pyrir.config import DelayConfig, InverseConfig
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

__all__ = [
    "MeasurementRunResult",
    "MeasurementCalibration",
    "run_measurement",
    "load_measurement_session",
    "load_measurement_calibration",
]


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
    """運用の終了状態と、取得・解析・保存それぞれの結果を区別する。

    recordingは全周期を含む原録音。反復時のresponse.recordingは解析に使った平均。
    """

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
    calibration_selection: dict | None = None
    delay_analysis: dict | None = None
    repetitions: int = 1

    def to_dict(self) -> dict:
        raw = self.recording
        diagnostic = (
            None if raw is None else json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
        )
        return {
            "path": str(self.path),
            "status": self.status,
            "mode": self.mode,
            **({"repetitions": self.repetitions} if self.repetitions > 1 else {}),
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
            "calibration_selection": deepcopy(self.calibration_selection),
            "delay_analysis": deepcopy(self.delay_analysis),
            "failure": _failure_summary(self.failure),
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
        }


def _metadata_budget(excitation, inventory, selection, config, setup_json, provenance, repetitions):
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
        + _trace_budget(config, repetitions)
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
    repetitions: int = 1,
    setup: dict[str, str | None] | None = None,
    acquisition_config: AcquisitionConfig | None = None,
    inverse_config: InverseConfig | None = None,
    enable_asio: bool = False,
    wav: bool = True,
    ir_wav_format: str = "full",
    control: AcquisitionControl | None = None,
    progress: Callable[[dict], None] | None = None,
    excitation_provenance: dict | None = None,
    calibration_selection: MeasurementCalibration | None = None,
    delay_config: DelayConfig | None = None,
) -> MeasurementRunResult:
    """1つのstreamで録再する。再試行せず、明示選択した校正だけを適用する。

    measureは音出し前にqを設計し、原録音を保存してから全長IRを計算する。
    repetitionsは正の整数。2回以上なら前後の無音を含む実励振を連続再生し、
    全周期を取得後、各周期の同じ標本位置で録音を平均してからIRを計算する。
    level_checkは逆設計・IRを作らず、全取得区間の振幅と固定の品質診断を要約する。
    有限で有効な取得のclip候補・全ゼロは警告として残し、IRも保持する。
    中断・欠損・非有限の取得から通常のIRは作らない。
    品質診断は原録音を変更せず、末尾応答の収束・SNR・取得の有効性を認定しない。
    校正を明示選択した場合だけ、保存qを再使用して主ピークと派生時間軸を
    別bundleへ保存する。波形を移動せず、未選択時は従来の処理を維持する。
    入出力ゲインはそれぞれ任意のメモで、省略・Noneのどちらも未申告を表す。

    新規sessionを予約した後の運用失敗は失敗正本と索引に残す。索引自体の
    I/O失敗や2度目の割込みは例外となり得る。予算はRSS全体の保証ではない。
    """
    if type(mode) is not str or mode not in ("measure", "level_check"):
        raise ValueError("mode must be measure or level_check")
    repetitions = _validate_repetitions(repetitions)
    if mode == "level_check" and repetitions != 1:
        raise ValueError("level_check requires repetitions=1")
    if type(ir_wav_format) is not str or ir_wav_format not in ("full", "lag_zero"):
        raise ValueError("ir_wav_format must be full or lag_zero")
    if mode == "level_check" and (inverse_config is not None or ir_wav_format != "full"):
        raise ValueError("level_check does not accept inverse settings or an IR WAV format")
    if mode == "level_check" and (calibration_selection is not None or delay_config is not None):
        raise ValueError("level_check does not accept calibration or delay settings")
    if calibration_selection is None:
        if delay_config is not None:
            raise ValueError("delay settings require an explicitly selected calibration")
    else:
        if type(calibration_selection) is not MeasurementCalibration:
            raise TypeError("calibration_selection must be MeasurementCalibration")
        delay_config = DelayConfig() if delay_config is None else delay_config
        if type(delay_config) is not DelayConfig:
            raise TypeError("delay_config must be DelayConfig")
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
    _validate_request(
        excitation, inventory, selection, acquisition_config, control, enable_asio, repetitions
    )
    _metadata_budget(
        excitation, inventory, selection, acquisition_config, setup_json, provenance, repetitions
    )
    prepared = None
    if calibration_selection is not None:
        prepared = prepare_measurement_calibration(
            calibration_selection,
            excitation,
            inventory,
            selection,
            acquisition_config,
            inverse_config,
            LoopbackSetup.from_dict(setup),
        )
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
    analyzed = context = delay_analysis = None
    calibration_summary = None if prepared is None else deepcopy(prepared.selection_summary)
    raw_path = raw_id = raw_record_id = result_path = result_id = response_id = None
    retained_bytes = retained_array_bytes(excitation, None, repetitions)
    reasons, warnings = [], []
    if prepared is not None:
        warnings.extend(
            dict(item, source_role="selected_calibration")
            for item in _bundle_warnings(prepared.selection.source)
        )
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
            calibration_summary,
            delay_analysis,
            repetitions,
        )
        document = result.to_dict()
        document.pop("path")
        document.update(
            format=FORMAT,
            schema_version=AVERAGED_SCHEMA_VERSION if repetitions > 1 else SCHEMA_VERSION,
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
                "delay": None if delay_config is None else asdict(delay_config),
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
            design = (
                design_inverse(
                    excitation.samples,
                    excitation.measurement_config,
                    inverse_config,
                    recording_samples=excitation.samples.size,
                )
                if prepared is None
                else prepared.design
            )
            roots.append(design)
            # raw/解析用コピーと全長zを保持する量。各演算の一時領域は別に検査する。
            retained_bytes = retained_array_bytes(
                excitation,
                design,
                repetitions,
                None if prepared is None else prepared.retained_bytes,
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
            **({"repetitions": repetitions} if repetitions > 1 else {}),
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
        if prepared is not None:
            phase = "calibration_context"
            context = build_loopback_context(
                captured, prepared.setup, block_id=prepared.selection.continue_block_id
            )
            raw = replace(raw, acquisition=dict(raw.acquisition, context=context))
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
            if repetitions > 1:
                analyzed = synchronous_average(raw, repetitions)
                response = estimate_impulse_response(analyzed.samples, design)
            else:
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
            notes=(
                f"IR input is the synchronous mean of {repetitions} periods. "
                "Original continuous acquisition is retained separately in raw."
                if repetitions > 1
                else f"P5.1 {mode}; original acquisition checkpoint is retained separately in raw."
            ),
        )
        result_path, result_id = saved.path, saved.bundle_id
        if response is not None:
            response_id = _manifest_roots(saved.path)[0]
        warnings.extend(_bundle_warnings(saved))
        if status == "running" and prepared is None:
            status = "completed"
    except (Exception, KeyboardInterrupt) as error:
        if status != "cancelled":
            status = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
        if failure is None:
            failure = _failure(phase, error, inputs=tuple(roots))
        reasons.append(f"save_result: {type(error).__name__}: {str(error) or 'cancelled'}")
        if getattr(error, "staging_path", None) is not None:
            reasons.append(f"staging_path: {error.staging_path}")
    if status == "running" and prepared is not None:
        # 原録音と通常IRの正本を確保してから、選択校正を含む派生解析へ進む。
        # ここでの失敗は既に保存したresultの成功IRや取得状態を書き換えない。
        phase = "save_delay_analysis"
        checkpoint()
        try:
            try:
                notify()
            except (Exception, KeyboardInterrupt):
                # progress/停止要求は子bundleの保存I/O失敗と区別する。
                phase = "delay_analysis"
                raise
            delayed = save_measurement_delay(
                path / "delay-analysis", prepared, response, analyzed, context, delay_config
            )
            delay_analysis = delayed.summary
            check_control()
            if delay_analysis["status"] == "applied":
                status = "completed"
            else:
                interrupted = (
                    delayed.failure is not None
                    and delayed.failure.error_type == "KeyboardInterrupt"
                )
                status = "cancelled" if interrupted else "failed"
                if interrupted:
                    control.cancel()
                reasons.append(
                    "delay_analysis: "
                    + (
                        delayed.failure.message
                        if delayed.failure is not None
                        else "requested delay correction is unavailable"
                    )
                )
        except (Exception, KeyboardInterrupt) as error:
            status = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
            reasons.append(f"{phase}: {type(error).__name__}: {str(error) or 'cancelled'}")
            if getattr(error, "staging_path", None) is not None:
                reasons.append(f"staging_path: {error.staging_path}")
    phase = "finished"
    return checkpoint()
