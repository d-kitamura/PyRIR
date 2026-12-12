"""GUIに渡す検査済みの結果。Qt・音声機器を使わず、保存物を変更しない。"""

import json
import math
from pathlib import Path
from weakref import WeakValueDictionary

import numpy as np

from pyrir._measurement_session import _INDEX_LIMIT, FORMAT, _inspect_measurement_session
from pyrir._storage_io import _open_member
from pyrir.analysis import frequency_response
from pyrir.correction import CorrectionError, correct_frequency_response
from pyrir.loopback import load_loopback_session
from pyrir.storage import StorageError
from pyrir.windowing import prepare_impulse_response

# 描画用の点だけを間引く。FFTには常に元の全長IRを渡す。
# 細いピークを見落とさずに拡大できるよう、表示範囲ごとに極値を選び直す。
_DISPLAY_BINS = 1024
_WAV_LABELS = {
    "excitation": "測定信号",
    "recording": "録音信号",
    "full_ir": "インパルス応答（全長）",
    "ir_from_lag_zero": "インパルス応答（0秒から）",
    "ir_from_loopback_zero": "インパルス応答（I/O遅延の補正後の0秒から）",
    "ir_view": "インパルス応答（解析範囲）",
    "coordinate_corrected_ir": "インパルス応答（時間軸を補正）",
}

# 同じ設定で繰り返した測定は周波数格子も同一。最後の表示側が参照を
# 解放した時点で、他の比較に使われていない格子は残さない。
_FREQUENCIES: WeakValueDictionary[tuple, np.ndarray] = WeakValueDictionary()


def _shared_grid(frequency, response, fft_length):
    key = (response.sample_rate_hz, fft_length, float(frequency[0]), frequency.size)
    frequency.setflags(write=False)
    candidate = _FREQUENCIES.setdefault(key, frequency)
    return (
        candidate if candidate is frequency or np.array_equal(candidate, frequency) else frequency
    )


def _extrema_indices(values, edges):
    """各区間の最小・最大を実際の位置で示す。非有限標本のある区間も識別する。"""
    if len(values) <= 2 * _DISPLAY_BINS:
        return np.arange(len(values))
    indices = {0, len(values) - 1}
    # NaN は min / max にも伝わる。通常の有限な列では、ズームのたびに区間ごとに
    # マスクを作らずに済み、長い列の全標本分の作業配列も必要ない。
    all_finite = math.isfinite(values.min()) and math.isfinite(values.max())
    for start, stop in zip(edges[:-1], edges[1:], strict=True):
        chunk = values[start:stop]
        if all_finite or (finite := np.isfinite(chunk)).all():
            indices.add(start + chunk.argmin())
            indices.add(start + chunk.argmax())
            continue
        indices.add(start + int(np.argmax(~finite)))
        positions = np.flatnonzero(finite)
        if positions.size:
            valid = chunk[positions]
            indices.add(start + positions[valid.argmin()])
            indices.add(start + positions[valid.argmax()])
    return np.array(sorted(indices))


def _series(x, y, count):
    return {
        "x": x.tolist(),
        # 波形の非有限値、振幅の厳密な零（−∞ dB）、位相の未定義点は、
        # 図の種類とともにnullを渡し、線形振幅0と取り違えない。
        "y": [float(v) if math.isfinite(v) else None for v in y],
        "count": count,
    }


def _waveform(samples, sample_rate_hz, offset_samples=0, *, first=0, stop=None):
    if samples is None or samples.size == 0:
        return None
    window = samples[first:stop]
    edges = np.unique(np.linspace(0, window.size, _DISPLAY_BINS + 1, dtype=np.intp))
    idx = _extrema_indices(window, edges) + first
    return _series((idx - offset_samples) / sample_rate_hz, samples[idx], int(samples.size))


