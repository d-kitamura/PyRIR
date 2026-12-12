"""反復ESSの取得・同期加算平均・検証済みセッションを模擬backendで検査する。"""

import json
from dataclasses import replace

import numpy as np
import pytest

import pyrir.measurement as measurement
from pyrir._acquisition_models import CALLBACK_COLUMNS
from pyrir._measurement_session import _inspect_measurement_session
from pyrir._sweep_average import synchronous_average
from pyrir.acquisition import AcquisitionConfig, AcquisitionControl, _validate_request
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import estimate_impulse_response
from pyrir.quality import assess_recording_quality
from pyrir.storage import StorageError, StoredExcitation, load_bundle
from tests.test_acquisition import _Flags
from tests.test_acquisition import _run as acquire
from tests.test_acquisition import setup as setup
from tests.test_measurement import _capture_delayed, _document, _raw, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def test_one_stream_crosses_period_boundaries_without_inserting_silence(setup):
    backend, _, _, excitation = setup
    backend.blocks = [7, 14, 12]
    result = acquire(setup, repetitions=3)
    assert result.status == "valid"
    assert result.expected_samples == result.captured_samples == 30
    assert result.effective_timeout_s == pytest.approx(10 + 30 / 48000)
    assert len(backend.streams) == 1
    output = np.concatenate(backend.streams[0].outputs)[:, 0]
    assert output[:30].tobytes() == np.tile(excitation.samples, 3).tobytes()
    np.testing.assert_array_equal(output[30:], 0)
    np.testing.assert_array_equal(result.samples, np.arange(30, dtype=np.float32) / 64)
    info = result.to_dict()
    assert info["schema_version"] == "1.1.0"
    assert info["callback_columns"] == list(CALLBACK_COLUMNS)
    assert [row[4] for row in info["callbacks"]] == [7, 14, 9]


def _audio_inputs(setup, apparatus):
    backend, inventory, selection, _ = setup
    excitation = apparatus[0]
    backend.reported_rate = excitation.measurement_config.sample_rate_hz
    return excitation, inventory, replace(selection, sample_rate_hz=backend.reported_rate)


@pytest.mark.parametrize("count", [2, 3, 4, 5, 8])
def test_measurement_retains_full_capture_and_verifies_mean_ir(tmp_path, setup, apparatus, count):
    inputs = _audio_inputs(setup, apparatus)
    backend = setup[0]
    x = inputs[0].samples
    # 遅延を持つ系に、逆符号の雑音（平均すると消えるクリップ候補を含む）
    # とfloat32へ再丸めすると失われる微小な標本差を加える。
    periods = np.tile(np.pad(x[:-4] / 2, (4, 0)), (count, 1))
    periods[0, 2], periods[1, 2] = 1, -1
    periods[:, 3] = np.float32(0.25)
    periods[0, 3] = np.nextafter(periods[0, 3], np.float32(1))
    backend.blocks = [periods.size]
    backend.input_mutations[0] = lambda data: data.__setitem__((slice(None), 0), periods.ravel())
    result = measurement.run_measurement(tmp_path / "average", *inputs, repetitions=count)
    assert result.status == "completed", result.reasons
    assert len(backend.streams) == 1
    assert result.recording.samples.tobytes() == periods.tobytes()
    assert _raw(result.path).samples.tobytes() == periods.tobytes()
    expected = periods.mean(axis=0, dtype=np.float64)
    assert expected[2] == 0 and expected[3] != np.float32(expected[3])
    assert result.response.recording.tobytes() == expected.tobytes()
    assert result.quality_diagnostics["clipping"]["count"] == 2
    assert (
        "excitation_metadata_mismatch"
        not in result.quality_diagnostics["windows"]["tail"]["reasons"]
    )
    # 同じqを用いた各周期の線形IRを平均した場合とも一致する。
    individual = [estimate_impulse_response(y, result.response.design).samples for y in periods]
    np.testing.assert_allclose(result.response.samples, np.mean(individual, axis=0), atol=1e-13)
    inspected = _inspect_measurement_session(result.path)
    assert inspected.document["schema_version"] == "1.5.0"
    assert inspected.document["repetitions"] == count
    assert inspected.document["captured_samples"] == periods.size
    assert inspected.raw.samples.tobytes() == expected.tobytes()
    assert inspected.raw.acquired_samples is None
    assert inspected.response.samples.tobytes() == result.response.samples.tobytes()
    assert inspected.document["result_verified"]
    exported = [
        item["parameters"]["source_stop_index"]
        for item in load_bundle(result.result_bundle_path).artifacts
        if item["quantity"] == "recording" and item["status"] == "written"
    ]
    assert sorted(exported) == [x.size, periods.size]


