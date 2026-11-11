# 初代Volt 4とWindows 11での初回導入

更新: 2026-11-11（Asia/Tokyo）。ユーザーの自宅デスクトップPCはPython 3.13が既に導入されており、初代UNIVERSAL AUDIO Volt 4（Gen 2ではない）で試す。Windows 11 x64を前提にする。目的はP4.1のデバイス一覧取得までで、録再・物理同期・測定精度はまだ確認しない。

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

次段階の形式・全二重openの手順は[音声機器ガイド](audio-devices.md)。ここでPython 3.13対応、録再実装、機種固定のコード変更は行わない。Windowsのドライバ導入・接続・一覧結果は利用者の実行待ちであり、公開資料とCIを実機成功として記録しない。
