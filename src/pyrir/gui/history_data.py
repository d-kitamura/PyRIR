"""保存先の索引だけを調べる。録音信号やIRの検査は選んだ結果を開くときに行う。"""

import json
import os
import stat
from pathlib import Path

from pyrir._storage_io import _directory_fd, _no_link, _open_member

# 大きな共有フォルダでも、探索・読込・GUIへの送信をそれぞれ制限する。
_MAX_ITEMS = 10_000
_MAX_ROWS = 1_000
_MAX_INPUT_BYTES = 64 * 2**20
_MAX_ROWS_BYTES = 2 * 2**20


def history_entry(path, document: dict) -> dict:
    """索引と読込済みの結果に共通の欄。実行状態・通知数は保存当時の記録を使う。"""
    # I/O遅延測定はRIR測定のsession_idに相当する識別子をblock_idとして保持している。
    calibration = "block_id" in document
    return {
        "path": str(path),
        "session_id": document["block_id" if calibration else "session_id"],
        "created_at": document["created_at"],
        "kind": "calibrate" if calibration else document["mode"],
        "status": document["status"],
        "sample_rate_hz": document["settings"]["measurement"]["sample_rate_hz"],
        "warning_count": len(document["warnings"]),
        "repetitions": document.get("repetitions", 1),
        # raw/ の保存に失敗しても、result/ に録音を残せた場合は比較できる。
        "has_raw": bool(
            not calibration
            and document["captured_samples"]
            and (document["raw_bundle"] or document["result_bundle"])
        ),
        "has_ir": bool(document.get("response_record_id")),
        "issue": "",
    }


def _unreadable(path: Path, reason: str) -> dict:
    # 索引の読込失敗は測定失敗を意味しない。部分的に読めた状態も採用しない。
    return {
        "path": str(path),
        "session_id": "",
        "created_at": "",
        "kind": "",
        "status": "",
        "sample_rate_hz": None,
        "warning_count": 0,
        "has_raw": False,
        "has_ir": False,
        "issue": reason,
    }


def _index_entry(path: Path, payload: bytes) -> dict:
    from pyrir import _measurement_session as measurement
    from pyrir import loopback

    # 通常の読込検査と同じJSON・版・構造の検査を使う。参照先の配列は開かない。
    try:
        doc = measurement._json(payload)
        if not isinstance(doc, dict):
            return _unreadable(path, "session.json の内容が正しくありません。")
        version = doc.get("schema_version")
        if (
            doc.get("format") == measurement.FORMAT
            and version in measurement._SUPPORTED_SCHEMA_VERSIONS
        ):
            measurement._structure(doc)
        elif doc.get("format") == loopback._FORMAT and version in (
            *loopback._LEGACY_VERSIONS,
            loopback._VERSION,
        ):
            loopback._session_structure(doc)
        else:
            return _unreadable(path, "この session.json の形式または版には対応していません。")
        return history_entry(path, doc)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return _unreadable(path, "session.json の内容が正しくありません。")


def _folders(root: Path, children, notices: list[str]):
    # セッションそのものを選んだ場合も扱う。子の中へは再帰しない。
    yield root
    skipped = 0
    for index, child in enumerate(children):
        if index >= _MAX_ITEMS:
            notices.append(f"直下の項目が{_MAX_ITEMS:,}件を超えたため、一部だけを調べました。")
            break
        try:
            info = child.stat(follow_symlinks=False)
            _no_link(info, child.name)
        except (OSError, ValueError):
            skipped += 1
            continue
        if stat.S_ISDIR(info.st_mode):
            yield root / child.name
    if skipped:
        notices.append(f"リンクや確認できない項目を{skipped:,}件除外しました。")


def read_history(path) -> dict:
    """利用者が選んだ保存先と直下のセッションを作成日時の新しい順に返す。"""
    # GUIプロセスではhistory_entryだけを使い、解析用ライブラリの読込は子で行う。
    from pyrir._measurement_session import _INDEX_LIMIT

    if not path:
        raise ValueError("一覧を表示する保存先を選んでください。")
    root = Path(os.path.abspath(path))
    rows, notices = [], []
    remaining = _MAX_INPUT_BYTES
    output_size = 0
    with _directory_fd(root) as fd, os.scandir(root if fd is None else fd) as children:
        for folder in _folders(root, children, notices):
            try:
                with _open_member(folder, "session.json") as stream:
                    size = os.fstat(stream.fileno()).st_size
                    if size > _INDEX_LIMIT:
                        row = _unreadable(folder, "session.json が読込上限の16 MiBを超えています。")
                    elif size > remaining:
                        notices.append("索引の合計が読込上限を超えたため、一部だけを調べました。")
                        break
                    else:
                        remaining -= size
                        row = _index_entry(folder, stream.read(size))
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                row = _unreadable(
                    folder, "session.json を読み取れません。場所とアクセス権を確認してください。"
                )
            # 読込不可の行も上限に含める。workerと同じASCIIエスケープで、
            # パスが長い場合の送信量も数える。
            if len(rows) >= _MAX_ROWS:
                notices.append(f"履歴が{_MAX_ROWS:,}件を超えたため、一部だけを表示しています。")
                break
            output_size += len(json.dumps(row, allow_nan=False)) + 2
            if output_size > _MAX_ROWS_BYTES:
                notices.append("一覧の上限に達したため、一部だけを表示しています。")
                break
            rows.append(row)

    # 保存時刻はUTC。小数部のない秒を同じ秒の小数付き時刻より新しくしない。
    rows.sort(key=lambda row: row["path"])
    rows.sort(key=lambda row: row["created_at"].removesuffix("Z"), reverse=True)
    return {"path": str(root), "entries": rows, "notice": " ".join(notices)}


def browse_history(path) -> dict:
    """1測定のフォルダを指定した場合は、同じ場所の他の測定も並べる。"""
    report = read_history(path)
    root = Path(report["path"])
    if any(row["path"] == str(root) and not row["issue"] for row in report["entries"]):
        report["focus_path"] = str(root)
        try:
            parent = read_history(root.parent)
        except (ValueError, OSError):
            # 共有先などで親の一覧を読めない場合も、直接指定した測定は閲覧できる。
            return report
        if any(row["path"] == str(root) for row in parent["entries"]):
            parent["focus_path"] = str(root)
            return parent
    return report
