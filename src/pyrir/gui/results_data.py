"""GUIに渡す検査済みの結果。Qt・音声機器を使わず、保存物を変更しない。"""

import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from weakref import WeakValueDictionary

import numpy as np

from pyrir._measurement_session import _INDEX_LIMIT, FORMAT, _inspect_measurement_session
from pyrir._storage_io import _open_member
from pyrir.analysis import _frequency_response_arrays, frequency_response
from pyrir.config import MeasurementConfig, SpectrumConfig, _finite_real, _integer
from pyrir.correction import (
    CorrectionError,
    _correct_frequency_arrays,
    _phase_rotation,
    correct_frequency_response,
)
from pyrir.fundamental import taper_alpha
from pyrir.loopback import load_loopback_session
from pyrir.storage import StorageError
from pyrir.windowing import _windowed_samples, prepare_impulse_response

# 描画用の点だけを間引く。FFTは全長でも切り出しでも、元の標本列から計算する。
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


@dataclass(frozen=True, slots=True)
class _FFTSource:
    """検査した測定から、範囲を選び直したときに使う条件と参照値だけを保持する。"""

    measurement: MeasurementConfig
    budget: int
    correction_samples: float | None


def _shared_grid(frequency, sample_rate_hz, fft_length):
    key = (sample_rate_hz, fft_length, float(frequency[0]), frequency.size)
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
                        "status": "NPY 確認済み",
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
                        "WAV ファイルを確認できませんでした"
                        if artifact["id"] in damaged
                        else {
                            "written": "WAV 保存済み",
                            "failed": "WAV 保存失敗",
                            "skipped": "WAV 保存を見送り",
                        }[artifact["status"]]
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
        raise StorageError("PyRIRの音響測定・レベル確認・I/O遅延測定のセッションを選択してください")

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
        # 解析オブジェクトごと残すと、逆フィルタやI/O遅延測定の親配列まで保持してしまう。
        detail = report["_zoom"] = {}
        if "raw" in plots:
            detail["raw"] = raw.samples
        if response is not None:
            detail["ir"] = response.samples
            correction = inspected.correction
            report["_fft_source"] = _FFTSource(
                response.design.measurement_config,
                response.design.inverse_config.memory_budget_bytes,
                correction.correction_samples if correction is not None else None,
            )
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


def _frequency_indices(frequency, values, other=None, *, logarithmic=True):
    """横軸を画面上で等幅に分け、補正前後の極値・未定義点を同じ周波数で残す。"""
    # 対数では周波数の比、線形では差を一定にする。境界値への補間はしない。
    space = np.geomspace if logarithmic else np.linspace
    boundaries = space(frequency[0], frequency[-1], _DISPLAY_BINS + 1)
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

    def corrected_phase():
        return correct_frequency_response(spectrum, correction).phase_rad

    return _spectrum_plots(
        spectrum,
        response.sample_rate_hz,
        detail,
        corrected_phase if correction is not None else None,
    )


