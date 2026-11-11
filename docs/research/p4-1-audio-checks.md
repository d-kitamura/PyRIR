# P4.1 — 音声機器照会のソフトウェア確認

更新: 2026-11-11（Asia/Tokyo）。D034。[公開APIと配布物](p4-1-audio-sources.md)の確認と、製品の試験・実機確認を分けて記録する。

## 試験の境界

P4.1の範囲は列挙、明示した入出力条件の個別照会、任意の未開始duplex open/closeとJSON診断。録再開始、欠損、電気的ループバックや音響伝搬の測定を行う段階ではない。

公開sounddevice APIを模したbackendを使い、正しい引数と状態遷移を独立して観測する。既存のIR数値許容差を機器の成立判定に転用せず、ソフトの宣言と実機の確認を分ける。

| 試験 | 確認した内容 |
| --- | --- |
| `test_audio_devices.py` 90件 | 入力型・有限値、明示IDとch、ASIO selector／1ch、非ASIO prefix／明示stream数、WASAPI flag、同一host制約、古い一覧・破損、取得不能情報、個別形式とduplexを分離した失敗、close保証、開始API不使用、ASIO初期化時点、実行環境 |
| `test_audio_cli.py` 26件 | CLIの設定引渡し、必要引数、optional依存エラー、UTF-8保存／ASCII互換標準出力、既存ファイル保護、JSON上限・重複キー・非有限値・schema・指紋、失敗結果と終了値、ヘルプだけでは音声初期化しないこと |
| 既存の試験 | 数値コア・保存・再解析・CLI・静的描画の回帰を維持。新しい音声依存がこれらの処理を開始時に初期化しないことを確認 |

個別照会の両方向が成功してもduplex openが失敗する例、属性取得に失敗してもcloseする例、close自体の失敗、openが返すレート不一致を試験した。Windows driverや実デバイスを模擬して妥当性を証明したという意味ではない。

レビューではASIOの現在の環境変数とimport時点の要求を混同する初稿を修正した。`asio_requested`（現在）、`asio_requested_at_load`（既知のimport時状態・不明はnull）、`asio_available`（列挙）を分ける。import後の変数追加・削除、外部で先にimportした場合を回帰試験へ追加した。PortAudioのreloadは行わない。

## 依存とローカル確認

sounddevice 0.5.6、CFFI 2.1.1、pycparser 3.12をaudio extra／audio lock／dev lockへ追加。uv 0.13.5で解決し、元からある依存版とbase／plot lockは維持した。Python依存のハッシュ付き導入、Windows CPython 3.12 amd64用wheelの取得・hash検査、`pip check`は成功。

クラウドLinuxにはPortAudio共有ライブラリがなく、実際の`python -m pyrir audio devices`は終了1・`AudioBackendError`・`PortAudio library not found`を返した。機器0件の成功へ変換していない。sudo／環境のscoped package helperは利用できず、環境設定の再公開や独自DLLの配置は行っていない。この環境で実backend列挙成功とは記録しない。

ローカルのRuff検査・整形、API/CLI関連132件（既存CLI16件を含む）は通過。sdist経由のwheelをビルド・強制導入し、isolated importがsite-packagesを指し、sounddeviceが未importであることを確認。そのwheelに対する全1,089ケースは1,088成功・Windows junction専用1件対象外（45.43秒）。確認後は開発用editableへ戻した。

## CIとWindows 11実機

CIはLinuxでPortAudioのOSパッケージを導入し、Windowsではsounddevice同梱DLLを使う。ビルドしたwheelの`audio devices`を実際に起動し、WindowsではASIO要求付きの別プロセスも実行する。列挙の成功とデバイスの有無を分け、全二重streamを開いたり録再したりする試験にはしない。CI結果は以下の通り。

ユーザーのWindows 11＋URX44V／AG03／LiveTrak L-8の実機は全て未検証。[実行手順](../audio-devices.md)に従って利用者が一覧・設定照会JSONとメーカーdriver版・端子対応を保存する。結果に応じて[対応表](../audio-support-matrix.md)へ範囲を限定して追記する。個別形式／未開始openの成功を、共通クロック・連続取得・物理的精度の確認済みへ昇格させない。


## CIの確定結果

[CI 42999228672](https://github.com/d-kitamura/PyRIR/actions/runs/42999228672)、対象コミット`93d4dde34ec50fa3406168d9d22a097507453188`は両OSで全ステップ成功。固定Python依存導入、Ruff、sdist/wheel、wheel導入、依存整合、製品CLIによるbackend列挙、全1,089ケースを実行した。

| 環境 | 全試験 | 製品CLIから確認した実backend |
| --- | --- | --- |
| Ubuntu 24.04 / Python 3.12.14 | 1,088成功、Windows junction専用1件対象外、35.58秒 | PortAudio版整数1246720、V19.6.0-devel、revision `396fe4b6699ae929d3a685b3ef8a7e97396139a4`。host APIはALSA／OSS、デバイス0件 |
| Windows Server 2025 / Python 3.12.10 | 1,088成功、POSIX named pipe専用1件対象外、59.38秒 | PortAudio版整数1246976、V19.7.0-devel、revision unknown。通常時はMME／DirectSound／WASAPI／WDM-KS、ASIO要求時はASIOも列挙。いずれもデバイス0件 |

Windowsでは`asio_requested`／`asio_requested_at_load`／`asio_available`が通常時すべてfalse、`--enable-asio`時すべてtrueだった。別プロセスで切替要求を評価し、既存backendをreloadしていない。実際にCLIが成功したことと、機器driver・stream open・録再・共通クロックの実機確認を分ける。これらのnative照会はstreamを開いていない。
