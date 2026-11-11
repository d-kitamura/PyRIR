"""録再終了後の正本保存。callbackからは呼び出さない。"""

import os
from collections.abc import Sequence

from pyrir._acquisition_models import AcquisitionResult
from pyrir.storage import RecordMetadata, SaveResult, save_bundle


def save_acquisition(
    destination: str | os.PathLike,
    result: AcquisitionResult,
    *,
    wav: bool = True,
    notes: str | None = None,
    metadata: Sequence[RecordMetadata] = (),
) -> SaveResult:
    """予定励振・生録音・全取得診断を既存JSON＋NPY正本へ保存する。

    中断・欠損も保存でき、保存の成功を取得成功へ変更しない。波形の値・
    時間原点は変更しない。WAVだけの失敗は既存のD029規約で警告とする。
    """
    if type(result) is not AcquisitionResult:
        raise TypeError("result must be an AcquisitionResult")
    return save_bundle(
        destination, (result.to_recording(),), wav=wav, notes=notes, metadata=metadata
    )