def cropped_spectrum(
    report: dict, start_lag: int, stop_lag: int, peak_lag_samples: int | None = None
) -> dict:
    """未補正の整数ラグ[start_lag, stop_lag)から振幅と位相を再計算する。

    波形は全長のまま共有し、振幅と位相の図・拡大用配列だけを新しくする。
    境界を何度動かしても窓は元のIRに一度だけ掛け、主ピークに時間原点を移さない。
    """
    source = report.get("_fft_source")
    samples = report.get("_zoom", {}).get("ir")
    if source is None or samples is None:
        raise ValueError("切り出しには全長のインパルス応答が必要です。")
    offset = report["offset_samples"]
    first = _integer("start_lag", start_lag, minimum=-sys.maxsize)
    stop = _integer("stop_lag", stop_lag, minimum=-sys.maxsize)
    if first < -offset or stop + offset > samples.size or stop - first < 2:
        raise ValueError("インパルス応答の範囲内で2標本以上を選んでください。")

    rate = source.measurement.sample_rate_hz
    if peak_lag_samples is None:
        # 主ピークを指定しない場合も、選択区間内で最も強い標本を窓で弱めない。
        region = samples[first + offset : stop + offset]
        # 大きな区間でも絶対値配列を確保せず、正負それぞれの極値だけを比べる。
        low, high = int(region.argmin()), int(region.argmax())
        peak_lag_samples = first + (low if abs(region[low]) > abs(region[high]) else high)
    alpha = taper_alpha(first, stop, rate, peak_lag_samples)
    selected = _windowed_samples(samples, first + offset, stop + offset, alpha, source.budget)[0]
    spectrum = _frequency_response_arrays(
        selected, first, source.measurement, source.budget, SpectrumConfig()
    )
    if not spectrum.passband_mask.any():
        raise ValueError("評価帯域にFFTの点がありません。切り出し範囲を広げてください。")

    def corrected_phase():
        # 全長の位相を補間せず、同じ検査済みの参照値を新たな周波数格子で適用する。
        return _correct_frequency_arrays(spectrum, source.correction_samples, source.budget)[1]

    detail = {}
    result = _spectrum_plots(
        spectrum, rate, detail, corrected_phase if source.correction_samples is not None else None
    )
    for array in detail.values():
        array.setflags(write=False)
    # 今回求まらなかった系列に、以前の格子の補正位相などを混ぜない。
    for kind in ("raw", "ir"):
        if kind in report["_zoom"]:
            detail[kind] = report["_zoom"][kind]
            result["plots"][kind] = report["plots"][kind]
    # FFT長の変化で周波数格子も変わる。線形軸の表示点も全長から引き継がない。
    cropped = {**report, **result, "_zoom": detail, "_linear_plots": {}}
    cropped.pop("spectrum_error", None)
    cropped["_crop"] = (first, stop)
    cropped["_taper_alpha"] = alpha
    return cropped


def with_phase_delay(report: dict, delay_s: float) -> dict:
    """表示中のFFT格子で未補正位相に +2πfτ を一度だけ加えた表示用コピーを返す。

    τ は秒。保存時に参照した遅延や切り出し条件は書き換えない。表示点を
    間引く前の全帯域で求めるので、拡大しても各点の周波数で補正される。
    """
    delay = _finite_real("delay_s", delay_s)
    source = report.get("_fft_source")
    detail = report.get("_zoom", {})
    frequency, phase = detail.get("frequency"), detail.get("phase")
    if source is None or frequency is None or phase is None or phase.shape != frequency.shape:
        raise ValueError("位相の補正には、未補正の周波数応答が必要です。")
    if not np.isfinite(phase).any():
        raise ValueError("平坦帯域に位相を表示できる点がありません。")

    # _spectrum_plots の平坦帯域は連続したFFT格子。DCからの番号を復元し、
    # 別の測定で得た遅延も、表示対象のサンプリング周波数で標本数に換算する。
    first = round(float(frequency[0]) / report["spacing_hz"])
    rotation, _ = _phase_rotation(
        report["fft_length"],
        delay * source.measurement.sample_rate_hz,
        source.budget,
        phase.size,
        first=first,
    )
    # 未定義点はNaNのまま。補正済みの系列があっても常に未補正位相から作る。
    corrected = np.angle(np.exp(1j * phase) * rotation)
    corrected.setflags(write=False)
    return {
        **report,
        "_zoom": {**detail, "phase_corrected": corrected},
        "plots": {**report["plots"], **_phase_plots(frequency, phase, corrected)},
        "_linear_plots": {},
        "phase_issue": None,
    }


def _phase_plots(frequency, phase, corrected):
    """補正前後のどちらの極値も残す共通の表示点を選ぶ。"""
    idx = _frequency_indices(frequency, phase, corrected)
    count = int(frequency.size)
    plots = {"phase": _series(frequency[idx], np.rad2deg(phase[idx]), count)}
    if corrected is not None:
        plots["phase_corrected"] = _series(frequency[idx], np.rad2deg(corrected[idx]), count)
    return plots


