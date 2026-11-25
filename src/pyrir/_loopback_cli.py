"""ループバック校正の取得CLI。設定・申告を検査し、進行をAPIへ委ねる。"""

import argparse
import json
from copy import deepcopy
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

_MAX_SETTINGS_BYTES = 64 * 2**10

_DELAY_CALIBRATION_HELP = (
    "ループバック測定で校正できるのは、入出力システムの時間遅延のみです。"
    "入出力システムの周波数特性や増幅量を測定して補正する機能ではありません。"
)


def install_parser(actions: argparse._SubParsersAction) -> None:
    """helpと保存済みsessionの確認では音声backendを初期化しない。"""
    from pyrir._acquisition_cli import _latency
    from pyrir._audio_cli import add_selection_arguments

    parser = actions.add_parser(
        "calibrate",
        help="電気的ループバックを事前5回録再し、暫定校正と全試行を保存",
        description=(
            "実際に信号を再生して録音します。同一機器の出力を適切な入力へ接続し、"
            "入力を出力へ戻すモニター経路を無効にしてください。"
            "各回の原録音を先に保存し、既定5回のIR主ピーク遅延を集計します。"
            "中断・取得無効・クリップ候補・処理失敗の後に次回を自動開始しません。"
        )
        + _DELAY_CALIBRATION_HELP,
        epilog=(
            "追加5回の可否は初回5回の全試行で判定します。校正は暫定です。別設定・再接続後へ自動適用しません。"
            "Ctrl+Cは一度だけ押し、部分保存と終了を待ってください。"
            "終了コード: 0=安定した暫定校正、または--boundedで代表候補の保存完了、"
            "1=保存等の実行エラー、2=入力・設定エラー、"
            "3=中断・失敗・回数不足・参照できる候補なし等を保存済み。"
        ),
    )
    add_selection_arguments(parser, clock_required=True)
    parser.add_argument(
        "--setup-json",
        required=True,
        help=(
            "driver/driver_version/driver_buffer/input_mode/dsp/connection_idを申告するJSON。"
            "input_gain・output_gainは任意の記録（省略・null可）"
        ),
    )
    parser.add_argument(
        "--measurement-config",
        help="MeasurementConfig属性のJSON。省略は既定ESS15秒。保存励振の指定とは併用不可",
    )
    parser.add_argument(
        "--excitation-bundle", help="生成の代わりに使用する保存励振の正本フォルダー"
    )
    parser.add_argument(
        "--excitation-record", help="保存実励振のrecord ID。excitation-bundleと必ず組で指定"
    )
    parser.add_argument(
        "--output", required=True, help="新しい校正sessionフォルダー。既存宛先は上書きしない"
    )
    parser.add_argument(
        "--repetitions", type=int, default=5, help="事前の予定回数（正整数、既定5）。5未満は参考値"
    )
    parser.add_argument(
        "--bounded",
        action="store_true",
        help=(
            "初回5回がすべて有効で遅延範囲だけが基準を超えた場合、同じ条件で5回を"
            "一度だけ追加する（最大10回、既定OFF、--repetitionsは5のみ）。"
            "全試行を保持し、代表候補の補正には別途明示選択が必要"
        ),
    )
    parser.add_argument(
        "--enable-asio", action="store_true", help="sounddevice import前にWindows ASIO DLLを要求"
    )
    parser.add_argument(
        "--blocksize", type=int, default=0, help="要求callbackフレーム数（既定0=hostに委任）"
    )
    parser.add_argument(
        "--latency", type=_latency, default="high", help="希望遅延low/high/正の秒数（既定high）"
    )
    parser.add_argument("--timeout", type=float, help="1回の録再待機上限秒。既定は録再長＋10秒")
    parser.add_argument(
        "--max-callback-records", type=int, default=10_000, help="各回の診断記録上限（既定10000）"
    )
    parser.add_argument(
        "--memory-budget-bytes",
        type=int,
        default=256 * 2**20,
        help="各回の取得管理領域予算byte（既定256 MiB）。解析予算とは別",
    )
    parser.add_argument(
        "--regularization-alpha", type=float, default=1e-8, help="逆FIRの正則化係数（既定1e-8）"
    )
    parser.add_argument(
        "--analysis-memory-budget-bytes",
        type=int,
        default=4 * 2**30,
        help="各数値処理・全試行の保持配列の見積り予算byte（既定4 GiB）。総RSS上限ではない",
    )
    parser.add_argument(
        "--search-start-s", type=float, default=-0.1, help="主ピーク探索の開始秒（既定−0.1）"
    )
    parser.add_argument(
        "--search-stop-s",
        type=float,
        default=1.0,
        help="主ピーク探索の終了秒（既定1）。直接音判定ではない",
    )
    parser.add_argument(
        "--no-wav", action="store_true", help="交換用float32 WAVを省く（既定は保存）。NPY正本は保持"
    )
    info = actions.add_parser(
        "calibration-info", help="校正sessionと参照する保存正本を検査して表示。録再は行わない"
    )
    info.add_argument("input", help="session.jsonを含む校正sessionフォルダー")


