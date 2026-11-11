"""WAVの交換用変換・時間原点・失敗時の正本分離を検査する。"""

import copy
import errno
import hashlib
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile

from pyrir import _storage_wav as storage_wav


def _graph() -> tuple[list[dict], dict[str, np.ndarray], list[str]]:
    """保存グラフ中の参照だけを使い、数値アルゴリズムを再実行しない。"""
    arrays = {
        "a_excitation": np.array([0.0, -0.0, 0.25, -0.25], dtype=np.float32),
        "a_recording": np.array([-0.0, 0.1, -0.2, 2.0], dtype=np.float64),
        "a_ir": np.array([0.125, -0.25, 0.5, 0.0, 0.0, 3.0, -1.0]),
        "a_view": np.array([0.0, 0.0, 3.0, -1.0]),
        "a_kernel": np.array([0.1, 0.2]),
    }
    records = [
        {
            "id": "r_excitation",
            "kind": "excitation",
            "output_array_id": "a_excitation",
            "measurement_config": {"sample_rate_hz": 48_000.0},
        },
        {
            "id": "r_recording",
            "kind": "recording",
            "samples_array_id": "a_recording",
            "sample_rate_hz": 48_000.0,
        },
        {
            "id": "r_design",
            "kind": "inverse_design",
            "measurement_config": {"sample_rate_hz": 48_000.0},
            "offset_samples": 3,
        },
        {
            "id": "r_ir",
            "kind": "impulse_response",
            "design_id": "r_design",
            "samples_array_id": "a_ir",
        },
        {
            "id": "r_view",
            "kind": "ir_view",
            "source_id": "r_ir",
            "samples_array_id": "a_view",
            "first_lag_samples": 0,
        },
        {"id": "r_calibration", "kind": "loopback_calibration", "delay_s": 1.5 / 48_000},
        {
            "id": "r_corrected",
            "kind": "delay_correction",
            "view_id": "r_view",
            "calibration_id": "r_calibration",
        },
    ]
    return records, arrays, ["r_ir"]


def _descriptors(arrays: dict[str, np.ndarray]) -> list[dict]:
    return [
        {
            "id": name,
            "shape": list(array.shape),
            "dtype": array.dtype.newbyteorder("<").str,
            "role": {"a_excitation": "excitation", "a_recording": "recording"}.get(name, "ir"),
        }
        for name, array in arrays.items()
    ]


def _raw_graph(samples: np.ndarray, fs: float = 48_000.0) -> tuple[list[dict], dict, list[str]]:
    return (
        [
            {
                "id": "r_recording",
                "kind": "recording",
                "samples_array_id": "a_recording",
                "sample_rate_hz": fs,
            }
        ],
        {"a_recording": samples},
        ["r_recording"],
    )


def test_float32_wav_rounding_signed_zero_scale_and_integrity(tmp_path: Path) -> None:
    # 1周りの半ULPで、上下どちらの偶数仮数へ丸めるかを独立に固定する。
    source = np.array([0.0, -0.0, 2.0, -2.0, 1 + 2**-24, 1 + 3 * 2**-24])
    original = source.tobytes()
    records, arrays, roots = _raw_graph(source)
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    assert artifact["status"] == "written"
    rate, actual = wavfile.read(tmp_path / artifact["path"])
    assert rate == 48_000
    assert actual.dtype == np.float32
    assert actual.view(np.uint32).tolist() == [
        0x00000000,
        0x80000000,
        0x40000000,
        0xC0000000,
        0x3F800000,
        0x3F800002,
    ]
    params = artifact["parameters"]
    assert params["changed_sample_count"] == 2
    assert params["max_abs_error"] == 2**-24
    assert params["underflow_to_zero_count"] == params["subnormal_count"] == 0
    assert artifact["diagnostic"] is None
    assert source.tobytes() == original
    data = (tmp_path / artifact["path"]).read_bytes()
    assert artifact["file_size"] == len(data)
    assert artifact["sha256"] == hashlib.sha256(data).hexdigest()
    storage_wav.validate_artifacts(records, _descriptors(arrays), [artifact])


