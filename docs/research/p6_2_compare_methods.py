"""D051の学校測定を再集計する。MATLABのtableの読込には研究用のmat-io 1.0.2を使う。"""

import argparse
import hashlib
import io
import json
from itertools import combinations, pairwise, product
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from matio import load_from_mat
from scipy.fft import rfft

D050 = Path(__file__).with_name("school-p61-placement-comparison-01.json")
MAT_SHA256 = "52f2725a48cd04cdf841758c9cf34686b7b473c4e4abad78f37a5630980f0694"
MAT_ROWS = ["ir_20261124_121321", "ir_20261124_122136", "ir_20261124_122641"]
STATISTICS = ("signed_median_db", "absolute_median_db", "absolute_p95_db")


def source(path):
    with path.open("rb") as handle:
        return {"name": path.name, "sha256": hashlib.file_digest(handle, "sha256").hexdigest()}


def pyrir_spectra(path, reference, grid):
    """ZIPの識別子をD050に照合し、各1次元配列の単位・格子・指紋を保つ。"""
    expected = [run for run in reference["runs"] if run["placement_phase"] == "after"]
    names = [f"return-{i:02d}.npy" for i in range(1, 4)]
    spectra, captures = {}, []
    with ZipFile(path) as archive:
        if sorted(archive.namelist()) != sorted(["manifest.json", *names]):
            raise ValueError("ZIPのファイル一覧がD051の形式と異なります")
        if archive.getinfo("manifest.json").file_size > 64 * 1024:
            raise ValueError("ZIPの目録が想定サイズを超えています")
        manifest = json.loads(archive.read("manifest.json"))
        if manifest["format"] != "pyrir-p6.2-band-spectra-v1" or manifest["grid"] != grid:
            raise ValueError("ZIPの形式またはFFT格子がD050と一致しません")
        for name, run, original in zip(names, manifest["runs"], expected, strict=True):
            fields = (
                "folder",
                "session_id",
                "stream_id",
                "session_json_sha256",
                "raw_bundle",
                "result_bundle",
                "ir_samples",
                "first_lag_samples",
                "excitation_sha256",
                "inverse_sha256",
            )
            if name != run["file"] or any(run[k] != original[k] for k in fields):
                raise ValueError(f"{name}: D050の再配置後の測定と一致しません")
            # 出力形式はヘッダー付き一次元float64。読み込む上限も検査済み格子から決める。
            if archive.getinfo(name).file_size > 8 * grid["total_bins"] + 4096:
                raise ValueError(f"{name}: 帯域配列のファイルサイズが想定範囲を超えています")
            values = np.load(io.BytesIO(archive.read(name)), allow_pickle=False)
            if values.dtype.str != "<f8" or values.shape != (grid["total_bins"],):
                raise ValueError(f"{name}: 配列型または長さが異なります")
            if hashlib.sha256(values.tobytes()).hexdigest() != run["sha256"]:
                raise ValueError(f"{name}: 帯域配列のSHA-256が異なります")
            if np.any(np.isnan(values) | np.isposinf(values)) or (
                np.count_nonzero(np.isneginf(values)) != run["undefined_bins"]
            ):
                raise ValueError(f"{name}: 無効ビンの記録が数値と一致しません")
            spectra[run["folder"]] = values
            captures.append(run)
    return spectra, captures


def matlab_spectra(path, grid):
    """独立に確認済みの3行から、保存IR全標本のFFTを同じ格子に作る。"""
    rows = load_from_mat(path)["measurementData"]
    if list(rows.index) != MAT_ROWS:
        raise ValueError("MATの行が予定した3回の順序と一致しません")
    band = slice(grid["first_band_bin"], grid["last_band_bin"] + 1)
    spectra, captures = {}, []
    for capture, row in rows.iterrows():
        if row["SampleRate"] != grid["sample_rate_hz"] or row["SamplesDropped"] != 0:
            raise ValueError(f"{capture}: 取得条件または品質の記録が一致しません")
        ir = row["ImpulseResponse"]["Amplitude"].item()
        if ir.shape != (192_000, 1) or not np.isfinite(ir).all():
            raise ValueError(f"{capture}: 4秒のモノラル有限IRを読み出せません")
        # ラグ0の対応は未確定。全長の振幅だけを使い、時間シフトやレベル補正を加えない。
        amplitude = np.abs(rfft(ir[:, 0], n=grid["fft_length"])[band])
        with np.errstate(divide="ignore"):
            spectra[capture] = 20 * np.log10(amplitude)
        captures.append(
            {
                "row": capture,
                "ir_samples": ir.size,
                "ir_sha256": hashlib.sha256(ir.astype("<f8").tobytes()).hexdigest(),
            }
        )
    return spectra, captures


