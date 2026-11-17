"""音声機器の照会・有限長録再CLI。ヘルプだけではPortAudioを初期化しない。"""

import argparse
import json
import sys
from pathlib import Path

_MAX_INVENTORY_BYTES = 4 * 2**20


def install_parser(commands: argparse._SubParsersAction) -> None:
    """照会と、明示した単発録再・校正・音響測定のコマンドを加える。"""
    audio = commands.add_parser("audio", help="音声機器の照会・有限長録再・校正・音響測定")
    actions = audio.add_subparsers(dest="audio_command", required=True)
    devices = actions.add_parser(
        "devices", help="host API・デバイス・チャンネル数を列挙してJSONへ記録"
    )
    check = actions.add_parser(
        "check",
        help="保存した一覧と明示した入出力設定を照合",
        description=(
            "一覧のIDと入出力チャンネルを明示します。個別の形式照会は録再の保証では"
            "ありません。--probe-duplexを指定した場合だけ、未開始の全二重streamを"
            "開いて閉じます。機器を占有・再設定する場合があるため他アプリを閉じてください。"
        ),
        epilog=(
            "終了コード: 0=要求した照会を完了、1=backend/出力保存エラー、"
            "2=入力・設定エラー、3=対応照会または全二重openの失敗。"
            "成功でも実録再・共通クロック・物理的遅延の確認済みとはなりません。"
        ),
    )
    add_selection_arguments(check)
    check.add_argument(
        "--probe-duplex",
        action="store_true",
        help="未開始の全二重streamを開いて閉じる。既定off。clock-evidenceの申告が必要",
    )
    for command in (devices, check):
        command.add_argument(
            "--enable-asio",
            action="store_true",
            help="WindowsのASIO対応DLLを最初のsounddevice import前に要求（既定は要求しない）",
        )
        command.add_argument(
            "--output", help="診断JSONを新しいUTF-8ファイルへ保存。既存ファイルは上書きしない"
        )

    from pyrir._acquisition_cli import install_parser as install_acquisition_parser

    install_acquisition_parser(actions)
    from pyrir._loopback_cli import install_parser as install_loopback_parser

    install_loopback_parser(actions)
    from pyrir._measurement_cli import install_parser as install_measurement_parser

    install_measurement_parser(actions)


def add_selection_arguments(
    parser: argparse.ArgumentParser, *, clock_required: bool = False
) -> None:
    """照会と録再でID・ch・host modeの意味を共通に保つ。"""
    parser.add_argument(
        "--inventory",
        required=True,
        help="audio devices --outputで保存したUTF-8 JSON一覧。古いIDの誤選択を照合",
    )
    for name, description in (
        ("host-api", "一覧にあるhost APIの0始まりID。別APIへ自動変更しない"),
        ("input-device", "一覧にある入力デバイスの0始まりID"),
        ("output-device", "一覧にある出力デバイスの0始まりID。同じ機器の入出力を選ぶ"),
        ("input-channel", "選択入力チャンネル（1始まり）。実機端子との対応は別途確認"),
        ("output-channel", "選択出力チャンネル（1始まり）。実機端子との対応は別途確認"),
    ):
        parser.add_argument(f"--{name}", type=int, required=True, help=description)
    parser.add_argument(
        "--sample-rate",
        type=float,
        default=48_000.0,
        help="要求レートHz（有限の正値、既定48000）。別レートへ自動変更しない",
    )
    parser.add_argument(
        "--wasapi-mode",
        choices=("shared", "exclusive"),
        help="WASAPIなら共有／排他を明示。他host APIでは指定しない。自動レート変換はoff",
    )
    for direction in ("input", "output"):
        parser.add_argument(
            f"--{direction}-stream-channels",
            type=int,
            help=(
                "実際に開くチャンネル数。非ASIOは省略時に選択ch番号まで、"
                "明示値は選択ch以上・デバイス上限以下。ASIOは1のみ"
            ),
        )
    parser.add_argument(
        "--clock-evidence",
        required=clock_required,
        help="同一インターフェース・同一ドライバ・共通クロックである根拠の利用者申告",
    )


def _print_json(value: object, *, error: bool = False) -> None:
    # Windowsで標準出力を別プログラムへ渡す場合も文字コードに依存させない。
    print(
        json.dumps(value, ensure_ascii=True, allow_nan=False, indent=2),
        file=sys.stderr if error else sys.stdout,
    )


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"nonfinite JSON value: {value}")


def _load_inventory(path):
    from pyrir.audio_devices import AudioInventory

    with Path(path).open("rb") as source:
        payload = source.read(_MAX_INVENTORY_BYTES + 1)
    if len(payload) > _MAX_INVENTORY_BYTES:
        raise ValueError("inventory JSON exceeds 4 MiB")
    data = json.loads(
        payload.decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_invalid_constant,
    )
    return AudioInventory.from_dict(data)


def dispatch(arguments: argparse.Namespace) -> int:
    """CLIの選択だけをAPIへ渡す。照会結果と、実機の検証状態を混同しない。"""
    if arguments.audio_command == "acquire":
        from pyrir._acquisition_cli import dispatch as dispatch_acquisition

        return dispatch_acquisition(arguments)
    if arguments.audio_command in ("calibrate", "calibration-info"):
        from pyrir._loopback_cli import dispatch as dispatch_loopback

        return dispatch_loopback(arguments)
    if arguments.audio_command in ("level-check", "measure", "measurement-info"):
        from pyrir._measurement_cli import dispatch as dispatch_measurement

        return dispatch_measurement(arguments)

    from pyrir.audio_devices import (
        AudioBackendError,
        AudioSelection,
        check_audio_configuration,
        discover_audio_devices,
    )

    try:
        if arguments.audio_command == "devices":
            result = discover_audio_devices(enable_asio=arguments.enable_asio)
            code = 0
        else:
            inventory = _load_inventory(arguments.inventory)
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
            result = check_audio_configuration(
                inventory,
                selection,
                probe_duplex=arguments.probe_duplex,
                enable_asio=arguments.enable_asio,
            )
            code = 0 if result.status == "passed" else 3
        report = result.to_dict()
    except AudioBackendError as exc:
        _print_json(
            {"status": "backend_error", "error_type": type(exc).__name__, "message": str(exc)},
            error=True,
        )
        return 1
    except (ValueError, TypeError, OSError, RecursionError) as exc:
        _print_json(
            {"status": "input_error", "error_type": type(exc).__name__, "message": str(exc)},
            error=True,
        )
        return 2
    if arguments.output is not None:
        try:
            # 本文を先に確定する。排他的作成なので既存の一覧や診断を置換しない。
            text = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
            with Path(arguments.output).open("x", encoding="utf-8", newline="\n") as target:
                target.write(text)
        except (OSError, ValueError) as exc:
            _print_json(
                {"status": "output_error", "error_type": type(exc).__name__, "message": str(exc)},
                error=True,
            )
            return 1
    _print_json(report)
    return code
