"""保存正本の確認・再解析と、明示的な音声機器操作のCLI。

解析条件の検査・計算はAPIへ委ねる。未指定の設定は保存された値を引き継ぎ、
現在のConfigの既定値によって過去の解析条件を置換しない。
"""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict

from pyrir.storage import load_bundle


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pyrir",
        description="PyRIR: 正本の確認・再解析、音声機器の照会と有限長録再。",
        epilog=(
            "audio acquire/calibrate/level-check/measureは実際に励振を再生して録音します。"
            "設定の根拠はdocs/parameter-guide.mdを参照。"
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)
    from pyrir._audio_cli import install_parser

    install_parser(commands)
    commands.add_parser("gui", help="PyRIRのデスクトップ測定画面を開く（GUI依存が必要）")
    inspect = commands.add_parser("inspect", help="正本を検査し、結果IDと種類をJSONで表示")
    inspect.add_argument("input", help="保存済み正本フォルダー")
    assess = commands.add_parser(
        "assess-loopback",
        help="保存した電気ループバック全試行から代表遅延候補を判定し、新しい正本へ保存",
        description="入力の校正recordを指定します。元の録音・全試行・全体の統計も保存します。",
        epilog="終了コード0は判定結果の保存成功です。補正への利用可否はstatusで確認します。",
    )
    assess.add_argument("input", help="校正を含む正本フォルダー")
    assess.add_argument("output", help="新しい保存先")
    assess.add_argument("--record", required=True, help="評価対象のloopback_calibrationのID")
    assess.add_argument("--no-wav", action="store_true", help="交換用WAVの書出しを省略")
    analyze = commands.add_parser(
        "reanalyze",
        help="結果IDを指定して再解析し、新しい正本フォルダーへ保存",
        description=(
            "未指定の条件は選択した結果の保存値を引き継ぎます。"
            "元の入力・結果を保持し、計算結果と比較情報を追加します。"
        ),
        epilog=(
            "終了コード: 0=正本保存成功（WAV警告は別記）、1=保存失敗、"
            "2=入力・設定・読込エラー、3=計算失敗を正本へ記録済み。"
            "②のループバック遅延を除去するWAV変換は未実装です。"
        ),
    )
    analyze.add_argument("input", help="保存済み正本フォルダー")
    analyze.add_argument("output", help="新しい保存先（既存のファイル・フォルダーは上書き不可）")
    analyze.add_argument("--record", required=True, help="再解析する結果ID。inspectで確認")
    analyze.add_argument(
        "--inverse-mode",
        choices=("reuse_inverse", "redesign_inverse"),
        default="reuse_inverse",
        help="reuse_inverse（既定）=保存qを再適用、redesign_inverse=保存実励振からqを再設計",
    )
    inverse = analyze.add_argument_group("逆フィルタ（redesign_inverseのみ）")
    inverse.add_argument(
        "--regularization-alpha",
        type=float,
        help="正則化係数α（正値）。増加は安定化と逆補正の偏りを増やす。未指定は保存値",
    )
    inverse.add_argument(
        "--memory-budget-bytes",
        type=int,
        help="計算の作業領域予算byte（正整数）。読込予算とは別。未指定は保存値",
    )
    window = analyze.add_argument_group("切出し・窓（該当する派生結果がある場合）")
    window.add_argument(
        "--start-lag-samples",
        type=int,
        help="切出し開始の整数ラグ標本（含む）。短縮すると早期応答を失う。未指定は保存値",
    )
    window.add_argument(
        "--stop-lag-samples",
        type=int,
        help="切出し終了の整数ラグ標本（含まない）。延長は残響・雑音を含む。未指定は保存値",
    )
    window.add_argument(
        "--taper-alpha",
        type=float,
        help="対称Tukey窓の割合[0,1]。0=矩形、1=Hann。増加は応答も変える。未指定は保存値",
    )
    spectrum = analyze.add_argument_group("周波数応答（該当する派生結果がある場合）")
    spectrum.add_argument(
        "--fft-length",
        type=int,
        help="FFT標本数（窓列の長さ以上）。増加は格子を細かくするが測定分解能を増やさない",
    )
    spectrum.add_argument(
        "--phase-min-magnitude",
        type=float,
        help="位相を定義する振幅閾値（0以上）。増加は低振幅の位相を未定義にする",
    )
    delay = analyze.add_argument_group("IR主ピーク遅延（該当する派生結果がある場合）")
    delay.add_argument(
        "--search-start-s",
        type=float,
        help="遅延探索開始秒。範囲外のピークは選ばない。未指定は保存値",
    )
    delay.add_argument(
        "--search-stop-s",
        type=float,
        help="遅延探索終了秒。広げると強い反射を選ぶ場合がある。未指定は保存値",
    )
    analyze.add_argument(
        "--calibration-record",
        help="補正に使う同じ正本内の校正または代表候補のrecord ID。補正結果の再解析時に指定",
    )
    analyze.add_argument(
        "--no-wav", action="store_true", help="交換用WAVを保存しない（既定は保存）"
    )
    analyze.add_argument(
        "--ir-wav-format",
        choices=("full", "lag_zero"),
        default="full",
        help=(
            "full（既定）=全長IR。lag_zero=インパルス応答の計算で発生する遅延を除去して"
            "wavファイルを保存します。このオプションを選択しても、"
            "入出力システムのループバック遅延は残ります。"
        ),
    )
    for command in (inspect, assess, analyze):
        command.add_argument(
            "--load-memory-budget-bytes",
            type=int,
            default=4 * 2**30,
            help="正本読込の予算byte（既定4 GiB、固有配列payloadの2倍を見積る）",
        )
    return parser