def test_float32_source_and_subnormal_zero_rounding_diagnostics(tmp_path: Path) -> None:
    source = np.array([2**-150, -(2**-150), 2**-149, -(2**-149), 2**-126, 0.0, -0.0])
    records, arrays, roots = _raw_graph(source)
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    _, actual = wavfile.read(tmp_path / artifact["path"])
    assert actual.view(np.uint32).tolist() == [
        0,
        0x80000000,
        1,
        0x80000001,
        0x00800000,
        0,
        0x80000000,
    ]
    assert artifact["parameters"]["underflow_to_zero_count"] == 2
    assert artifact["parameters"]["subnormal_count"] == 2
    assert artifact["parameters"]["changed_sample_count"] == 2
    assert artifact["parameters"]["max_abs_error"] == 2**-150
    # float32を入力した再出力ではsubnormalも±0も変換誤差なしで残る。
    folder = tmp_path / "second"
    folder.mkdir()
    records2, arrays2, roots2 = _raw_graph(actual)
    artifact2 = storage_wav.export_wavs(folder, records2, arrays2, roots2)[0]
    assert artifact2["parameters"]["changed_sample_count"] == 0
    assert artifact2["parameters"]["max_abs_error"] == 0
    _, second = wavfile.read(folder / artifact2["path"])
    np.testing.assert_array_equal(second.view(np.uint32), actual.view(np.uint32))


@pytest.mark.parametrize("form,start,first_lag", [("full", 0, -3), ("lag_zero", 3, 0)])
def test_one_ir_wav_with_exact_original_range_and_origin(
    tmp_path: Path, form: str, start: int, first_lag: int
) -> None:
    records, arrays, roots = _graph()
    before = {name: array.tobytes() for name, array in arrays.items()}
    artifacts = storage_wav.export_wavs(tmp_path, records, arrays, roots, ir_wav_format=form)
    assert len(artifacts) == 3
    assert all(artifact["status"] == "written" for artifact in artifacts)
    selected = [artifact for artifact in artifacts if artifact["source_id"] == "r_ir"]
    assert len(selected) == 1
    artifact = selected[0]
    _, output = wavfile.read(tmp_path / artifact["path"])
    np.testing.assert_array_equal(output, arrays["a_ir"][start:].astype(np.float32))
    assert artifact["parameters"]["source_start_index"] == start
    assert artifact["parameters"]["source_stop_index"] == 7
    assert artifact["parameters"]["first_lag_samples"] == first_lag
    assert artifact["parameters"]["time_origin_s"] == first_lag / 48_000
    assert artifact["parameters"]["delay_correction_applied"] is False
    assert np.argmax(output) == 5 - start  # Dだけを除き、実測系の2標本を残す。
    assert {name: array.tobytes() for name, array in arrays.items()} == before
    storage_wav.validate_artifacts(records, _descriptors(arrays), artifacts)


def test_derived_roots_preserve_origin_and_do_not_pretend_waveform_correction(
    tmp_path: Path,
) -> None:
    records, arrays, _ = _graph()
    artifacts = storage_wav.export_wavs(tmp_path, records, arrays, ["r_view", "r_corrected"])
    assert len(artifacts) == 5
    corrected = next(artifact for artifact in artifacts if artifact["source_id"] == "r_corrected")
    _, samples = wavfile.read(tmp_path / corrected["path"])
    np.testing.assert_array_equal(samples, arrays["a_view"])
    params = corrected["parameters"]
    assert params["time_origin_s"] == -1.5 / 48_000
    assert params["first_lag_samples"] == 0
    assert params["coordinate_correction_applied"] is True
    assert params["waveform_delay_correction_applied"] is False
    assert params["calibration_record_id"] == "r_calibration"
    storage_wav.validate_artifacts(records, _descriptors(arrays), artifacts)


def test_disabled_has_no_requests_files_or_unsupported_format_warning(tmp_path: Path) -> None:
    records, arrays, roots = _graph()
    assert (
        storage_wav.export_wavs(
            tmp_path, records, arrays, roots, enabled=False, ir_wav_format="loopback_corrected"
        )
        == []
    )
    assert list(tmp_path.iterdir()) == []


def test_unavailable_loopback_format_is_failed_without_a_fallback(tmp_path: Path) -> None:
    records, arrays, roots = _graph()
    artifacts = storage_wav.export_wavs(
        tmp_path, records, arrays, roots, ir_wav_format="loopback_corrected"
    )
    assert [artifact["status"] for artifact in artifacts] == ["written", "written", "failed"]
    failed = artifacts[-1]
    assert failed["source_id"] == "r_ir"
    assert failed["diagnostic"]["code"] == "unsupported_ir_wav_format"
    assert failed["parameters"]["waveform_delay_correction_applied"] is False
    assert all(failed[key] is None for key in ("path", "file_size", "sha256"))
    assert len(list((tmp_path / "exports").glob("*.wav"))) == 2
    storage_wav.validate_artifacts(records, _descriptors(arrays), artifacts)


