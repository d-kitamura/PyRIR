"""GUIに渡す検査済みの結果。Qt・音声機器を使わず、保存物を変更しない。"""

import json
import math
from pathlib import Path

import numpy as np

from pyrir._measurement_session import _INDEX_LIMIT, FORMAT, _inspect_measurement_session
from pyrir._storage_io import _open_member
from pyrir.analysis import frequency_response
from pyrir.correction import CorrectionError, correct_frequency_response
from pyrir.loopback import load_loopback_session
from pyrir.storage import StorageError
from pyrir.windowing import prepare_impulse_response

# 長い録音の全点をGUIプロセスへコピーしない。縮約は表示だけに適用し、FFTには
# 常に元の全長IRを渡す。ピークの細い波形を固定間隔の間引きで失わないようにする。
_DISPLAY_BINS = 1024


def _extrema_indices(values, edges):
    """各区間の最小・最大を実際の位置で示す。非有限標本のある区間も識別する。"""
    if len(values) <= 2 * _DISPLAY_BINS:
        return np.arange(len(values))
    indices = {0, len(values) - 1}
    for start, stop in zip(edges[:-1], edges[1:], strict=True):
        chunk = values[start:stop]
        finite = np.isfinite(chunk)
        if not finite.all():
            indices.add(start + int(np.argmax(~finite)))
            positions = np.flatnonzero(finite)
            if positions.size:
                indices.add(start + positions[np.argmin(chunk[positions])])
                indices.add(start + positions[np.argmax(chunk[positions])])
        else:
            indices.add(start + np.argmin(chunk))
            indices.add(start + np.argmax(chunk))
    return np.array(sorted(indices))


def _series(x, y, count):
    return {
        "x": x.tolist(),
        # 波形の非有限値、振幅の厳密な零（−∞ dB）、位相の未定義点は、
        # 図の種類とともにnullを渡し、線形振幅0と取り違えない。
        "y": [float(v) if math.isfinite(v) else None for v in y],
        "count": count,
    }


def _waveform(samples, sample_rate_hz, offset_samples=0):
    if samples is None or samples.size == 0:
        return None
    edges = np.unique(np.linspace(0, samples.size, _DISPLAY_BINS + 1, dtype=np.intp))
    idx = _extrema_indices(samples, edges)
    return _series((idx - offset_samples) / sample_rate_hz, samples[idx], int(samples.size))


def _file_rows(manifests, doc):
    """原録音と応答のNPYの場所、portable WAVの書出し・検査結果を示す。"""
    rows = []
    for folder, manifest in manifests.items():
        paths = {a["id"]: a["path"] for a in manifest["arrays"]}
        for record in manifest["records"]:
            if record["id"] not in manifest["roots"] or record["kind"] not in (
                "recording",
                "impulse_response",
            ):
                continue
            array = record["samples_array_id"]
            if array is not None:
                rows.append(
                    {
                        "kind": "全長IR" if record["kind"] == "impulse_response" else "原録音",
                        "path": folder + "/" + paths[array],
                        "status": "NPY 読込検査済み",
                    }
                )
        damaged = {
            w["artifact_id"]
            for w in doc["bundle_warnings"]
            if w["bundle_id"] == manifest["bundle_id"] and w["code"] == "artifact_integrity"
        }
        for artifact in manifest["artifacts"]:
            rows.append(
                {
                    "kind": artifact["quantity"],
                    "path": folder + "/" + (artifact["path"] or artifact["id"]),
                    "status": (
                        "WAV 読込検査失敗"
                        if artifact["id"] in damaged
                        else "WAV " + artifact["status"]
                    ),
                }
            )
    return rows


