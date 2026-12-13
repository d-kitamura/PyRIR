"""結果画面の残響解析。測定の読込世代ごとに、検査済みの全長IRだけを参照する。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

if TYPE_CHECKING:
    from pyrir._decay_models import ReverberationResult


def analyze_report(report: dict) -> ReverberationResult:
    """計算の根拠は保存済みの条件。現在の録音設定やFFTの切り出し位置は使わない。"""
    from pyrir.reverberation import analyze_reverberation

    doc = report["document"]
    source = report.get("_fft_source")
    samples = report.get("_zoom", {}).get("ir")
    if (
        report["kind"] != "measure"
        or doc.get("status") != "completed"
        or doc.get("acquisition_status") != "valid"
        or not doc.get("result_verified")
        or source is None
        or samples is None
    ):
        raise ValueError(
            "残響時間を調べるには、録音が有効で、インパルス応答が検査済みの本測定を選んでください。"
        )

    estimate = (doc.get("delay_analysis") or {}).get("estimate") or {}
    result = analyze_reverberation(
        samples,
        report["offset_samples"],
        source.measurement,
        peak_lag_samples=estimate.get("lag_samples"),
        search=doc["settings"].get("delay"),
        memory_budget_bytes=source.budget,
    )
    quality = doc.get("quality_diagnostics") or {}
    clipping = quality.get("clipping", {})
    notes = []
    if clipping.get("state") != "available":
        notes.append("録音の音量が上限に達したかどうかを確認できません。")
    elif clipping["count"]:
        notes.append(
            f"録音にクリップ候補が{clipping['count']:,}標本あります。音割れの可能性があります。"
        )
    if (quality.get("tail") or {}).get("elevated"):
        notes.append(
            "録音の最後に大きな音があります。物音が入ったか、響きが残った可能性があります。"
        )
    if doc.get("delay_analysis") and not estimate:
        notes.append(
            "主ピークの時刻を決められず、探した範囲で最も振幅の大きい位置を目印にしました。"
        )
    return replace(result, warnings=(*notes, *result.warnings))


@dataclass(eq=False)
class _Entry:
    report: dict
    result: ReverberationResult | None = None
    error: str = ""

    @property
    def pending(self) -> bool:
        return self.result is None and not self.error


class _Delivery(QObject):
    ready = Signal(object, object, str)


class _Task(QRunnable):
    def __init__(self, entry: _Entry, delivery: _Delivery):
        super().__init__()
        self.entry = entry
        self.delivery = delivery

    def run(self):
        try:
            result = analyze_report(self.entry.report)
        except MemoryError:
            self.delivery.ready.emit(self.entry, None, "残響時間の計算に必要なメモリが足りません。")
        except Exception as error:
            self.delivery.ready.emit(self.entry, None, str(error) or "残響時間を計算できません。")
        else:
            self.delivery.ready.emit(self.entry, result, "")


class DecayAnalysis(QObject):
    """1件ずつ計算し、外れた測定の結果や同じフォルダを開き直す前の値を破棄する。"""

    updated = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.entries: dict[int, _Entry] = {}
        self._delivery = _Delivery()
        self._delivery.ready.connect(self._accept)
        self._active = False
        self._enabled = False

    def select(self, selected: list[tuple[int, dict]], enabled: bool):
        # 同じreportの間はIRと測定条件が不変で、解析法も固定。表示記号の変更は許す。
        retained = {id(entry.report): entry for entry in self.entries.values()}
        self.entries = {
            index: retained.get(id(report)) or _Entry(report) for index, report in selected
        }
        self._enabled = enabled
        self._advance()

    def _advance(self):
        if self._enabled and not self._active:
            for entry in self.entries.values():
                if entry.pending:
                    self._active = True
                    QThreadPool.globalInstance().start(_Task(entry, self._delivery))
                    break

    @Slot(object, object, str)
    def _accept(self, entry, result, error):
        self._active = False
        # 同じパス・同じセッションIDでも、再読込後には別の検査結果として扱う。
        current = entry in self.entries.values()
        if current:
            entry.result = result
            entry.error = error
        self._advance()
        if current and self._enabled:
            self.updated.emit()
