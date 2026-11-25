"""学校の既存記録を使い、11月19日のASIO校正を継続できる条件を照合する。

実行例: python docs/research/p6_3_calibration_reuse.py
school-acoustic-ir-01-review.zipを展開した場合は --asio-raw .../raw も指定できる。
"""

import argparse
import hashlib
import json
import math
from pathlib import Path

from pyrir._loopback_context import LoopbackSetup, validate_recording_context
from pyrir._measurement_calibration import (
    _validate_current_signature,
    validate_measurement_selection,
)
from pyrir._measurement_session import _check_raw
from pyrir.storage import load_bundle

HERE = Path(__file__).resolve().parent
CALIBRATION = "p5-4-school-calibration-d044-3-02-info.json"


def differing_keys(first: dict, second: dict) -> list[str]:
    return sorted(k for k in first.keys() | second.keys() if first.get(k) != second.get(k))


def applied_record(calibration: dict, session: dict) -> dict:
    """学校のCLIが検査した結果を取り出し、校正ID・明示選択・減算の向きを照合する。"""
    selection = session["calibration_selection"]
    validate_measurement_selection(selection)
    result = calibration["result_bundle"]
    applied = session["delay_analysis"]
    reference = calibration["calibration"]
    if not (
        session["result_verified"]
        and session["status"] == "completed"
        and calibration["calibration_verified"]
        and selection["source_bundle_id"] == result["bundle_id"]
        and selection["record_id"] == result["calibration_record_id"]
        and selection["continue_block_id"] == calibration["block_id"]
        and selection["calibration"] == reference == applied["reference"]
        and applied["status"] == "applied"
        and applied["compatibility"]["can_apply"]
    ):
        raise ValueError("保存された校正・選択・適用結果を照合できません")
    _validate_current_signature(selection, session["settings"], raw=None, response=None)
    total = applied["estimate"]["lag_samples"]
    corrected = applied["residual_delay_samples"]
    if not math.isclose(total - reference["median_samples"], corrected, rel_tol=0, abs_tol=1e-12):
        raise ValueError("補正後主ピークが総主ピークと校正中央値の差に一致しません")
    return {
        "session_id": session["session_id"],
        "stream_id": session["stream_id"],
        "recorded_compatibility": applied["compatibility"],
        "total_peak_samples": total,
        "corrected_peak_samples": corrected,
    }


def verify_asio_raw(path: Path, session: dict) -> dict:
    """実際の原録音を検査できる01のみ。録音と無関係な値でcontextを補完しない。"""
    bundle = load_bundle(path)
    ref = session["raw_bundle"]
    if bundle.bundle_id != ref["bundle_id"] or ref["record_id"] not in bundle.manifest["roots"]:
        raise ValueError("校正適用01のraw参照と一致しません")
    raw = bundle.records[ref["record_id"]]
    _check_raw(bundle, raw, session)
    selected = session["calibration_selection"]
    _validate_current_signature(selected, session["settings"], raw, response=None)
    validate_recording_context(
        raw, LoopbackSetup.from_dict(session["setup"]), block_id=selected["continue_block_id"]
    )
    context = raw.acquisition["context"]
    ref_context = selected["reference_context"]
    changed_config = differing_keys(dict(ref_context["configuration"]), dict(context.configuration))
    changed_path = differing_keys(dict(ref_context["path"]), dict(context.path))
    if changed_config or context.block_id != ref_context["block_id"]:
        raise ValueError("ASIO原録音と使用校正の取得構成またはblockが異なります")
    return {
        "manifest_sha256": hashlib.sha256((path / "manifest.json").read_bytes()).hexdigest(),
        "bundle_id": bundle.bundle_id,
        "stream_id": context.stream_id,
        "block_id_matches": True,
        "actual_excitation_matches_signature": True,
        "configuration_differences_including_reported_timing": changed_config,
        "declared_path_differences": changed_path,
        "restart_verified": context.restart_verified,
    }


def recorded_differences(before: dict, after: dict) -> dict:
    """両方に記録された要求を比較する。機器の実バッファ長や物理的な状態は推測しない。"""
    original, current = before["settings"], after["settings"]
    conditions = {}
    for section in ("measurement", "selection"):
        for key in differing_keys(original[section], current[section]):
            conditions[f"{section}.{key}"] = [original[section][key], current[section][key]]
    for section, keys in (
        ("acquisition", ("blocksize", "latency")),
        ("inverse", ("regularization_alpha",)),
    ):
        if original[section] is None or current[section] is None:
            continue
        for key in keys:
            if original[section][key] != current[section][key]:
                conditions[f"{section}.{key}"] = [original[section][key], current[section][key]]
    first_setup, last_setup = before["setup"] or {}, after["setup"] or {}
    for key in ("connection_id", "driver", "driver_version", "driver_buffer"):
        if key in first_setup and key in last_setup and first_setup[key] != last_setup[key]:
            conditions["setup." + key] = [first_setup[key], last_setup[key]]
    return conditions


