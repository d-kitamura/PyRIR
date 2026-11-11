"""保存済み励振を明示して1回だけ録再するCLI。信号生成・IR解析は行わない。"""

import argparse
import math
from copy import deepcopy
from dataclasses import asdict


def _latency(value: str) -> str | float:
    if value in ("low", "high"):
        return value
    try:
        seconds = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "latency must be low, high, or positive seconds"
        ) from error
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("latency seconds must be finite and positive")
    return seconds


def install_parser(actions: argparse._SubParsersAction) -> None:
    """helpの構築で録再backendをimportしない。"""
    from pyrir._audio_cli import add_selection_arguments

    parser = actions.add_parser(
        "acquire",
        help="保存したfloat32励振を再生し、同時録音を新しい正本へ保存",
        description=(
            "指定した励振recordを1回再生して録音します。"
            "信号生成・IR推定は行わず、生録音・部分録音・取得診断を保存します。"
            "同じ機器を使用する他の音声アプリを終了し、再生先とレベルを確認してください。"
        ),
        epilog=(
            "Ctrl+Cは録再中のキャンセルとして取得済み部分を保存します。"
            "nativeドライバ内の停止不能な待ちをtimeoutで強制終了する保証はありません。"
            "終了コード: 0=有効な取得と保存完了、1=backend/保存エラー、"
            "2=入力・設定・読込・資源エラー、3=中断・無効な取得を保存済み。"
        ),
    )
    parser.add_argument(
        "--excitation-bundle", required=True, help="保存済みの励振を含むJSON＋NPY正本フォルダー"
    )
    parser.add_argument(
        "--excitation-record", required=True, help="再生するexcitation record ID。inspectで確認"
    )
    add_selection_arguments(parser, clock_required=True)
    parser.add_argument(
        "--output",
        required=True,
        help="取得結果を保存する新しい正本フォルダー。既存宛先は上書き不可",
    )
    parser.add_argument(
        "--enable-asio", action="store_true", help="sounddevice import前にWindows ASIO DLLを要求"
    )
    parser.add_argument(
        "--blocksize",
        type=int,
        default=0,
        help="callbackの要求フレーム数（既定0=host最適値、正整数で固定要求）。実値は記録",
    )
    parser.add_argument(
        "--latency",
        type=_latency,
        default="high",
        help="希望遅延low/highまたは正の秒数（既定high）。実測往復遅延ではない",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        help="録再待機の上限秒。未指定は予定録再時間＋10秒。短すぎると正常取得も中断",
    )
    parser.add_argument(
        "--max-callback-records",
        type=int,
        default=10_000,
        help="callback診断の最大件数（既定10000）。超過時は診断を捨てず取得失敗",
    )
    parser.add_argument(
        "--memory-budget-bytes",
        type=int,
        default=256 * 2**20,
        help="録再配列・診断の管理領域予算byte（既定256 MiB）。正本読込の既定4 GiBとは別",
    )
    parser.add_argument(
        "--no-wav", action="store_true", help="交換用float32 WAVを保存しない（既定は保存）"
    )


def dispatch(arguments: argparse.Namespace) -> int:
    """全入力を検査してから録再し、無効な取得も保存して終了値で区別する。"""
    from pyrir._audio_cli import _load_inventory, _print_json
    from pyrir._storage_io import _directory_chain
    from pyrir.acquisition import AcquisitionConfig, acquire
    from pyrir.acquisition_storage import save_acquisition
    from pyrir.audio_devices import AudioBackendError, AudioSelection
    from pyrir.storage import RecordMetadata, StoredExcitation, _destination, load_bundle

    try:
        config = AcquisitionConfig(
            blocksize=arguments.blocksize,
            latency=arguments.latency,
            timeout_s=arguments.timeout,
            max_callback_records=arguments.max_callback_records,
            memory_budget_bytes=arguments.memory_budget_bytes,
        )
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
        bundle = load_bundle(arguments.excitation_bundle)
        excitation = bundle.records.get(arguments.excitation_record)
        if not isinstance(excitation, StoredExcitation):
            raise ValueError("excitation-record must identify a stored excitation in the bundle")
        if excitation.measurement_config.sample_rate_hz != selection.sample_rate_hz:
            raise ValueError("selected sample rate must match the stored excitation sample rate")
        # 明らかに保存できない宛先では再生を始めない。競合は保存時にも検査する。
        destination = _destination(arguments.output, not arguments.no_wav, "full")
        _directory_chain(destination.parent)
        result = acquire(
            excitation, inventory, selection, config=config, enable_asio=arguments.enable_asio
        )
    except AudioBackendError as error:
        _print_json(
            {"status": "backend_error", "error_type": type(error).__name__, "message": str(error)},
            error=True,
        )
        return 1
    except (ValueError, TypeError, OSError, MemoryError, RecursionError) as error:
        _print_json(
            {"status": "input_error", "error_type": type(error).__name__, "message": str(error)},
            error=True,
        )
        return 2
    try:
        # 保存済み励振の処理時情報を維持し、今回参照した正本とrecordを明示する。
        # 取得時刻や現在のproducerで過去の励振生成日時・版を埋め直さない。
        source_record = next(
            record
            for record in bundle.manifest["records"]
            if record["id"] == arguments.excitation_record
        )
        provenance = deepcopy(source_record["provenance"])
        provenance["source_bundle_id"] = bundle.bundle_id
        provenance["source_record_id"] = arguments.excitation_record
        saved = save_acquisition(
            destination,
            result,
            wav=not arguments.no_wav,
            metadata=(RecordMetadata(result.excitation, provenance),),
        )
    except (ValueError, TypeError, OSError, MemoryError) as error:
        report = {
            "status": "save_error",
            "outcome": result.outcome,
            "acquisition_status": result.status,
            "error_type": type(error).__name__,
            "message": str(error),
        }
        if getattr(error, "staging_path", None) is not None:
            report["staging_path"] = str(error.staging_path)
        _print_json(report, error=True)
        return 1
    _print_json(
        {
            "status": result.status,
            "outcome": result.outcome,
            "path": str(saved.path),
            "bundle_id": saved.bundle_id,
            "captured_samples": 0 if result.samples is None else len(result.samples),
            "submitted_samples": result.submitted_samples,
            "playback_completed": result.playback_completed,
            "reasons": list(result.reasons),
            "quality": list(result.quality),
            "source_warnings": [asdict(warning) for warning in bundle.warnings],
            "warnings": [asdict(warning) for warning in saved.warnings],
        }
    )
    return 0 if result.status == "valid" else 3