def test_synchronous_mean_does_not_realign_a_one_sample_shift(setup):
    backend, _, _, excitation = setup
    n = excitation.samples.size
    periods = np.zeros((2, n), dtype=np.float32)
    periods[0, 3] = periods[1, 4] = 0.5
    backend.blocks = [periods.size]
    backend.input_mutations[0] = lambda data: data.__setitem__((slice(None), 0), periods.ravel())
    raw = acquire(setup, repetitions=2).to_recording()
    mean = synchronous_average(raw, 2)
    # 1標本ずれたインパルス対は周波数に応じて弱まり、ナイキスト周波数で相殺する。
    expected = 0.5 * np.cos(np.pi * np.fft.rfftfreq(n))
    np.testing.assert_allclose(np.abs(np.fft.rfft(mean.samples)), expected, atol=1e-15)


def test_levels_and_windows_use_the_unaveraged_continuous_input(setup, apparatus):
    backend = setup[0]
    x, inventory, selection = _audio_inputs(setup, apparatus)
    config = replace(x.measurement_config, pre_silence_s=0.5, post_silence_s=0.5)
    x = StoredExcitation(generate_excitation(config), config)
    n = x.samples.size
    samples = np.zeros(3 * n, dtype=np.float32)
    samples[:512] = 0.125
    samples[n + 513] = -1
    samples[-512:] = 0.0625
    backend.blocks = [samples.size]
    backend.input_mutations[0] = lambda data: data.__setitem__((slice(None), 0), samples)
    raw = acquire((backend, inventory, selection, x), repetitions=3).to_recording()
    quality = assess_recording_quality(raw)
    assert quality["clipping"]["count"] == 1
    assert quality["clipping"]["first_index"] == n + 513
    assert quality["input_levels"]["peak_fs"] == 1
    assert quality["windows"]["pre"]["mean_fs"] == 0.125
    assert quality["windows"]["tail"]["mean_fs"] == 0.0625
    assert quality["windows"]["tail"]["stop_sample"] == samples.size


@pytest.mark.parametrize("fault", ["dropout", "stop", "nonfinite", "capacity", "close"])
def test_bad_later_period_never_yields_an_average(tmp_path, setup, apparatus, fault):
    inputs = _audio_inputs(setup, apparatus)
    backend = setup[0]
    n = inputs[0].samples.size
    backend.blocks = [n, n, n]
    control = AcquisitionControl()
    config = AcquisitionConfig(max_callback_records=2 if fault == "capacity" else 3)
    if fault == "dropout":
        backend.flags[1] = _Flags("input_overflow")
    elif fault == "stop":
        backend.before_callback = lambda i, stream: control.request_stop() if i == 1 else None
    elif fault == "nonfinite":
        backend.input_mutations[1] = lambda data: data.__setitem__((0, 0), np.nan)
    elif fault == "close":
        backend.close_failure = True
    result = measurement.run_measurement(
        tmp_path / fault,
        *inputs,
        repetitions=3,
        control=control,
        acquisition_config=config,
        wav=False,
    )
    assert result.status == ("cancelled" if fault == "stop" else "failed")
    assert result.recording.samples.size == n * {"stop": 1, "dropout": 2, "capacity": 2}.get(
        fault, 3
    )
    assert result.response is None
    inspected = _inspect_measurement_session(result.path)
    assert inspected.response is None
    assert inspected.raw.samples.tobytes() == result.recording.samples.tobytes()


@pytest.mark.parametrize("value", [True, False, 1.0, "3", 0, -2, None])
def test_repetitions_must_be_a_positive_integer_before_io(tmp_path, apparatus, value):
    with pytest.raises((TypeError, ValueError), match="repetitions"):
        _run(tmp_path / "bad", apparatus, repetitions=value)
    assert not (tmp_path / "bad").exists()