@pytest.mark.parametrize(
    "source,fs,code",
    [
        (np.ones(3), 48_000.5, "noninteger_sample_rate"),
        (np.array([np.inf]), 48_000.0, "nonfinite_samples"),
        (np.array([np.nan]), 48_000.0, "nonfinite_samples"),
        (np.array([np.finfo(np.float64).max]), 48_000.0, "float32_overflow"),
        (np.array([1 + 2j]), 48_000.0, "unsupported_samples"),
    ],
)
def test_impossible_exchange_does_not_mutate_source_or_create_file(
    tmp_path: Path, source: np.ndarray, fs: float, code: str
) -> None:
    before = source.tobytes()
    records, arrays, roots = _raw_graph(source, fs)
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    assert artifact["status"] == "failed"
    assert artifact["diagnostic"]["code"] == code
    assert all(artifact[key] is None for key in ("path", "file_size", "sha256"))
    assert source.tobytes() == before
    assert not (tmp_path / "exports").exists()
    storage_wav.validate_artifacts(records, _descriptors(arrays), [artifact])


def test_unacquired_recording_has_no_fabricated_wav(tmp_path: Path) -> None:
    records, _, roots = _raw_graph(np.zeros(0))
    records[0]["samples_array_id"] = None
    assert storage_wav.export_wavs(tmp_path, records, {}, roots) == []
    assert list(tmp_path.iterdir()) == []


def test_empty_partial_recording_is_distinct_from_unacquired(tmp_path: Path) -> None:
    records, arrays, roots = _raw_graph(np.zeros(0, dtype=np.float32))
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    assert artifact["status"] == "written"
    _, actual = wavfile.read(tmp_path / artifact["path"])
    assert actual.shape == (0,)
    assert artifact["parameters"]["changed_sample_count"] == 0
    storage_wav.validate_artifacts(records, _descriptors(arrays), [artifact])


def test_riff_and_sample_rate_limits_without_large_allocations() -> None:
    # RIFFの長さ欄は先頭8 byteを含まない。境界の1標本差を確認する。
    maximum_count = ((2**32 - 1) - (58 - 8)) // 4
    assert storage_wav._format_limits(48_000, maximum_count) == 48_000
    with pytest.raises(ValueError, match="RIFF"):
        storage_wav._format_limits(48_000, maximum_count + 1)
    maximum_rate = (2**32 - 1) // 4
    assert storage_wav._format_limits(maximum_rate, 0) == maximum_rate
    with pytest.raises(ValueError, match="byte rate"):
        storage_wav._format_limits(maximum_rate + 1, 0)


def test_diagnostics_scan_is_chunked(monkeypatch: pytest.MonkeyPatch) -> None:
    source = np.zeros(3 * storage_wav._CHUNK_SAMPLES + 5)
    source[-1] = 0.1
    real_isfinite = np.isfinite
    observed = []

    def checked_isfinite(array):
        observed.append(array.size)
        assert array.size <= storage_wav._CHUNK_SAMPLES
        return real_isfinite(array)

    monkeypatch.setattr(storage_wav.np, "isfinite", checked_isfinite)
    result = storage_wav._conversion_diagnostics(source)
    assert result["changed_sample_count"] == 1
    assert len(observed) == 8


def test_disk_full_removes_partial_and_marks_remaining_unattempted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_write(handle, rate, samples):
        handle.write(b"partial")
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(storage_wav.wavfile, "write", broken_write)
    records, arrays, roots = _graph()
    artifacts = storage_wav.export_wavs(tmp_path, records, arrays, roots)
    assert [artifact["status"] for artifact in artifacts] == ["failed", "skipped", "skipped"]
    assert all(artifact["path"] is None for artifact in artifacts)
    assert list((tmp_path / "exports").iterdir()) == []
    storage_wav.validate_artifacts(records, _descriptors(arrays), artifacts)