def read_result(path) -> dict:
    """session.jsonの種類に応じて正本を検査する。FFT・IR再推定・録再は始めない。"""
    path = Path(path).absolute()
    # ここは形式を選ぶだけ。各readerが改めてindex・必須NPY・参照関係を検査する。
    with _open_member(path, "session.json") as stream:
        payload = stream.read(_INDEX_LIMIT + 1)
    if len(payload) > _INDEX_LIMIT:
        raise StorageError("session.json が読込上限の16 MiBを超えています")
    header = json.loads(payload)
    kind = header.get("format") if isinstance(header, dict) else None
    if kind == "pyrir-loopback-session":
        document = load_loopback_session(path)
        return {"kind": "calibrate", "path": str(path), "document": document, "plots": {}}
    if kind != FORMAT:
        raise StorageError("PyRIRの音響測定・レベル確認・校正セッションを選択してください")

    inspected = _inspect_measurement_session(path)
    document = inspected.document
    raw = inspected.raw
    response = inspected.response
    plots = {}
    if raw is not None:
        recording = _waveform(raw.samples, raw.sample_rate_hz)
        if recording is not None:
            plots["raw"] = recording
    if response is not None:
        plots["ir"] = _waveform(response.samples, response.sample_rate_hz, response.offset_samples)
    return {
        "kind": document["mode"],
        "path": str(path),
        "document": document,
        "plots": plots,
        "offset_samples": None if response is None else response.offset_samples,
        "files": _file_rows(inspected.manifests, document),
    }


def read_spectrum(path) -> dict:
    """明示要求時のみ、保存済み全長IRの原点・尺度を保持した一側FFTを計算する。"""
    path = Path(path).absolute()
    inspected = _inspect_measurement_session(path)
    if inspected.response is None:
        raise ValueError("このセッションには周波数応答を表示できる全長IRがありません")
    document = inspected.document
    correction = inspected.correction
    # 保存した補正のviewは元の全長IRと標本ごとに照合済み。この同じviewのFFTに
    # 一度だけ +2πfτ を加える。ピーク時刻の差や現在の機器設定を補正量に使わない。
    view = (
        correction.view if correction is not None else prepare_impulse_response(inspected.response)
    )
    del inspected  # FFTの作業領域を確保する前に、重複する録音・IRへの参照を手放す。
    spectrum = frequency_response(view)
    band = spectrum.passband_mask
    frequency = spectrum.frequencies_hz[band]
    if not frequency.size:
        raise ValueError("指定された評価帯域内にFFTの格子点がありません")
    # Hz軸は対数。区間ごとの最小・最大を「元の格子点」のまま表示し、
    # 平滑化や、描画点を使った位相補間は行わない。
    boundaries = np.geomspace(frequency[0], frequency[-1], _DISPLAY_BINS + 1)
    edges = np.unique(np.append(np.searchsorted(frequency, boundaries), frequency.size))
    count = int(frequency.size)
    magnitude = spectrum.magnitude_db[band]
    idx = _extrema_indices(magnitude, edges)
    plots = {"magnitude": _series(frequency[idx], magnitude[idx], count)}

    phase = spectrum.phase_rad[band]
    idx = _extrema_indices(phase, edges)
    issue = None
    if correction is not None:
        if not np.isfinite(phase).any():
            issue = "評価帯域に位相を表示できる点がありません。"
        else:
            try:
                # 補正すると位相の折り返し位置も変わる。両方の極値・未定義点を
                # 含む共通の周波数で表示し、切替時にも数値表の同じ行を比較できる。
                corrected = correct_frequency_response(spectrum, correction).phase_rad[band]
                idx = np.union1d(idx, _extrema_indices(corrected, edges))
                plots["phase_corrected"] = _series(
                    frequency[idx], np.rad2deg(corrected[idx]), count
                )
            except MemoryError:
                issue = "位相の補正に必要なメモリが足りません。未補正の位相を表示します。"
            except CorrectionError as error:
                issue = f"位相を補正できませんでした。未補正の位相を表示します。\n{error}"
    plots["phase"] = _series(frequency[idx], np.rad2deg(phase[idx]), count)
    return {
        "path": str(path),
        "session_id": document["session_id"],
        "result_bundle": document["result_bundle"],
        "delay_analysis": document.get("delay_analysis"),
        "phase_issue": issue,
        "plots": plots,
        "fft_length": spectrum.fft_length,
        "spacing_hz": spectrum.frequency_spacing_hz,
    }
