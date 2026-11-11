# P4.1 — 音声デバイス照会の公開API・配布物確認

確認: 2026-11-11（Asia/Tokyo）。対象はsounddevice **0.5.6**、PortAudioの公開契約とWindows配布物。P1.3で参照した0.5.3から採用時点の版を再確認した。機器との実際の録再・共通クロック・遅延精度は本調査で確認していない。実装・ソフトウェア試験の結果は[現在地](../status.md)へ記録する。

## 1. 版・依存・配布物

| 項目 | 確認した事実 | P4.1への意味 |
| --- | --- | --- |
| sounddevice | [PyPI](https://pypi.org/pypi/sounddevice/0.5.6/json)の現安定版0.5.6。Python≥3.7、MIT。公式NEWSは2026-08-17の版としてWindows ARM64判別修正を記載 | CPython 3.12 x64の採用範囲に入る。ARM用wheelの存在はPyRIRの対象拡張を意味しない |
| 直接依存 | sounddeviceは`cffi`を要求。NumPyは任意extraだがPyRIRは既に採用済み | 数値コアと分けた`audio` extraで導入し、機器のない数値解析環境を維持できる |
| CFFI | [PyPI 2.1.1](https://pypi.org/pypi/cffi/2.1.1/json): Python≥3.10、MIT-0。CPython向けにpycparserを要求 | cp312 Linux x86_64／Windows amd64 wheelを確認。実際の固定値・hashはlockを正本にする |
| pycparser | [PyPI 3.12](https://pypi.org/pypi/pycparser/3.12/json): Python≥3.11、BSD-3-Clause、追加実行依存なし | CPython 3.12と整合する。CFFIの推移依存 |
| Linux | sounddeviceの汎用wheelはPortAudio共有ライブラリを同梱しない。公式導入説明は`libportaudio2`等を別途導入すると記載 | PythonのlockだけでOS共有ライブラリを固定・導入したとは扱わない。使用時にPortAudioの報告版を保存する |
| Windows | PyPIの`py3-none-win_amd64` wheelを取得し、配布hashと一致。ASIOなし／ありの64-bit DLLを同梱 | 標準pip導入が初期候補。メーカーのASIOドライバは別に必要であり、wheelが機器ドライバを導入するわけではない |
| PortAudio | [最新公開release](https://github.com/PortAudio/portaudio/releases/tag/v19.7.0)はv19.7.0。sounddeviceの同梱バイナリsubmoduleのビルド定義も同タグをcheckout | ライブラリ一般の最新版と実際にロードされたDLLは別。custom DLLやOSパッケージが上書きし得る |

sounddevice 0.5.6のWindows amd64 wheel内容は実際にZIPとして開き、METADATA・LICENSEとDLL名／hashを確認した。Windowsでロード・実行したという意味ではない。

```text
sounddevice-0.5.6-py3-none-win_amd64.whl
SHA-256: 7f4162f514f007b0bf25a3ccfed3f1705bc2ec311888a90232729eec4f57a4f4
sounddevice-0.5.6-py3-none-any.whl（PyPIの宣言hash）
SHA-256: de099612311ad81e55d31ccbd83f43ea6bf4d87b48f9b6ea55a1fbcde0eee4e0

同梱libportaudio64bit.dll
SHA-256: ec080194f01e4095c7fb43dbd7ed05af922c5b34295056a9ff56782741d65481
同梱libportaudio64bit-asio.dll
SHA-256: e38618a0cb83a0287bee3b8bd68a710ae0d34178217ef4fa21ed56f765111943

cffi-2.1.1-cp312-cp312-win_amd64.whl（PyPIの宣言hash）
SHA-256: f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a
cffi-2.1.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl（同）
SHA-256: c1453022f490d2459a11819d83ad1d586e9ff65a12ac3e705ffebd46d3685dcf
```

sounddevice自体のMIT表示と、PortAudio同梱物・ASIO SDKの扱いは区別する。[portaudio-binariesのREADME](https://github.com/spatialaudio/portaudio-binaries/blob/bf2681cd2c6c88c2ad83341049b2420d805d5353/README.md)はPortAudioをMIT、Steinberg Audio Stream I/O APIを別の著作権主体として記載する。ASIOを含むDLL全体の条件をsounddeviceのMITだけから断定しない。現段階の個人・研究室内での依存導入と、将来のexeへの同梱・外部配布時の通知／SDK条件確認を分ける。PyRIR自体の公開LICENSEは変更しない。

## 2. ASIOの有効化とロードの範囲

公式[0.5.6 installation.rst](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/doc/installation.rst)のASIO Supportを確認した。

- Windowsのpip配布はASIOなし／ありのDLLを持ち、既定はASIOなし。`SD_ENABLE_ASIO`を**sounddeviceの最初のimportより前**に設定する。
- 環境変数は存在が判定され、文字列の値は判定されない。`SD_ENABLE_ASIO=0`も「無効」にはならない。無効にするには変数を削除し、新しいPythonプロセスで確認する。
- import済みのプロセスで環境変数だけを変更しても、ロード済みライブラリを切り替えたことにはならない。PyRIRはimport時点を管理し、暗黙のreload・終了／再初期化をしない方針が妥当。
- PATH上のcustom `portaudio.dll`が優先される場合は、環境変数による同梱DLL選択は効かない。condaのPortAudioもpip同梱DLLと同一扱いにしない。
- 実際の`query_hostapis()`でASIOの有無を確認する。ASIO DLLの要求、ASIO host APIがあること、機器ドライバが列挙されること、設定を開けること、実測が成立することを別々に示す。

公式[0.5.6公開モジュール](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/src/sounddevice.py)の限定したロード箇所を照合し、環境変数の存在判定・customライブラリ探索の順番を確認した。選定の根拠確認であり、実装全体の監査・転載ではない。

## 3. 公開APIで得られるものと得られないもの

| 公開API | 得られる情報／受け付ける設定 | 限界 |
| --- | --- | --- |
| `query_devices()` | device index、名前、host API index、最大入出力ch数、既定レート、low/high既定遅延 | 対応レートの完全な一覧、メーカーのdriver版、物理端子名、シリアル番号、共通クロックは取得しない |
| `query_hostapis()` | host APIの表示名、所属device ID、API内の既定入出力 | 既定入出力が同一物理機器だとは保証しない。実体同定や再接続後の永続IDではない |
| `check_input_settings()` / `check_output_settings()` | device・ch数・アプリdtype・レート・extra settingsの個別対応照会。成功時は戻り値なし、不適合は例外 | 入出力を同時に開いた結果ではない。レイテンシ希望値や稼働時の欠損・同期は検証しない |
| `get_portaudio_version()` | 使用ライブラリの版整数・説明文字列 | ドライバ版やDLLファイルの完全な由来・hashではない |
| `Stream(...)` | 指定組合せの全二重ストリームを開く。成功直後はinactive/stopped | 同じレートで開けたことと、同一クロック・実測成功は別 |

公開APIだけで取得できない情報はnull／不明とし、利用者の申告やメーカー資料の確認を別フィールドで残す。最大ch数を物理端子数へ置き換えず、同名deviceの一致を共通クロックの根拠にしない。
PortAudioの`pa_asio.h`には`PaAsio_GetInputChannelName`／`PaAsio_GetOutputChannelName`という公開C拡張があるが、sounddevice 0.5.6の公開Python APIには対応する関数がない。P4.1で私有`_ffi`／`_lib`へ依存して必須化せず、端子との対応は実機・メーカー説明で確認する。

## 4. チャンネルとWASAPIの設定

### ASIO

`AsioSettings(channel_selectors=[...])`は0始まりのチャンネルを選ぶ。selector数は対応するStreamの`channels`と一致しなければならない。公式説明は不一致がクラッシュにつながる可能性を明記するため、Python側で範囲・個数を先に検査する。
1入力・1出力を任意のASIOチャンネルへ対応付ける場合、入出力それぞれ`channels=1`、selectorを1要素とする。利用者の端子番号を1始まりで表示する場合は、APIの0始まりと変換箇所を明示する。

### ASIO以外

sounddeviceの汎用Streamには任意チャンネルのselectorがない。例えば3番目の入力を使うには少なくとも3chを開き、後段で配列の3列目を選ぶ設計が必要になる。P4.1の設定照会・open確認も、実際に開くch数に対して行う。
論理的な測定1chと、開くトランスポートch数を区別する。monoを拒否してstereoだけを許す機器もあり得るが、別ch数やauto-convertへ黙って再試行した結果を、要求条件の成功と表示しない。

### WASAPI

`WasapiSettings(exclusive=False, auto_convert=False, explicit_sample_format=False)`の公開説明を確認した。

- `exclusive=True`は共有ミキサーを迂回する要求。機器DSPや全処理の不存在を保証するものではない。
- `auto_convert=True`は共有モードでのシステム側チャンネル行列・レート変換を許す。排他モードでは効果がない。測定条件として使うなら明示する必要があり、P4.1で暗黙有効化しない。
- `explicit_sample_format=True`は指定した標本形式を強制し、PortAudioによる適切な動作形式の選択を許さない。排他なら機器、共有ならミキサーが指定形式に対応しないと失敗する。
- アプリfloat32を扱いたいことと、機器のnative形式がfloat32であることは別。integer native形式の機器では、明示形式を強制すると失敗し得る。通常のfloat32入出力を優先する場合、明示形式強制を既定にせず、変換条件／不明部分を記録する方針が妥当。
- `auto_convert=False`だけで、すべての変換が存在しないとは断定しない。アプリ側dtype、WASAPIのflag、OS設定・実デバイスのnative形式を区別する。

## 5. 全二重openの確認と実測の境界

PortAudio v19.7.0の[portaudio.h](https://github.com/PortAudio/portaudio/blob/v19.7.0/include/portaudio.h)は、`Pa_OpenStream`成功後をinactive/stoppedとする。sounddeviceの`Stream`の公開説明も同じ契約である。

**`with sd.Stream(...)`は照会だけには使わない。** context managerの`__enter__`が`start()`を自動呼出しするため、音声処理を開始する。未開始のopen確認は通常のconstructorで作り、属性を確認後、`finally`で`close()`する。`start()`・`read()`・`write()`・便利関数の`playrec()`等を呼ばない。

未開始でもopenはドライバ資源を確保し、排他モード・レート設定等へ影響し得る。列挙・個別形式照会とは別の明示操作とする。成功しても録音標本は存在せず、欠損・開始対応・電気／音響遅延を確認したとはしない。

`blocksize=0`はPortAudioによる適切なサイズ選択を要求する。固定非零値はAPIによって追加バッファ・遅延を生じ得る。`latency='high'`は一般に非対話用途の頑健性を狙う既定だが、安定稼働の保証ではない。P4.1のopenで使う値を記録し、P4.2以降の実際の取得設定と無条件に同一視しない。
`Stream.latency`はAPI報告値、`Stream.samplerate`はAPIが把握するレートであり、ハードウェア実周波数が不明な場合は要求レートが返る。電気的ループバックの実測遅延やクロックの計測値として使わない。

## 6. 確認した資料の識別値と範囲

原本は今回の一時作業場所へ取得して照合し、リポジトリには本文・DLL・wheelを転載しない。

| 資料 | 版・確認範囲 | SHA-256 |
| --- | --- | --- |
| [installation.rst](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/doc/installation.rst) | 0.5.6、導入・ASIO・custom PortAudio・代替配布 | `5e2842e6964a7d4ee5760c4b274f42f3a6687ddd81bc1238bbf66f9014b0d8d8` |
| [src/sounddevice.py](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/src/sounddevice.py) | 0.5.6、指定APIのdocstring、ロード・Stream開始の限定箇所 | `d77bf40ba945491538dd6a93b5fb8f45d051c10689f0e10c0b928ef89f172891` |
| [NEWS.rst](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/NEWS.rst) | 0.5.6までのASIO DLL・WASAPI flags・対応アーキテクチャの変更履歴 | `49715013456c2e5e7805197f934e8d1434730a2ca3616dc8845e6b8f92961e09` |
| [PortAudio公開ヘッダー](https://github.com/PortAudio/portaudio/blob/v19.7.0/include/portaudio.h) | v19.7.0、形式照会・open/start・報告レート／遅延 | `0e2d81de9cd89fb93bfd7f5dc1807627884cc7fe8a5483107328215e7bd447e5` |
| [ASIO公開ヘッダー](https://github.com/PortAudio/portaudio/blob/v19.7.0/include/pa_asio.h) | v19.7.0、channel selectors・Cのチャンネル名API | `bb6b63ebdf43156fe1f6a10027e2d4156913a9d6a8807d5a1496e2c2da6f2a06` |
| [バイナリの説明](https://github.com/spatialaudio/portaudio-binaries/blob/bf2681cd2c6c88c2ad83341049b2420d805d5353/README.md) | sounddevice同梱submodule commit、host APIs・著作権主体 | `b3cb053566b6f38c38bdf4822e53f8f8a2a377e05c503fdd69c52e5d1c6c104c` |
| [ビルド定義](https://github.com/spatialaudio/portaudio-binaries/blob/bf2681cd2c6c88c2ad83341049b2420d805d5353/.github/workflows/build-libs.yml) | 同commit、PortAudio v19.7.0・ASIO有無・Windows構成 | `a82d8497e8a33091b17689b44934c330b9c827bb1ffef5ee7ad492ced2c354db` |

上記のファイル全体hashは原本識別用であり、全実装の監査・全APIの検証を意味しない。ASIO SDKのバージョンはこのビルド定義ではダウンロードURLだけで固定されておらず、今回取得したDLLのSDK版は不明として残す。実際の使用環境の版・host API・機器照会を別に記録する。
