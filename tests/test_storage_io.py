"""外部形式を独立に組み立て、確保前検査・値の保持・宛先保護を確かめる。"""

import hashlib
import json
import os
import struct
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pyrir import _storage_io as storage_io


def _descriptor(path, *, dtype="<f8", shape=None, role="recording", identifier="a_raw"):
    if shape is None:
        shape = [2]
    payload = path.read_bytes()
    return {
        "id": identifier,
        "path": f"arrays/{identifier}.npy",
        "dtype": dtype,
        "shape": shape,
        "role": role,
        "nbytes": shape[0] * np.dtype(dtype).itemsize,
        "file_size": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def _independent_npy(directory, header, *, payload=b"\0" * 16, version=b"\1\0"):
    arrays = directory / "arrays"
    arrays.mkdir(exist_ok=True)
    path = arrays / "a_raw.npy"
    # NPY v1の16 byte整列は仕様から組み立て、製品writerを期待値にしない。
    encoded = header.encode("latin1")
    encoded += b" " * (-(10 + len(encoded) + 1) % 16) + b"\n"
    path.write_bytes(b"\x93NUMPY" + version + struct.pack("<H", len(encoded)) + encoded + payload)
    return path


@pytest.mark.parametrize(
    "contents",
    [
        '{"x": 1, "x": 2}',
        '{"nested": {"x": 1, "x": 2}}',
        '{"x": NaN}',
        '{"x": Infinity}',
        '{"x": -Infinity}',
        '{"x": 1e400}',
        '\ufeff{"x": 1}',
        "[1, 2]",
        '{"x": ',
    ],
)
def test_manifest_rejects_noncanonical_json(tmp_path, contents):
    (tmp_path / "manifest.json").write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError):
        storage_io.read_manifest(tmp_path)


def test_manifest_roundtrip_keeps_large_integer_negative_zero_and_unicode(tmp_path):
    manifest = {"integer": 2**100 + 7, "negative_zero": -0.0, "label": "計測", "unknown": None}
    storage_io.write_manifest(tmp_path, manifest)
    result = storage_io.read_manifest(tmp_path)
    assert result["integer"] == 2**100 + 7
    assert struct.pack("<d", result["negative_zero"]) == b"\0" * 7 + b"\x80"
    assert result["label"] == "計測"
    assert result["unknown"] is None
    assert (tmp_path / "manifest.json").read_bytes().endswith(b"\n")


def test_manifest_size_uses_exact_encoded_utf8_length(tmp_path):
    manifest = {"label": '計測\n\\"', "number": -0.0, "tree": [None, True, {"x": 12}]}
    expected = json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    assert storage_io.manifest_size(manifest) == len(expected.encode("utf-8"))
    storage_io.write_manifest(tmp_path, manifest)
    assert (tmp_path / "manifest.json").read_bytes() == expected.encode("utf-8")


def test_oversized_manifest_is_rejected_without_creating_file(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_io, "MAX_MANIFEST_BYTES", 32)
    manifest = {"label": "計測" * 20}
    with pytest.raises(ValueError, match="exceeds"):
        storage_io.manifest_size(manifest)
    with pytest.raises(ValueError, match="exceeds"):
        storage_io.write_manifest(tmp_path, manifest)
    assert not (tmp_path / "manifest.json").exists()


@pytest.mark.parametrize("bad", [[], {"x": float("nan")}, {"x": np.int64(1)}, {1: "x"}])
def test_manifest_size_rejects_invalid_json(bad):
    with pytest.raises(ValueError):
        storage_io.manifest_size(bad)


def test_shared_json_dag_is_bounded_before_encoding(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_io, "MAX_MANIFEST_BYTES", 64)
    shared = None
    for _ in range(12):
        shared = [shared, shared]

    def forbidden(*args, **kwargs):
        pytest.fail("oversized shared DAG must be rejected before encoding")

    monkeypatch.setattr(json, "JSONEncoder", forbidden)
    with pytest.raises(ValueError, match="exceeds 64 bytes"):
        storage_io.manifest_size({"shared": shared})
    with pytest.raises(ValueError, match="exceeds 64 bytes"):
        storage_io.write_manifest(tmp_path, {"shared": shared})
    assert not (tmp_path / "manifest.json").exists()


