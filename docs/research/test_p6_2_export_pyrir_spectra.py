"""D051の転送用スペクトルを、既知の模擬測定の保存IRから独立に検算する。"""

import hashlib
import importlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pytest

from pyrir.storage import load_bundle

RESEARCH = Path(__file__).resolve().parent


@pytest.fixture(scope="module")
def block(tmp_path_factory):
    """実機の記録と混合せず、再配置前後6フォルダーとそのD050比較結果を生成する。"""
    root = tmp_path_factory.mktemp("d051") / "測定 データ"
    root.mkdir()
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(RESEARCH))
        exporter = importlib.import_module("p6_2_export_pyrir_spectra")
        comparison = importlib.import_module("p6_1_compare_level_repeats")
        rehearse = importlib.import_module("p6_1_rehearse_level_repeats")
        short = importlib.import_module("test_p6_1_compare_level_repeats").SHORT

    sessions = []
    for ordinal, gain in enumerate((0, 0, 0, -2, 0, 3)):
        phase = "return" if ordinal >= 3 else "take"
        path = root / f"school-p61-{phase}-{ordinal % 3 + 1:02d}"
        rehearse.create_session(
            path, -30, gain, ordinal + 1, config=short, setup={"placement": phase}
        )
        sessions.append(path)

    # Windowsで作られたファイルのSHAは、CRLFを含む原バイトに対して照合する。
    index = sessions[-1] / "session.json"
    index.write_bytes(index.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    report = comparison.compare_block("D051 synthetic", sessions, placement=True)
    assert report["status"] == "compared"
    reference = root / "reference.json"
    reference.write_text(json.dumps(report, indent=2), encoding="utf-8", newline="\r\n")
    return exporter, sessions[3:], reference, report


def test_archive_matches_full_ir_fft_and_cannot_overwrite(block, tmp_path):
    exporter, paths, reference, report = block
    output = tmp_path / "result.zip"
    exporter.export_spectra(paths, output, reference)
    with ZipFile(output) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        grid = manifest["grid"]
        members = manifest["runs"]
        assert len(members) == 3
        assert set(archive.namelist()) == {"manifest.json", *(row["file"] for row in members)}
        for path, row, ref in zip(paths, members, report["runs"][3:], strict=True):
            assert row["session_id"] == ref["session_id"]
            assert (
                row["session_json_sha256"]
                == hashlib.sha256((path / "session.json").read_bytes()).hexdigest()
            )
            band = np.load(io.BytesIO(archive.read(row["file"])), allow_pickle=False)
            assert band.dtype.str == "<f8" and band.shape == (grid["total_bins"],)
            assert row["sha256"] == hashlib.sha256(band.tobytes()).hexdigest()
            # 製品の保存IRに直接FFTを掛ける。片側2倍、正規化、ビンずれを検出する。
            result = ref["result_bundle"]
            ir = load_bundle(path / result["path"]).records[result["response_record_id"]]
            transformed = np.fft.rfft(ir.samples, n=grid["fft_length"])
            valid_band = slice(grid["first_band_bin"], grid["last_band_bin"] + 1)
            expected = 20 * np.log10(np.abs(transformed[valid_band]))
            np.testing.assert_allclose(band, expected, atol=1e-11, rtol=0)
    original = output.read_bytes()
    with pytest.raises(FileExistsError):
        exporter.export_spectra(paths, output, reference)
    assert output.read_bytes() == original


def test_wrong_sessions_are_rejected_without_partial_zip(block, tmp_path):
    exporter, paths, reference, _ = block
    outfile = tmp_path / "wrong.zip"
    # 末尾の測定だけが別回。先頭2つのスペクトルは公開されない。
    with pytest.raises(ValueError):
        exporter.export_spectra([paths[0], paths[1], paths[1]], outfile, reference)
    assert not outfile.exists()
    # 同じフォルダー名・同じ励振レベルでも本物の学校記録とは区別する。
    with pytest.raises(ValueError):
        exporter.export_spectra(paths, outfile)
    assert not outfile.exists()


@pytest.mark.parametrize("value", [-np.inf, np.nan, np.inf])
def test_only_zero_magnitude_may_have_nonfinite_db(block, tmp_path, monkeypatch, value):
    exporter, paths, reference, _ = block
    real_read = exporter.load_level_session

    def inject_one_bin(path):
        row, band = real_read(path)
        if path == paths[-1]:
            band[0] = value
        return row, band

    monkeypatch.setattr(exporter, "load_level_session", inject_one_bin)
    output = tmp_path / "edge.zip"
    if not np.isneginf(value):
        with pytest.raises(ValueError):
            exporter.export_spectra(paths, output, reference)
        assert not output.exists()
        return
    exporter.export_spectra(paths, output, reference)
    with ZipFile(output) as archive:
        last = json.loads(archive.read("manifest.json"))["runs"][-1]
        assert last["undefined_bins"] == 1
        array = np.load(io.BytesIO(archive.read(last["file"])), allow_pickle=False)
        assert np.isneginf(array[0])
