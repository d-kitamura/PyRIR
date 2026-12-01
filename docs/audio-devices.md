# 音声デバイス・設定の照会 API／CLI

更新: 2026-11-11（Asia/Tokyo）。P4.1・D034。sounddevice 0.5.6／PortAudioを使い、接続した機器の一覧と、指定した入出力条件を確認する。
ソフトウェア試験・CIと実機で確認した範囲は[現在地](status.md)に分けて記録する。録再・欠損・電気的ループバック遅延の測定はP4.2以降で行う。

## 1. 今回確認できること

`audio devices`はhost API・デバイスID・名前・最大入出力チャンネル数・既定レート等を一覧にする。`audio check`は保存した一覧と現在の列挙を照合し、利用者が選んだ入出力のチャンネル数・float32形式・レートが受け付けられるかを確認する。

| 段階 | 何を確認するか | ここからは分からないこと |
| --- | --- | --- |
| 一覧 | ロードされたPortAudioが返すhost APIとデバイス情報 | 全対応レートの一覧、物理端子名、メーカーdriver版、共通クロック |
| 個別の形式照会 | 入力・出力それぞれが指定条件を受け付けるか | 入出力を同時に開けること、実際の録再・欠損 |
| 任意の全二重open確認 | 指定した入出力を同時に開き、開始せずに閉じられるか | 共通クロックの実測、連続録再・開始原点・電気／音響遅延 |

全二重openは`--probe-duplex`で明示した場合だけ行う。音声ストリームの開始・再生・録音はしないが、open自体はドライバ資源の確保や排他モード・レート設定へ影響し得る。使用中の他アプリとの競合も、その条件の結果として残す。

初期の測定対象は同一インターフェース・同一ドライバ・共通サンプルクロックの1入力1出力（D011）。同じAPI・名前・レートであることだけでは、この条件を自動認定しない。USBマイクと別サウンドカード等の独立クロック構成は対象外である。

<a name="bit-depth"></a>

### ビット深度とアプリが扱う標本形式