def pair_summary(spectra, left, right, group, band=slice(None)):
    """差の符号はleft − right。両方が有限のビンを各1票として集計する。"""
    a, b = spectra[left][band], spectra[right][band]
    valid = np.isfinite(a) & np.isfinite(b)
    delta = a[valid] - b[valid]
    if not delta.size:
        raise ValueError(f"{left}, {right}: 有効な比較ビンがありません")
    median, p95 = np.percentile(np.abs(delta), [50, 95], method="linear")
    return {
        "group": group,
        "minuend": left,
        "subtrahend": right,
        "valid_bins": int(delta.size),
        "excluded_bins": int(a.size - delta.size),
        "signed_median_db": float(np.median(delta)),
        "absolute_median_db": float(median),
        "absolute_p95_db": float(p95),
    }


def compare(archive, mat):
    sources = {"pyrir_zip": source(archive), "matlab_mat": source(mat), "d050": source(D050)}
    if sources["matlab_mat"]["sha256"] != MAT_SHA256:
        raise ValueError("D051で照合済みのMATLABの最終累積MAT（03）を指定してください")
    ref = json.loads(D050.read_bytes())
    grid = {
        k: ref["grid"][k]
        for k in ("sample_rate_hz", "fft_length", "first_band_bin", "last_band_bin", "total_bins")
    }
    pyrir, pyrir_runs = pyrir_spectra(archive, ref, grid)
    matlab, matlab_runs = matlab_spectra(mat, grid)
    spectra = pyrir | matlab
    pairs = []
    for group, ids in (("within_pyrir", pyrir), ("within_matlab", matlab)):
        for earlier, later in combinations(ids, 2):
            pairs.append(pair_summary(spectra, later, earlier, group))
    for left, right in product(matlab, pyrir):
        pairs.append(pair_summary(spectra, left, right, "matlab_minus_pyrir"))

    # D050で同じ3組を既に計算した。取得順を名前に戻して向き・ビン数・3指標を照合する。
    ids = {r["run"]: r["folder"] for r in ref["runs"]}
    saved = {
        (ids[p["minuend_run"]], ids[p["subtrahend_run"]]): p
        for p in ref["pairs"]
        if p["group"] == "within_after"
    }
    for p in pairs:
        if p["group"] == "within_pyrir":
            old = saved[p["minuend"], p["subtrahend"]]
            if any(p[k] != old[k] for k in ("valid_bins", "excluded_bins")) or any(
                not np.isclose(p[k], old[k], rtol=0, atol=1e-9) for k in STATISTICS
            ):
                raise ValueError("PyRIR内の反復差がD050の記録と一致しません")

    # 以下は帯域による違いを読むための補助集計。主評価の全帯域15組を置き換えない。
    bins = np.arange(grid["first_band_bin"], grid["last_band_bin"] + 1)
    frequency = bins * grid["sample_rate_hz"] / grid["fft_length"]
    edges = (25, 100, 1000, 10000, 18000)
    bands = []
    for lower, upper in pairwise(edges):
        last = upper == edges[-1]
        start = np.searchsorted(frequency, lower)
        stop = np.searchsorted(frequency, upper, side="right" if last else "left")
        band = slice(start, stop)
        bands.append(
            {
                "lower_hz": lower,
                "upper_hz": upper,
                "upper_inclusive": last,
                "first_bin": int(bins[start]),
                "last_bin": int(bins[stop - 1]),
                "pairs": [
                    pair_summary(spectra, m, p, "matlab_minus_pyrir", band)
                    for m, p in product(matlab, pyrir)
                ],
            }
        )
    return {
        "sources": sources,
        "grid": grid,
        "passband_hz": [25, 18000],
        "pyrir_runs": pyrir_runs,
        "matlab_runs": matlab_runs,
        "pairs": pairs,
        "exploratory_bands": bands,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="学校PCが書き出した振幅スペクトルZIP")
    parser.add_argument("mat", type=Path, help="3回を含むMATLAB測定器の累積MAT")
    parser.add_argument("--output", type=Path, required=True, help="新しく作る比較JSON")
    args = parser.parse_args()
    report = json.dumps(compare(args.archive, args.mat), indent=2, allow_nan=False)
    with args.output.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(report + "\n")


if __name__ == "__main__":
    main()