def test_repetition_limits_are_checked_before_acquisition(tmp_path, setup, apparatus):
    with pytest.raises(ValueError, match="level_check"):
        _run(tmp_path / "level", apparatus, mode="level_check", repetitions=2)
    with pytest.raises(MemoryError, match="managed bytes"):
        _run(tmp_path / "huge", apparatus, repetitions=10**7)
    with pytest.raises(MemoryError, match="maximum array size"):
        _run(tmp_path / "unaddressable", apparatus, repetitions=10**5000)
    with pytest.raises(ValueError, match="at least 8"):
        acquire(setup, repetitions=3, config=AcquisitionConfig(blocksize=4, max_callback_records=7))
    # 実機で使う通常長と診断量も、ドライバを開く前の予算検査だけで確認する。
    backend, inventory, selection, _ = setup
    cfg = MeasurementConfig()
    excitation = StoredExcitation(generate_excitation(cfg), cfg)
    _, timeout = _validate_request(
        excitation,
        inventory,
        selection,
        AcquisitionConfig(blocksize=512, max_callback_records=30000),
        AcquisitionControl(),
        True,
        repetitions=5,
    )
    assert timeout == 85
    assert not backend.streams
    assert not list(tmp_path.iterdir())


def test_rejects_valid_bundle_for_a_different_mean(tmp_path, setup, apparatus):
    """bundle単独では整合する別の録音・IRでも、全周期の平均と一致しなければ退ける。"""
    inputs = _audio_inputs(setup, apparatus)
    n = inputs[0].samples.size
    setup[0].blocks = [n, n]
    result = measurement.run_measurement(tmp_path / "session", *inputs, repetitions=2, wav=False)
    assert result.status == "completed", result.reasons
    verified = _inspect_measurement_session(result.path)
    # 全周期ではなく最初の1周期のみからIRを作り、平均の属性を付けてしまった場合。
    wrong = replace(verified.raw, samples=result.recording.samples[:n].astype(np.float64))
    response = estimate_impulse_response(wrong.samples, result.response.design)
    replacement = measurement.save_bundle(
        tmp_path / "replacement",
        (response, result.recording, inputs[0], response.design),
        wav=False,
        recording_sources=((response, wrong),),
    )
    bundle = load_bundle(replacement.path)
    (result.path / "result").rename(result.path / "first-result")
    replacement.path.rename(result.path / "result")
    document = _document(result.path)
    identifier = bundle.manifest["roots"][0]
    document["result_bundle"].update(bundle_id=bundle.bundle_id, response_record_id=identifier)
    document["response_record_id"] = identifier
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(StorageError, match="synchronous average"):
        _inspect_measurement_session(result.path)


def test_repeated_measurement_reuses_saved_calibration(
    tmp_path, monkeypatch, apparatus, saved_calibration
):
    _, selected, setup = saved_calibration
    _capture_delayed(monkeypatch, 8)
    single = measurement.acquire

    def repeated(*args, repetitions, **kwargs):
        original = single(*args, **kwargs)
        samples = np.tile(original.samples, repetitions)
        n = samples.size
        row = replace(original.callbacks[0], frames=n, captured_frames=n, submitted_frames=n)
        return replace(
            original,
            repetitions=repetitions,
            samples=samples,
            submitted_samples=n,
            callback_frames=n,
            callbacks=(row,),
        )

    monkeypatch.setattr(measurement, "acquire", repeated)
    result = _run(
        tmp_path / "acoustic",
        apparatus,
        repetitions=5,
        acquisition_config=AcquisitionConfig(max_callback_records=30000),
        calibration_selection=selected,
        setup=setup.to_dict(),
    )
    assert result.status == "completed", result.reasons
    assert result.delay_analysis["residual_delay_samples"] == pytest.approx(8 - 3, abs=1e-8)
    inspected = _inspect_measurement_session(result.path)
    assert inspected.correction is not None
    assert inspected.raw.samples.tobytes() == result.response.recording.tobytes()
    assert inspected.correction.samples.tobytes() == result.response.samples.tobytes()
    document = _document(result.path)
    document["repetitions"] = 4
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(StorageError, match="acquisition diagnostic"):
        _inspect_measurement_session(result.path)
