"""P6.1の2水準×3回を保存済みsessionから読み、同水準と水準間のIR振幅差を比較する。

6つのフォルダーを録音順に指定する。各回の水準は検査済みの保存設定から読む。
実行例は docs/p6-1-validation.md を参照。
"""

import argparse
import json
import os
from collections import Counter
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from p6_1_level_session import load_level_session

GRID_FIELDS = ("sample_rate_hz", "fft_length", "first_band_bin", "last_band_bin")
GROUPS = ("within_low", "within_high", "between")


def check_block(rows: list[dict]) -> list[dict]:
    """全試行を追跡し、識別情報・取得条件の取り違えを比較前に見つける。"""
    reasons = []
    for row in rows:
        if row["reasons"]:
            reasons.append(
                {"code": "ineligible_session", "run": row["run"], "details": row["reasons"]}
            )

    for field in ("session_id", "stream_id"):
        seen = {}
        for row in rows:
            identity = row.get(field)
            if identity is None:
                continue
            if identity in seen:
                reasons.append({"code": "duplicate_" + field, "runs": [seen[identity], row["run"]]})
            else:
                seen[identity] = row["run"]

    if reasons:
        return reasons

    counts = Counter(row["level_dbfs"] for row in rows)
    if sorted(counts.values()) != [3, 3]:
        reasons.append({"code": "expected_two_levels_with_three_runs_each"})

    first = rows[0]
    first_at_level = {}
    for row in rows:
        for field in (*GRID_FIELDS, "ir_samples", "first_lag_samples"):
            if row[field] != first[field]:
                reasons.append({"code": "different_grid", "field": field, "runs": [1, row["run"]]})
        settings = row["comparison_settings"]
        baseline = first["comparison_settings"]
        for field in sorted(baseline.keys() | settings.keys()):
            if settings.get(field) != baseline.get(field):
                reasons.append(
                    {"code": "different_settings", "field": field, "runs": [1, row["run"]]}
                )
        # 水準を変えると励振も逆フィルタも変わる。同じ水準でのみ実際の配列を照合する。
        reference = first_at_level.setdefault(row["level_dbfs"], row)
        for field in ("excitation_sha256", "inverse_sha256"):
            if row[field] != reference[field]:
                reasons.append(
                    {
                        "code": "different_waveform_within_level",
                        "field": field,
                        "runs": [reference["run"], row["run"]],
                    }
                )
    return reasons


def excitation_scale_check(low: np.ndarray, high: np.ndarray, level_step_db: float) -> dict:
    """実波形を指定倍率と比較し、低い水準での絶対FS誤差を許容丸め幅とともに残す。"""
    scale = 10.0 ** (level_step_db / 20.0)
    result = {"low_to_high_amplitude_ratio": scale, "passed": False}
    if low.shape != high.shape:
        return {**result, "reason": "different_waveform_lengths"}

    expected = scale * high.astype(np.float64)
    peak = float(np.max(np.abs(expected)))
    # 2つの水準を別々に生成してfloat32へ丸めるため、ビット一致は要求しない。
    # 許容値は低い側の波形peak基準。非正規化数はfloat32の最小刻みを考慮する。
    precision = np.finfo(np.float32)
    tolerance = 4 * (float(precision.eps) * peak + float(precision.smallest_subnormal))
    maximum = float(np.max(np.abs(low - expected)))
    return {
        **result,
        "max_abs_difference_fs": maximum,
        "tolerance_fs": tolerance,
        "passed": maximum <= tolerance,
    }


def pair_metrics(a: np.ndarray, b: np.ndarray, display_indices: np.ndarray) -> dict:
    """両方の振幅が有限のdB値を持つ全ビンで a-b を計算する。"""
    valid = np.isfinite(a) & np.isfinite(b)
    delta = a[valid] - b[valid]
    # 表示用の抜き出しは統計の標本から独立に固定。0振幅のビンへ表示下限を代入しない。
    shown = []
    for index in display_indices:
        shown.append(float(a[index] - b[index]) if valid[index] else None)
    metrics = {
        "valid_bins": int(delta.size),
        "excluded_bins": int(a.size - delta.size),
        "display_signed_db": shown,
    }
    if delta.size:
        median, p95 = np.percentile(np.abs(delta), [50, 95], method="linear")
        metrics.update(
            signed_median_db=float(np.median(delta)),
            absolute_median_db=float(median),
            absolute_p95_db=float(p95),
        )
    return metrics


