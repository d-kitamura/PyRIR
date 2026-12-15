"""閲覧中の位相表示に使う、利用者が選んだI/O遅延測定の読込み。"""

import math
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class DelayReference:
    """遅延は参照元の秒数で保持し、RIRのサンプルレートで換算し直さない。"""

    path: str
    block_id: str
    record_id: str
    delay_s: float
    label: str


def load_delay_reference(path: str, expected_block_id: str | None = None) -> DelayReference:
    """選択した測定自体を検査する。表示先のRIRとの条件や測定順は問わない。"""
    from pyrir.loopback import load_loopback_session

    if not path or not os.fspath(path).strip():
        raise ValueError("I/O遅延測定のフォルダを選んでください。")
    try:
        # 測定画面の参照欄は result を指す。検査時には必ず session.json と
        # その参照先を一緒に読む。セッション名自体が result の場合もある。
        folder = Path(os.path.abspath(path))
        if folder.name == "result" and not os.path.lexists(folder / "session.json"):
            folder = folder.parent
        doc = load_loopback_session(folder)
    except MemoryError as error:
        raise ValueError("データが大きいため、I/O遅延測定の結果を読み込めません。") from error
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
        raise ValueError(
            "I/O遅延測定の結果を確認できません。session.json と測定データがそろった"
            "I/O遅延測定のフォルダを選んでください。"
        ) from error

    if expected_block_id is not None and doc["block_id"] != expected_block_id:
        raise ValueError("一覧の作成後にI/O遅延測定の結果が変わりました。一覧を更新してください。")
    if doc["status"] != "completed":
        raise ValueError("このI/O遅延測定は正常に完了していません。完了した結果を選んでください。")
    if not doc["calibration_verified"]:
        raise ValueError("保存されたI/O遅延の値を確認できません。")

    calibration = doc["calibration"]
    bounded = doc.get("bounded") or {}
    assessment = bounded.get("assessment") or {}
    if calibration["status"] in ("stable_provisional", "insufficient_count"):
        record_id = doc["calibration_record_id"]
        delay = calibration["delay_s"]
        label = "安定"
        if calibration["status"] == "insufficient_count":
            label = f"回数不足（有効 {doc['included_trials']} 回、参考値）"
    elif (
        doc.get("bounded_assessment_verified")
        and assessment.get("status") == "representative_candidate"
    ):
        # 全体が不安定なときは、保存時の判定で選ばれた代表候補だけを使う。
        record_id = bounded["assessment_record_id"]
        delay = assessment["representative_delay_s"]
        count = len(assessment["representative_trial_ids"])
        label = f"代表候補 {count}/{doc['attempted_trials']} 回、全体は不安定"
    elif calibration["status"] == "unstable":
        raise ValueError("I/O遅延が不安定で、補正に使える代表候補もありません。")
    else:
        raise ValueError("この測定には補正に使えるI/O遅延の値がありません。")
    if not record_id or type(delay) not in (float, int) or not math.isfinite(delay):
        raise ValueError("保存されたI/O遅延の値を確認できません。")
    return DelayReference(str(folder), doc["block_id"], record_id, float(delay), label)
