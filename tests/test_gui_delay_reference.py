"""保存済みのI/O遅延を表示用に選ぶ。録音はすべて模擬入力。"""

import json
from dataclasses import replace

import numpy as np
import pytest

from pyrir.config import CalibrationConfig
from pyrir.gui._delay_reference import DelayReference, load_delay_reference
from tests.test_loopback import _install_capture, _run
from tests.test_loopback import apparatus as apparatus
from tests.test_loopback_bounded import _REJECTED, _captures


@pytest.fixture
def stable(monkeypatch, tmp_path, apparatus):
    _captures(monkeypatch, (1,) * 5)
    run = _run(tmp_path / "result", apparatus, wav=False)
    assert run.status == "completed" and run.calibration.stable
    return run


def test_session_or_result_folder_returns_same_verified_seconds(monkeypatch, tmp_path, stable):
    monkeypatch.chdir(tmp_path)
    expected = DelayReference(
        str(stable.path),
        stable.block_id,
        stable.calibration_record_id,
        stable.calibration.delay_s,
        "安定",
    )
    assert load_delay_reference("result", stable.block_id) == expected
    assert load_delay_reference(str(stable.calibration_bundle_path)) == expected
    assert expected.delay_s == pytest.approx(1 / 1024, abs=1e-8)


def test_changed_history_or_incomplete_folder_is_not_used(stable):
    with pytest.raises(ValueError, match="一覧を更新"):
        load_delay_reference(str(stable.path), "previous-block")
    for path in ("", stable.path.parent, stable.attempts[0].raw_bundle_path):
        with pytest.raises(ValueError, match="フォルダ"):
            load_delay_reference(str(path))
    index = stable.path / "session.json"
    document = json.loads(index.read_text(encoding="utf-8"))
    document["calibration"]["delay_s"] += 1
    index.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="確認できません"):
        load_delay_reference(str(stable.calibration_bundle_path))


def test_insufficient_count_is_identified_as_a_reference(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    run = _run(
        tmp_path / "short",
        apparatus,
        calibration_config=CalibrationConfig(repetitions=3),
        wav=False,
    )
    ref = load_delay_reference(str(run.path))
    assert ref.record_id == run.calibration_record_id
    assert ref.delay_s == run.calibration.delay_s
    assert "回数不足" in ref.label and "3" in ref.label


def test_representative_uses_its_own_id_and_delay(monkeypatch, tmp_path, apparatus):
    # 主群内にも小さな遅延差をつけ、全体と主群の中央値が異なるようにする。
    def shift(capture, index):
        x = capture.samples
        fraction = 1 if index in (1, 10) else 0.01 * index
        return replace(capture, samples=(1 - fraction) * x + fraction * np.pad(x[:-1], (1, 0)))

    _install_capture(monkeypatch, shift)
    run = _run(tmp_path / "candidate", apparatus, bounded=True, wav=False)
    assert run.assessment.status == "representative_candidate"
    ref = load_delay_reference(str(run.path))
    assert ref.record_id == run.assessment_record_id
    assert ref.delay_s == run.assessment.representative_delay_s != run.calibration.delay_s
    assert "8/10" in ref.label and "全体は不安定" in ref.label


def test_unstable_median_without_a_candidate_is_not_a_reference(monkeypatch, tmp_path, apparatus):
    _captures(monkeypatch, _REJECTED)
    run = _run(tmp_path / "unstable", apparatus, bounded=True, wav=False)
    assert run.calibration.delay_s is not None
    with pytest.raises(ValueError, match="不安定"):
        load_delay_reference(str(run.path))


def test_failed_measurement_is_not_a_reference(monkeypatch, tmp_path, apparatus):
    _install_capture(
        monkeypatch, lambda capture, _: replace(capture, samples=np.zeros_like(capture.samples))
    )
    run = _run(tmp_path / "failed", apparatus, wav=False)
    assert run.status == "failed"
    with pytest.raises(ValueError, match="正常に完了"):
        load_delay_reference(str(run.path))
