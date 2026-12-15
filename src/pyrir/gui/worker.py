"""GUIの1操作を新しいPythonプロセスで実行する。Qt・音声デバイスは起動時に不要。"""

import hashlib
import json
import os
import sys
from dataclasses import asdict
from threading import Thread

from pyrir._capture_excitation import generated_excitation, saved_excitation
from pyrir.acquisition import AcquisitionConfig, AcquisitionControl
from pyrir.audio_devices import (
    AudioInventory,
    AudioSelection,
    check_audio_configuration,
    discover_audio_devices,
)
from pyrir.config import (
    CalibrationConfig,
    DelayConfig,
    InverseConfig,
    MeasurementConfig,
    SampleCounts,
)
from pyrir.levels import signal_levels
from pyrir.monitor import monitor_levels


def _prepare_excitation(payload, sample_rate, acquisition):
    config = MeasurementConfig(**payload["measurement"])
    if config.sample_rate_hz != sample_rate:
        raise ValueError("測定信号と入出力のサンプルレートをそろえてください。")
    source = payload.get("excitation_source")
    if source is None:
        return generated_excitation(
            config,
            max_callback_records=acquisition.max_callback_records,
            memory_budget_bytes=acquisition.memory_budget_bytes,
        )
    excitation, provenance, warnings = saved_excitation(source["bundle"], source["record_id"])
    # 選択時に表示した設定と由来をもう一度確認する。差し替え後の波形を黙って鳴らさない。
    if (
        excitation.measurement_config != config
        or provenance["source_bundle_id"] != source["bundle_id"]
        or hashlib.sha256(excitation.samples).hexdigest() != source["sample_sha256"]
    ):
        raise ValueError(
            "保存済みの測定信号や測定条件が変わりました。"
            "「測定条件」で「詳細設定を表示」にチェックを入れ、信号を選び直してください。"
        )
    return excitation, provenance, warnings


def _output_observer(counts: SampleCounts, trial: int, planned: int, progress):
    """1試行につき、出力に渡した最後の標本が属する区間だけを順次知らせる。"""
    last_stage = None

    def notify(submitted: int) -> None:
        nonlocal last_stage
        # 機器の準備時間を含む経過秒数から推測しない。全標本を渡した後も
        # 機器のバッファに信号が残り得るので、doneは録再の成功を意味しない。
        if submitted >= counts.total_samples:
            stage = "done"
        elif submitted > counts.pre_silence_samples + counts.sweep_samples:
            stage = "post"
        elif submitted > counts.pre_silence_samples:
            stage = "sweep"
        else:
            stage = "pre"
        if stage != last_stage:
            last_stage = stage
            progress(
                {
                    "phase": "calibration_output",
                    "stage": stage,
                    "trial": trial,
                    "planned_trials": planned,
                }
            )

    return notify