def _file_rows(manifests, doc):
    """録音信号と応答のNPYの場所、portable WAVの書出し・検査結果を示す。"""
    rows = []
    repetitions = doc.get("repetitions", 1)
    for folder, manifest in manifests.items():
        paths = {a["id"]: a["path"] for a in manifest["arrays"]}
        # 反復時は全周期の原本と、表示中のIRの計算に使った平均波形を区別する。
        references = {
            record["recording_id"]
            for record in manifest["records"]
            if repetitions > 1
            and record["kind"] == "impulse_response"
            and record["id"] in manifest["roots"]
        }
        recordings = {}
        for record in manifest["records"]:
            if record["id"] in references:
                label = f"録音信号（{repetitions}回の平均）"
            elif record["id"] not in manifest["roots"]:
                continue
            elif record["kind"] == "impulse_response":
                label = "インパルス応答"
            elif record["kind"] == "recording":
                label = "録音信号（平均前）" if repetitions > 1 else "録音信号"
            else:
                continue
            if record["kind"] == "recording":
                recordings[record["id"]] = label
            array = record["samples_array_id"]
            if array is not None:
                rows.append(
                    {
                        "kind": label,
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
            quantity = artifact["quantity"]
            rows.append(
                {
                    "kind": recordings.get(
                        artifact["source_id"], _WAV_LABELS.get(quantity, quantity)
                    ),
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
    return _read_result(path, display=False)


def read_display(path) -> dict:
    """結果画面用。正本を一度だけ検査して、ズーム用の配列と周波数応答も返す。

    配列は読込スレッドから表示側へ参照で渡す。全標本のJSON化やウィンドウごとの
    ファイル再読込は行わない。周波数解析だけが失敗した場合も検査済みの波形を返す。
    """
    return _read_result(path, display=True)


def _read_result(path, *, display: bool):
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
    report = {
        "kind": document["mode"],
        "path": str(path),
        "document": document,
        "plots": plots,
        "offset_samples": None if response is None else response.offset_samples,
        "files": _file_rows(inspected.manifests, document),
    }
    if display and plots:
        # 解析オブジェクトごと残すと、逆フィルタや校正の親配列まで保持してしまう。
        detail = report["_zoom"] = {}
        if "raw" in plots:
            detail["raw"] = raw.samples
        if response is not None:
            detail["ir"] = response.samples
            correction = inspected.correction
            del inspected, raw
            try:
                spectrum = _spectrum(response, correction, detail)
            except MemoryError:
                report["spectrum_error"] = "振幅と位相の計算に必要なメモリが足りません。"
            except ValueError as error:
                report["spectrum_error"] = f"振幅と位相を計算できません。{error}"
            else:
                plots.update(spectrum.pop("plots"))
                report.update(spectrum)
        for array in detail.values():
            array.setflags(write=False)
    return report


def read_spectrum(path) -> dict:
    """明示要求時のみ、保存済み全長IRの原点・尺度を保持した一側FFTを計算する。"""
    path = Path(path).absolute()
    inspected = _inspect_measurement_session(path)
    if inspected.response is None:
        raise ValueError("このセッションには周波数応答を表示できる全長IRがありません")
    document, response, correction = inspected.document, inspected.response, inspected.correction
    del inspected
    return {
        "path": str(path),
        "session_id": document["session_id"],
        "result_bundle": document["result_bundle"],
        "delay_analysis": document.get("delay_analysis"),
        **_spectrum(response, correction),
    }


def _frequency_indices(frequency, values, other=None):
    """Hz軸は対数。補正前後で折り返し位置が変わるため両方の極値・未定義点を残す。"""
    boundaries = np.geomspace(frequency[0], frequency[-1], _DISPLAY_BINS + 1)
    edges = np.unique(np.append(np.searchsorted(frequency, boundaries), frequency.size))
    indices = _extrema_indices(values, edges)
    if other is not None:
        indices = np.union1d(indices, _extrema_indices(other, edges))
    return indices


def _spectrum(response, correction, detail=None):
    # 保存した補正のviewは元の全長IRと標本ごとに照合済み。この同じviewのFFTに
    # 一度だけ +2πfτ を加える。ピーク時刻の差や現在の機器設定を補正量に使わない。
    view = correction.view if correction is not None else prepare_impulse_response(response)
    spectrum = frequency_response(view)
    band = spectrum.passband_mask
    frequency = spectrum.frequencies_hz[band]
    if not frequency.size:
        raise ValueError("指定された評価帯域内にFFTの格子点がありません")
    # Hz軸は対数。区間ごとの最小・最大を「元の格子点」のまま表示し、
    # 平滑化や、描画点を使った位相補間は行わない。
    count = int(frequency.size)
    magnitude = spectrum.magnitude_db[band]
    idx = _frequency_indices(frequency, magnitude)
    plots = {"magnitude": _series(frequency[idx], magnitude[idx], count)}

    phase = spectrum.phase_rad[band]
    corrected = None
    issue = None
    if correction is not None:
        if not np.isfinite(phase).any():
            issue = "評価帯域に位相を表示できる点がありません。"
        else:
            try:
                corrected = correct_frequency_response(spectrum, correction).phase_rad[band]
            except MemoryError:
                issue = "位相の補正に必要なメモリが足りません。未補正の位相を表示します。"
            except CorrectionError as error:
                issue = f"位相を補正できませんでした。未補正の位相を表示します。\n{error}"
    idx = _frequency_indices(frequency, phase, corrected)
    plots["phase"] = _series(frequency[idx], np.rad2deg(phase[idx]), count)
    if corrected is not None:
        plots["phase_corrected"] = _series(frequency[idx], np.rad2deg(corrected[idx]), count)
    if detail is not None:
        detail.update(
            frequency=_shared_grid(frequency, response, spectrum.fft_length),
            magnitude=magnitude,
            phase=phase,
        )
        if corrected is not None:
            detail["phase_corrected"] = corrected
    return {
        "phase_issue": issue,
        "plots": plots,
        "fft_length": spectrum.fft_length,
        "spacing_hz": spectrum.frequency_spacing_hz,
    }


def visible_series(report: dict, kind: str, limits: tuple[float, float]) -> dict:
    """元の時刻・周波数格子で表示範囲の極値を再選択する。再解析・補間は行わない。"""
    overview = report["plots"][kind]
    left, right = limits
    detail = report.get("_zoom", {})
    if kind not in detail or (left <= overview["x"][0] and right >= overview["x"][-1]):
        return overview
    if right < overview["x"][0] or left > overview["x"][-1]:
        return {"x": [], "y": [], "count": overview["count"]}
    # 線が左右の端で途切れないよう、表示区間のすぐ外の標本も1点ずつ含める。
    values = detail[kind]
    if kind in ("raw", "ir"):
        rate = report["document"]["settings"]["measurement"]["sample_rate_hz"]
        offset = report["offset_samples"] if kind == "ir" else 0
        first = max(0, math.floor(left * rate) + offset)
        stop = math.ceil(right * rate) + offset + 1
        return _waveform(values, rate, offset, first=first, stop=stop)

    frequency = detail["frequency"]
    first = int(np.searchsorted(frequency, left))
    stop = int(np.searchsorted(frequency, right, side="right"))
    if kind == "magnitude":
        first, stop = max(0, first - 1), stop + 1
    elif first == stop:
        # 位相は線で結ばない。格子点間まで拡大したとき、枠外の点を表に残さない。
        return {"x": [], "y": [], "count": overview["count"]}
    other = None
    if kind != "magnitude" and "phase_corrected" in detail:
        other = detail["phase" if kind == "phase_corrected" else "phase_corrected"][first:stop]
    idx = _frequency_indices(frequency[first:stop], values[first:stop], other) + first
    y = values[idx] if kind == "magnitude" else np.rad2deg(values[idx])
    return _series(frequency[idx], y, int(values.size))