def compare_block(block: str, paths: list[Path]) -> dict:
    """取得順・警告を保持し、比較条件を満たす全6回がそろった場合に15組を集計する。"""
    if not block.strip() or len(paths) != 6:
        raise ValueError(
            "Specify one block label and six measurement sessions in acquisition order"
        )
    rows = []
    spectra = []
    excitations = {}
    for ordinal, path in enumerate(paths, start=1):
        try:
            row, spectrum = load_level_session(path)
        except (OSError, ValueError, MemoryError) as exc:
            row = {
                "reasons": ["session_read_error"],
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
            spectrum = None
        excitation = row.pop("_excitation", None)
        if excitation is not None:
            excitations.setdefault(row["level_dbfs"], excitation)
        rows.append({**row, "run": ordinal, "folder": path.name})
        spectra.append(spectrum)

    reasons = check_block(rows)
    report = {
        "status": "blocked",
        "block": block,
        "runs": rows,
        "reasons": reasons,
        "levels": sorted({row["level_dbfs"] for row in rows if row.get("level_dbfs") is not None}),
        "pairs": [],
        "groups": {},
        "grid": None,
        "excitation_scale_check": None,
    }
    if reasons:
        return report

    low_level, high_level = report["levels"]
    scale_check = excitation_scale_check(
        excitations[low_level], excitations[high_level], low_level - high_level
    )
    report["excitation_scale_check"] = scale_check
    if not scale_check["passed"]:
        reasons.append({"code": "different_excitation_shape_across_levels"})
        return report

    first = rows[0]
    first_bin, last_bin = first["first_band_bin"], first["last_band_bin"]
    total_bins = last_bin - first_bin + 1
    # 全統計は線形周波数格子で求め、図だけ対数間隔の実在ビンを抜き出す。
    display = np.unique(np.rint(np.geomspace(first_bin, last_bin, 121)).astype(int))
    report["grid"] = {
        **{key: first[key] for key in GRID_FIELDS},
        "total_bins": total_bins,
        "display_bins": display.tolist(),
    }
    for row, spectrum in zip(rows, spectra, strict=True):
        if spectrum is None or spectrum.shape != (total_bins,):
            reasons.append({"code": "missing_band_spectrum", "run": row["run"]})
    if reasons:
        return report

    pairs = []
    for i, j in combinations(range(len(rows)), 2):
        # 同水準は「後の取得−先の取得」、水準間は取得順にかかわらず「高水準−低水準」。
        a, b = j, i
        if rows[i]["level_dbfs"] == rows[j]["level_dbfs"]:
            group = "within_low" if rows[i]["level_dbfs"] == report["levels"][0] else "within_high"
        else:
            group = "between"
            if rows[a]["level_dbfs"] < rows[b]["level_dbfs"]:
                a, b = b, a
        # 校正の有無によらず、同一探索窓で求めた未補正の総主ピークを比べる。
        # 推定不能の理由は元の行のpeak_delayに残し、振幅差の評価は独立に行う。
        peak_a = rows[a]["peak_delay"]["lag_samples"]
        peak_b = rows[b]["peak_delay"]["lag_samples"]
        pair = {
            "peak_difference_samples": peak_a - peak_b
            if peak_a is not None and peak_b is not None
            else None,
            "group": group,
            "minuend_run": rows[a]["run"],
            "subtrahend_run": rows[b]["run"],
            **pair_metrics(spectra[a], spectra[b], display - first_bin),
        }
        if pair["valid_bins"] == 0:
            reasons.append({"code": "no_common_finite_bins", "runs": [a + 1, b + 1]})
        pairs.append(pair)
    if reasons:
        return report

    # 同じ取得を複数の組が共有する。組ごとの分位点の範囲を示し、独立な試行数とは扱わない。
    groups = {}
    for group in GROUPS:
        members = [pair for pair in pairs if pair["group"] == group]
        groups[group] = {"pair_count": len(members)}
        for field in ("signed_median_db", "absolute_median_db", "absolute_p95_db"):
            values = [pair[field] for pair in members]
            groups[group][field] = {"min": min(values), "max": max(values)}
    report.update(status="compared", pairs=pairs, groups=groups)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--block", required=True, help="同じ起動・物理配置で測定したブロックの名前")
    parser.add_argument("--output", required=True, type=Path, help="新しく作る比較結果JSON")
    parser.add_argument("sessions", nargs=6, type=Path, help="実際の取得順に並べた測定フォルダー")
    args = parser.parse_args()
    if os.path.lexists(args.output):
        parser.error(f"出力先が既にあります: {args.output}")
    report = compare_block(args.block, args.sessions)
    # 失敗も全6回と理由を記録する。書き込みが終わってから公開し、既存の出力を保持する。
    with TemporaryDirectory(dir=args.output.parent) as folder:
        staged = Path(folder) / "summary.json"
        staged.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        if os.name == "nt":
            staged.rename(args.output)
        else:
            os.link(staged, args.output)
    print(f"{report['status']}  {args.output}")
    return 0 if report["status"] == "compared" else 1


if __name__ == "__main__":
    raise SystemExit(main())
