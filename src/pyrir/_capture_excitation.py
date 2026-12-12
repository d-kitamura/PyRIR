"""CLI・GUIの録再前に同じ実励振と保存来歴を準備する。"""

from copy import deepcopy
from dataclasses import asdict
from datetime import UTC, datetime

from pyrir import excitation as ess
from pyrir._storage_models import StoredExcitation
from pyrir.config import MeasurementConfig


def saved_excitation(bundle_path, record_id: str):
    """利用者が指定したrecordを復元する。最新・先頭の波形を自動選択しない。"""
    # 新しく作る信号だけを鳴らす場合、保存物の読込み・解析に伴う初期化を省く。
    from pyrir.storage import load_bundle

    bundle = load_bundle(bundle_path)
    excitation = bundle.records.get(record_id)
    if not isinstance(excitation, StoredExcitation):
        raise ValueError("excitation-record must identify a stored excitation")
    record = next(r for r in bundle.manifest["records"] if r["id"] == record_id)
    provenance = deepcopy(record["provenance"])
    provenance.update(source_bundle_id=bundle.bundle_id, source_record_id=record_id)
    return excitation, provenance, [asdict(warning) for warning in bundle.warnings]


def generated_excitation(
    config: MeasurementConfig, *, max_callback_records: int, memory_budget_bytes: int
):
    # 取得層と同じ16N+4096Cの見積りを、巨大な励振を生成する前にも確認する。
    # 配列を作ってから予算超過を知ることを避ける。取得層でも再検査する。
    required_bytes = 16 * config.sample_counts().total_samples + 4096 * max_callback_records
    if required_bytes > memory_budget_bytes:
        raise MemoryError(
            f"planned acquisition requires an estimated {required_bytes} managed bytes; "
            f"budget is {memory_budget_bytes}"
        )
    excitation = StoredExcitation(ess.generate_excitation(config), config)
    provenance = {
        "origin": "computed",
        "processed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "software": None,
        "source_bundle_id": None,
        "source_record_id": None,
    }
    return excitation, provenance, []