| 情報 | 何の値か・どこで分かるか |
|---|---|
| アプリ入出力の標本形式 | PyRIRとPortAudioの間で受け渡す値は入出力とも `float32`（32ビット浮動小数点）。アプリの形式照会と実録再で指定する。 |
| Windows共有モードの既定形式 | 学校PCで利用者が確認した値は、再生A・録音Aとも2チャンネル・24ビット・48 kHz。Windows専用の端点プロパティを照会すれば、入出力別に取得可能。現行PyRIRの共通の列挙APIはこの項目を収集していない。[実機記録](audio-support-matrix.md)／[Windowsの端点の既定形式](https://learn.microsoft.com/en-us/windows/win32/coreaudio/pkey-audioengine-deviceformat) |
| 機器のビット深度 | sounddeviceの通常の列挙には、ADC/DACのビット数やASIOドライバが各端子に使う標本形式の項目がない。GUIは「取得不可」と表示する。共有モードの値をASIO・排他モードへ転記しない。[sounddevice 0.5.6の列挙項目](https://python-sounddevice.readthedocs.io/en/0.5.6/api/checking-hardware.html#sounddevice.query_devices)／[PortAudioのデバイス情報](https://www.portaudio.com/docs/v19-doxydocs/structPaDeviceInfo.html) |

Windowsのオーディオエンジン内部のミックス形式は浮動小数点の場合がある。将来、端点の形式を追加表示するときは、対象端点・モード・情報源を明記し、標本コンテナの幅とその中の有効ビット数も区別する。いずれの表示からもアナログ変換の実効分解能や録音のSNRは算出できない。[GetMixFormat](https://learn.microsoft.com/en-us/windows/win32/api/audioclient/nf-audioclient-iaudioclient-getmixformat)／[WAVEFORMATEXTENSIBLE](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ksmedia/ns-ksmedia-waveformatextensible)

## 2. Windows 11で最初に実行する手順

Python環境・ソース取得から始める場合は、[初代Volt 4での初回導入](volt4-first-run.md)に公式ドライバ、Python 3.12の追加、ZIP取得から一覧JSONまでの具体的な手順をまとめている。

まず使う機器を1台選ぶ。候補のURX44V、AG03、LiveTrak L-8をすべて試す必要はない。メーカーがその型番・Windows 11向けに配布する公式ドライバを導入し、USBで接続する。型番・driver版・本体のレート設定を控える。詳しい候補条件は[対応表§7](audio-support-matrix.md#7-ユーザーが予定する実機候補2026-11-11)を参照する。

Python 3.12の64-bit版を使う。リポジトリを取得したフォルダーでPowerShellを開き、次を実行する。既にこのリポジトリ用の`.venv`がある場合、最初の作成コマンドは不要。

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.venv\Scripts\python.exe -m pip check
```

仮想環境をactivateせずPythonのパスを明示するため、PowerShellの実行ポリシーを変更する必要はない。開発lockには数値・描画・音声照会の依存を含む。sounddeviceのWindows wheelがPortAudioを提供するが、機器メーカーのドライバは別途必要。導入・更新の詳細は[依存管理](dependencies.md)へまとめる。

### 2.1 一覧を保存する

公式ASIOドライバを使う候補では、次を新しいPythonプロセスで実行する。

```powershell
.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output audio-devices-01.json
```

ASIOの有効化を要求しない場合は`--enable-asio`を省略する。一覧JSONを開き、`hostapis`の`index`・`name`、`devices`の`index`・名前・host API・最大チャンネル数を確認する。`asio_requested`は現在の環境変数による有効化要求、`asio_requested_at_load`はPyRIRが把握する最初のimport時点の要求、`asio_available`は列挙されたASIOの有無である。外部で先にimportされてimport時点を把握できなければ、`asio_requested_at_load`はnullにする。いずれも機器の動作確認ではない。

JSONの`--output`はUTF-8で新しいファイルだけへ保存する。同名ファイルが既にある場合は別名を使う。PowerShellの`>`による文字コード依存を避け、共有する結果はこのオプションで保存する。

### 2.2 入出力の形式を照会する

以下の`HOST_API_ID`、`INPUT_ID`、`OUTPUT_ID`、`INPUT_CHANNEL`、`OUTPUT_CHANNEL`を、一覧と機器の端子対応で確認した整数へ置き換える。host API・デバイスIDは**0始まり**、チャンネル指定は**1始まり**である。OS既定値から自動選択しない。

ASIOの例:

```powershell
.venv\Scripts\python.exe -m pyrir audio check --inventory audio-devices-01.json --host-api HOST_API_ID --input-device INPUT_ID --output-device OUTPUT_ID --input-channel INPUT_CHANNEL --output-channel OUTPUT_CHANNEL --sample-rate 48000 --enable-asio --output audio-check-01.json
```

ASIOでは入力と出力に同じdevice IDを指定する。WASAPIでは同じ物理インターフェースの入力・出力が別IDになる場合がある。WASAPIを選ぶときは`--wasapi-mode exclusive`または`--wasapi-mode shared`を追加し、両側が同じhost APIに属することと物理的な接続を確認する。

この段階では`--probe-duplex`を付けず、各方向の形式照会だけを行う。レート・デバイス・チャンネル数が使えなくても、別の値へ自動で切り替えない。`default_sample_rate_hz`は機器が返した既定値であり、使えるレートの完全な一覧ではない。

ASIO以外で選択チャンネルを含む複数chを開く必要がある場合は、§4に従って`--input-stream-channels`／`--output-stream-channels`を明示する。例えば選択入力が1番でも機器が2ch単位だけを許す場合、理由を確認して`--input-stream-channels 2`と指定する。ソフトが黙ってステレオへ変更することはない。

### 2.3 必要なら、開始せず全二重で開く

同一インターフェース・同一ドライバ・共通クロックの根拠を確認できた場合に、前のコマンドへ次の2つを追加して、新しい出力名で実行する。

```text
--clock-evidence "同じ機器のUSB入力と出力を使用。確認した型番・接続・クロック設定をここへ記載" --probe-duplex
```

上記の説明文は、そのまま共通クロックの根拠になるものではない。実際に確認した接続やメーカー資料・設定に置き換える。`clock_evidence`は利用者の申告として保存し、ソフトによるクロック検証とは表示しない。
個別照会が両方成功し、根拠が記載された場合だけopenを試す。開いた後は開始せず、APIが返すレート・遅延等を記録して閉じる。`physical_clock_verified`と`streaming_verified`はこの工程ではfalseのまま。

共有する診断は一覧JSONとcheck JSONの両方、使用型番、メーカーdriver版、選択番号と端子対応のメモ。メモに必要のない個人情報を含める必要はない。Windows 11のローカルPCでこの操作を行い、クラウド上の成功で実機確認を代替しない。

## 3. Python API

```python
from pyrir.audio_devices import (
    AudioSelection,
    check_audio_configuration,
    discover_audio_devices,
)

inventory = discover_audio_devices(enable_asio=True)
print(inventory.to_dict())

# 下記の識別子は、一覧と接続で確認した整数へ置き換える。
selection = AudioSelection(
    host_api=HOST_API_ID,
    input_device=INPUT_ID,
    output_device=OUTPUT_ID,
    input_channel=INPUT_CHANNEL,
    output_channel=OUTPUT_CHANNEL,
    sample_rate_hz=48_000,
)
result = check_audio_configuration(inventory, selection, enable_asio=True)
print(result.to_dict())
```

`enable_asio=True`はWindows向け。ASIOを使わない場合は省略する。保存した一覧を使う場合は、UTF-8 JSONを読み、`AudioInventory.from_dict(data)`で形式・項目・指紋を検査して復元する。`audio check`はこれを行うCLIである。

各`AudioSelection`は不変の設定。設定変更時には新しいオブジェクトを作る。全二重open確認には`clock_evidence`を設定し、`check_audio_configuration(..., probe_duplex=True)`を明示する。数値コアや再解析だけのimportで音声ライブラリを初期化しない。

## 4. チャンネル・ASIO・WASAPIの注意

### 測定する1chと、開くチャンネル数

| host API | P14の選択と実際に開く数 |
| --- | --- |
| ASIO | 1始まりの選択chを0始まりselectorへ変換し、アプリ側は入力・出力それぞれ1ch。明示stream数も1のみ |
| ASIO以外 | 選択ch番号kに対し、既定では先頭からk chを開く条件で照会。明示stream数はk以上・最大ch数以下 |

これは多チャンネル同時測定の追加ではない。P4.1は開く条件を照会し、実際の選択列の取出し・他出力列の扱いはP4.2の録再実装で確認する。番号と実機端子の対応は、APIの最大ch数から推測しない。LiveTrak L-8のMASTER L/R等の経路も、実際の列挙と本体資料で確認する。

<a name="asio-library"></a>

### ASIOの有効化

Windows GUIの標準導入では、起動後の音声処理にASIO対応版のPortAudioを使う。「ホストAPI」でWASAPIを選べば、WASAPIで録再する。保守時にASIO非対応版を使うには、GUIを起動するプロセスの環境で `PYRIR_GUI_DISABLE_ASIO=1` を指定する。GUIの音声用子プロセスが非対応版を要求するため、親プロセスやCLIの環境を変更せずに切り分けられる。[GUIの接続設定](parameter-guide.md#p39)

`--enable-asio`は最初のsounddevice import前に`SD_ENABLE_ASIO`を設定する。既にASIOなしでimportしたPythonプロセスを、その場でreloadして切り替えない。新しいプロセスで実行する。
外部で`SD_ENABLE_ASIO`が設定されている場合は、その要求も保持する。import後に環境変数を変更した現在値と、ロード時点に把握した要求値を分けて記録し、変数の変更だけでDLLを切り替えたとは扱わない。値が`0`でも変数が存在すれば有効化要求になる。無効にしたい場合は変数を削除して新しいプロセスを起動する。PATH上のcustom DLLやcondaの配布がある場合、標準pip同梱DLLと同じ挙動とは限らない。ASIOの有無は実際の一覧で確認する。

### WASAPIの共有・排他

共有／排他は明示選択する。P4.1は`auto_convert=False`として、共有モードの自動レート／チャンネル変換を暗黙に有効化しない。`explicit_sample_format=False`とし、アプリfloat32と機器の整数形式等の間でPortAudioが動作形式を選ぶことは許す。これは「すべての変換がない」という保証ではない。
排他でも機器のDSPやゲイン・外部経路は残る。共有モードではOSミキサー設定も確認する。他のAPIや別レートへ自動で回避しない。

## 5. 診断の読み方・終了コード

照会結果は選択条件、一覧、入力／出力の個別結果、任意のduplex結果、開くch数・mapping、共通クロック申告を分けて保存する。単独の`status="passed"`だけで、実際の録再・共通クロック・音響測定が検証済みとは判断しない。

| 終了コード | 意味 |
| --- | --- |
| 0 | 要求した列挙または照会が完了・成功。個別照会だけならduplex・録再は未検証 |
| 1 | 音声依存・PortAudioの初期化、または結果JSONの保存に失敗 |
| 2 | 引数・設定・一覧ファイルが不正、一覧の対応が変わった等 |
| 3 | 指定条件の個別照会または全二重open確認が不成立 |

Pythonの版・実装、CPUアーキテクチャ、PyRIR・sounddevice・PortAudioの版と、OSの報告情報を診断へ記録する。取得できないPyRIR版等は不明値にし、実機の識別情報と混同しない。メーカーdriver名・版、ファームウェア、物理端子名、物理クロック等を公開APIから取得できない場合は、不明として残す。PortAudioの版をメーカーdriver版へ流用しない。open時のレート・latencyはAPI報告であり、実クロック周波数やケーブルによる往復遅延測定値とは別である。

一覧の`catalog_fingerprint`は記述内容の変化を検出するためのもの。同一名・同じ構成の機器を一意に識別するシリアル番号ではなく、共通クロックの証明でもない。再接続・driver変更等の後は新しいプロセスで一覧を取り直す。同じPythonプロセス内の再照会がhotplugを完全に反映するとは限らない。保存一覧と現在の記述が異なる場合に、似た名前へ自動対応付けしない。

## 6. 固定したprobe条件と次の工程

P4.1の全二重open確認はアプリ形式float32、`blocksize=0`、`latency="high"`、`clip_off=True`、`dither_off=True`を指定する。0はPortAudioへブロック選択を任せる意味であり、長さ0の録音ではない。highは互換性・安定性を重視した照会用の要求で、低遅延や欠損なしの保証ではない。P4.2の取得バッファ・希望遅延設定を今回確定したとは扱わない。

録再の開始・停止・キャンセル、取得標本・時刻・欠損・クリップの記録はP4.2以降、実機の電気的ループバックはP4.3以降で確認する。今回のJSONは機器照会の診断であり、測定正本のJSON＋NPY bundleや校正結果を生成しない。
詳細なAPIの根拠・版・利用条件は[公開資料の確認](research/p4-1-audio-sources.md)、各設定の目安・影響は[パラメータガイド](parameter-guide.md)のP01・P12–P14・P37–P42を参照する。


P4.2で[有限長録再API／CLI](acquisition.md)を実装した。`devices`／`check`は引き続き録再を開始しない。`audio acquire`だけが指定した保存済み励振を再生・録音し、部分結果・状態も正本へ保存する。
