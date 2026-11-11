# 初代Volt 4のWindows 11照会記録

更新: 2026-11-11（Asia/Tokyo）。ユーザーが自宅PCで実行した診断JSONの確認。クラウドから実機を操作した結果ではない。

## 一覧取得

- ユーザー申告: [初回手順](../volt4-first-run.md)をすべて問題なく実行。機器は初代UNIVERSAL AUDIO Volt 4（Gen 1）。
- 添付ファイル: `volt4-devices-01.json`、29,459 bytes。
- SHA-256: `4feccef215bb7992db42346ed85ade95227cdce757caa92f7ea6d60c5cb1aeb5`。
- JSONの取得日時: `2026-11-11T12:21:32.767545Z`（日本時間21:21:32）。
- `AudioInventory.from_dict`とCLIの厳密な一覧loaderで、schema・項目・catalog fingerprintの整合をオフライン検査し、正常に読めた。
- 元JSONはチャットの添付として受領し、リポジトリには測定候補に必要な情報を以下へ抜粋する。

| 項目 | JSONの報告値 |
| --- | --- |
| OS | `Windows-11-10.0.26300-SP0` |
| Python | CPython 3.12.10、machine `AMD64` |
| PyRIR / sounddevice | `0.1.0.dev0` / `0.5.6` |
| PortAudio | `1246976`、`PortAudio V19.7.0-devel, revision unknown` |
| ASIOの現在要求 / import時要求 / 列挙可用性 | すべて `true` |
| ASIO host API | ID `2`、名前 `ASIO` |
| ASIOデバイス | ID `24`、名前 `Universal Audio Volt`、入力・出力とも同じentry |
| 報告最大チャンネル数 | 入力4、出力4 |
| ASIOの報告既定レート | `44100.0` Hz |
| メーカードライバ名・版、物理端子名、物理クロック | `null`、この照会からは取得できない |

host API・デバイスIDは今回の一覧での値であり、再接続や構成変更後も不変とはしない。`44100.0` Hzは報告既定値であり、48 kHzの可否や利用可能な全レートを表さない。WASAPI側のVolt entryは既定192 kHzを報告しているが、ASIOの48 kHz照会のためにWindowsの既定形式を変更する指示はしない。
PortAudioの版はメーカーのASIOドライバ版ではない。機器世代はユーザー申告に基づき、汎用名`Universal Audio Volt`だけから判定したものではない。

## 確認できた範囲と次の試験

**Windows 11実機での一覧取得とASIOの4入力／4出力の列挙を確認した。** 個別形式の対応、全二重open、実録再、物理クロック、端子との対応、往復遅延は未確認。JSON中の既定latency値を実測遅延と扱わない。

次は[初回手順§6](../volt4-first-run.md#6-一覧確認後に48-khzの形式を照会する)のコマンドで、同じASIO entryの論理入力1・出力1、48 kHz、float32を個別照会する。ASIO selectorは両方向`0`、アプリ側は各1ch。選択chと実端子の対応は後続の実機試験で確認する。コマンドの引数と保存一覧に対する選択はオフライン検査済みだが、実機での形式照会結果はまだ受領していない。

この段階では`--probe-duplex`を付けず、ストリームを開かない。個別照会が通った後、必要に応じて同一機器・共通クロックの接続根拠を申告した未開始openを別途確認する。録再取得層のP4.2は別依頼で進める。
