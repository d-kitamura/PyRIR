"""音声を開かず、保存索引の一覧と、選んだ結果の読込検査を区別する。"""

import json
from pathlib import Path

import pytest

import pyrir.measurement as measurement
from pyrir._measurement_session import _INDEX_LIMIT
from pyrir.gui import history_data
from pyrir.gui.history_data import history_entry, read_history
from pyrir.gui.results_data import read_result
from tests import test_loopback
from tests.test_measurement import _install_capture, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_storage_io import _symlink_or_skip

loopback_apparatus = test_loopback.apparatus


def _write(folder, payload):
    folder.mkdir(parents=True)
    (folder / "session.json").write_bytes(payload)


def test_history_matches_opened_sessions_without_reading_any_bundles(
    monkeypatch, tmp_path, apparatus, loopback_apparatus
):
    _install_capture(monkeypatch)
    test_loopback._install_capture(monkeypatch)
    measure = _run(tmp_path / "本測定", apparatus, wav=False)
    level = _run(tmp_path / "レベル確認", apparatus, mode="level_check", wav=False)
    calibration = test_loopback._run(tmp_path / "校正", loopback_apparatus, bounded=True, wav=False)
    expected = {}
    for run in (measure, level, calibration):
        doc = read_result(run.path)["document"]
        entry = history_entry(run.path, doc)
        assert entry["status"] == "completed" and entry["sample_rate_hz"] == 1024
        assert entry["warning_count"] == len(doc["warnings"])
        expected[entry["kind"]] = entry
    assert expected["calibrate"]["session_id"] == calibration.block_id
    assert not expected["calibrate"]["has_raw"] and not expected["calibrate"]["has_ir"]
    assert expected["measure"]["has_raw"] and expected["measure"]["has_ir"]
    assert expected["level_check"]["has_raw"] and not expected["level_check"]["has_ir"]

    # 索引が記録する保存状態は、現在の正本の検査結果とは別。消失後も履歴から探せる。
    next((measure.path / "raw").rglob("*.npy")).unlink()
    report = read_history(tmp_path)
    assert not report["notice"]
    assert {entry["kind"]: entry for entry in report["entries"]} == expected
    assert read_history(measure.path)["entries"] == [expected["measure"]]
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    with pytest.raises((OSError, ValueError)):
        read_result(measure.path)


def test_history_finds_recording_saved_only_in_result(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    save = measurement.save_bundle

    def fail_raw(path, *args, **kwargs):
        if path.name == "raw":
            raise OSError("synthetic disk full")
        return save(path, *args, **kwargs)

    monkeypatch.setattr(measurement, "save_bundle", fail_raw)
    run = _run(tmp_path / "録音を救済", apparatus, wav=False)
    (entry,) = read_history(tmp_path)["entries"]
    assert entry["status"] == "failed" and entry["has_raw"]
    assert "raw" in read_result(run.path)["plots"]


def test_history_uses_creation_time_and_keeps_unfinished_states(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    source = _run(tmp_path / "測定", apparatus, wav=False)
    original = json.loads((source.path / "session.json").read_bytes())
    root = tmp_path / "保存先"
    for name, suffix, state in (
        ("a", "", "failed"),
        ("b", ".1", "cancelled"),
        ("c", ".100001", "running"),
    ):
        document = {**original, "status": state, "created_at": f"2026-01-01T00:00:00{suffix}Z"}
        _write(root / name, json.dumps(document).encode())
    _write(root / "さらに下" / "孫", b"invalid")
    (root / "無関係.txt").write_text("unused")
    report = read_history(root)
    assert report["path"] == str(root)
    assert [row["status"] for row in report["entries"]] == ["running", "cancelled", "failed"]
    assert [Path(row["path"]).name for row in report["entries"]] == ["c", "b", "a"]


def test_bad_indexes_keep_their_path_without_spoiling_other_results(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    good = _run(tmp_path / "正常", apparatus, wav=False)
    original = (good.path / "session.json").read_bytes()
    _write(tmp_path / "途中", original[:-3])
    _write(tmp_path / "重複", b'{"status":"completed",' + original[1:])
    _write(tmp_path / "版", b'{"format":"pyrir-loopback-session","schema_version":"99.0.0"}')
    _write(tmp_path / "欠落", b'{"format":"pyrir-measurement-session","schema_version":"1.4.0"}')
    (tmp_path / "超過").mkdir()
    with (tmp_path / "超過" / "session.json").open("wb") as stream:
        stream.truncate(_INDEX_LIMIT + 1)
    rows = read_history(tmp_path)["entries"]
    valid, *invalid = rows
    assert valid["path"] == str(good.path) and valid["has_ir"]
    assert all(not row["status"] and not row["session_id"] and row["issue"] for row in invalid)
    issues = {Path(row["path"]).name: row["issue"] for row in invalid}
    assert set(issues) == {"途中", "重複", "版", "欠落", "超過"}
    assert "16 MiB" in issues["超過"] and "版" in issues["版"]


def test_history_skips_links_and_rejects_linked_root(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    outside = _run(tmp_path / "外", apparatus, wav=False)
    root = tmp_path / "保存先"
    folder = root / "索引がリンク"
    folder.mkdir(parents=True)
    _symlink_or_skip(outside.path / "session.json", folder / "session.json")
    link = root / "外へのリンク"
    _symlink_or_skip(outside.path, link, directory=True)
    report = read_history(root)
    assert "リンク" in report["notice"]
    (row,) = report["entries"]
    assert row["path"] == str(folder) and row["issue"] and not row["session_id"]
    with pytest.raises((ValueError, OSError)):
        read_history(link)


def test_history_rejects_unselected_or_missing_parent(tmp_path):
    with pytest.raises(ValueError, match="保存先"):
        read_history("")
    with pytest.raises(FileNotFoundError):
        read_history(tmp_path / "未作成")


def test_non_file_indexes_are_also_subject_to_the_row_limit(monkeypatch, tmp_path):
    for name in ("1", "2"):
        (tmp_path / name / "session.json").mkdir(parents=True)
    monkeypatch.setattr(history_data, "_MAX_ROWS", 1)
    report = read_history(tmp_path)
    (row,) = report["entries"]
    assert row["issue"] and "上限" not in row["issue"]
    assert "1件" in report["notice"]


@pytest.mark.parametrize(
    "limit", ["_MAX_ITEMS", "_MAX_ROWS", "_MAX_INPUT_BYTES", "_MAX_ROWS_BYTES"]
)
def test_incomplete_list_always_has_a_notice(monkeypatch, tmp_path, limit):
    assert read_history(tmp_path) == {"path": str(tmp_path), "entries": [], "notice": ""}
    for name in ("1", "2"):
        _write(tmp_path / name, b"{}")
    monkeypatch.setattr(history_data, limit, 1)
    report = read_history(tmp_path)
    assert report["notice"] and len(report["entries"]) < 2