def run_job(kind: str, payload: dict, control: AcquisitionControl, progress) -> dict:
    """選択・設定はスナップショットから復元する。機器・出力先の再試行はしない。"""
    if kind == "history":
        from pyrir.gui.history_data import browse_history

        return browse_history(payload["path"])
    if kind == "open":
        from pyrir.gui.results_data import read_result

        return read_result(payload["path"])
    if kind == "inspect_excitation":
        source, provenance, warnings = saved_excitation(payload["bundle"], payload["record_id"])
        levels = signal_levels(source.samples)
        if levels["state"] not in {"zero", "finite"} or levels["peak_fs"] > 1:
            raise ValueError("保存済みの測定信号に、再生できる範囲（±1 FS）を超えた値があります。")
        return {
            "bundle": payload["bundle"],
            "record_id": payload["record_id"],
            "bundle_id": provenance["source_bundle_id"],
            "measurement": asdict(source.measurement_config),
            "sample_sha256": hashlib.sha256(source.samples).hexdigest(),
            "output_peak_dbfs": levels["peak_dbfs"],
            "source_warnings": warnings,
        }
    if kind == "inventory":
        return discover_audio_devices(enable_asio=payload["enable_asio"]).to_dict()
    if kind not in {"check", "monitor", "level_check", "measure", "calibrate"}:
        raise ValueError(f"不明なGUI操作です（{kind}）。")
    inventory = AudioInventory.from_dict(payload["inventory"])
    selection = AudioSelection(**payload["selection"])
    if kind == "check":
        return check_audio_configuration(
            inventory,
            selection,
            probe_duplex=payload["probe_duplex"],
            enable_asio=payload["enable_asio"],
        ).to_dict()

    if kind == "monitor":
        # 出力の有無は専用の開始操作で決める。文字列 "false" などを真と解釈しない。
        repeat = payload.get("repeat")
        if type(repeat) is not bool:
            raise ValueError("モニターで測定信号を反復するか指定してください。")

        def preparing(stage: str) -> None:
            progress({"phase": "monitor_startup", "stage": stage})

        acquisition = AcquisitionConfig(**payload["acquisition"])
        excitation = None
        if repeat and not control.cancel_requested:
            preparing("signal")
            if not control.cancel_requested:
                excitation, _, _ = _prepare_excitation(
                    payload, selection.sample_rate_hz, acquisition
                )
        return monitor_levels(
            inventory,
            selection,
            excitation=excitation,
            config=acquisition,
            enable_asio=payload["enable_asio"],
            control=control,
            progress=progress,
            on_startup=preparing,
        )

    # 操作ごとに子プロセスを起動する。モニターで使わないIR解析・保存処理と
    # その依存ライブラリは、ここまで進んだ場合にだけ読み込む。
    from pyrir._storage_io import _directory_chain
    from pyrir.loopback import LoopbackSetup, run_loopback
    from pyrir.measurement import load_measurement_calibration, run_measurement
    from pyrir.storage import _destination

    # 保存先の確認はGUIスレッドから分離する。競合による上書きは開始時にも
    # run_measurement/run_loopbackのmkdirが拒否する（この事前確認だけに依存しない）。
    try:
        destination = _destination(payload["destination"], payload["wav"], payload["ir_wav_format"])
        _directory_chain(destination.parent)
    except FileExistsError as exc:
        raise FileExistsError(
            f"同名の保存先があります。新しいセッション名を指定してください。{payload['destination']}"
        ) from exc
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"保存先の親フォルダが見つかりません。{exc.filename}") from exc

    acquisition = AcquisitionConfig(**payload["acquisition"])
    source, provenance, warnings = _prepare_excitation(
        payload, selection.sample_rate_hz, acquisition
    )
    common = {
        "acquisition_config": acquisition,
        "enable_asio": payload["enable_asio"],
        "wav": payload["wav"],
        "control": control,
        "progress": progress,
        "excitation_provenance": provenance,
    }
    if payload.get("delay") is not None:
        common["delay_config"] = DelayConfig(**payload["delay"])
    if payload.get("inverse") is not None:
        common["inverse_config"] = InverseConfig(**payload["inverse"])
    args = (destination, source, inventory, selection)
    if kind == "calibrate":

        def calibration_progress(event):
            # 追加試行に移ると予定回数も変わるので、取得直前の通知から受け取る。
            if event["phase"] == "acquire":
                control._on_submitted = _output_observer(
                    source.sample_counts, event["trial"], event["planned_trials"], progress
                )
            progress(event)

        if progress is not None:
            common["progress"] = calibration_progress
        try:
            result = run_loopback(
                *args,
                setup=LoopbackSetup.from_dict(payload["setup"]),
                bounded=payload["bounded"],
                calibration_config=CalibrationConfig(repetitions=payload.get("repetitions", 5)),
                **common,
            )
        finally:
            control._on_submitted = None
    else:
        if kind == "measure":
            common["repetitions"] = payload.get("repetitions", 1)
        reference = payload.get("reference")
        if reference is not None:
            common["calibration_selection"] = load_measurement_calibration(
                reference["bundle"],
                reference["record_id"],
                continue_block_id=reference["continue_block_id"],
            )
        result = run_measurement(
            *args,
            mode=kind,
            setup=payload["setup"],
            ir_wav_format=payload["ir_wav_format"],
            **common,
        )
    # APIの運用終了と取得／解析の成否は別。中断・部分保存も元のstatusで返す。
    report = {**result.to_dict(), "source_warnings": warnings}
    if kind == "calibrate":
        # 測定直後にも、保存結果を開いたときと同じクロックの記録を手順4に渡す。
        report["settings"] = {"selection": selection.to_dict()}
    return report


def _watch_cancel(commands, control: AcquisitionControl) -> None:
    # GUIが閉じてpipeが途切れた場合も、残りのループバック試行を鳴らさない。
    # このスレッドはEventを立てるだけ。PortAudioの停止・保存は実行側が所有する。
    try:
        # 最初の要求以降、この専用pipeで受け付ける操作は中断だけである。
        # 親が書込み途中で消えた場合も、壊れたJSONを理由に録再を継続しない。
        commands.readline()
    finally:
        control.cancel()
        commands.close()


def _error_message(error: Exception) -> str:
    # 開始失敗の後に中断・解放も失敗すると最後の例外だけでは原因が消える。
    # 明示的に言い換えた例外（raise ... from ...）の内部までは表示しない。
    messages = [f"{type(error).__name__}: {error}"]
    while not error.__suppress_context__ and error.__context__ is not None and len(messages) < 3:
        error = error.__context__
        messages.append(f"{type(error).__name__}: {error}")
    return " → ".join(reversed(messages))


def main() -> int:
    # ライブラリ／ドライバのstdoutをプロトコルへ混入させない。
    wire = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    def send(kind: str, data) -> None:
        encoded = json.dumps({"event": kind, "data": data}, allow_nan=False).encode("ascii")
        try:
            wire.write(encoded + b"\n")
            wire.flush()
        except BrokenPipeError:
            # 表示相手の終了を保存失敗にしない。中断要求に変換し、正本の保存を待つ。
            control.cancel()

    # 専用の入力FDを使い、停止待ちがPython終了時のsys.stdinロックを保持しないようにする。
    commands = os.fdopen(os.dup(sys.stdin.fileno()), "rb")
    control = AcquisitionControl()
    try:
        request = json.loads(commands.readline())
        if request.get("cancelled_at_start", False):
            control.cancel()
        Thread(target=_watch_cancel, args=(commands, control), daemon=True).start()
        report = run_job(
            request["kind"], request["payload"], control, lambda event: send("progress", event)
        )
        send("result", report)
    except Exception as exc:
        send("error", _error_message(exc))
        return 1
    finally:
        wire.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
