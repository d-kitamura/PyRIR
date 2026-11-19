"""P6.1の2水準比較用に、保存済みの1測定を照合し未補正の全長IRを読む。"""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np

from pyrir.analysis import frequency_response
from pyrir.config import DelayConfig
from pyrir.delay import estimate_peak_delay
from pyrir.measurement import load_measurement_session
from pyrir.storage import Recording, load_bundle
from pyrir.windowing import prepare_impulse_response

# 全水準、全試行に同じ未補正のラグ範囲を使う。P5の音響主ピーク探索と合わせる。
PEAK_SEARCH = DelayConfig(search_start_s=-0.1, search_stop_s=1.0)


def _comparison_settings(document: dict, acquisition: dict) -> dict:
    """固定条件を抜き出す。未選択デバイスや、その日に変わり得る既定出力を混ぜない。"""
    settings = document["settings"]
    selected = settings["selection"]
    inventory = acquisition["inventory"]
    devices = {device["index"]: device for device in inventory["devices"]}
    hosts = {host["index"]: host["name"] for host in inventory["hostapis"]}
    # 取得側設定には、制限時間やメモリ予算もある。経路・音量を決める情報だけ比べる。
    # setupは利用者の自由記述なので、付記(note等)を取り除いた条件を比べ、元の宣言も残す。
    setup = document["setup"] or {}
    return {
        "measurement": {
            k: v for k, v in settings["measurement"].items() if k != "output_level_dbfs"
        },
        "regularization_alpha": settings["inverse"]["regularization_alpha"],
        "setup": {
            k: v
            for k, v in setup.items()
            if k.lower() not in {"note", "notes", "comment", "comments"}
        },
        "selection": {k: v for k, v in selected.items() if k != "clock_evidence"},
        "host_api_name": hosts[selected["host_api"]],
        "input_device_name": devices[selected["input_device"]]["name"],
        "output_device_name": devices[selected["output_device"]]["name"],
        "transport": acquisition["transport"],
        "reported_sample_rate_hz": acquisition["reported_sample_rate_hz"],
    }


def _metadata(document: dict) -> dict:
    """未完了・過去形式のsessionにも存在する情報から記録する。欠測値を0で埋めない。"""
    selected = document.get("calibration_selection") or {}
    analysis = document.get("delay_analysis") or {}
    diagnostics = document.get("quality_diagnostics")
    cfg = document["settings"]["measurement"]
    return {
        "session_id": document["session_id"],
        "stream_id": document["stream_id"],
        "created_at": document["created_at"],
        "status": document["status"],
        "phase": document["phase"],
        "mode": document["mode"],
        "acquisition_status": document["acquisition_status"],
        "captured_samples": document["captured_samples"],
        "level_dbfs": cfg["output_level_dbfs"],
        "sample_rate_hz": cfg["sample_rate_hz"],
        "setup": document["setup"],
        "clock_evidence": document["settings"]["selection"]["clock_evidence"],
        "excitation_provenance": document["excitation_provenance"],
        "result_verified": document["result_verified"],
        "raw_bundle": document["raw_bundle"],
        "result_bundle": document["result_bundle"],
        "calibration": {
            "selected": bool(selected),
            "source_bundle_id": selected.get("source_bundle_id"),
            "record_id": selected.get("record_id"),
            "delay_status": analysis.get("status"),
        },
        "levels": document["levels"],
        "quality": document["quality"],
        "diagnostic_windows": None if diagnostics is None else diagnostics["windows"],
        "clipping": None if diagnostics is None else diagnostics["clipping"],
        "acquisition_reasons": document["reasons"],
        "warnings": document["warnings"],
        "bundle_warnings": document["bundle_warnings"],
        "failure": document["failure"],
        "reasons": [],
    }


def load_level_session(path: Path) -> tuple[dict, np.ndarray | None]:
    """全参照を製品readerで検査し、比較記録と通過帯域内の全FFTビンの振幅(dB)を返す。"""
    document = load_measurement_session(path)
    row = _metadata(document)
    # sessionの索引は録再中に更新され得る。読込検査時と異なる索引の指紋を結び付けない。
    index_bytes = (path / "session.json").read_bytes()
    stored_fields = {
        k: v for k, v in document.items() if k not in {"result_verified", "bundle_warnings"}
    }
    if json.loads(index_bytes) != stored_fields:
        raise ValueError("measurement index changed after session verification")
    row["session_json_sha256"] = hashlib.sha256(index_bytes).hexdigest()
    if document["mode"] != "measure":
        row["reasons"].append("not_measurement_mode")
    if document["status"] != "completed" or document["acquisition_status"] != "valid":
        row["reasons"].append("measurement_not_completed_and_valid")
    if not document["result_verified"] or not document["response_computed"]:
        row["reasons"].append("verified_full_ir_unavailable")
    if row["reasons"]:
        return row, None

    # readerがraw checkpointとresult内の原録音・IRとの対応を照合済み。
    # resultから両方を読み、校正版やWAVのトリミングを比較値に持ち込まない。
    reference = document["result_bundle"]
    bundle = load_bundle(path / reference["path"])
    if bundle.bundle_id != reference["bundle_id"]:
        raise ValueError("result bundle changed after session verification")
    ir = bundle.records[reference["response_record_id"]]
    (raw,) = (obj for obj in bundle.roots if isinstance(obj, Recording))
    acquisition = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
    try:
        row["comparison_settings"] = _comparison_settings(document, acquisition)
    except (KeyError, TypeError) as error:
        # 古い・破損した付随メタデータでは経路を推定しない。検査済みの取得履歴は残す。
        row["reasons"].append(f"missing recorded route: {error}")
        return row, None
    row["excitation_sha256"] = hashlib.sha256(
        raw.excitation.samples.astype("<f4", copy=False)
    ).hexdigest()
    row["inverse_sha256"] = hashlib.sha256(
        ir.design.coefficients.astype("<f8", copy=False)
    ).hexdigest()
    row["ir_samples"] = ir.samples.size
    row["first_lag_samples"] = -ir.offset_samples
    peak = estimate_peak_delay(ir, PEAK_SEARCH)
    row["peak_delay"] = {
        "search": asdict(PEAK_SEARCH),
        "status": peak.status,
        "reason": peak.reason,
        "lag_samples": peak.lag_samples,
        "delay_s": peak.delay_s,
        "integer_lag_samples": peak.integer_lag_samples,
        "peak_value": peak.peak_value,
    }

    # 1測定ずつ処理し、IR・窓・複素スペクトルは次の測定へ持ち越さない。
    spectrum = frequency_response(prepare_impulse_response(ir))
    bins = np.flatnonzero(spectrum.passband_mask)
    if not bins.size:
        row["reasons"].append("empty_passband")
        return row, None
    row["fft_length"] = spectrum.fft_length
    row["first_band_bin"] = int(bins[0])
    row["last_band_bin"] = int(bins[-1])
    # 異なる水準でも、実際に出した波形が指定の倍率関係になっているかを上位で照合する。
    # 保存配列のfloat32を渡す。集計側はこのキーを出力前に取り除く。
    row["_excitation"] = raw.excitation.samples
    return row, spectrum.magnitude_db[spectrum.passband_mask]
