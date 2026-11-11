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

## 一覧取得時点の確認範囲

**Windows 11実機での一覧取得とASIOの4入力／4出力の列挙を確認した。** 個別形式の対応、全二重open、実録再、物理クロック、端子との対応、往復遅延は未確認。JSON中の既定latency値を実測遅延と扱わない。

次は[初回手順§6](../volt4-first-run.md#6-一覧確認後に48-khzの形式を照会する)のコマンドで、同じASIO entryの論理入力1・出力1、48 kHz、float32を個別照会する。ASIO selectorは両方向`0`、アプリ側は各1ch。選択chと実端子の対応は後続の実機試験で確認する。コマンドの引数と保存一覧に対する選択はオフライン検査済みだが、実機での形式照会結果はまだ受領していない。

この段階では`--probe-duplex`を付けず、ストリームを開かない。個別照会が通った後、必要に応じて同一機器・共通クロックの接続根拠を申告した未開始openを別途確認する。録再取得層のP4.2は別依頼で進める。

## 48 kHzの個別形式照会

ユーザーから`volt4-check-01.json`（32,865 bytes）を受領。SHA-256は`5134531f44c82c5a61649df261bfc87db80cb2db891c82dda391ad6ab2805cb5`。埋込一覧の取得日時は`2026-11-11T12:29:14.103260Z`（日本時間21:29:14）。これは一覧照会の時刻であり、完了時刻ではない。

重複キー・非有限定数を拒否してJSONを読み、埋込一覧を`AudioInventory.from_dict`、選択を`AudioSelection`で検査した。埋込一覧の指紋は先の一覧と一致し、選択から計算したtransportと診断値も一致した。結果JSON全体の公開loaderがあるという意味ではない。

| 項目 | 受領JSONの結果 |
| --- | --- |
| 選択 | ASIO host API `2`、入力／出力device `24`、論理入力1／出力1 |
| 形式 | 48,000 Hz、float32、アプリ側は入力1ch／出力1ch、ASIO selectorは各0 |
| 個別入力／出力 | どちらも`passed`、エラー情報はすべて`null` |
| 全体 | `status: passed` |
| 全二重open | `not_requested`、`stream_started: false` |
| クロック申告・実測 | `clock_status: unknown`、`physical_clock_verified: false` |
| 実録再 | `streaming_verified: false` |

**この構成で48 kHz／float32の入力と出力の個別形式照会が成功した。** 未申告・未実施の項目がunknown／falseなのは想定どおり。物理端子の対応、全二重open、実録再、共通クロックの実測、往復遅延はまだ未確認。

次は[初回手順§7](../volt4-first-run.md#7-録再を始めず入出力を同時に開く)に従い、同じ初代Volt 4のASIO入出力を使う接続を申告して未開始の全二重openを確認する。申告文はユーザーの機器・接続の説明に基づく案内であり、この受領JSONに申告が含まれていたと扱わない。成功しても録再・物理クロックの実測保証にはしない。

## 全二重open再試行時の一覧不一致

ユーザーはDiscordで通話中に§7を実行し、作成された`volt4-duplex-01.json`を削除して再試行したと報告した。再試行時の表示は`status: input_error`、`error_type: AudioConfigurationError`、`message: audio catalog changed; enumerate again and explicitly reselect devices`。最初のJSONは未受領のため、初回のopen成否は不明。失敗結果もJSONに保存されるので、ファイル作成だけでは成功としない。

コードを確認すると、指紋は全host APIと全デバイスの記述から作り、既定レート・API報告遅延・既定デバイス等も比較する。日時は比較対象ではない。このエラーは形式照会・openより前に発生し、削除した出力JSONは比較に使わない。

元一覧のASIO既定レートは44.1 kHz、open要求は48 kHzだった。初回openに伴う報告値変更、Discord等の影響、選択していないデバイスの記述変更が候補になるが、実際の差分は新しい一覧を受領するまで不明。同じ例外だけから競合・機器故障・ユーザー操作ミスとは判定しない。

次は[初回手順§8](../volt4-first-run.md#8-audio-catalog-changedで止まった場合)で音声アプリを終了して`volt4-devices-02.json`を採取し、旧一覧との比較・ID再確認後に新しい出力名で再試行する。既存の48 kHz個別形式照会成功は保持し、全二重open・実録再は引き続き未確認。コード・照合方針は変更していない。

## 再取得した一覧02の差分

ユーザーから`volt4-devices-02.json`（29,453 bytes）を受領した。SHA-256は`dd617e73f08b91abdbcbc79241cde26139e07b9787f50fb8823deff1e41a66ad`、取得日時は`2026-11-11T12:38:45.153162Z`（日本時間21:38:45）。CLIの厳密loaderでschema・指紋を検査して正常に読み込めた。指紋は`fb89351dbb5f000ab3ea20b089a55edb601c02059bf31dfa209fee28b758befe`へ変わっている。

位置ごとの差分に加え、host APIと一意な名前を対応させて並び順と設定の変化を区別した。この対応付けは診断用であり、製品の自動再選択へ導入したものではない。

| 項目 | 一覧01から02への変化 |
| --- | --- |
| ASIO host API／device | `2`／`24`のまま。`Universal Audio Volt`、最大4入力／4出力も同じ |
| ASIOの報告既定レート | 44,100 Hzのまま。以前挙げた「ASIOの既定レート変更」はこの差分では観測されなかった |
| ASIOのhigh入力／出力latency | 各`0.18575963718820862`秒から各`0.046439909297052155`秒へ変更。low値は同じ。実測往復遅延ではない |
| WASAPIのVolt入力／出力4 entry | 報告既定レートが192,000 Hzから48,000 Hzへ変更。名前に対応するIDも並び替わった |
| MME／DirectSound／WASAPI／WDM-KS | 一部entryの順序が変化。WDM-KSの対応する4 entryでも報告既定レートが192,000 Hzから48,000 Hzへ変更 |
| WASAPI／WDM-KSの既定入出力 | 並び替えに対応してIDが変更。名前で追うと同じ既定入力／出力を指す |

旧一覧と現在の一覧の不一致を確認した。Discordの使用、最初のopen、その他の設定変更のどれが変化を起こしたかは、この差分だけでは確定できない。削除された初回open結果の成否も不明のまま。

新一覧のASIO host `2`／device `24`を明示的に再確認し、同じ入力1／出力1・48 kHz／float32で未開始openを再試行するコマンドを[初回手順§8](../volt4-first-run.md#8-audio-catalog-changedで止まった場合)へ追記した。参照一覧は`volt4-devices-02.json`、出力名は`volt4-duplex-02.json`。引数と選択はオフライン検証済み。実機での再試行結果はまだ受領していない。

## 全二重open／closeの成功（再試行02）

ユーザーから`volt4-duplex-02.json`（32,937 bytes）を受領した。SHA-256は`2e117187643b4e9e7253b2f73ca2a3066bf93d10c79c7b03f130e840b12688fd`。埋込一覧の取得日時は`2026-11-11T12:42:25.172449Z`（日本時間21:42:25）であり、open完了時刻とは区別する。

重複キー・非有限定数を拒否してJSONを読み、埋込一覧のschema・指紋、選択、選択から求めたtransportとの整合をオフラインで確認した。埋込一覧の指紋は`volt4-devices-02.json`と一致し、今回の再試行では一覧照合を通過した。

| 項目 | 受領JSONの結果 |
| --- | --- |
| 構成 | Windows 11、初代Volt 4、ASIO host `2`／device `24`、論理入力1／出力1、float32 |
| 個別入力／出力、全体 | すべて`passed` |
| 全二重open | `duplex_probe.status: passed`、`error: null` |
| close | `close_error: null` |
| streamの報告レート | `48000.0` Hz、要求と一致 |
| 稼働状態／開始 | `active: false`、`stream_started: false` |
| API報告入力latency | `0.04416666666666667`秒（約44.167 ms） |
| API報告出力latency | `0.0505`秒（50.5 ms） |
| クロック構成の申告 | `USB接続した1台の初代Volt 4のASIO入力と出力を使用`、`clock_status: declared` |
| 物理クロック／実録再の検証 | `physical_clock_verified: false`、`streaming_verified: false` |

**今回の構成でP4.1の一覧取得・個別形式照会・未開始全二重open／closeの確認を完了した。** 未開始のため実録再は未検証のままで正常。latency値はAPI報告であり、実測往復遅延や校正値として利用しない。構成の申告を物理同期の実測保証へ読み替えない。

メーカードライバの実版、端子と論理chの対応、連続録再・欠損・遅延の安定性、電気的ループバックの実測は後続で記録・検証する。ASIO以外や別チャンネル・レートへの一般化はしない。以前のDiscord使用との因果や削除された初回openの成否は不明のまま保持する。

次の実装工程は別依頼のP4.2（録再取得層、開始・停止・キャンセル・タイムアウト・切断・欠損の扱い）。追加のP4.1コマンドの実行は現時点で求めない。今回の作業は受領診断の検証・記録で、製品コード・依存は変更していない。
