"""同じ励振を連続再生したときの同期加算平均と原録音の照合。"""

import json

import numpy as np

from pyrir._acquisition_models import REPETITIONS_FLAG
from pyrir.loopback import _capture_fingerprint
from pyrir.storage import Recording, StorageError


def synchronous_average(raw: Recording, repetitions: int) -> Recording:
    """全周期の同じ標本位置を平均し、1周期分の解析用録音を返す。

    1周期は前後の無音を含む実励振の長さ。ピーク位置を探して揃えると
    到来時刻や位相が変わるため、切れ目を録再開始時からの標本数で決める。
    同じ逆フィルタの線形畳み込みは加算平均と交換できるので、推定は1回で済む。
    """
    if (
        repetitions < 2
        or raw.excitation is None
        or raw.samples is None
        or raw.acquisition["status"] != "valid"
        or raw.acquisition["completion"] != "complete"
        or raw.acquisition["flags"].get(REPETITIONS_FLAG) != str(repetitions)
        or raw.samples.size != repetitions * raw.excitation.samples.size
        or not np.isfinite(raw.samples).all()
    ):
        raise ValueError("synchronous averaging requires all complete, valid, finite periods")
    period_samples = raw.excitation.samples.size
    # 原録音のfloat32列をビューで区切る。全周期をfloat64へ複製せず、
    # float64で先頭周期から順に加え、最後に一度だけ割る。
    mean = np.zeros(period_samples, dtype=np.float64)
    for period in raw.samples.reshape(repetitions, period_samples):
        mean += period
    mean /= repetitions
    provenance = {
        "method": "synchronous_sample_mean_float64",
        "repetitions": repetitions,
        "period_samples": period_samples,
        "source_sha256": _capture_fingerprint(raw),
    }
    # 平均波形は機器が直接返した標本列ではない。実際の録音と全callbackは
    # 原録音側に残し、ここには取得条件と原録音への参照を保存する。
    acquisition = dict(
        raw.acquisition,
        expected_samples=period_samples,
        source_dtype=None,
        encoding="float64_fs",
        flags={"pyrir_synchronous_average_v1": json.dumps(provenance, sort_keys=True)},
    )
    return Recording(
        mean,
        raw.sample_rate_hz,
        excitation=raw.excitation,
        acquisition=acquisition,
        quality=raw.quality,
    )


def check_average_binding(expected: Recording, stored: Recording) -> None:
    """通常IR・校正解析とも、同じ原録音から再計算した平均値に結び付ける。"""
    if (
        stored.acquired_samples is not None
        or stored.samples is None
        or stored.samples.dtype != expected.samples.dtype
        or stored.samples.tobytes() != expected.samples.tobytes()
        or stored.acquisition != expected.acquisition
        or stored.quality != expected.quality
        or stored.sample_rate_hz != expected.sample_rate_hz
        or stored.excitation is None
        or stored.excitation.samples.dtype != expected.excitation.samples.dtype
        or stored.excitation.samples.tobytes() != expected.excitation.samples.tobytes()
    ):
        raise StorageError("IR recording differs from the synchronous average of the raw recording")
