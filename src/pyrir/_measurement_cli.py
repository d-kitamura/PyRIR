"""単発のレベル確認と、反復平均も選べる音響測定のCLI。計算と保存はセッションAPIへ委ねる。"""

import argparse


def _repetitions(text: str) -> int:
    from pyrir.config import _parse_sweep_repetitions

    try:
        return _parse_sweep_repetitions(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _add_capture_arguments(parser: argparse.ArgumentParser) -> None:
    """録再条件は両モードで共通。レベル確認のための自動ゲインは追加しない。"""
    from pyrir._acquisition_cli import _latency
    from pyrir._audio_cli import add_selection_arguments

    add_selection_arguments(parser, clock_required=True)
    parser.add_argument(
        "--setup-json",
        help=(
            "現在の機材・設置条件の申告JSON（64 KiB以下）。校正選択時はdriver/"
            "driver_version/driver_buffer/input_mode/dsp/connection_idの6項目が必須。"
            "input_gain・output_gainは任意の記録（省略・null可）。他の値は非空文字列"
        ),
    )
    parser.add_argument(
        "--measurement-config",
        help=(
            "MeasurementConfig属性のJSON。省略時は前1秒＋ESS10秒＋後4秒、peak −20 dBFS。"
            "低い出力からの確認にはoutput_level_dbfsを明示。保存励振とは併用不可"
        ),
    )
    parser.add_argument(
        "--excitation-bundle", help="生成の代わりに使用する保存実励振の正本フォルダ"
    )
    parser.add_argument(
        "--excitation-record", help="保存実励振のrecord ID。excitation-bundleと必ず組で指定"
    )
    parser.add_argument(
        "--output", required=True, help="新しいsessionフォルダ。既存宛先は上書きしない"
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
    parser.add_argument("--timeout", type=float, help="録再待機上限秒。既定は録再長＋10秒")
    parser.add_argument(
        "--max-callback-records", type=int, default=10_000, help="診断記録上限（既定10000）"
    )
    parser.add_argument(
        "--memory-budget-bytes",
        type=int,
        default=256 * 2**20,
        help="取得管理領域の見積り予算byte（既定256 MiB）。解析予算とは別",
    )
    parser.add_argument(
        "--no-wav", action="store_true", help="交換用float32 WAVを省く（既定は保存）。NPY正本は保持"
    )


def install_parser(actions: argparse._SubParsersAction) -> None:
    """helpでは音声backendを初期化しない。取得は利用者が指定した回数だけ行う。"""
    from pyrir._loopback_cli import _DELAY_CALIBRATION_HELP

    diagnostic_help = (
        "録音冒頭と予定末尾の各0.5秒が前後の無音内に収まる場合に、"
        "平均値・RMSと末尾レベルを診断します。"
        "区間不足・未取得・非有限等は理由付きで評価不可と表示します。"
        "警告は取得状態と別に保持し、SNRや応答尾部の収録完了を保証しません。"
        "平均減算・ハイパスによる自動DC除去は行いません。"
    )
    epilog = (
        "出力レベルは自動調整しません。"
        "Ctrl+Cは一度だけ押し、部分保存と終了を待ってください。"
        "終了コード: 0=要求した取得・処理・正本保存完了（警告は別途確認）、"
        "1=保存等の実行エラー、2=入力・設定エラー、3=中断・取得無効・処理失敗を保存済み。"
    )
    level = actions.add_parser(
        "level-check",
        help="励振を1回録再し、原録音とデジタルレベルを保存",
        description=(
            "実際にスピーカーへ信号を再生して録音します。低い出力から利用者が"
            "調整するための単発確認です。既定では15秒の録再後に、無音を含む全取得区間の"
            "peak/RMSを表示します。連続メーターではありません。"
            "デジタルレベルは音圧やアナログ段の非飽和を"
            "保証しません。IR推定は行いません。"
        )
        + diagnostic_help,
        epilog=epilog,
    )
    _add_capture_arguments(level)
    measure = actions.add_parser(
        "measure",
        help="測定信号を再生して録音し、原録音を先に保存して全長IRを推定・保存",
        description=(
            "実際にスピーカーへ信号を再生して録音します。"
            "複数回を選ぶと、前後の無音を含め同じ信号を連続して再生します。"
            "全回の録音を同じ位置の標本ごとに平均し、1件の測定結果を得ます。"
            "取得が有効な有限録音から"
            "全長の相対IRを推定します。録音のクリップ候補は警告として保持します。"
            "校正を明示選択した場合だけ、指定範囲の総主ピーク遅延・校正の往復基準値・"
            "差分を表示し、派生データの時間座標へ補正を適用します。"
            "保存済みの代表候補recordを選んだ場合は代表遅延を用い、"
            "全試行のunstable判定と候補の選択履歴を別に保持します。"
            "補正は暫定で、stream再開始の原点一致は未検証です。経路差を記録し、"
            "差分を純粋な空気中の伝搬遅延と断定しません。原IRの波形は保持します。"
        )
        + _DELAY_CALIBRATION_HELP
        + diagnostic_help,
        epilog=epilog,
    )
    _add_capture_arguments(measure)
    measure.add_argument(
        "--repetitions",
        type=_repetitions,
        default=1,
        help="本測定のスイープ回数（1以上の整数、既定1回）。2回以上では録音信号を同期加算平均",
    )
    measure.add_argument(
        "--regularization-alpha", type=float, default=1e-8, help="逆FIRの正則化係数（既定1e-8）"
    )
    measure.add_argument(
        "--analysis-memory-budget-bytes",
        type=int,
        default=4 * 2**30,
        help=(
            "数値処理の作業領域見積り予算byte（既定4 GiB）。保存校正を使う場合も"
            "保存逆設計の作業見積り以上が必要。プロセス全体のRSS上限ではない"
        ),
    )
    measure.add_argument(
        "--ir-wav-format",
        choices=("full", "lag_zero"),
        default="full",
        help=(
            "full=全長IR（既定）。lag_zero=インパルス応答の計算で発生する遅延を除去して"
            "wavファイルを保存します。このオプションを選択しても、"
            "入出力システムのループバック遅延は残ります。全長NPYは保持"
        ),
    )
    measure.add_argument(
        "--calibration-bundle",
        help="使用する校正の正本bundle（例: loopback-001/result）。record・continue-blockと組で指定",
    )
    measure.add_argument(
        "--calibration-record",
        help=(
            "明示選択する通常校正または成立済み代表候補のrecord ID。"
            "候補はbounded_calibration_assessmentを指定。最新や代表候補を自動選択しない"
        ),
    )
    measure.add_argument(
        "--continue-block",
        help=(
            "選択した校正のblock ID。接続・構成を継続している利用者申告。"
            "指定自体が構成の物理的な一致を証明するものではない。現在のsetup-jsonも必須"
        ),
    )
    measure.add_argument(
        "--delay-search-start",
        type=float,
        help="校正選択時の音響IR主ピーク探索開始[s]（既定−0.1）。未選択時は指定不可",
    )
    measure.add_argument(
        "--delay-search-stop",
        type=float,
        help="校正選択時の音響IR主ピーク探索終了[s]（既定1）。直接音の自動判定ではない",
    )
    info = actions.add_parser(
        "measurement-info",
        help="保存した測定sessionと参照正本・診断を検査して表示。録再は行わない",
        description=(
            "保存した測定sessionと参照正本を検査し、保存済みの品質診断を表示します。"
            "診断のない旧保存形式1.0には診断値を補いません。"
            "明示選択した校正がある場合は総主ピーク遅延・往復基準値・差分と暫定状態も表示します。"
        )
        + diagnostic_help,
    )
    info.add_argument("input", help="session.jsonを含むレベル確認／測定sessionフォルダ")


def _setup(path: str | None) -> dict[str, str | None] | None:
    """申告値をそのまま読む。未申告の機材設定や過去の校正時の値を補わない。"""
    from pyrir._loopback_cli import _read_settings
    from pyrir._measurement_session import setup_snapshot

    if path is None:
        return None
    values, _ = setup_snapshot(_read_settings(path))
    return values


def _selected_calibration(arguments: argparse.Namespace, setup: dict | None) -> dict:
    """明示選択だけをAPIへ渡す。探索範囲を単独指定しても校正を自動選択しない。"""
    references = (
        arguments.calibration_bundle,
        arguments.calibration_record,
        arguments.continue_block,
    )
    present = [value is not None for value in references]
    delay_requested = (
        arguments.delay_search_start is not None or arguments.delay_search_stop is not None
    )
    if not any(present):
        if delay_requested:
            raise ValueError("delay-search-start/stop require explicit calibration selection")
        return {}
    if not all(present):
        raise ValueError(
            "calibration-bundle, calibration-record and continue-block must be supplied together"
        )
    if any(not value.strip() for value in references):
        raise ValueError("calibration references must not be empty")
    if setup is None:
        raise ValueError("calibration selection requires current settings in setup-json")

    from pyrir._loopback_context import LoopbackSetup
    from pyrir.config import DelayConfig

    # 今回の申告だけを検査し、未記録のゲインを過去の校正値で補わない。
    LoopbackSetup.from_dict(setup)
    defaults = DelayConfig()
    delay_config = DelayConfig(
        search_start_s=defaults.search_start_s
        if arguments.delay_search_start is None
        else arguments.delay_search_start,
        search_stop_s=defaults.search_stop_s
        if arguments.delay_search_stop is None
        else arguments.delay_search_stop,
    )
    from pyrir._measurement_calibration import load_measurement_calibration

    selection = load_measurement_calibration(
        arguments.calibration_bundle,
        arguments.calibration_record,
        continue_block_id=arguments.continue_block,
    )
    return {"calibration_selection": selection, "delay_config": delay_config}


def dispatch(arguments: argparse.Namespace) -> int:
    from pyrir._audio_cli import _load_inventory, _print_json
    from pyrir._loopback_cli import _excitation
    from pyrir._storage_io import _directory_chain
    from pyrir.acquisition import AcquisitionConfig
    from pyrir.audio_devices import AudioBackendError, AudioSelection
    from pyrir.config import InverseConfig
    from pyrir.measurement import load_measurement_session, run_measurement
    from pyrir.storage import _destination

    if arguments.audio_command == "measurement-info":
        try:
            report = load_measurement_session(arguments.input)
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
        mode = "level_check" if arguments.audio_command == "level-check" else "measure"
        setup = _setup(arguments.setup_json)
        acquisition_config = AcquisitionConfig(
            blocksize=arguments.blocksize,
            latency=arguments.latency,
            timeout_s=arguments.timeout,
            max_callback_records=arguments.max_callback_records,
            memory_budget_bytes=arguments.memory_budget_bytes,
        )
        inverse_config = None
        ir_wav_format = "full"
        if mode == "measure":
            inverse_config = InverseConfig(
                regularization_alpha=arguments.regularization_alpha,
                memory_budget_bytes=arguments.analysis_memory_budget_bytes,
            )
            ir_wav_format = arguments.ir_wav_format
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
        destination = _destination(arguments.output, not arguments.no_wav, ir_wav_format)
        _directory_chain(destination.parent)
        measurement_arguments = {}
        if mode == "measure":
            measurement_arguments = _selected_calibration(arguments, setup)
            measurement_arguments["repetitions"] = arguments.repetitions
        excitation, provenance, warnings = _excitation(arguments, selection.sample_rate_hz)
    except (ValueError, TypeError, OSError, MemoryError, RecursionError) as error:
        _print_json(
            {"status": "input_error", "error_type": type(error).__name__, "message": str(error)},
            error=True,
        )
        return 2
    try:
        result = run_measurement(
            destination,
            excitation,
            inventory,
            selection,
            mode=mode,
            setup=setup,
            acquisition_config=acquisition_config,
            inverse_config=inverse_config,
            enable_asio=arguments.enable_asio,
            wav=not arguments.no_wav,
            ir_wav_format=ir_wav_format,
            excitation_provenance=provenance,
            progress=lambda event: _print_json({"progress": event}, error=True),
            **measurement_arguments,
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
    # APIが失敗を索引へ保存した場合も、原保存／最終保存／派生保存・backend不成立は1。
    # 取得層が返したinvalidや解析失敗は3。中断は保存中でも3を維持する。
    failure = report.get("failure")
    backend_failed = failure is not None and failure["error_type"] == "AudioBackendError"
    save_failed = any(
        reason.startswith(("save_raw:", "save_result:", "save_delay_analysis:"))
        for reason in result.reasons
    )
    if result.status != "cancelled" and (save_failed or backend_failed):
        return 1
    return 0 if result.status == "completed" else 3
