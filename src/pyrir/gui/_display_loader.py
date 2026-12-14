"""履歴で選択した測定だけを読み、同じ検査済みの波形から表示用の周波数応答を作る。"""

from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot


class _Delivery(QObject):
    ready = Signal(object, object, str)


class _ReadDisplay(QRunnable):
    """GUIに触れず1件を完結させる。大きな配列はJSONに変換せず参照を引き渡す。"""

    def __init__(self, ticket, row, delivery):
        super().__init__()
        self.ticket = ticket
        self.row = row
        self.delivery = delivery

    def run(self):
        try:
            from .results_data import read_display

            report = read_display(self.row["path"])
            doc = report["document"]
            identity = doc["block_id"] if report["kind"] == "calibrate" else doc["session_id"]
            if self.row["session_id"] != identity or self.row["kind"] != report["kind"]:
                raise ValueError("一覧の作成後に測定が変わりました。一覧を更新してください。")
        except Exception as error:
            # 別の測定の読込みを妨げないよう、失敗も1件の完了として必ず画面に返す。
            self.delivery.ready.emit(self.ticket, None, f"{type(error).__name__}: {error}")
        else:
            self.delivery.ready.emit(self.ticket, report, "")


class DisplayLoader(QObject):
    """選択中だけ保持する。連打時も実行中の1件以外は最新の選択から決め直す。"""

    changed = Signal()
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._delivery = _Delivery()
        self._delivery.ready.connect(self._accept)
        self._active = None
        self._wanted = {}
        self._comparison = set()
        self._reports = {}
        self._failures = {}
        self._current = None
        self._generation = 0

    @staticmethod
    def _key(row):
        return (Path(row["path"]), row["session_id"], row["kind"])

    def clear(self):
        # 同じ名前・同じIDでも更新前の読込結果を更新後のリストに戻さない。
        self._generation += 1
        self._wanted.clear()
        self._comparison.clear()
        self._failures.clear()
        self._reports.clear()
        self._current = None

    def keep_comparison(self, enabled: bool):
        """一時的に外れる系列の検査結果を保持し、戻るたびの再読込とFFTを避ける。"""
        self._comparison = set(self._wanted) if enabled and len(self._wanted) > 1 else set()

    def select(self, rows, current):
        self._wanted = {self._key(row): row for row in rows}
        self._current = self._key(current) if current else None
        retained = self._wanted.keys() | self._comparison
        if self._active and self._active[1] not in retained:
            # 解除後すぐ同じ行を選び直しても、解除前の古い読込を採用しない。
            self._generation += 1
        for cache in self._reports, self._failures:
            for key in cache.keys() - retained:
                del cache[key]
        self._advance()

    def seed(self, report):
        """I/O遅延測定など波形のない結果は、直前に検査した内容だけで詳細を表示できる。"""
        from .history_data import history_entry

        key = self._key(history_entry(report["path"], report["document"]))
        if not report["plots"]:
            self._reports[key] = report

    @Slot(object, object, str)
    def _accept(self, ticket, report, error):
        self._active = None
        generation, key = ticket
        if generation == self._generation and (key in self._wanted or key in self._comparison):
            if error:
                self._failures[key] = error
            else:
                self._reports[key] = report
        if self._wanted:
            self._advance()

    def _advance(self):
        if self._active is None:
            # 複数の大きなFFT用配列を同時確保しない。主対象を優先して1件ずつ読む。
            for key in (self._current, *self._wanted):
                if key in self._wanted and key not in self._reports and key not in self._failures:
                    self._active = (self._generation, key)
                    QThreadPool.globalInstance().start(
                        _ReadDisplay(self._active, self._wanted[key], self._delivery)
                    )
                    break
        self.changed.emit()
        if not self.pending:
            self.finished.emit()

    @property
    def pending(self):
        return len(self._wanted.keys() - self._reports.keys() - self._failures.keys())

    @property
    def errors(self):
        return [(str(key[0]), self._failures[key]) for key in self._wanted if key in self._failures]

    @property
    def current(self):
        return self._reports.get(self._current)

    @property
    def selected(self):
        # 到着順に関係なく、左の一覧で割り当てた記号と色を固定する。
        return [
            (i, self._reports[key]) for i, key in enumerate(self._wanted) if key in self._reports
        ]
