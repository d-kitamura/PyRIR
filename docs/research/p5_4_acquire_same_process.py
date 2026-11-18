"""同じPythonプロセスで既存audio acquireを5回呼ぶ、P5.4専用の診断。

実行すると保存済み励振を5回再生する。取得算法の変更・IR解析・再試行はしない。
出力先を新規群フォルダー配下のtrial-001〜005へ固定し、各回の表示と群記録を残す。
このファイルのimportや--helpでは音声backendを読み込まず、録再を開始しない。

実行形式:
  python p5_4_acquire_same_process.py --output-root NEW_FOLDER -- ACQUIRE_ARGUMENTS
ACQUIRE_ARGUMENTSはaudio acquireの引数。--outputは本スクリプトが指定する。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import sys
import traceback
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

TRIAL_COUNT = 5


def _now() -> str:
    return datetime.now(UTC).isoformat()


class _Tee:
    """通常の画面表示を保ち、同じ文字列をUTF-8ログにも残す。"""

    def __init__(self, console, logfile, capture=None):
        self.streams = (console, logfile) if capture is None else (console, logfile, capture)

    def write(self, text):
        for stream in self.streams:
            stream.write(text)
            stream.flush()
        return len(text)

    def flush(self):
        for stream in self.streams:
            stream.flush()


def _checkpoint(root: Path, document: dict) -> None:
    # 自分が新規作成した群の索引だけを更新し、取得bundleへは触れない。
    temporary = root / "group.json.tmp"
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(root / "group.json")


def _software_identity(cli) -> dict:
    package = Path(cli.__file__).resolve().parent
    filenames = (
        "cli.py",
        "_audio_cli.py",
        "_acquisition_cli.py",
        "acquisition.py",
        "_acquisition_callback.py",
        "_acquisition_models.py",
        "audio_devices.py",
    )
    try:
        version = metadata.version("pyrir")
    except metadata.PackageNotFoundError:
        version = None
    return {
        "python": sys.version,
        "executable": sys.executable,
        "platform": platform.platform(),
        "pyrir_version": version,
        "package_path": str(package),
        "source_sha256": {
            name: hashlib.sha256((package / name).read_bytes()).hexdigest() for name in filenames
        },
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def _report_problem(report: object) -> str | None:
    """終了コード0でも警告はあり得るため、既存CLIのJSONも確認する。"""
    if not isinstance(report, dict):
        return "CLI stdout is not a JSON object"
    if (
        report.get("status") != "valid"
        or report.get("outcome") != "completed"
        or report.get("playback_completed") is not True
    ):
        return "CLI did not report a completed valid acquisition"
    captured = report.get("captured_samples")
    if type(captured) is not int or captured <= 0 or captured != report.get("submitted_samples"):
        return "CLI reported inconsistent sample counts"
    for key in ("quality", "reasons", "warnings", "source_warnings"):
        if report.get(key) != []:
            return f"CLI {key} is nonempty or missing; retain this trial and inspect it"
    return None


def _run_attempt(cli, root: Path, attempt: dict) -> int:
    capture = io.StringIO()
    prefix = attempt["trial"]
    with (
        (root / f"{prefix}.stdout.txt").open("x", encoding="utf-8") as stdout_file,
        (root / f"{prefix}.stderr.txt").open("x", encoding="utf-8") as stderr_file,
        redirect_stdout(_Tee(sys.stdout, stdout_file, capture)),
        redirect_stderr(_Tee(sys.stderr, stderr_file)),
    ):
        try:
            # subprocessは作らず、既存CLI入口へ毎回同じPIDから直接渡す。
            code = cli.main(attempt["argv"])
            attempt["cli_exit_code"] = code
            if type(code) is not int or code != 0:
                attempt["stop_reason"] = f"CLI returned {code!r}"
                return code if type(code) is int and code > 0 else 1
            report = json.loads(capture.getvalue())
            attempt["report"] = report
            problem = _report_problem(report)
            if problem is not None:
                attempt["stop_reason"] = problem
                return 3
            attempt["status"] = "completed"
            return 0
        except KeyboardInterrupt:
            attempt["status"] = "interrupted"
            attempt["stop_reason"] = "KeyboardInterrupt; no retry"
            return 130
        except (Exception, SystemExit) as error:
            attempt["stop_reason"] = f"{type(error).__name__}: {error}"
            traceback.print_exc()
            return 1
        finally:
            attempt["finished_at"] = _now()
            if attempt["status"] == "running":
                attempt["status"] = "stopped"


def run_group(output_root: Path, acquire_arguments: list[str]) -> int:
    """固定5回。警告・失敗・割込みで止め、番号飛ばしや継続再開はしない。"""
    root = output_root.absolute()
    if root.exists() or root.is_symlink():
        raise FileExistsError(f"output root already exists: {root}")
    if any(arg == "--output" or arg.startswith("--output=") for arg in acquire_arguments):
        raise ValueError("--output is managed by this script; use --output-root")
    # parserの確認は音声backendを読み込まない。5回とも音出し前に確認する。
    from pyrir import cli

    commands = []
    for number in range(1, TRIAL_COUNT + 1):
        argv = [
            "audio",
            "acquire",
            *acquire_arguments,
            "--output",
            str(root / f"trial-{number:03d}"),
        ]
        cli._parser().parse_args(argv)
        commands.append(argv)
    document = {
        "format": "pyrir-p54-same-process-diagnostic",
        "schema_version": 1,
        "planned_trials": TRIAL_COUNT,
        "pid": os.getpid(),
        "working_directory": str(Path.cwd()),
        "started_at": _now(),
        "finished_at": None,
        "status": "running",
        "software": _software_identity(cli),
        "acquire_arguments": acquire_arguments,
        "attempts": [],
        "not_run_trials": TRIAL_COUNT,
    }
    root.mkdir()  # 存在確認後の競合も拒否。既存群へ追記しない。
    _checkpoint(root, document)
    code = 1
    try:
        for number, argv in enumerate(commands, start=1):
            print(f"Same-process trial {number}/{TRIAL_COUNT}; PID {os.getpid()}", flush=True)
            attempt = {
                "trial": f"trial-{number:03d}",
                "pid": os.getpid(),
                "argv": argv,
                "started_at": _now(),
                "status": "running",
            }
            document["attempts"].append(attempt)
            document["not_run_trials"] = TRIAL_COUNT - number
            _checkpoint(root, document)
            code = _run_attempt(cli, root, attempt)
            _checkpoint(root, document)
            if code != 0:
                document["status"] = "interrupted" if code == 130 else "stopped"
                break
        else:
            document["status"] = "completed"
    except KeyboardInterrupt:
        document["status"] = "interrupted"
        document["error"] = "KeyboardInterrupt between operations; no retry"
        code = 130
    except Exception as error:
        document["status"] = "stopped"
        document["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        document["finished_at"] = _now()
        # ログopen前の割込み・I/O失敗でも、群だけ停止して試行をrunningに残さない。
        if document["attempts"] and document["attempts"][-1]["status"] == "running":
            unfinished = document["attempts"][-1]
            unfinished["status"] = document["status"]
            unfinished["finished_at"] = document["finished_at"]
            unfinished["stop_reason"] = document.get("error", "group stopped before CLI completion")
        _checkpoint(root, document)
    return code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("acquire_arguments", nargs=argparse.REMAINDER)
    arguments = parser.parse_args(argv)
    forwarded = arguments.acquire_arguments
    if forwarded[:1] == ["--"]:
        forwarded = forwarded[1:]
    try:
        return run_group(arguments.output_root, forwarded)
    except (ValueError, OSError) as error:
        print(f"Diagnostic stopped: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
