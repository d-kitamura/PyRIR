"""D050の再配置比較を、既知の伝達ゲインで保存した6収録と取り違えの反例で照合する。"""

import importlib
import json
import subprocess
import sys
from copy import deepcopy
from itertools import combinations
from pathlib import Path

import pytest

RESEARCH = Path(__file__).resolve().parent
# すべて同じ公称出力。再配置後−前の組に正・負・ゼロが含まれるよう伝達ゲインを選ぶ。
GAINS_DB = (0, 1, -1, 2, 0, -2)
LABELS = ("original stand position", "stand returned to mark")


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    """同じ実励振・qを使い、模擬入出力から製品形式の測定フォルダーを6個作る。"""
    folder = tmp_path_factory.mktemp("placement-trials")
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(RESEARCH))
        rehearsal = importlib.import_module("p6_1_rehearse_level_repeats")
        short = importlib.import_module("test_p6_1_compare_level_repeats").SHORT
    paths = []
    for i, gain in enumerate(GAINS_DB):
        path = folder / f"session-{i + 1}"
        setup = {"input_gain": "fixed", "placement": LABELS[i // 3]}
        # 後群の伝達遅延を2標本だけ増やし、振幅差に加えて主ピーク差の符号も検査する。
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(rehearsal, "DELAY_SAMPLES", 48 if i < 3 else 50)
            rehearsal.create_session(path, -30, gain, i + 1, config=short, setup=setup)
        paths.append(path)
    return paths


def test_placement_cli_all_pair_signs_and_groups(sessions, tmp_path):
    output = tmp_path / "comparison.json"
    subprocess.run(
        [
            sys.executable,
            str(RESEARCH / "p6_1_compare_level_repeats.py"),
            "--placement",
            "--block",
            "known change",
            "--output",
            str(output),
            *sessions,
        ],
        check=True,
    )
    report = json.loads(output.read_bytes())
    assert report["mode"] == "placement" and report["status"] == "compared"
    assert report["levels"] == [-30]
    assert [r["placement_phase"] for r in report["runs"]] == ["before"] * 3 + ["after"] * 3
    assert [r["placement_label"] for r in report["runs"]] == [LABELS[i // 3] for i in range(6)]
    assert {k: g["pair_count"] for k, g in report["groups"].items()} == {
        "within_before": 3,
        "within_after": 3,
        "between": 9,
    }
    remaining = set(combinations(range(1, 7), 2))
    for pair in report["pairs"]:
        # 各組は取得の遅い方から早い方を引く。群をまたぐと必ず「後−前」となる。
        a, b = pair["minuend_run"], pair["subtrahend_run"]
        remaining.remove((b, a))
        expected_group = "within_before" if a <= 3 else ("within_after" if b >= 4 else "between")
        assert pair["group"] == expected_group
        expected_db = GAINS_DB[a - 1] - GAINS_DB[b - 1]
        assert pair["signed_median_db"] == pytest.approx(expected_db, abs=1e-3)
        assert pair["absolute_p95_db"] == pytest.approx(abs(expected_db), abs=1e-3)
        expected_delay = 2 if expected_group == "between" else 0
        assert pair["peak_difference_samples"] == pytest.approx(expected_delay, abs=1e-3)
    assert not remaining


@pytest.fixture(scope="module")
def verified_sessions(sessions):
    """条件判定の反例だけは読み戻し済みデータを使い、同じ6収録のFFT反復を省く。"""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(RESEARCH))
        comparison = importlib.import_module("p6_1_compare_level_repeats")
    return comparison, {path: comparison.load_level_session(path) for path in sessions}


def test_identical_declared_geometry_can_describe_two_episodes(
    sessions, verified_sessions, monkeypatch
):
    comparison, cached = verified_sessions

    def identical_geometry(path):
        before, spectrum = cached[path]
        row = deepcopy(before)
        # 机上の印に戻した後も同じ寸法を書ける。文章から再配置の距離を推定しない。
        row["comparison_settings"]["setup"]["placement"] = LABELS[0]
        row["setup"]["placement"] = LABELS[0]
        return row, spectrum

    monkeypatch.setattr(comparison, "load_level_session", identical_geometry)
    report = comparison.compare_block("return to same mark", sessions, placement=True)
    assert report["status"] == "compared" and report["groups"]["between"]["pair_count"] == 9


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("level", "expected_one_level_for_placement"),
        ("gain", "different_settings"),
        ("no_label", "missing_placement_label"),
        ("label_within", "different_placement_within_phase"),
        ("reverse_groups", "sessions_out_of_order"),
        ("within_order", "sessions_out_of_order"),
        ("duplicate", "duplicate_session_id"),
        ("missing", "ineligible_session"),
        ("different_q", "different_waveform_within_level"),
    ],
)
def test_mixed_or_partial_block_retains_all_six_slots(
    sessions, verified_sessions, monkeypatch, change, code
):
    comparison, cached = verified_sessions
    paths = list(sessions)

    def load(path):
        if change == "missing" and path == sessions[5]:
            raise FileNotFoundError(path)
        template, spectrum = cached[path]
        row = deepcopy(template)
        setup = row["comparison_settings"]["setup"]
        if path == sessions[5]:
            if change == "level":
                row["level_dbfs"] = -36
            elif change == "gain":
                setup["input_gain"] = "changed after return"
            elif change == "no_label":
                setup.pop("placement")
            elif change == "label_within":
                setup["placement"] = "another stand position"
            elif change == "different_q":
                row["inverse_sha256"] = "0" * 64
        row["setup"] = setup.copy()
        return row, spectrum

    if change == "reverse_groups":
        paths = paths[3:] + paths[:3]
    elif change == "within_order":
        paths[1], paths[2] = paths[2], paths[1]
    elif change == "duplicate":
        paths[2] = paths[1]
    monkeypatch.setattr(comparison, "load_level_session", load)
    report = comparison.compare_block("invalid block", paths, placement=True)
    assert report["status"] == "blocked" and report["pairs"] == []
    assert [r["folder"] for r in report["runs"]] == [p.name for p in paths]
    assert code in {reason["code"] for reason in report["reasons"]}
