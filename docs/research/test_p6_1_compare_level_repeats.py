"""P6.1の2水準集計。分位点・欠測・収録の取り違えを小さな反例で検査する。"""

import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from pyrir.config import MeasurementConfig

RESEARCH = Path(__file__).resolve().parent
# 複製・波形チェックの回帰試験は短い収録を使う。学校条件での数値予行は別に行う。
SHORT = MeasurementConfig(
    sample_rate_hz=8192,
    start_frequency_hz=64,
    stop_frequency_hz=3500,
    passband_start_hz=90,
    passband_stop_hz=3000,
    pre_silence_s=0.5,
    post_silence_s=0.5,
    sweep_duration_s=0.25,
)


@pytest.fixture
def comparison(monkeypatch):
    # 単体の研究スクリプトをコマンド実行時と同じ検索パスで読む。
    monkeypatch.syspath_prepend(str(RESEARCH))
    return importlib.import_module("p6_1_compare_level_repeats")


def test_signed_and_absolute_quantiles_use_all_defined_bins(comparison):
    # 5個の有限差は −12, −5, −1, +4, +23 dB。表示点からは両端の値が落ちる。
    a = np.array([-72, -65, -61, -56, -37, -np.inf, -60])
    b = np.array([-60, -60, -60, -60, -60, -60, -np.inf])
    result = comparison.pair_metrics(a, b, np.array([1, 3, 5, 6]))
    assert result["valid_bins"] == 5
    assert result["excluded_bins"] == 2
    assert result["display_signed_db"] == [-5, 4, None, None]
    assert result["signed_median_db"] == -1
    assert result["absolute_median_db"] == 5
    assert result["absolute_p95_db"] == pytest.approx(20.8)
    json.dumps(result, allow_nan=False)


def test_block_preserves_runs_when_a_pair_has_no_common_finite_bins(comparison, monkeypatch):
    # 両回とも非ゼロの周波数を持つが、そのビンが一致しない例。
    spectra = np.array(
        [[0, -np.inf], [-np.inf, 0], [0, 0], [0, 0], [0, 0], [0, 0]],
        dtype=float,
    )

    def load(path):
        i = int(path.name)
        level = [-36, -30][i % 2]
        return {
            "reasons": [],
            "session_id": f"session-{i}",
            "stream_id": f"stream-{i}",
            "level_dbfs": level,
            "comparison_settings": {},
            "peak_delay": {"lag_samples": 0},
            "sample_rate_hz": 48_000,
            "fft_length": 64,
            "ir_samples": 64,
            "first_lag_samples": -16,
            "first_band_bin": 1,
            "last_band_bin": 2,
            "excitation_sha256": str(level),
            "inverse_sha256": str(level),
            "_excitation": np.array([0, 10 ** (level / 20), 0], dtype=np.float32),
        }, spectra[i]

    monkeypatch.setattr(comparison, "load_level_session", load)
    result = comparison.compare_block("disjoint", [Path(str(i)) for i in range(6)])
    assert result["status"] == "blocked"
    assert len(result["runs"]) == 6
    assert result["pairs"] == []
    assert any(
        reason["code"] == "no_common_finite_bins" and set(reason["runs"]) == {1, 2}
        for reason in result["reasons"]
    )
    json.dumps(result, allow_nan=False)


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    """製品が保存した実形式の6回分をこの試験専用に生成する。"""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(RESEARCH))
        rehearsal = importlib.import_module("p6_1_rehearse_level_repeats")
    folder = tmp_path_factory.mktemp("two-level-block")
    paths = []
    for i, level in enumerate((-36, -30, -36, -30, -36, -30), start=1):
        path = folder / f"take-{i}"
        rehearsal.create_session(path, level, -10.0, i, config=SHORT)
        paths.append(path)
    return paths


def test_copied_bundle_is_one_acquisition_and_new_report_is_not_overwritten(sessions, tmp_path):
    # フォルダー名を付け替えても取得IDは同一。水準ごとの見かけの個数は各3回で保つ。
    copy = tmp_path / "another-take"
    shutil.copytree(sessions[0], copy)
    inputs = [*sessions[:2], copy, *sessions[3:]]
    output = tmp_path / "report.json"
    command = [
        sys.executable,
        str(RESEARCH / "p6_1_compare_level_repeats.py"),
        "--block",
        "copied",
        "--output",
        str(output),
        *map(str, inputs),
    ]
    assert subprocess.run(command, check=False).returncode == 1
    original = output.read_bytes()
    report = json.loads(original)
    assert report["status"] == "blocked" and report["pairs"] == []
    assert [run["folder"] for run in report["runs"]] == [p.name for p in inputs]
    duplicates = {reason["code"] for reason in report["reasons"] if reason.get("runs") == [1, 3]}
    assert {"duplicate_session_id", "duplicate_stream_id"} <= duplicates
    assert subprocess.run(command, check=False).returncode != 0
    assert output.read_bytes() == original


def test_inverted_stored_sweeps_in_one_level_are_rejected(
    sessions, comparison, tmp_path, monkeypatch
):
    # 水準内では実励振もqも3回同じだが、水準間では符号まで変わっている。
    rehearsal = importlib.import_module("p6_1_rehearse_level_repeats")
    generate = rehearsal.generate_excitation
    monkeypatch.setattr(rehearsal, "generate_excitation", lambda config: -generate(config))
    inputs = sessions.copy()
    for index in (1, 3, 5):
        inputs[index] = tmp_path / f"inverted-{index}"
        rehearsal.create_session(inputs[index], -30, -10.0, index + 1, config=SHORT)
    report = comparison.compare_block("opposite-polarity", inputs)
    assert report["status"] == "blocked"
    assert report["pairs"] == []
    assert report["excitation_scale_check"]["passed"] is False
    assert "different_excitation_shape_across_levels" in [r["code"] for r in report["reasons"]]