def unselected_record(calibration: dict, session: dict) -> dict:
    """実際に選択のなかった試行を遡及比較する。欠けた申告は欠測のまま残す。"""
    if session["calibration_selection"] is not None or session["delay_analysis"] is not None:
        raise ValueError("校正未選択の比較に選択済みsessionが含まれています")
    conditions = recorded_differences(calibration, session)
    # 旧校正を実際に選択・適用した試行ではない。確認できた必要条件だけで判定する。
    if not conditions:
        raise ValueError("この記録では旧校正と異なる条件を特定できません")
    return {
        "session_id": session["session_id"],
        "measurement_mode": session["mode"],
        "calibration_selected": False,
        "observed_differences": conditions,
        "missing_calibration_setup_fields": sorted(
            calibration["setup"].keys() - (session["setup"] or {}).keys()
        ),
        "conclusion": "old_reference_incompatible_from_observed_fields",
    }


def run(asio_raw: Path | None) -> dict:
    sources = {}

    def read(name):
        payload = (HERE / name).read_bytes()
        sources[name] = hashlib.sha256(payload).hexdigest()
        return json.loads(payload)

    calibration = read(CALIBRATION)
    acoustics = [read(f"p5-4-school-acoustic-ir-{i:02d}-info.json") for i in range(1, 4)]
    selected = acoustics[0]["calibration_selection"]
    if any(item["calibration_selection"] != selected for item in acoustics[1:]):
        raise ValueError("音響3回で元校正のグラフ・条件・解析署名が一致しません")
    reports = [applied_record(calibration, item) for item in acoustics]
    if len({item["stream_id"] for item in reports}) != 3:
        raise ValueError("音響3回のstreamが重複しています")
    shared = "school-p63-shared-after-restart-01-session.json"
    exclusive = "school-p63-exclusive-level-02-session.json"
    b960 = "school-p63-exclusive-b960-02-session.json"
    others = {
        name: read(name)
        for name in (
            "school-p61-take-01-session.json",
            "school-p61-take-02-session.json",
            "school-p63-ir-01-session.json",
            shared,
            exclusive,
            b960,
        )
    }
    # 原録音の検査結果に含まれる実励振の指紋も照合して、モード差と水準差を分ける。
    captures = {}
    for name, report in (
        (exclusive, "school-p63-exclusive-02-clicks.json"),
        (b960, "school-p63-b960-02-clicks.json"),
    ):
        check = read(report)
        for trial, role in ((shared, "shared"), (name, "exclusive")):
            raw = check[role]["capture"]
            session = others[trial]
            if (
                not check["excitation_arrays_identical"]
                or raw["session_id"] != session["session_id"]
                or raw["raw_bundle_id"] != session["raw_bundle"]["bundle_id"]
                or raw["wasapi_mode"] != session["settings"]["selection"]["wasapi_mode"]
                or (trial in captures and captures[trial] != raw["excitation_payload_sha256"])
            ):
                raise ValueError("WASAPI sessionと原録音検査の参照を照合できません")
            captures[trial] = raw["excitation_payload_sha256"]
    pairs = []
    for first, last, expected_key in (
        (shared, exclusive, "selection.wasapi_mode"),
        (exclusive, b960, "acquisition.blocksize"),
    ):
        changes = recorded_differences(others[first], others[last])
        if captures[first] != captures[last] or set(changes) != {expected_key}:
            raise ValueError("同じ実励振・同一端点での切り分け条件に一致しません")
        pairs.append(
            {
                "from_session": first,
                "to_session": last,
                "excitation_f32le_sha256": captures[first],
                "observed_differences": changes,
            }
        )
    return {
        "calibration_id": calibration["calibration"]["calibration_id"],
        "source_bundle_id": calibration["result_bundle"]["bundle_id"],
        "reference_record_id": calibration["calibration_record_id"],
        "block_id": calibration["block_id"],
        "status": calibration["calibration"]["status"],
        "median_samples": calibration["calibration"]["median_samples"],
        "range_samples": calibration["calibration"]["range_samples"],
        "sample_rate_hz": calibration["settings"]["measurement"]["sample_rate_hz"],
        "school_verified_applied_asio": reports,
        "first_acoustic_raw_check": None
        if asio_raw is None
        else verify_asio_raw(asio_raw, acoustics[0]),
        "retrospective_unselected": {
            name: unselected_record(calibration, session) for name, session in others.items()
        },
        "unselected_wasapi_pairs": pairs,
        "input_json_sha256": sources,
        "scope": {
            "calibration_bundle_samples_reloaded": False,
            "saved_inverse_coefficients_reloaded": False,
            "new_physical_reuse_or_restart_test": False,
            "new_correction_applied": False,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asio-raw", type=Path, help="学校の音響01のrawフォルダー")
    print(
        json.dumps(run(parser.parse_args().asio_raw), indent=2, ensure_ascii=False, allow_nan=False)
    )