def _json(value: object, *, error: bool = False) -> None:
    # リダイレクト先のWindows文字コードに依存せず、JSONとして日本語を復元可能にする。
    print(
        json.dumps(value, ensure_ascii=True, allow_nan=False, indent=2),
        file=sys.stderr if error else sys.stdout,
    )


def _overrides(arguments: argparse.Namespace, names: tuple[str, ...]) -> dict | None:
    specified = {
        name: getattr(arguments, name) for name in names if getattr(arguments, name) is not None
    }
    return specified or None


def _inspect(bundle) -> None:
    root_ids = set(bundle.manifest["roots"])
    _json(
        {
            "path": str(bundle.path),
            "bundle_id": bundle.bundle_id,
            "schema_version": bundle.manifest["schema_version"],
            "records": [
                {"id": record["id"], "kind": record["kind"], "root": record["id"] in root_ids}
                for record in bundle.manifest["records"]
            ],
            "warnings": [asdict(warning) for warning in bundle.warnings],
        }
    )


def _assess_loopback(arguments, bundle) -> int:
    """入力校正を親に持つ判定を追記し、移入した原recordのIDと取得情報を保持する。"""
    from datetime import UTC, datetime

    from pyrir.calibration import LoopbackCalibration
    from pyrir.calibration_policy import assess_existing_loopback
    from pyrir.storage import RecordMetadata, _current_producer, save_derived_bundle

    try:
        calibration = bundle.records.get(arguments.record)
        if not isinstance(calibration, LoopbackCalibration):
            raise ValueError("--record must select a saved LoopbackCalibration")
        assessment = assess_existing_loopback(calibration)
    except (ValueError, TypeError, MemoryError) as error:
        _json({"status": "input_error", "message": str(error)}, error=True)
        return 2

    provenance = {
        "origin": "computed",
        "processed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "software": _current_producer(),
        "source_bundle_id": bundle.bundle_id,
        "source_record_id": arguments.record,
    }
    try:
        saved = save_derived_bundle(
            arguments.output,
            bundle,
            (assessment,),
            metadata=(RecordMetadata(assessment, provenance),),
            wav=not arguments.no_wav,
        )
    except (ValueError, TypeError, OSError, MemoryError) as error:
        _json({"status": "save_error", "message": str(error)}, error=True)
        return 1
    _json(
        {
            "path": str(saved.path),
            "bundle_id": saved.bundle_id,
            "assessment_record_id": saved.root_ids[-1],
            "status": assessment.status,
            "method_version": assessment.method_version,
            "reasons": assessment.reasons,
            "notices": assessment.notices,
            "strict_status": calibration.status,
            "strict_range_samples": calibration.range_samples,
            "representative_samples": assessment.representative_samples,
            "representative_trial_ids": assessment.representative_trial_ids,
            "nonrepresentative_trial_ids": assessment.nonrepresentative_trial_ids,
            "additional_trials": assessment.additional_trials,
            "warnings": [asdict(warning) for warning in saved.warnings],
            "source_warnings": [asdict(warning) for warning in bundle.warnings],
        }
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """コマンド終了コードを返す。KeyboardInterruptや内部実装エラーを成功へ変換しない。"""
    arguments = _parser().parse_args(argv)
    if arguments.command == "gui":
        from pyrir.gui import main as gui_main

        return gui_main()
    if arguments.command == "audio":
        from pyrir._audio_cli import dispatch

        return dispatch(arguments)
    try:
        bundle = load_bundle(
            arguments.input, memory_budget_bytes=arguments.load_memory_budget_bytes
        )
    except (ValueError, TypeError, OSError, MemoryError) as error:
        _json(
            {"status": "input_error", "error_type": type(error).__name__, "message": str(error)},
            error=True,
        )
        return 2
    if arguments.command == "inspect":
        _inspect(bundle)
        return 0

    if arguments.command == "assess-loopback":
        return _assess_loopback(arguments, bundle)

    from pyrir.reanalysis import reanalyze

    try:
        result = reanalyze(
            bundle,
            arguments.record,
            inverse_mode=arguments.inverse_mode,
            inverse_config=_overrides(arguments, ("regularization_alpha", "memory_budget_bytes")),
            window_config=_overrides(
                arguments, ("start_lag_samples", "stop_lag_samples", "taper_alpha")
            ),
            spectrum_config=_overrides(arguments, ("fft_length", "phase_min_magnitude")),
            delay_config=_overrides(arguments, ("search_start_s", "search_stop_s")),
            calibration_record_id=arguments.calibration_record,
        )
    except (ValueError, TypeError, KeyError) as error:
        _json(
            {"status": "input_error", "error_type": type(error).__name__, "message": str(error)},
            error=True,
        )
        return 2
    try:
        saved = result.save(
            arguments.output, wav=not arguments.no_wav, ir_wav_format=arguments.ir_wav_format
        )
    except (ValueError, TypeError, OSError, MemoryError) as error:
        _json(
            {"status": "save_error", "error_type": type(error).__name__, "message": str(error)},
            error=True,
        )
        return 1
    failure = result.run.failure
    _json(
        {
            "path": str(saved.path),
            "bundle_id": saved.bundle_id,
            "status": result.run.status,
            "outputs": [type(output).__name__ for output in result.run.outputs],
            "comparisons": result.run.comparisons,
            "failure": None
            if failure is None
            else {
                "operation": failure.operation,
                "error_type": failure.error_type,
                "message": failure.message,
            },
            "source_warnings": [asdict(warning) for warning in bundle.warnings],
            "warnings": [asdict(warning) for warning in saved.warnings],
        }
    )
    return 0 if failure is None else 3
