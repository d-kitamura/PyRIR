# 初代Volt 4とWindows 11での初回導入

更新: 2026-11-11（Asia/Tokyo）。ユーザーの自宅デスクトップPCはPython 3.13が既に導入されており、初代UNIVERSAL AUDIO Volt 4（Gen 2ではない）で試す。Windows 11 x64を前提にする。目的はP4.1のデバイス一覧取得・個別形式照会・未開始全二重open／closeで、録再・物理同期・測定精度はまだ確認しない。

## 1. Volt 4の公式ドライバと接続

[UA公式のWindows ASIOドライバ案内](https://help.uaudio.com/hc/en-us/articles/54032985528212-How-to-Install-the-Volt-ASIO-Driver-for-Windows)は全Voltモデルを対象としている。記事内の直接ダウンロードを利用し、ZIPを展開して中のインストーラを画面の指示に従って実行する。再起動を求められた場合は再起動する。既に公式ASIOドライバで使っている場合は再導入を前提にしない。

[公式の直接配布先](https://www.uaudio.com/apps/volt-control/win/installer)の確認時ファイル名は`Volt_Control_1_3_0_88_Win.zip`。これは配布パッケージ名であり、実ドライバの版と断定しない。インストーラをこのクラウドで実行したという意味でもない。
[UA Connectの公式手順](https://help.uaudio.com/hc/en-us/articles/4409233546644-UA-Connect-with-Volt-Interfaces)には初代向けの案内もある。既に使っている場合はそちらからドライバを導入できる。Gen 2／Max／876向けのUAD Console設定を初代へ転用しない。

Volt 4をUSBデータケーブルでPCへ接続し、背面電源を入れる。給電条件は[初代Volt 4の公式マニュアル](https://help.uaudio.com/hc/en-us/articles/8588391492372-Volt-4-Hardware-Manual)に従う。今回の一覧取得ではマイク・スピーカー・電気ループバックの配線は必要ない。

## 2. Python 3.12を追加する

現在のPyRIRは`>=3.12,<3.13`を対象とする。既存の3.13は残し、Windows CIで確認した**Python 3.12.10の64-bit版**を並行して導入する。

[Python公式3.12.10ページ](https://www.python.org/downloads/release/python-31210/)の「Windows installer (64-bit)」を使う。[公式インストーラ直リンク](https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe)も同じ配布物を指す。通常のInstall Nowで導入し、Python Launcher（py）とpipを使用できる状態にする。既存のPython 3.13を削除したり、PATHの既定Pythonを切り替えたりする必要はない。

インストール後、新しいPowerShellを開いて確認する。

```powershell
py -3.12 --version
py -3.12 -c "import struct; print(struct.calcsize('P') * 8)"
```

それぞれ`Python 3.12.10`と`64`が出れば次へ進む。`py`や3.12が見つからなければ、そのエラーを共有し、3.13で代用して先へ進めない。3.12.10を3.12系列の最新セキュリティ版とは呼ばず、ここではWindows公式インストーラとCIで確認した版として指定する。

## 3. PyRIRのソースを取得する

1. GitHubへログインして[PyRIR](https://github.com/d-kitamura/PyRIR)を開く。
2. ブランチが`main`であることを確認し、緑色の「Code」から「Download ZIP」を選ぶ。
3. ZIPを「すべて展開」する。ZIP内を直接開いた状態では実行しない。
4. 展開された中で`pyproject.toml`、`requirements-dev.lock`、`src`が直接見えるフォルダーを開く。展開時に同名のフォルダーが二重になる場合は内側を使う。
5. フォルダーの空白部分を右クリックし「ターミナルで開く」を選び、PowerShellを使用する。

GitHubの画面にCodeが出なければ、ログインと対象リポジトリのアクセス権を確認する。このZIP手順はGitコマンドの導入を前提にしない。更新時は新しいZIPを別フォルダーへ展開して環境を作るか、後からGitによる取得へ移行する。

## 4. PyRIR専用環境を作る

上記フォルダーで、次を**1行ずつ**実行する。エラーが出た行で止まり、その表示を確認する。最後の`.`もコマンドの一部。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.\.venv\Scripts\python.exe -m pip check
```

`.venv`はこのフォルダー用のPython環境で、以後はそのPythonをパスで指定する。activateやPowerShellの実行ポリシー変更は不要。NumPy・SciPy・sounddevice等はlockに従ってまとめて導入されるため、別々の版を手作業で追加しない。最後に`No broken requirements found.`と表示されることを確認する。

## 5. Volt 4の一覧を保存する

Volt 4を接続・電源onにして、同じPowerShellで実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output volt4-devices-01.json
```

同じフォルダーに`volt4-devices-01.json`ができる。既に同名ファイルがある場合は`volt4-devices-02.json`等の別名にする。これは列挙のみで、streamを開いたり録再したりしない。

取得したJSONを共有し、実際のhost API・デバイスIDを確認してから個別の入出力照会コマンドを具体化する。公式アプリ設定例のASIO名は`Universal Audio Volt`だが、PyRIRでの名前・IDを事前に決め打ちしない。Voltが見つからなくてもJSONは診断に使える。コマンドがエラーになった場合はコマンドとエラー全文を共有する。

次段階の形式・全二重openの一般的な手順は[音声機器ガイド](audio-devices.md)。ここでPython 3.13対応、録再実装、機種固定のコード変更は行わない。

## 6. 一覧確認後に48 kHzの形式を照会する

2026-11-11にユーザーから受領した`volt4-devices-01.json`は正常に読め、ASIO host API `2`、デバイス`24`（`Universal Audio Volt`、最大4入力／4出力）を確認した。[確認記録](research/p4-1-volt4-checks.md)を参照。

同じ接続・設定を維持し、§5と同じPowerShell・フォルダーで次を実行する。これは今回の一覧に対応する番号であり、他のPCや再列挙後に固定して使う値ではない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory volt4-devices-01.json --host-api 2 --input-device 24 --output-device 24 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --output volt4-check-01.json
```

最初の形式照会として論理入力1・出力1を選ぶ。物理端子との対応や最終的な測定配線を確定する操作ではなく、マイク・スピーカー・ループバックの配線はまだ不要。録再や全二重streamのopenは行わない。ASIO一覧の既定レート44.1 kHzは利用可能なレート一覧ではないので、48 kHzを明示して照会する。

期待する結果は全体の`status`と`individual_input.status`／`individual_output.status`が`passed`。`duplex_probe.status`は`not_requested`、`clock_status`は`unknown`、`physical_clock_verified`と`streaming_verified`は`false`のままで正常。これらは今回まだ確認していない項目を表す。

生成された`volt4-check-01.json`を共有する。エラーの場合も、生成されていればJSON、生成されなければエラー表示を共有する。出力ファイルが既にあれば`volt4-check-02.json`等を使う。`audio catalog changed`の場合は新しい名前で一覧を取り直し、IDを再確認してから進める。

## 7. 録再を始めず入出力を同時に開く

2026-11-11に受領した`volt4-check-01.json`では、ASIOの入力1・出力1、48 kHz／float32の個別形式照会が両方`passed`だった。次は同じ条件で全二重streamを開き、開始せず閉じられるか確認する。

Volt 4を使うDAW・通話アプリ等を終了する。機器を開く操作は占有・レート設定を伴う場合がある。マイク・スピーカー・ループバックの配線はまだ不要。USB接続した同じ1台の初代Volt 4のASIO入出力を使う構成で、次を同じPowerShell・フォルダーから実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory volt4-devices-01.json --host-api 2 --input-device 24 --output-device 24 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "USB接続した1台の初代Volt 4のASIO入力と出力を使用" --probe-duplex --output volt4-duplex-01.json
```

`--clock-evidence`は接続構成の利用者申告として記録する。上記と異なる接続なら、その文面のまま実行しない。共通クロックの根拠として同一機器・同一ASIO入出力を使うことを記録するが、同期の実測を行うオプションではない。

成功時は全体と`duplex_probe.status`が`passed`、`reported_sample_rate_hz`が`48000.0`、`active`と`stream_started`が`false`となる。`clock_status`は`declared`へ変わるが、`physical_clock_verified`と`streaming_verified`は`false`のまま。API報告の入力／出力latencyは電気的ループバックの実測値ではない。

`volt4-duplex-01.json`を共有する。失敗した場合も、生成されていればJSON、なければエラー表示を共有する。既存出力がある場合は新しい名前を使う。接続・機器設定の変更などで一覧が不一致になった場合は、§5の一覧取得からやり直してIDを確認する。録再を開始する取得層のP4.2は、別の開発依頼で進める。

## 8. `audio catalog changed`で止まった場合

このエラーは保存した一覧と現在の一覧が異なることを意味し、その試行では個別形式照会・全二重openへ進む前に停止する。比較には全デバイスの既定レート・API報告遅延・既定デバイス等も含まれるため、IDの変更や機器の抜差しだけが原因ではない。結果JSONの削除はこの照合に影響しない。

1. 通話を終え、Discordはタスクトレイのアイコンからも終了する。Voltを使用する他の音声アプリも終了する。
2. 同じPowerShell・フォルダーで、現在の一覧を新しい名前で保存する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output volt4-devices-02.json
```

3. `volt4-devices-02.json`を共有し、前回との差分・現在のASIOとデバイスIDを確認する。それまでは旧一覧でopenを繰り返さない。

IDを再確認した後、`--inventory`を新しい一覧へ変更し、結果の出力先も`volt4-duplex-02.json`等の新しい名前にして再試行する。診断ファイルは失敗時も削除せず残す。初回openで報告レート等が変わった可能性や他アプリの影響は、新旧一覧と結果から切り分ける。Discordを使用していたことだけで原因や測定の成否を断定しない。

2026-11-11に受領した`volt4-devices-02.json`では、ASIO host API `2`／入出力device `24`が引き続き同じVoltを指すと確認した。ASIO報告遅延と他APIの順序・報告レート等が変わっている。[差分の記録](research/p4-1-volt4-checks.md)を参照。同じ接続・音声アプリを終了した状態を維持し、次で再試行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory volt4-devices-02.json --host-api 2 --input-device 24 --output-device 24 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "USB接続した1台の初代Volt 4のASIO入力と出力を使用" --probe-duplex --output volt4-duplex-02.json
```

生成された`volt4-duplex-02.json`を成功・失敗にかかわらず共有する。JSONができなければエラー表示を共有する。再生・録音は開始しない。現在のPython環境で実行でき、製品コードの更新は不要。再度一覧不一致になる場合は照合を無効化せず、最新の一覧とエラーから変動を調べる。

## 9. 今回の構成でP4.1の確認を完了

2026-11-11に受領した`volt4-duplex-02.json`で、個別入力／出力と未開始全二重openがすべて`passed`、closeのエラーもなし。streamの報告レートは48 kHzで、`active`／`stream_started`はともに`false`だった。[確認記録](research/p4-1-volt4-checks.md)に結果とAPI報告遅延、未確認項目を保存した。

今回のWindows 11・初代Volt 4・ASIO・入力1／出力1・48 kHz／float32構成について、P4.1の初回確認は完了。追加の照会コマンドの実行は現時点で不要。受領済みJSONは今後の比較用に保持する。実録再・物理同期・実測遅延を合格にするものではない。

次はP4.2の録再取得層を別依頼で実装し、その手順に従って実機の録再へ進む。電気的ループバックと遅延測定はP4.3–P4.4、スピーカーからマイクの音響測定はP5で確認する。