def _spectrum_plots(spectrum, sample_rate_hz, detail, corrected_phase):
    """全長でも切り出しでも、同じ評価帯域と位相の定義で表示点を選ぶ。"""
    band = spectrum.passband_mask
    frequency = spectrum.frequencies_hz[band]
    if not frequency.size:
        raise ValueError("指定した平坦帯域に、FFTで計算した周波数の点がありません。")
    # 既定の対数軸の表示点を先に用意する。区間ごとの最小・最大を元の格子点で示し、
    # 平滑化や、描画点を使った位相補間は行わない。
    count = int(frequency.size)
    magnitude = spectrum.magnitude_db[band]
    idx = _frequency_indices(frequency, magnitude)
    plots = {"magnitude": _series(frequency[idx], magnitude[idx], count)}

    phase = spectrum.phase_rad[band]
    corrected = None
    issue = None
    if corrected_phase is not None:
        if not np.isfinite(phase).any():
            issue = "平坦帯域に位相を表示できる点がありません。"
        else:
            try:
                corrected = corrected_phase()[band]
            except MemoryError:
                issue = "位相の補正に必要なメモリが足りません。未補正の位相を表示します。"
            except CorrectionError as error:
                issue = f"位相を補正できませんでした。未補正の位相を表示します。\n{error}"
    plots.update(_phase_plots(frequency, phase, corrected))
    if detail is not None:
        detail.update(
            frequency=_shared_grid(frequency, sample_rate_hz, spectrum.fft_length),
            magnitude=magnitude,
            phase=phase,
        )
        if corrected is not None:
            detail["phase_corrected"] = corrected
    return {
        "phase_issue": issue,
        "plots": plots,
        "fft_length": spectrum.fft_length,
        "spacing_hz": sample_rate_hz / spectrum.fft_length,
    }


def frequency_series(report: dict, kind: str, *, logarithmic: bool = True) -> dict:
    """周波数軸の尺度に合わせた全帯域の表示点。図と数値表で共有する。"""
    overview = report["plots"][kind]
    detail = report.get("_zoom", {})
    if (
        logarithmic
        or kind in ("raw", "ir")
        or kind not in detail
        or len(overview["x"]) == overview["count"]
    ):
        return overview
    # 切り替えのたびに長いFFT結果を走査しないよう、線形軸は必要なときだけ作る。
    cache = report.setdefault("_linear_plots", {})
    if kind not in cache:
        cache[kind] = _frequency_view(detail, kind, 0, overview["count"], logarithmic=False)
    return cache[kind]


def visible_series(
    report: dict, kind: str, limits: tuple[float, float], *, logarithmic: bool = True
) -> dict:
    """元の時刻・周波数格子で表示範囲の極値を再選択する。再解析・補間は行わない。"""
    overview = report["plots"][kind]
    left, right = limits
    detail = report.get("_zoom", {})
    if kind not in detail or (left <= overview["x"][0] and right >= overview["x"][-1]):
        return frequency_series(report, kind, logarithmic=logarithmic)
    if right < overview["x"][0] or left > overview["x"][-1]:
        return {"x": [], "y": [], "count": overview["count"]}
    # 線が左右の端で途切れないよう、表示区間のすぐ外の標本も1点ずつ含める。
    if kind in ("raw", "ir"):
        rate = report["document"]["settings"]["measurement"]["sample_rate_hz"]
        offset = report["offset_samples"] if kind == "ir" else 0
        first = max(0, math.floor(left * rate) + offset)
        stop = math.ceil(right * rate) + offset + 1
        return _waveform(detail[kind], rate, offset, first=first, stop=stop)

    frequency = detail["frequency"]
    first = int(np.searchsorted(frequency, left))
    stop = int(np.searchsorted(frequency, right, side="right"))
    if kind == "magnitude":
        first, stop = max(0, first - 1), stop + 1
    elif first == stop:
        # 位相は線で結ばない。格子点間まで拡大したとき、枠外の点を表に残さない。
        return {"x": [], "y": [], "count": overview["count"]}
    return _frequency_view(detail, kind, first, stop, logarithmic=logarithmic)


def _frequency_view(detail, kind, first, stop, *, logarithmic):
    """全体表示でも拡大表示でも、同じ規則で元のFFT格子から点を取り出す。"""
    frequency = detail["frequency"][first:stop]
    values = detail[kind][first:stop]
    other = None
    if kind != "magnitude" and "phase_corrected" in detail:
        other = detail["phase" if kind == "phase_corrected" else "phase_corrected"][first:stop]
    idx = _frequency_indices(frequency, values, other, logarithmic=logarithmic)
    y = values[idx] if kind == "magnitude" else np.rad2deg(values[idx])
    return _series(frequency[idx], y, int(detail[kind].size))