def test_cleanup_failure_is_fatal_not_reported_as_safe_optional_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_write(handle, rate, samples):
        handle.write(b"partial")
        raise OSError(errno.ENOSPC, "disk full")

    original_unlink = Path.unlink

    def denied_unlink(path, *args, **kwargs):
        if path.suffix == ".wav":
            raise PermissionError("cannot remove partial WAV")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(storage_wav.wavfile, "write", broken_write)
    monkeypatch.setattr(Path, "unlink", denied_unlink)
    records, arrays, roots = _graph()
    with pytest.raises(PermissionError, match="partial WAV"):
        storage_wav.export_wavs(tmp_path, records, arrays, roots)


def test_existing_file_is_neither_overwritten_nor_removed(tmp_path: Path) -> None:
    folder = tmp_path / "exports"
    folder.mkdir()
    existing = folder / "e_recording_000001.wav"
    existing.write_bytes(b"existing")
    records, arrays, roots = _raw_graph(np.ones(3))
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    assert artifact["status"] == "failed"
    assert artifact["diagnostic"]["error_type"] == "FileExistsError"
    assert existing.read_bytes() == b"existing"


def test_writer_payload_error_is_detected_and_partial_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_write = wavfile.write

    def wrong_write(handle, rate, samples):
        original_write(handle, rate, samples + np.float32(1.0))

    monkeypatch.setattr(storage_wav.wavfile, "write", wrong_write)
    records, arrays, roots = _raw_graph(np.ones(3))
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    assert artifact["status"] == "failed"
    assert "payload" in artifact["diagnostic"]["message"]
    assert list((tmp_path / "exports").iterdir()) == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("path", "../outside.wav"),
        ("source_id", "r_missing"),
        ("id", "e_../../outside"),
        ("quantity", "full_ir"),
        ("encoding", "pcm_24"),
        ("file_size", True),
        ("sha256", "0" * 63),
        ("status", "complete"),
        ("diagnostic", {"code": "failure"}),
    ],
)
def test_malformed_artifact_is_rejected_before_file_access(
    tmp_path: Path, field: str, value: object
) -> None:
    records, arrays, roots = _raw_graph(np.ones(3))
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    artifact[field] = value
    with pytest.raises(ValueError):
        storage_wav.validate_artifacts(records, _descriptors(arrays), [artifact])


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_start_index", 1),
        ("source_stop_index", 4),
        ("first_lag_samples", True),
        ("time_origin_s", 0.5),
        ("sample_rate_hz", 44_100),
        ("waveform_delay_correction_applied", True),
        ("changed_sample_count", 4),
        ("changed_sample_count", 1),
        ("max_abs_error", float("nan")),
        ("max_abs_error", 0.1),
        ("underflow_to_zero_count", 1),
        ("subnormal_count", None),
    ],
)
def test_forged_origin_or_conversion_metadata_is_rejected(
    tmp_path: Path, field: str, value: object
) -> None:
    records, arrays, roots = _raw_graph(np.ones(3))
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    artifact["parameters"][field] = value
    with pytest.raises(ValueError):
        storage_wav.validate_artifacts(records, _descriptors(arrays), [artifact])


def test_duplicate_ir_exports_and_wrong_source_role_are_rejected(tmp_path: Path) -> None:
    records, arrays, roots = _graph()
    artifacts = storage_wav.export_wavs(tmp_path, records, arrays, roots)
    duplicate = copy.deepcopy(artifacts[-1])
    duplicate["id"] += "_duplicate"
    with pytest.raises(ValueError, match="multiple WAV"):
        storage_wav.validate_artifacts(records, _descriptors(arrays), [*artifacts, duplicate])
    descriptors = _descriptors(arrays)
    descriptors[0]["role"] = "ir"
    with pytest.raises(ValueError, match="role"):
        storage_wav.validate_artifacts(records, descriptors, artifacts)


@pytest.mark.parametrize("shape,dtype", [([], "<f8"), ([True], "<f8"), ([1], "object")])
def test_array_descriptor_shape_and_dtype_are_checked_before_numpy(
    tmp_path: Path, shape: list, dtype: str
) -> None:
    records, arrays, roots = _raw_graph(np.ones(3))
    artifact = storage_wav.export_wavs(tmp_path, records, arrays, roots)[0]
    descriptors = _descriptors(arrays)
    descriptors[0].update(shape=shape, dtype=dtype)
    with pytest.raises(ValueError, match="shape/dtype"):
        storage_wav.validate_artifacts(records, descriptors, [artifact])
