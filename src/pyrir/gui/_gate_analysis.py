"""基本波の切り出しは閲覧中だけの派生解析。読込検査済みの全長IRとFFTは保持する。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

if TYPE_CHECKING:
    from pyrir.fundamental import FundamentalGate


@dataclass(eq=False)
class Gate:
    """時間は丸めを繰り返さないよう、全長IRのラグ原点から数えた整数標本で持つ。"""

    source: dict
    rate: float
    bounds: tuple[int, int]
    automatic: FundamentalGate
    limits: tuple[int, int]
    result: dict | None = None
    error: str = ""

    @classmethod
    def propose(cls, report: dict) -> Gate:
        from pyrir.fundamental import propose_gate

        doc = report["document"]
        settings = doc["settings"]
        estimate = (doc.get("delay_analysis") or {}).get("estimate") or {}
        samples = report["_zoom"]["ir"]
        offset = report["offset_samples"]
        proposal = propose_gate(
            samples,
            offset,
            report["_fft_source"].measurement,
            peak_lag_samples=estimate.get("lag_samples"),
            search=settings.get("delay"),
        )
        return cls(
            report,
            report["_fft_source"].measurement.sample_rate_hz,
            (-offset, len(samples) - offset),
            proposal,
            (proposal.start_lag_samples, proposal.stop_lag_samples),
        )

    @property
    def suggested(self):
        return self.automatic.start_lag_samples, self.automatic.stop_lag_samples

    @property
    def warning(self):
        start, stop = self.limits
        if not start <= self.automatic.peak_lag_samples < stop:
            return "主ピークが範囲外です。「時間波形」で主ピークの前後まで範囲を広げてください。"
        if start <= self.automatic.second_harmonic_lag_samples < stop:
            return "第2高調波の予測位置を含みます。「時間波形」で開始位置を確認してください。"
        return self.automatic.warning

    @property
    def pending(self):
        return self.result is None and not self.error


class _Delivery(QObject):
    ready = Signal(object, object, str)


class _Transform(QRunnable):
    def __init__(self, gate, delivery):
        super().__init__()
        self.gate = gate
        self.limits = gate.limits
        self.delivery = delivery

    def run(self):
        from .results_data import cropped_spectrum

        # 操作中に変わり得る範囲は、依頼時に控えた値を使う。
        try:
            result = cropped_spectrum(
                self.gate.source, *self.limits, self.gate.automatic.peak_lag_samples
            )
        except MemoryError:
            self.delivery.ready.emit(self, None, "FFTに必要なメモリが足りません。")
        except Exception as error:
            self.delivery.ready.emit(
                self, None, str(error) or "切り出した範囲で振幅と位相を計算できません。"
            )
        else:
            self.delivery.ready.emit(self, result, "")


class GateAnalysis(QObject):
    """比較する測定ごとに1組の時間範囲と、その範囲で求めた振幅・位相を対応させる。"""

    updated = Signal()

    def __init__(self):
        super().__init__()
        self._delivery = _Delivery()
        self._delivery.ready.connect(self._accept)
        self._busy = False
        self.enabled = False
        self.entries: dict[int, Gate] = {}
        self.failures: dict[int, str] = {}
        self._saved: dict[int, Gate] = {}

    def keep_comparison(self, enabled: bool):
        # 一覧で一時的にAだけを選ぶ間も、元の各測定の手動範囲と計算結果を保つ。
        self._saved = self.entries.copy() if enabled else {}

    def select(self, reports, enabled):
        # 同じフォルダを開き直したときも、再検査前の値を使い回さない。
        self.enabled = enabled
        entries = {}
        self.failures.clear()
        for report in reports:
            key = id(report)
            if key in self.entries:
                entries[key] = self.entries[key]
            elif key in self._saved:
                entries[key] = self._saved[key]
            elif enabled:
                try:
                    entries[key] = Gate.propose(report)
                except MemoryError:
                    self.failures[key] = "切り出し範囲を決めるためのメモリが足りません。"
                except (TypeError, ValueError, OverflowError) as error:
                    self.failures[key] = f"範囲を自動で決められません。{error}"
        self.entries = entries
        self._advance()

    def change(self, gate: Gate, limits: tuple[int, int]):
        if gate.limits != limits:
            gate.limits = limits
            gate.result = None
            gate.error = ""
            self._advance()
            self.updated.emit()

    def _advance(self):
        # 長いIRを同時に何件も変換しない。待機中の範囲変更は常に最新の1件にまとめる。
        if self._busy or not self.enabled:
            return
        for gate in self.entries.values():
            if gate.pending:
                self._busy = True
                QThreadPool.globalInstance().start(_Transform(gate, self._delivery))
                break

    @Slot(object, object, str)
    def _accept(self, task, result, error):
        self._busy = False
        gate = task.gate
        current = self.entries.get(id(gate.source)) is gate and gate.limits == task.limits
        if current:
            gate.result = result
            gate.error = error
        self._advance()
        if current and self.enabled:
            self.updated.emit()
