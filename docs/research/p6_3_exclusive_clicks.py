"""P6.3の排他・共有モードのマイク録音で、短い広帯域成分を比較する。"""

import argparse
import json
from pathlib import Path

import numpy as np
from p6_3_exclusive_raw import load_capture
from scipy.ndimage import median_filter
from scipy.signal import correlate, stft

HERE = Path(__file__).parent
EXCLUSIVE_SESSIONS = {
    "01": HERE / "school-p63-exclusive-level-01-session.json",
    "02": HERE / "school-p63-exclusive-level-02-session.json",
    "b960-01": HERE / "school-p63-exclusive-b960-01-session.json",
    "b960-02": HERE / "school-p63-exclusive-b960-02-session.json",
}
SHARED_RESTART_SESSION = HERE / "school-p63-shared-after-restart-01-session.json"
FRAME = 256
HOP = 64
BACKGROUND_FRAMES = 151
BAND_HZ = (3000, 15000)
THRESHOLD_DB = 12.0
GROUP_GAP_S = 0.05


def transient_score(recording, rate=48_000):
    """各時刻の広帯域上昇量。単位は周辺の同じ周波数に対するdBで、音圧ではない。"""
    frequencies, times, spectrum = stft(
        recording.astype(np.float64),
        rate,
        window="hann",
        nperseg=FRAME,
        noverlap=FRAME - HOP,
        boundary=None,
        padded=False,
    )
    band = (frequencies >= BAND_HZ[0]) & (frequencies <= BAND_HZ[1])
    db = 20 * np.log10(np.maximum(np.abs(spectrum[band]), 1e-12))
    # 持続する雑音や緩やかなレベルの変化は周波数ビンごとに局所中央値で差し引く。
    # 通過中のスイープやその高調波が数ビンを占めても、それだけで高得点になりにくい。
    background = median_filter(db, size=(1, BACKGROUND_FRAMES), mode="nearest")
    return times, np.median(db - background, axis=0)


def event_groups(times_s, scores_db, threshold_db=THRESHOLD_DB):
    """近接するしきい値超過を束ねる。時刻は録音先頭基準の窓中心。"""
    selected = np.flatnonzero(scores_db >= threshold_db)
    if selected.size == 0:
        return []
    groups = np.split(selected, np.flatnonzero(np.diff(times_s[selected]) > GROUP_GAP_S) + 1)
    events = []
    for group in groups:
        peak = group[np.argmax(scores_db[group])]
        events.append(
            {
                "time_s": float(times_s[peak]),
                "score_db": float(scores_db[peak]),
                "first_crossing_window_center_s": float(times_s[group[0]]),
                "last_crossing_window_center_s": float(times_s[group[-1]]),
            }
        )
    return events


def summarize(y, meta):
    rate = meta["sample_rate_hz"]
    times, scores = transient_score(y, rate)
    events = event_groups(times, scores)
    return {
        "capture": meta,
        "peak_score_db": float(scores.max()),
        "events": events,
        "event_counts_by_threshold_db": {
            str(th): len(event_groups(times, scores, th)) for th in (9, 12, 15, 18)
        },
    }


def relative_lags(exclusive, shared, rate):
    """排他01で選んだ固定窓を使用する。他の試行では窓内の突発音にも影響される。"""
    # マイク録音は固定ゲインのまま比較する。正規化は相互相関の評価量のみに使う。
    # 探索は±100 ms。正のラグは、共有の同じ形の波形が後に現れることを表す。
    span = round(0.1 * rate)
    rows = []
    for center_s in (5.60, 6.93, 8.45, 9.15, 9.95):
        center = round(center_s * rate)
        for duration_ms in (180, 250, 400):
            half = round(rate * duration_ms / 2000)
            a = exclusive[center - half : center + half].astype(np.float64)
            b = shared[center - half - span : center + half + span].astype(np.float64)
            weight = np.hanning(a.size)
            numerator = correlate(b, a * weight, "valid", method="fft")
            energy = correlate(b**2, weight, "valid", method="fft") * np.sum(a**2 * weight)
            if np.any(energy <= 0):
                raise ValueError("比較窓に相互相関を評価できない無音区間があります")
            coefficient = numerator / np.sqrt(energy)
            best = int(np.argmax(coefficient))
            rows.append(
                {
                    "center_s": center_s,
                    "duration_ms": duration_ms,
                    "shared_minus_exclusive_lag_samples": best - span,
                    "correlation": float(coefficient[best]),
                }
            )
    return rows


def analyze(exclusive_raw, shared_raw, *, shared_after_restart=False, exclusive_run="01"):
    y_ex, x_ex, ex = load_capture(exclusive_raw, EXCLUSIVE_SESSIONS[exclusive_run])
    # 対照となる共有録音を索引で指定し、前日と同日のデータを取り違えないようにする。
    shared_session = (
        SHARED_RESTART_SESSION
        if shared_after_restart
        else HERE / "school-p63-level-03-session.json"
    )
    y_sh, x_sh, sh = load_capture(shared_raw, shared_session)
    if (ex["wasapi_mode"], sh["wasapi_mode"]) != ("exclusive", "shared"):
        raise ValueError("排他と共有の入力順を確認してください")
    if x_ex.tobytes() != x_sh.tobytes() or ex["sample_rate_hz"] != sh["sample_rate_hz"]:
        raise ValueError("2回の励振または標本レートが異なります")
    return {
        "method": {
            "window": "periodic Hann",
            "window_samples": FRAME,
            "hop_samples": HOP,
            "band_hz_inclusive": BAND_HZ,
            "median_background_frames": BACKGROUND_FRAMES,
            "threshold_db": THRESHOLD_DB,
            "group_maximum_gap_s": GROUP_GAP_S,
            "time_origin": "first microphone sample",
        },
        "excitation_arrays_identical": True,
        "exclusive": summarize(y_ex, ex),
        "shared": summarize(y_sh, sh),
        "local_cross_correlation_by_window": relative_lags(y_ex, y_sh, ex["sample_rate_hz"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exclusive_raw", type=Path)
    parser.add_argument("shared_raw", type=Path)
    parser.add_argument(
        "--exclusive-run", choices=tuple(EXCLUSIVE_SESSIONS), default="01", help="照合する排他録音"
    )
    parser.add_argument(
        "--shared-after-restart", action="store_true", help="同日・再起動後の共有01を対照にする"
    )
    args = parser.parse_args()
    report = analyze(
        args.exclusive_raw,
        args.shared_raw,
        shared_after_restart=args.shared_after_restart,
        exclusive_run=args.exclusive_run,
    )
    print(json.dumps(report, indent=2, allow_nan=False))