def _read_settings(path: str) -> dict:
    """小さな申告・設定ファイルだけを読む。重複キーと非有限JSONは拒否する。"""
    from pyrir._audio_cli import _invalid_constant, _unique_object

    with Path(path).open("rb") as source:
        payload = source.read(_MAX_SETTINGS_BYTES + 1)
    if len(payload) > _MAX_SETTINGS_BYTES:
        raise ValueError("settings JSON exceeds 64 KiB")
    value = json.loads(
        payload.decode("utf-8-sig"),
        object_pairs_hook=_unique_object,
        parse_constant=_invalid_constant,
    )
    if type(value) is not dict:
        raise ValueError("settings JSON must be an object")
    return value


def _excitation(arguments, sample_rate):
    from pyrir.config import MeasurementConfig
    from pyrir.excitation import generate_excitation
    from pyrir.storage import StoredExcitation, load_bundle

    has_bundle = arguments.excitation_bundle is not None
    has_record = arguments.excitation_record is not None
    if has_bundle != has_record:
        raise ValueError("excitation-bundle and excitation-record must be supplied together")
    if has_bundle and arguments.measurement_config is not None:
        raise ValueError("measurement-config cannot be combined with a stored excitation")
    if has_bundle:
        bundle = load_bundle(arguments.excitation_bundle)
        excitation = bundle.records.get(arguments.excitation_record)
        if not isinstance(excitation, StoredExcitation):
            raise ValueError("excitation-record must identify a stored excitation")
        record = next(
            r for r in bundle.manifest["records"] if r["id"] == arguments.excitation_record
        )
        provenance = deepcopy(record["provenance"])
        provenance.update(source_bundle_id=bundle.bundle_id, source_record_id=record["id"])
        warnings = [asdict(warning) for warning in bundle.warnings]
    else:
        settings = (
            {}
            if arguments.measurement_config is None
            else _read_settings(arguments.measurement_config)
        )
        config = MeasurementConfig(**({"sample_rate_hz": sample_rate} | settings))
        if config.sample_rate_hz != sample_rate:
            raise ValueError("measurement and selected sample rates must match")
        # 取得層と同じ16N+4096Cの見積りを、巨大な励振を生成する前にも確認する。
        # 配列を作ってから予算超過を知ることを避ける。取得層でも再検査する。
        required_bytes = (
            16 * config.sample_counts().total_samples + 4096 * arguments.max_callback_records
        )
        if required_bytes > arguments.memory_budget_bytes:
            raise MemoryError(
                f"planned acquisition requires an estimated {required_bytes} managed bytes; "
                f"budget is {arguments.memory_budget_bytes}"
            )
        excitation = StoredExcitation(generate_excitation(config), config)
        provenance = {
            "origin": "computed",
            "processed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "software": None,
            "source_bundle_id": None,
            "source_record_id": None,
        }
        warnings = []
    if excitation.measurement_config.sample_rate_hz != sample_rate:
        raise ValueError("stored excitation and selected sample rates must match")
    return excitation, provenance, warnings


