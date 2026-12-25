# PyRIR　Windows 11 テスト版

## ZIPを受け取った方へ

対象はWindows 11のx64版です。Pythonのインストールは不要です。

1. 配布元を確認してから、ZIPを右クリックして **「すべて展開」** を選びます。テスト版にコード署名はありません。組織の設定で実行できない場合は管理者にご相談ください。
2. 展開先の `PyRIR` フォルダを開き、**`PyRIR.exe`** をダブルクリックします。「接続」「測定」「結果」が表示されたら起動完了です。ショートカットを作る場合も、ファイル本体は `_internal` と一緒に置いてください。
3. [測定のコツをまとめた9枚のスライド](handouts/PyRIR-Field-Guide-ja.pdf)は、同じフォルダの **`PyRIR-Field-Guide-ja.pdf`** から開けます。アプリの設定に迷ったら「？」かF1キーでヘルプを開きます。
4. 音を出す前にスピーカーの音量を下げます。[機器の接続と測定の手順](gui-quickstart.md)を確認してから、レベル確認を行ってください。ASIOを使う場合は機器メーカーのドライバーが必要です。

測定データは、アプリと別の書き込み可能な場所に保存します。更新するときはアプリを閉じ、新しいZIPを別のフォルダに展開します。以前の測定は「結果」から保存先を選んで開けます。個人・研究室内のテスト用です。

<a name="checks"></a>

## 実機での確認項目

| 確認すること | 操作と確認の目安 |
|---|---|
| 起動と閲覧 | Pythonを導入していないWindows 11 x64の標準ユーザーで起動。PDF・F1ヘルプ・配線図を開き、既存データのグラフやスペクトログラムを表示する |
| 接続 | 入出力が同一機器・同一ドライバー・共通クロックであることを確認。接続テストと無音の同時接続を試す。ASIO利用時は対象機器名と端子を確認 |
| 測定 | 音量を下げてレベルを確認。通常のRIR測定と途中停止を別々に試し、音が止まること、完了と中断が区別されることを確認 |
| 再読込 | 日本語と空白を含む保存先から再起動後に結果を開く。録音、IR、残響時間、振幅・位相応答を確認 |
| I/O遅延を使う場合 | [ループバックの手順](gui-quickstart.md#loopback)に従い、測定後にマイクとスピーカーへ配線を戻す。位相の補正表示を確認 |

不具合は「はじめに.txt」の末尾にある版情報、Windowsの版、機器名、再現手順、エラー表示と一緒に記録してください。個人名やフォルダのパスを共有する必要はありません。

<a name="build"></a>

## 開発者向けのビルド手順

ビルドに使うPCにはWindows x64、CPython 3.12 x64、依存を取得するネット接続が必要です。CIではWindows Server 2025・CPython 3.12.10を使います。リポジトリのルートで実行します。

```powershell
py -3.12 -X utf8 tools/windows/build_app.py
```

[ビルドスクリプト](../tools/windows/build_app.py)は一時環境に[GUIの依存](../requirements-gui.lock)と[ビルド用の依存](../tools/windows/requirements.lock)をハッシュ照合して導入し、このチェックアウトのwheelをインストールします。[PyInstallerの設定](../tools/windows/PyRIR.spec)から、GUI本体と録再用の子プロセスでライブラリを共有するフォルダを作ります。PDF、案内、[依存の版とライセンス](dependencies.md#windows-bundle)も入ります。

ZIPを一時フォルダに展開し、PythonをPATHから外した状態で[自己検査](../tools/windows/smoke.py)を行います。標準・ASIO対応の両方でデバイスを列挙します。ストリームを開始せず、合成データで解析・保存・再読込・描画を検査します。機器の台数は合格条件に含めません。成功すると `dist` に `PyRIR-Windows-x64-<コミットの先頭7文字>.zip` とSHA-256の照合ファイルを出力します。コミットを取得できない場合は `local` と表示します。共有用は未コミットの変更がない状態でビルドしてください。

### GitHub Actionsで検査する場合

[Windows test build](../.github/workflows/windows-test.yml) は手動実行です。入力を空にすると検査だけを行い、配布物はアップロードしません。実行結果は公開される可能性があります。機器名や測定データを渡さないでください。

受け取りが必要なときだけ、受取人の公開証明書（PEMをBase64で符号化した文字列）を `recipient_certificate` に指定します。秘密鍵は受取人のPCだけで保管します。検査後にZIPをOpenSSL CMSで暗号化し、暗号化したファイルと照合用ハッシュだけを1日間の成果物にします。受取人はダウンロード後に次の手順で元のZIPに戻し、表示されたSHA-256を `.sha256` と照合します。利用者には確認済みのZIPを渡します。

```powershell
openssl cms -decrypt -binary -inform DER -in PyRIR.zip.cms -inkey recipient.key -out PyRIR.zip
Get-FileHash -Algorithm SHA256 PyRIR.zip
```

[方式を選んだ理由と代替案](decisions.md#d018)／[実施記録](history/2026-12-25.md#windows-test)
