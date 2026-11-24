"""学校PCの再配置後3回の全長IRから、D051で比較する帯域の振幅（dB）をZIPへ保存する。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from p6_1_compare_level_repeats import GRID_FIELDS
from p6_1_level_session import load_level_session

REFERENCE = Path(__file__).with_name("school-p61-placement-comparison-01.json")
FOLDERS = [f"school-p61-return-{number:02d}" for number in range(1, 4)]
DEFAULT_OUTPUT = Path("school-p62-pyrir-spectra-01.zip")


def _write_run(archive: ZipFile, path: Path, expected: dict, grid: dict, number: int) -> dict:
    # 製品の読込検査を含むD050と同じ経路で、未補正の全長IRから再計算する。
    row, spectrum = load_level_session(path)
    if spectrum is None or row["reasons"]:
        raise ValueError(f"{path}: 比較に使える全長IRを読めません: {row['reasons']}")

    identity_fields = (
        "session_json_sha256",
        "session_id",
        "stream_id",
        "raw_bundle",
        "result_bundle",
        "excitation_sha256",
        "inverse_sha256",
        "ir_samples",
        "first_lag_samples",
    )
    for field in (*identity_fields, "status", "acquisition_status", "result_verified"):
        if row[field] != expected[field]:
            raise ValueError(f"{path}: {expected['folder']} の記録と {field} が一致しません")
    if any(row[field] != grid[field] for field in GRID_FIELDS):
        raise ValueError(f"{path}: D050で使った周波数格子と一致しません")

    # dBの定義できない零振幅は -inf のまま残し、比較するときに両方が有限の点を選ぶ。
    values = np.ascontiguousarray(spectrum, dtype="<f8")
    if values.shape != (grid["total_bins"],) or np.any(np.isnan(values) | np.isposinf(values)):
        raise ValueError(f"{path}: 帯域配列の形状または数値が不正です")
    filename = f"return-{number:02d}.npy"
    with archive.open(filename, "w") as member:
        np.save(member, values, allow_pickle=False)
    return {
        "folder": expected["folder"],
        **{key: row[key] for key in identity_fields},
        "file": filename,
        "sha256": hashlib.sha256(values).hexdigest(),
        "undefined_bins": int(np.count_nonzero(np.isneginf(values))),
    }


def export_spectra(paths: list[Path], output: Path, reference_path: Path = REFERENCE) -> None:
    """D050の測定識別子と格子を照合し、3回すべての検査が通ったZIPだけを公開する。"""
    if len(paths) != 3:
        raise ValueError("再配置後の3フォルダーを取得順に指定してください")
    if os.path.lexists(output):
        raise FileExistsError(f"出力先が既にあります: {output}")
    report = json.loads(reference_path.read_bytes())
    rows = [run for run in report["runs"] if run["placement_phase"] == "after"]
    if (
        report["status"] != "compared"
        or report["mode"] != "placement"
        or [run["folder"] for run in rows] != FOLDERS
    ):
        raise ValueError("照合元に再配置後の3回を取得順に特定できません")
    grid = {field: report["grid"][field] for field in (*GRID_FIELDS, "total_bins")}
    if grid["last_band_bin"] - grid["first_band_bin"] + 1 != grid["total_bins"]:
        raise ValueError("照合元の周波数格子のビン数が一致しません")

    with TemporaryDirectory(dir=output.parent) as folder:
        staged = Path(folder) / "spectra.zip"
        with ZipFile(staged, "w", compression=ZIP_DEFLATED, compresslevel=1) as archive:
            runs = []
            for number, (path, expected) in enumerate(zip(paths, rows, strict=True), start=1):
                runs.append(_write_run(archive, path, expected, grid, number))
            manifest = {"format": "pyrir-p6.2-band-spectra-v1", "grid": grid, "runs": runs}
            archive.writestr("manifest.json", json.dumps(manifest, indent=2, allow_nan=False))
        # 途中失敗では一時ファイルだけが消える。同名の出力が先に完成した場合も上書きしない。
        if os.name == "nt":
            staged.rename(output)
        else:
            os.link(staged, output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="新しく作るZIP")
    parser.add_argument(
        "sessions",
        type=Path,
        nargs="*",
        default=list(map(Path, FOLDERS)),
        help="取得順の3フォルダー（省略時は school-p61-return-01 ～ 03）",
    )
    args = parser.parse_args()
    try:
        export_spectra(args.sessions, args.output)
    except (ValueError, OSError, MemoryError) as error:
        parser.exit(1, f"出力できません: {error}\n")
    print(f"保存しました: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