def test_hash_limit_rejects_file_before_streaming(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_bytes(b"x" * 128)

    def fail_if_hashing(*args, **kwargs):
        pytest.fail("oversized file must be rejected before hashing")

    monkeypatch.setattr(storage_io, "_hash_stream", fail_if_hashing)
    with pytest.raises(ValueError, match="exceeds"):
        storage_io.sha256_file(path, max_bytes=127)


@pytest.mark.parametrize("dtype", ["<f4", "<f8", ">f8", "<c16", "|b1"])
@pytest.mark.parametrize("length", [0, 19])
def test_npy_size_matches_file_including_header(tmp_path, dtype, length):
    values = np.zeros(length, dtype=dtype)
    expected = storage_io.estimate_npy_size(values)
    descriptor = storage_io.write_array(tmp_path, "a_size", values, "recording")
    assert expected == descriptor["file_size"]
    assert expected == (tmp_path / "arrays" / "a_size.npy").stat().st_size


def test_npy_size_does_not_copy_payload(monkeypatch):
    values = np.zeros(1_000, dtype=np.float64)[::2]

    def forbidden(*args, **kwargs):
        pytest.fail("estimate must not allocate a payload copy")

    monkeypatch.setattr(np, "array", forbidden)
    assert storage_io.estimate_npy_size(values) == 128 + values.nbytes


@pytest.mark.parametrize(
    "bad", [np.zeros((2, 2)), np.zeros(2, dtype=np.int64), np.ma.array([1.0], mask=[True])]
)
def test_npy_size_rejects_unsupported_sources(bad):
    with pytest.raises(ValueError):
        storage_io.estimate_npy_size(bad)


@pytest.mark.parametrize("target", ["manifest", "npy_header", "npy_payload"])
@pytest.mark.parametrize("fault", ["bit_flip", "short_write"])
def test_writer_rejects_silent_corruption_against_intended_bytes(
    tmp_path, monkeypatch, target, fault
):
    original = storage_io._open_member
    corrupted = False

    class FaultyWriter:
        def __init__(self, stream):
            self.stream = stream
            self.calls = 0

        def write(self, data):
            nonlocal corrupted
            self.calls += 1
            target_call = 2 if target == "npy_payload" else 1
            if self.calls == target_call:
                changed = bytes(data)
                if fault == "bit_flip":
                    changed = bytes([changed[0] ^ 1]) + changed[1:]
                else:
                    changed = changed[:-1]
                self.stream.write(changed)
                corrupted = True
                return len(data)  # OSエラーもshort-write通知もない故障を模擬する。
            return self.stream.write(data)

        def __getattr__(self, name):
            return getattr(self.stream, name)

    @contextmanager
    def faulty_member(directory, relative_path, *, create=False):
        with original(directory, relative_path, create=create) as stream:
            yield FaultyWriter(stream) if create else stream

    monkeypatch.setattr(storage_io, "_open_member", faulty_member)
    expected = "sha256 mismatch" if fault == "bit_flip" else "file_size mismatch"
    with pytest.raises(ValueError, match=expected):
        if target == "manifest":
            storage_io.write_manifest(tmp_path, {"notes": "intended content"})
        else:
            storage_io.write_array(tmp_path, "a_fault", np.array([1.0, -0.0]), "recording")
    assert corrupted


def test_depth_check_ignores_brackets_and_escaped_quotes_in_strings(tmp_path):
    manifest = {"text": "[" * 200 + '\\"' + "]" * 200}
    storage_io.write_manifest(tmp_path, manifest)
    assert storage_io.read_manifest(tmp_path) == manifest


def test_deep_json_is_rejected_before_parser_recursion(tmp_path):
    (tmp_path / "manifest.json").write_text('{"x":' + "[" * 33 + "0" + "]" * 33 + "}")
    with pytest.raises(ValueError, match="nesting"):
        storage_io.read_manifest(tmp_path)


@pytest.mark.parametrize("bad", [{"x": float("nan")}, {"x": np.float64(1)}, {1: "x"}, {"x": (1,)}])
def test_manifest_writer_rejects_non_json_values_before_creation(tmp_path, bad):
    with pytest.raises(ValueError):
        storage_io.write_manifest(tmp_path, bad)
    assert not (tmp_path / "manifest.json").exists()


def test_manifest_size_limit_is_checked_before_read(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_io, "MAX_MANIFEST_BYTES", 64)
    (tmp_path / "manifest.json").write_text(json.dumps({"x": "x" * 100}))
    with pytest.raises(ValueError, match="exceeds"):
        storage_io.read_manifest(tmp_path)


@pytest.mark.parametrize("dtype", ["<f4", "<f8", "<c16", "|b1", ">f4", ">f8", ">c16"])
def test_npy_roundtrip_preserves_bits_dtype_and_readonly_ownership(tmp_path, dtype):
    source = np.array([0, -0.0, 2, -3], dtype=dtype)
    before = source.tobytes()
    descriptor = storage_io.write_array(tmp_path, "a_raw", source, "recording")
    loaded = storage_io.read_arrays(tmp_path, [descriptor], memory_budget_bytes=1024)["a_raw"]
    expected = source.copy()
    if expected.dtype.byteorder == ">":
        expected.byteswap(inplace=True)
    assert loaded.dtype.str == source.dtype.newbyteorder("<").str
    assert loaded.tobytes() == expected.tobytes()
    assert loaded.flags.owndata
    assert loaded.flags.c_contiguous
    assert not loaded.flags.writeable
    assert source.tobytes() == before
    assert not np.shares_memory(source, loaded)
    with pytest.raises(ValueError, match="read-only"):
        loaded[0] = 1


@pytest.mark.parametrize(
    "bits,dtype,uint",
    [
        ([0x80000000, 0x7FC01234, 0xFF800000], "<f4", "<u4"),
        ([0x8000000000000000, 0x7FF8000000001234, 0xFFF0000000000000], "<f8", "<u8"),
    ],
)
def test_negative_zero_nan_payload_and_infinity_survive_byte_order_conversion(
    tmp_path, bits, dtype, uint
):
    source = np.array(bits, dtype=uint).view(dtype)
    source = source.byteswap().view(source.dtype.newbyteorder(">"))
    descriptor = storage_io.write_array(tmp_path, "a_raw", source, "recording")
    loaded = storage_io.read_arrays(tmp_path, [descriptor], 1024)["a_raw"]
    assert loaded.view(uint).tolist() == bits


def test_empty_npy_and_noncontiguous_sources(tmp_path):
    empty = storage_io.write_array(tmp_path, "a_empty", np.empty(0), "recording")
    data = np.arange(10.0)[::2]
    selected = storage_io.write_array(tmp_path, "a_selected", data, "recording")
    loaded = storage_io.read_arrays(tmp_path, [empty, selected], 1024)
    assert loaded["a_empty"].shape == (0,)
    assert loaded["a_empty"].flags.owndata
    np.testing.assert_array_equal(loaded["a_selected"], [0, 2, 4, 6, 8])


def test_reads_existing_independent_raw_only_fixture():
    directory = Path(__file__).resolve().parents[1] / "docs/examples/storage-v1/raw-only"
    manifest = storage_io.read_manifest(directory)
    arrays = storage_io.read_arrays(directory, manifest["arrays"], 1024)
    assert len(arrays) == 1
    array = next(iter(arrays.values()))
    assert array.dtype == np.float64
    assert array.size == 8
    assert not array.flags.writeable


@pytest.mark.parametrize(
    "header",
    [
        "{'descr': '|O', 'fortran_order': False, 'shape': (2,)}",
        "{'descr': '>f8', 'fortran_order': False, 'shape': (2,)}",
        "{'descr': '<f8', 'fortran_order': True, 'shape': (2,)}",
        "{'descr': '<f8', 'fortran_order': 0, 'shape': (2,)}",
        "{'descr': '<f8', 'fortran_order': False, 'shape': (True,)}",
        "{'descr': '<f8', 'fortran_order': False, 'shape': (1, 2)}",
        "{'descr': '<f8', 'fortran_order': False, 'shape': (99999999999999999999999,)}",
        "{'descr': '<f8', 'descr': '<f8', 'fortran_order': False, 'shape': (2,)}",
        "{'descr': '<f8', 'fortran_order': False, 'shape': (2,), 'extra': 0}",
        "__import__('os').system('exit 42')",
    ],
)
def test_npy_header_rejected_before_array_allocation(tmp_path, monkeypatch, header):
    path = _independent_npy(tmp_path, header)
    descriptor = _descriptor(path)

    def forbidden(*args, **kwargs):
        raise AssertionError("must reject unsafe header before allocation")

    monkeypatch.setattr(storage_io.np, "empty", forbidden)
    with pytest.raises(ValueError):
        storage_io.read_arrays(tmp_path, [descriptor], 1024)


def test_npy_v2_is_rejected(tmp_path):
    path = _independent_npy(
        tmp_path, "{'descr': '<f8', 'fortran_order': False, 'shape': (2,)}", version=b"\2\0"
    )
    with pytest.raises(ValueError, match="v1.0"):
        storage_io.read_arrays(tmp_path, [_descriptor(path)], 1024)


def test_oversized_npy_header_rejected_without_reading_payload(tmp_path):
    arrays = tmp_path / "arrays"
    arrays.mkdir()
    path = arrays / "a_raw.npy"
    path.write_bytes(b"\x93NUMPY\1\0" + struct.pack("<H", 4097) + b" " * 4097 + b"\0" * 16)
    with pytest.raises(ValueError, match="NPY bounds"):
        storage_io.read_arrays(tmp_path, [_descriptor(path)], 1024)


@pytest.mark.parametrize(
    "change",
    [
        {"shape": [True]},
        {"dtype": "|O"},
        {"dtype": "<f16"},
        {"role": "unknown"},
        {"path": "../a_raw.npy"},
        {"path": "arrays\\a_raw.npy"},
        {"id": "con"},
        {"sha256": "0" * 63},
        {"nbytes": True},
        {"extra": 1},
    ],
)
def test_descriptor_rejected_before_io(tmp_path, change):
    path = _independent_npy(tmp_path, "{'descr': '<f8', 'fortran_order': False, 'shape': (2,)}")
    descriptor = _descriptor(path)
    descriptor.update(change)
    with pytest.raises(ValueError):
        storage_io.read_arrays(tmp_path, [descriptor], 1024)


@pytest.mark.parametrize("budget", [True, 0, -1, 32.0])
def test_memory_budget_must_be_positive_integer(tmp_path, budget):
    with pytest.raises(ValueError):
        storage_io.read_arrays(tmp_path, [], budget)


def test_budget_and_all_files_are_checked_before_any_array_allocation(tmp_path, monkeypatch):
    first = storage_io.write_array(tmp_path, "a_first", np.arange(2.0), "recording")
    second = storage_io.write_array(tmp_path, "a_second", np.arange(2.0), "recording")

    def forbidden(*args, **kwargs):
        raise AssertionError("must preflight all files before allocation")

    monkeypatch.setattr(storage_io.np, "empty", forbidden)
    with pytest.raises(MemoryError, match="64 bytes"):
        storage_io.read_arrays(tmp_path, [first, second], 63)
    (tmp_path / second["path"]).write_bytes(b"broken")
    with pytest.raises(ValueError, match="file_size"):
        storage_io.read_arrays(tmp_path, [first, second], 64)


def test_duplicate_array_ids_rejected(tmp_path):
    descriptor = storage_io.write_array(tmp_path, "a_raw", np.arange(2.0), "recording")
    with pytest.raises(ValueError, match="duplicate array id"):
        storage_io.read_arrays(tmp_path, [descriptor, descriptor], 1024)


@pytest.mark.parametrize("mutation", ["hash", "append", "truncate"])
def test_corrupt_npy_rejected(tmp_path, mutation):
    descriptor = storage_io.write_array(tmp_path, "a_raw", np.arange(2.0), "recording")
    path = tmp_path / descriptor["path"]
    data = path.read_bytes()
    if mutation == "hash":
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    elif mutation == "append":
        path.write_bytes(data + b"extra")
    else:
        path.write_bytes(data[:-1])
    with pytest.raises(ValueError, match="sha256|file_size"):
        storage_io.read_arrays(tmp_path, [descriptor], 1024)


def test_manifest_consistent_trailing_npy_payload_still_rejected(tmp_path):
    path = _independent_npy(
        tmp_path, "{'descr': '<f8', 'fortran_order': False, 'shape': (2,)}", payload=b"\0" * 17
    )
    with pytest.raises(ValueError, match="payload length"):
        storage_io.read_arrays(tmp_path, [_descriptor(path)], 1024)


@pytest.mark.parametrize("unchanged_metadata", [False, True])
def test_change_during_hashing_is_detected(tmp_path, monkeypatch, unchanged_metadata):
    descriptor = storage_io.write_array(tmp_path, "a_raw", np.arange(2.0), "recording")
    path = tmp_path / descriptor["path"]
    original = storage_io._hash_stream

    def mutate(stream):
        digest = original(stream)
        data = path.read_bytes()
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        return digest

    monkeypatch.setattr(storage_io, "_hash_stream", mutate)
    if unchanged_metadata:
        # 同じ長さの書換えは、OSの更新時刻等へ直ちに反映されるとは限らない。
        # metadata差を検出できない条件でも、読込中のSHA-256が必ず拒否する。
        fingerprint = storage_io._fingerprint(path.stat())
        monkeypatch.setattr(storage_io, "_fingerprint", lambda info: fingerprint)
        expected_error = ValueError
        expected_message = "NPY changed while loading: a_raw"
    else:
        # 実OSではmetadata検査とpayload検査のどちらで検出されても正しい。
        expected_error = (OSError, ValueError)
        expected_message = (
            r"^(NPY changed (after preflight|while loading): a_raw"
            r"|file changed while reading: arrays/a_raw\.npy)$"
        )
    with pytest.raises(expected_error, match=expected_message):
        storage_io.read_arrays(tmp_path, [descriptor], 1024)


def _changed_stat(info, **changes):
    # stat_resultのtuple再構成ではns属性を精度損失なく保てないため、
    # OS境界のテストでは読み取る属性だけをそのまま複製する。
    fields = (
        "st_dev",
        "st_ino",
        "st_mode",
        "st_size",
        "st_mtime_ns",
        "st_ctime_ns",
        "st_file_attributes",
    )
    return SimpleNamespace(**{**{key: getattr(info, key, 0) for key in fields}, **changes})


def test_path_and_descriptor_ctime_may_have_different_windows_meanings(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_bytes(b'{"notes": "stable"}\n')
    original = Path.lstat

    def creation_time_lstat(self, *args, **kwargs):
        info = original(self, *args, **kwargs)
        if self == path:
            return _changed_stat(info, st_ctime_ns=info.st_ctime_ns - 1_000_000_000)
        return info

    monkeypatch.setattr(Path, "lstat", creation_time_lstat)
    assert storage_io.read_manifest(tmp_path) == {"notes": "stable"}


@pytest.mark.parametrize("phase", ["opening", "reading"])
def test_same_api_path_timestamp_change_is_still_rejected(tmp_path, monkeypatch, phase):
    path = tmp_path / "manifest.json"
    path.write_bytes(b'{"notes": "stable"}\n')
    original = Path.lstat
    visits = 0

    def changed_lstat(self, *args, **kwargs):
        nonlocal visits
        info = original(self, *args, **kwargs)
        if self == path:
            visits += 1
            trigger = 2 if phase == "opening" else 3
            if visits >= trigger:
                return _changed_stat(info, st_ctime_ns=info.st_ctime_ns + 100)
        return info

    monkeypatch.setattr(Path, "lstat", changed_lstat)
    with pytest.raises(OSError, match=f"changed while {phase}"):
        storage_io.read_manifest(tmp_path)


def test_same_api_descriptor_timestamp_change_is_still_rejected(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_bytes(b'{"notes": "stable"}\n')
    identity = storage_io._identity(path.stat())
    original = os.fstat
    visits = 0

    def changed_fstat(descriptor):
        nonlocal visits
        info = original(descriptor)
        if storage_io._identity(info) == identity:
            visits += 1
            # opened、read_manifest内のサイズ取得、終了時の順序。
            if visits >= 3:
                return _changed_stat(info, st_ctime_ns=info.st_ctime_ns + 100)
        return info

    monkeypatch.setattr(os, "fstat", changed_fstat)
    with pytest.raises(OSError, match="changed while reading"):
        storage_io.read_manifest(tmp_path)


def test_verify_file_does_not_accept_missing_size_or_wrong_hash(tmp_path):
    target = tmp_path / "exports"
    target.mkdir()
    data = b"independent artifact bytes"
    (target / "e_test.wav").write_bytes(data)
    storage_io.verify_file(
        tmp_path, "exports/e_test.wav", len(data), hashlib.sha256(data).hexdigest()
    )
    with pytest.raises(ValueError, match="file_size"):
        storage_io.verify_file(tmp_path, "exports/e_test.wav", len(data) + 1, "0" * 64)
    with pytest.raises(ValueError, match="sha256"):
        storage_io.verify_file(tmp_path, "exports/e_test.wav", len(data), "0" * 64)


@pytest.mark.parametrize(
    "relative", ["../secret", "/etc/passwd", "arrays/../secret", "C:/x", "x\\y", "./x"]
)
def test_verify_rejects_nonfixed_relative_paths(tmp_path, relative):
    with pytest.raises(ValueError, match="path"):
        storage_io.verify_file(tmp_path, relative, 0, "0" * 64)


def _symlink_or_skip(source, destination, *, directory=False):
    try:
        destination.symlink_to(source, target_is_directory=directory)
    except OSError as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")


def test_symlink_manifest_is_rejected(tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _symlink_or_skip(outside, bundle / "manifest.json")
    with pytest.raises((ValueError, OSError), match="symlink|reparse|loop"):
        storage_io.read_manifest(bundle)


def test_symlink_bundle_directory_is_rejected(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "manifest.json").write_text("{}")
    link = tmp_path / "link"
    _symlink_or_skip(real, link, directory=True)
    with pytest.raises((ValueError, OSError), match="symlink|reparse|loop"):
        storage_io.read_manifest(link)


def test_symlink_arrays_directory_is_rejected(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    descriptor = storage_io.write_array(real, "a_raw", np.arange(2.0), "recording")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _symlink_or_skip(real / "arrays", bundle / "arrays", directory=True)
    with pytest.raises((ValueError, OSError), match="symlink|reparse|loop"):
        storage_io.read_arrays(bundle, [descriptor], 1024)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction behavior")
def test_windows_junction_is_rejected(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "manifest.json").write_text("{}")
    junction = tmp_path / "junction"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(real)], capture_output=True, text=True
    )
    if result.returncode:
        pytest.skip(f"junction creation unavailable: {result.stderr}")
    try:
        with pytest.raises(ValueError, match="reparse"):
            storage_io.read_manifest(junction)
    finally:
        os.rmdir(junction)


@pytest.mark.skipif(os.name != "posix", reason="POSIX named pipe")
def test_nonregular_file_rejected_without_blocking(tmp_path):
    os.mkfifo(tmp_path / "manifest.json")
    with pytest.raises(ValueError, match="regular file"):
        storage_io.read_manifest(tmp_path)


def test_existing_output_files_are_never_overwritten(tmp_path):
    storage_io.write_manifest(tmp_path, {"first": True})
    original = (tmp_path / "manifest.json").read_bytes()
    with pytest.raises(FileExistsError):
        storage_io.write_manifest(tmp_path, {"second": True})
    assert (tmp_path / "manifest.json").read_bytes() == original
    descriptor = storage_io.write_array(tmp_path, "a_raw", np.arange(2.0), "recording")
    with pytest.raises(FileExistsError):
        storage_io.write_array(tmp_path, "a_raw", np.zeros(2), "recording")
    assert storage_io.sha256_file(tmp_path / descriptor["path"]) == descriptor["sha256"]


@pytest.mark.parametrize("existing", ["empty_directory", "directory", "file"])
def test_publish_preserves_existing_destination(tmp_path, existing):
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "manifest.json").write_text("new")
    destination = tmp_path / "saved"
    if existing == "file":
        destination.write_text("old")
    else:
        destination.mkdir()
        if existing == "directory":
            (destination / "old").write_text("old")
    with pytest.raises((FileExistsError, OSError)):
        storage_io.publish_directory(stage, destination)
    assert (stage / "manifest.json").read_text() == "new"
    if existing == "file":
        assert destination.read_text() == "old"
    elif existing == "directory":
        assert (destination / "old").read_text() == "old"
    else:
        assert list(destination.iterdir()) == []


@pytest.mark.skipif(
    not (sys.platform.startswith("linux") or os.name == "nt"), reason="supported OS"
)
def test_competing_publish_has_one_winner_and_preserves_loser(tmp_path):
    stages = [tmp_path / "first", tmp_path / "second"]
    for i, stage in enumerate(stages):
        stage.mkdir()
        (stage / "identity").write_text(str(i))
    destination = tmp_path / "result"
    barrier = threading.Barrier(2)

    def publish(i):
        barrier.wait(timeout=10)
        try:
            storage_io.publish_directory(stages[i], destination)
            return True
        except FileExistsError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(publish, range(2)))
    assert outcomes.count(True) == 1
    winner = outcomes.index(True)
    loser = 1 - winner
    assert (destination / "identity").read_text() == str(winner)
    assert not stages[winner].exists()
    assert (stages[loser] / "identity").read_text() == str(loser)
