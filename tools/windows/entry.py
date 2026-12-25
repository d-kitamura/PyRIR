"""GUIと録再用子プロセスは同じライブラリを読み込み、入口と標準入出力を分ける。"""

import sys
import traceback
from pathlib import Path


def main() -> int:
    if Path(sys.executable).name.casefold() == "pyrir-worker.exe":
        from pyrir.gui.worker import main as worker_main

        return worker_main()

    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        report = Path(sys.argv[2])
        if report.exists():
            return 2
        try:
            from smoke import run

            run(report)
        except Exception:
            report.write_text(traceback.format_exc(), encoding="utf-8")
            return 1
        return 0

    from pyrir.gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())
