"""閲覧用の遅延をRIRごとに保持する。測定画面の次回用の選択とは独立。"""

from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from ._delay_reference import DelayReference, load_delay_reference


def _identity(report):
    # A/B の記号は選択順で入れ替わる。同名で別の測定に置き換わった場合にも引き継がない。
    return Path(report["path"]), report["document"].get("session_id")


class _Delivery(QObject):
    ready = Signal(object, object, str)


class _ReadDelay(QRunnable):
    def __init__(self, delivery, target, path, block_id):
        super().__init__()
        self.delivery = delivery
        self.target = target
        self.path = path
        self.block_id = block_id

    def run(self):
        # 参照先セッションの配列まで検査するので、GUIスレッドで読まない。
        try:
            reference = load_delay_reference(self.path, self.block_id)
        except ValueError as error:
            self.delivery.ready.emit(self, None, str(error))
        except Exception:
            self.delivery.ready.emit(self, None, "I/O遅延測定の結果を読み込めませんでした。")
        else:
            self.delivery.ready.emit(self, reference, "")


class PhaseDelays(QObject):
    """参照値は終了まで、派生した位相配列は表示中のFFTに限って保持する。"""

    changed = Signal()
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self._delivery = _Delivery()
        self._delivery.ready.connect(self._accept)
        self.pending = None
        self._choices: dict[tuple, DelayReference] = {}
        self._cache = {}

    def reference(self, report):
        return self._choices.get(_identity(report)) if report else None

    def select(self, reports):
        active = {id(report) for report in reports}
        self._cache = {key: value for key, value in self._cache.items() if key in active}
        if self.pending and id(self.pending.target) not in active:
            self.pending = None

    def choose(self, report, path, block_id):
        if path is None:
            self.pending = None
            self._choices.pop(_identity(report), None)
            self._cache.pop(id(report), None)
            self.changed.emit()
            return
        task = self.pending = _ReadDelay(self._delivery, report, path, block_id)
        QThreadPool.globalInstance().start(task)

    @Slot(object, object, str)
    def _accept(self, task, reference, error):
        if task is not self.pending:
            return
        self.pending = None
        if error:
            self.failed.emit(error)
            return
        self._choices[_identity(task.target)] = reference
        self._cache.pop(id(task.target), None)
        self.changed.emit()

    def spectrum(self, report, spectrum):
        """元の測定・切り出し範囲が同じ間だけ同じ補正を再利用する。"""
        reference = self.reference(report)
        if reference is None or spectrum is None or "phase" not in spectrum["plots"]:
            self._cache.pop(id(report), None)
            return spectrum
        cached = self._cache.get(id(report))
        if cached and cached[0] is spectrum:
            return cached[1]
        from .results_data import with_phase_delay

        try:
            result = with_phase_delay(spectrum, reference.delay_s)
        except (MemoryError, ValueError, OverflowError) as error:
            # 選択した遅延で計算できない場合に、保存時の別の補正を表示しない。
            issue = (
                "位相の補正に必要なメモリが足りません。"
                if isinstance(error, MemoryError)
                else "この範囲では位相を補正できません。"
            )
            plots = {k: v for k, v in spectrum["plots"].items() if k != "phase_corrected"}
            result = {**spectrum, "plots": plots, "phase_issue": issue}
        self._cache[id(report)] = spectrum, result
        return result