def dispatch(arguments: argparse.Namespace) -> int:
    from pyrir._audio_cli import _load_inventory, _print_json
    from pyrir._loopback_context import LoopbackSetup
    from pyrir._storage_io import _directory_chain
    from pyrir.acquisition import AcquisitionConfig
    from pyrir.audio_devices import AudioBackendError, AudioSelection
    from pyrir.calibration_policy import INITIAL_TRIALS
    from pyrir.config import CalibrationConfig, DelayConfig, InverseConfig
    from pyrir.loopback import load_loopback_session, run_loopback
    from pyrir.storage import _destination

    if arguments.audio_command == "calibration-info":
        try:
            report = load_loopback_session(arguments.input)
        except (ValueError, TypeError, OSError, MemoryError, RecursionError) as error:
            _print_json(
                {
                    "status": "input_error",
                    "error_type": type(error).__name__,
                    "message": str(error),
                },
                error=True,
            )
            return 2
        _print_json(report)
        return 0
    try:
        # 設定・宛先を全て検査してから生成／取得へ進む。未知値はAPIへ補完しない。
        if arguments.bounded and arguments.repetitions != INITIAL_TRIALS:
            raise ValueError("--bounded requires --repetitions 5 (initial 5, maximum 10)")
        setup = LoopbackSetup.from_dict(_read_settings(arguments.setup_json))
        acquisition_config = AcquisitionConfig(
            blocksize=arguments.blocksize,
            latency=arguments.latency,
            timeout_s=arguments.timeout,
            max_callback_records=arguments.max_callback_records,
            memory_budget_bytes=arguments.memory_budget_bytes,
        )
        inverse_config = InverseConfig(
            regularization_alpha=arguments.regularization_alpha,
            memory_budget_bytes=arguments.analysis_memory_budget_bytes,
        )
        delay_config = DelayConfig(
            search_start_s=arguments.search_start_s, search_stop_s=arguments.search_stop_s
        )
        calibration_config = CalibrationConfig(repetitions=arguments.repetitions)
        selection = AudioSelection(
            host_api=arguments.host_api,
            input_device=arguments.input_device,
            output_device=arguments.output_device,
            input_channel=arguments.input_channel,
            output_channel=arguments.output_channel,
            sample_rate_hz=arguments.sample_rate,
            wasapi_mode=arguments.wasapi_mode,
            input_stream_channels=arguments.input_stream_channels,
            output_stream_channels=arguments.output_stream_channels,
            clock_evidence=arguments.clock_evidence,
        )
        inventory = _load_inventory(arguments.inventory)
        destination = _destination(arguments.output, not arguments.no_wav, "full")
        _directory_chain(destination.parent)
        excitation, provenance, warnings = _excitation(arguments, selection.sample_rate_hz)
    except (ValueError, TypeError, OSError, MemoryError, RecursionError) as error:
        _print_json(
            {"status": "input_error", "error_type": type(error).__name__, "message": str(error)},
            error=True,
        )
        return 2
    try:
        result = run_loopback(
            destination,
            excitation,
            inventory,
            selection,
            setup=setup,
            acquisition_config=acquisition_config,
            inverse_config=inverse_config,
            delay_config=delay_config,
            calibration_config=calibration_config,
            bounded=arguments.bounded,
            enable_asio=arguments.enable_asio,
            wav=not arguments.no_wav,
            excitation_provenance=provenance,
            progress=lambda event: _print_json({"progress": event}, error=True),
        )
    except AudioBackendError as error:
        _print_json(
            {"status": "backend_error", "error_type": type(error).__name__, "message": str(error)},
            error=True,
        )
        return 1
    except OSError as error:
        report = {
            "status": "save_error",
            "path": str(destination),
            "error_type": type(error).__name__,
            "message": str(error),
        }
        if getattr(error, "staging_path", None) is not None:
            report["staging_path"] = str(error.staging_path)
        _print_json(report, error=True)
        return 1
    except (ValueError, TypeError, MemoryError, RecursionError) as error:
        _print_json(
            {
                "status": "input_error",
                "path": str(destination),
                "error_type": type(error).__name__,
                "message": str(error),
            },
            error=True,
        )
        return 2
    report = result.to_dict()
    report["source_warnings"] = warnings
    _print_json(report)
    # 原保存／最終保存の失敗は、索引へ記録できた場合も保存エラーとして返す。
    # Ctrl+Cは保存中でもキャンセルの終了値を維持する。
    if result.status != "cancelled" and any(
        reason.startswith(("save_raw:", "save_index:", "save_initial:", "save_result:"))
        for reason in result.reasons
    ):
        return 1
    if result.status != "completed":
        return 3
    if arguments.bounded:
        # 候補が使えても全体の校正はunstableのまま。保存済みの判定を区別して返す。
        if result.assessment_record_id is None or result.assessment is None:
            return 3
        return (
            0
            if result.assessment.status in ("stable_provisional", "representative_candidate")
            else 3
        )
    return 0 if result.calibration is not None and result.calibration.stable else 3
