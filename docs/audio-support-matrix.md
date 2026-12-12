# Windows 11 音声入出力の対応表と記録項目

作成 2026-11-10（P1.3）、更新 2026-12-12（P7.2a）。学校のWindows 11＋URX44V・48 kHzで、ASIOの録再・事前校正を参照した音響測定、WASAPI共有の未補正IR、WASAPI排他の録再条件を検証した。§2に条件ごとの到達点、§7に実機手順と経過を示す。[連続レベルモニターの実機確認](#p72a-school)／[校正の再利用条件](research/p6-3-calibration-reuse.md)／[ソース版候補の測定条件・数値・制約](source-validation-report.md)／[Windows測定手順](source-measurement-guide.md)
初期対象は、同一オーディオインターフェース・同一ドライバ・共通サンプルクロックによる1入力1出力の全二重録再（D011）。
D013/D034でsounddevice 0.5.6／PortAudioを照会層へ採用し、P4.2で有限長録再を実装した。P4.3の実機結果は§7と[反復結果・図](research/p4-3-school-loopback-repeats.md)へ記録する。P2.1ではNumPy/SciPyによる数値基盤を採用し、音声I/Oの依存は対応工程へ分けた。本書は機器の購入指定や、ASIO等の対応保証ではない。
遅延の定義・座標補正・校正の状態は[ループバック・遅延仕様](latency-spec.md)を正とする。D016-Aで事前5回のみ・暫定参照、D016-Bで主ピーク指標をユーザーが選択済み。前後比較はP4の検証計画・将来の任意機能案として保持し、初期の利用手順には要求しない。仕様の確定をWindowsでの動作確認とは扱わない。

## 1. 対応状態の意味

| 状態 | 意味 |
| --- | --- |
| 検証候補 | 公開APIを踏まえて調査・実機試験する構成。動作確認済みではない |
| 未検証 | 対象のOS・機器・ドライバ・設定の組で、所定の試験を実施していない |
| 確認済み | 記録した構成と設定で、録再・欠損・尺度・反復遅延等の指定試験を通過した。別設定への保証ではない |
| 非対応 | D011の対象外、または特定構成で必要な機能を利用できないと確認したもの。理由と範囲を記録する |

公開APIに名前があること、手元のPortAudioに組み込まれていること、デバイスが列挙されること、実機測定で検証済みであることを別々に記録する。
例えばASIOが現在のビルドに含まれないことを、そのインターフェースがPyRIRの全方式で非対応という意味にはしない。

## 2. host API・モード別の初期表

| host API / モード | 今回の位置付け | 構成ごとに確認する事項 | 実機状態 |
| --- | --- | --- | --- |
| ASIO | 構成ごとに検証 | ASIO対応PortAudioの有効化、対象ドライバ、入出力のチャンネル対応、全二重で開ける設定、同一クロックの根拠 | §7のURX44V構成で15秒×5回、60秒連続、中断・新規取得とP4.4校正の取得〜読込みを確認。11月19日の音響測定3回で同じブロックのループバック校正を適用。再起動後の再利用は未検証。[校正の照合結果](research/p6-3-calibration-reuse.md) |
| WASAPI 排他 | 学校の指定条件でクリックを観測 | 排他モードで開ける入出力、サンプル形式・レート、他アプリとの競合、同一インターフェースの入出力対応 | 学校PCのURX44VのA入力・A出力で48 kHz・float32・各2チャンネルの個別形式照会と、未開始の全二重ストリームの開閉に成功。要求blocksize 0・latency highの15秒の排他録再は2回とも取得状態valid、2回とも可聴クリックあり。排他01・同日共有・排他02の原録音で突発成分は9・0・10群。当該2録音は研究用IR評価に使わない。要求960標本の2試行ではスイープを聞き取る前に各1回の発音を聴取。録音の候補は設定上のスイープ中に各1群。開始前に聞こえた可能性と録音の候補の対応は未確認。両条件の排他録音は診断用として保持した。[960標本の結果](research/p6-3-exclusive-clicks.md#960標本での追試と結論)／[クリック音の解析](research/p6-3-exclusive-clicks.md)／[開閉診断](research/school-p63-exclusive-duplex-01.json)／[レベル確認01](research/school-p63-exclusive-level-01-session.json) |
| WASAPI 共有 | 学校の指定条件で未補正IRを確認 | Windowsミキサーの形式、共有経路の変換・処理、アプリの要求値との対応、入出力が同一機器・クロックである根拠 | 学校PCのURX44VのAで48 kHz・float32・各2チャンネルを開き、各ペアの左を使った15秒のレベル確認が03で正常完了。Windowsの既定形式は再生・録音とも2チャンネル・24ビット・48 kHzと利用者が確認。03の原録音から全長IRを推定し、未補正主ピーク85.996 msを確認。同条件の別測定01では学校PCの測定CLIで有効な録再・IR保存を確認。01との未補正主ピーク差は−0.028標本。ラグ0〜4秒の100 Hz〜10 kHzで振幅差の中央値0.35 dB、95パーセンタイル1.54 dB。電気的な往復遅延は未測定。[解析結果と図](research/p6-3-school-wasapi-ir.md) |
| MME | 互換性の検証候補 | 対象ビルドへの組込み、同一機器の全二重、経路の変換・処理、開始時刻・欠損・反復遅延 | 未検証 |
| DirectSound | 互換性の検証候補 | 対象ビルドへの組込み、同一機器の全二重、経路の変換・処理、開始時刻・欠損・反復遅延 | 未検証 |
| 独立クロックの別デバイス、例: USBマイク＋別サウンドカード出力 | D011により対象外 | 同期・ドリフト補償を初期版や将来工程へ自動追加しない | 非対応 |

WASAPI排他の公開説明はソフトウェアミキサーを迂回するという内容であり、あらゆる機器内DSP・音声処理が存在しない保証ではない。
同じhost API名やドライバ名だけでは共有クロックを証明できない。機器仕様・クロック設定・入出力の実体対応を確認し、根拠不明は「不明」のまま残す。
「不明」を適合済み・非対応へ自動分類しない。P4.1は根拠不明でも個別形式を照会できるが、全二重open確認には利用者の`clock_evidence`を要求する。この申告を物理クロックの検証とは扱わず、録再の開始条件はP4.2で具体化する。独立クロック構成を対象へ追加する意味ではない。
特定のhost APIをすべての利用者の既定値や精度保証にしない。

## 3. P4.1の初回照会と再利用

- 初回はhost API、入力・出力、チャンネルを利用者が明示して選ぶ。OS既定の入力と出力をそのまま組み合わせ、D011適合を自動認定しない。
- 数値のデバイスIDだけに依存しない。列挙順は再接続等で変わり得るため、保存した識別情報と現在の列挙を対応付け、曖昧な場合は選び直す。
- 入出力それぞれの設定照会を行い、その後、組合せを全二重ストリームで開けるか確認する。個別の対応照会だけを全二重の動作保証としない。
- 指定したサンプルレート・形式が利用できないときは理由を示す。黙って別レート、別デバイス、別host APIへ変更しない。
- レートやチャンネルの自動変換を利用する設定は明示し、変換の有無・APIで把握できない箇所を保存する。WASAPI共有の自動変換を測定設定に隠して有効化しない。
- 保存済み設定を再利用する場合も、接続機器・ドライバ・チャンネル・取得条件の一致を再確認する。ループバック値は[遅延仕様§6](latency-spec.md)の校正状態・対象ブロック・構成条件を照合し、過去の値を新規測定へ自動適用しない。

上記に対応する[機器照会API／CLI](audio-devices.md)をP4.1で実装した。入力／出力を個別照会し、`--probe-duplex`を明示した場合だけストリームを開始せずopen・属性照会・closeする。録再コード、OS設定の自動変更、独自のSNR合否判定は含まない。

ASIO有効化は現在の環境変数の要求、把握できるロード時の要求、実際に列挙されたhost APIを分ける。import後の環境変数変更でロード済みDLLが切り替わるとは扱わない。ASIOは同一device IDを要求し、選択した1始まりchを0始まりselectorへ変換して各方向1chで開く条件を調べる。他APIは選択chを含む先頭ch数を開き、明示したstream数があればその数で照会する。WASAPIの共有／排他は明示し、`auto_convert=False`、`explicit_sample_format=False`とする。個別照会成功から全二重や変換不存在を推論しない。

保存した一覧と現在のhost API・device記述を指紋で照合し、不一致なら再選択する。指紋は永続的な物理IDではなく、同名・同構成の機器を区別できない場合がある。同じプロセスの再列挙がhotplugを反映する保証もないため、再接続等の後は新しいCLIプロセスで一覧を取り直す。メーカーdriver版・物理端子名・共通クロック等は公開APIから取得できなければ不明とする。

## 4. 機器ごとの試験記録テンプレート

実機試験ごとに以下を埋める。取得できない項目は推測で埋めず、不明と確認方法を残す。

| 区分 | 保存する項目 | 解釈上の注意 |
| --- | --- | --- |
| 試験識別 | 試験ID、日時、担当、PyRIR版、試験仕様版、結果への参照 | 環境の起動確認と測定精度の試験を区別 |
| OS・実行環境 | Windows 11のビルド、CPUアーキテクチャ、Python、音声ライブラリ、PortAudioの版と由来 | pip同梱・別途導入・独自DLLの相違を識別 |
| 機器・ドライバ | メーカー・型番、ファームウェア、ドライバ名・版、接続方式 | 型番をコードに固定するためではなく再現条件として保存 |
| 入出力の実体 | 入力／出力の表示名・識別情報・列挙ID、同一機器への対応付け | IDや表示名だけで物理的な共有クロックを認定しない |
| host API | API名・版、ASIO有効化の状態、WASAPI共有／排他等の追加設定 | ライブラリのAPI識別値と機器設定を区別 |
| クロック | クロック源、共通クロックの根拠、仕様の参照箇所・設定情報 | APIが共通のサンプルレート値を受け付けたこととは別 |
| チャンネル | 入力1ch・出力1chの選択と実機端子の対応、インデックスの規約 | ASIOのselector数と開くch数の整合性も確認 |
| サンプルレート | 要求値、ストリームから報告された値、OS／ドライバ側設定 | API報告値はハードウェアクロックの実周波数測定ではない |
| サンプル形式 | アプリへ渡す／受ける形式、機器／ミキサーの形式、変換の有無・不明箇所 | float32等のアプリ形式とADCの物理分解能を同一視しない |
| バッファと遅延 | 要求blocksize・希望latency、実callbackフレーム数、APIの入力／出力遅延報告 | 希望値・API推定値・電気的往復の実測値を別に保存。取得用の利用者設定はP4.2以降で定義。P4.1のopen確認はblocksize 0／latency highで固定 |
| OS・経路の処理 | ミキサー、再サンプリング、AGC・ノイズ抑制・エコー処理・機器DSPの設定または不明 | 共通クロックでも信号処理の影響は残り得る |
| 取得の原記録 | 励振と生録音、開始／終了、要求と取得の標本数、stream ID、各callbackの標本カウンタ・フレーム数・時刻・状態、例外・中断 | underflow/overflowや不足を成功扱いせず、波形が存在することだけで合格にしない |
| 配列原点 | x[0]/y[0]に対応するcallback・block内offset、`inputBufferAdcTime`・`outputBufferDacTime`・`currentTime`、時刻の欠如・不連続 | 同じcallbackの入出力先頭を物理的な同時刻とみなさない。下記の時刻条件も保存 |
| 再開始・再接続 | 同一稼働stream内、同一openのstop/start、新規open、再接続・再起動、設定変更を区別した試験IDと結果 | §5の各ケースを別に評価。同じopen内の安定性を新規openや別設定へ一般化しない |
| 電気・音響経路 | 両経路の接続図または端子対応、ケーブル・切替手順、入力モード・ゲイン・機器DSP、差異または不明箇所 | 予定した配線切替と処理経路の変更を区別。ライン／マイク等の差を黙って同一経路と扱わない |
| ループバック | 校正ID・版、対象ブロック、事前群と各試行ID、推定法・帯域・探索範囲、各回の遅延・品質、代表値・ばらつき・適合状態。P4前後比較では後群も記録 | APIのinputLatency＋outputLatencyで代替せず、不適合な回を黙って除外しない。初期の暫定参照とP4の前後確認、経路差を分ける |
| 結論 | 確認済みの範囲、未検証条件、失敗理由、警告、残る制約 | ひとつの構成の結果をhost API全体や全機種へ一般化しない |

ADC/DACタイムスタンプとcallback実行時刻を区別し、配列原点がblock途中ならoffset/fsを対応付ける。
同じstream内で共通の時刻基準が報告されても、物理原点の精度が保証されたとはしない。原点が未規定の別stream間で報告時刻を直接減算しない。
時刻が不明・0・不連続ならその状態を残し、妥当な時刻を推測で補わない。報告値が得られないことだけで正常な音声録再を無効にするとも決めない。
P1.4の初期仕様は配列軸`(i−D)/fs`を使い、API時刻や遅延報告で補正しない。電気実測値からAPIのlatencyをさらに差し引くこともない。
定義の詳細は[遅延仕様§2](latency-spec.md)、保存スキーマはP3、時刻と取得の実機検証はP4以降の担当である。

## 5. P4で分けて確認する開始・校正の条件

各host API・機器構成で次のケースを別の試験として記録する。**§7のURX44V構成で、新規openする15秒×5回、60秒単一stream、中断・部分保存後の新規プロセスによる15秒取得を確認した。同じopen内のstop/start、機器再接続・PC再起動・別設定等は未検証**で、ひとつのケースの合格で他を確認済みにしない。
これは開発時のP4検証計画であり、通常の利用者に全ケースや事後校正を毎回要求する手順ではない。初期の利用手順は事前5回のみで、補正は暫定参照とする。

| ケース | 必要な記録・比較 | 判定の限界・校正の扱い |
| --- | --- | --- |
| 同じopen・稼働中のstream内で連続取得 | 同じstream ID、連続した標本カウンタ、各試行の位置・前後余白・状態・遅延 | 連続取得内の安定性のみ。stop/startや新規openの開始対応は未確認 |
| 同じopenのstreamをstop/start | openは維持したこと、各開始停止の履歴、開始時のcallback・原点対応、各回の遅延 | 再開始の影響を評価。close/openによる変動とは別 |
| 試行ごとにclose/openして取得 | 新しいstream ID、実際のopen/start/stop/close手順、音響側と同じ信号長・設定、各回の原点・遅延 | D016-Aの事前5回の校正に対応。反復と個別の失敗を残し、同じopen内の結果で代替しない。P4の前後比較もこの開始条件で検証 |
| Ctrl+C中断後、新規プロセスで取得 | 中断の理由・部分列・終了処理、別のstream ID、新しい取得の状態・原波形・遅延比較 | 今回構成で部分保存と新規取得を確認。中断回は無効のまま保持し、校正に使わない。既存5回群への追加や校正再利用の保証とはしない |
| 機器再接続・PC再起動・ドライバ変更 | 変更前後の識別情報・設定・列挙対応と、新たに取得した校正 | 以前の値を自動再利用しない。変更前の構成に対する検証記録は保持する |
| レート・バッファ・host API・ch・処理等の変更 | 変更した条件、実値、取得・推定結果、波形条件・解析帯域・推定法の対応 | 新しい条件の録再と校正を確認。設定名の一致だけで実経路の一致や安定性を保証しない |
| 電気→音響の切替、およびP4検証時の音響→電気の切戻し | ブロックID、電気と音響の経路差、各試行の状態。前後比較試験では切戻し後の同じ電気経路と両群の適合・安定性も記録 | 予定した切替自体を校正の失効理由にはしない。入力モード・ゲイン・DSP等も変われば「経路差あり」として残す。事後への切戻しは初期の必須手順ではない |

事前群の安定性だけでは音響測定中の変化を確認できない。P4等で前後の電気測定まで行って安定していても、その間にある**各音響試行のADC/DAC配列原点差Δが同じだったことは証明できない**。
同時参照入力のない初期範囲では、この未観測の変動を残る制約として表示する。API報告時刻の一致だけを代わりの証明にしない。
初期の事前群・暫定参照と、P4の前後確認に関する状態・回数・安定性目標・失敗時の扱いは[遅延仕様§5–6](latency-spec.md)に従い、本表で別の閾値を設けない。
経路差があると、同じ機器の端子を使っても共通部分の遅延だけを除去できたとは限らない。補正は選択した校正版に基づく座標変更として記録し、原録音・未補正IRを保持する。
バッファ長・希望レイテンシの数値既定や機器別の実際の可用性はP4で決める。ここで開始条件を分けたことを、その実装・検証の完了とはしない。

## 6. 公開資料の根拠

P4.1では採用版sounddevice 0.5.6を追加確認した。[採用版の確認記録](research/p4-1-audio-sources.md)にWindows wheel・ASIO DLL、公開API、WASAPI flags、未開始openの契約とhashを記録する。以下の0.5.3はP1.3当時の参照履歴として保持する。

既確認のS01/S08と、今回参照したsounddevice **0.5.3の公開ドキュメント**を用いた。0.5.3をPyRIRの採用版に決めたという意味ではない。
2026-11-10にRead the Docsの同版ページは403だったため、公式GitHubリポジトリの同版タグから公開説明を取得した。実装ロジックやコードは転載していない。

| 資料 | 今回確認した公開説明 | 本書への反映 |
| --- | --- | --- |
| [sounddevice 0.5.3 installation.rst](https://raw.githubusercontent.com/spatialaudio/python-sounddevice/0.5.3/doc/installation.rst) | Windowsのpip導入、ASIO Support、Custom PortAudio Library、Alternative Packages | 参照版のpipはASIOあり／なしのDLLを提供し、既定ではASIOなし。ASIO有効化はimport前の設定が必要。別導入のPortAudio/DLLで条件が変わる |
| [sounddevice 0.5.3 公開API docstring](https://raw.githubusercontent.com/spatialaudio/python-sounddevice/0.5.3/sounddevice.py) | `query_devices`、`query_hostapis`、`check_input_settings`、`check_output_settings`、`AsioSettings`、`WasapiSettings`の説明のみ | デバイス／host APIの列挙、個別設定照会、ASIOのch selector、WASAPIの排他・自動変換・形式指定を区別 |
| [PortAudioの既確認ヘッダー](https://raw.githubusercontent.com/PortAudio/portaudio/1ca0eeedb678c3cca80f3306c474d69a7a4b5278/include/portaudio.h) | S08の取得時刻・状態フラグ等、および今回追加で確認した`PaHostApiTypeId`の公開列挙 | ASIO/WASAPI/MME/DirectSoundのAPI識別と、実際のビルドの可用性・実機確認を分離 |

今回取得した原本の識別情報:

```text
sounddevice 0.5.3 doc/installation.rst
SHA-256: 5e2842e6964a7d4ee5760c4b274f42f3a6687ddd81bc1238bbf66f9014b0d8d8
sounddevice 0.5.3 sounddevice.py
SHA-256: db3bfdb3b71c934a6fb169aab41e61a90fd1d1491aa03fccc97e8e895d3c2b58
```

API説明はASTでdocstringだけを抽出して読んだ。上のハッシュは取得ファイル全体の識別値であり、全実装の監査を意味しない。
PortAudio原本の版・ハッシュと既確認範囲は[公開API読書記録](research/p1-1-source-notes.md)に保持する。
公開説明の確認から得られるのは調査・設定・試験設計の根拠までで、Windows 11実機の測定成功や精度ではない。
P1.4で追加した時刻・開始停止・前後校正の根拠と留保は[遅延関連の公開資料確認](research/p1-4-latency-sources.md)に記録する。PortAudioの説明や草稿のモデルを、特定のWindowsドライバで確認済みの挙動と同一視しない。


## P6.3 学校PCでのWASAPI共有の検証

初回は学校のURX44Vを使用し、ASIOで実測済みの機器・配線を保ってWindowsの音声経路を変える。前回の一覧にはWindows WASAPIの `A (Yamaha URX44V)` が入力・出力それぞれにあり、最大各2チャンネル、報告既定レートは両方48 kHzだった。本体のUSB MAIN AとLINE OUT L・入力1との対応は手順5・6で調べた。[前回の一覧](research/school-p61-devices-20261124-01.json)／[技術選定 D054](decisions.md#d054--p63の最初の接続構成)

1. URX44VをUSB接続した学校PCのPyRIRフォルダーで、PowerShellから次の1行を実行し、生成された `school-p63-devices-01.json` を共有する。アンプやマイクの操作は不要。`--enable-asio` は以前と同様にASIOも一覧に含めるための指定で、録音や再生を開始しない。

   ```powershell
   .\.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output school-p63-devices-01.json
   ```

2. 今回の一覧ではWindows WASAPIはID 3、Aの入力はID 38、出力はID 29。学校PCの同じフォルダーで次の1行を実行し、WASAPI共有で48 kHz・float32・各2チャンネルの形式を入力と出力それぞれに照会する。使用する論理チャンネルは各ペアの第1チャンネル。録音・再生は開始しない。

   ```powershell
   .\.venv\Scripts\python.exe -m pyrir audio check --inventory school-p63-devices-01.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode shared --enable-asio --output school-p63-check-01.json
   ```

   出力した診断JSONを共有する。両方向の形式照会の成否を個別に確認する。一覧が変わったというエラーでファイルが作成されなかった場合は、画面のエラー文を残す。

3. 入力・出力の個別形式照会が両方通ったら、同じ設定の入出力を1本の全二重ストリームとして開き、開始前に閉じる。同じ1台のURX44Vに接続した状態で、使用中のオーディオアプリがあれば閉じて次の1行を実行する。

   ```powershell
   .\.venv\Scripts\python.exe -m pyrir audio check --inventory school-p63-devices-01.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode shared --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --probe-duplex --output school-p63-duplex-01.json
   ```

   `school-p63-duplex-01.json` を共有する。ファイルが作成されなかった場合は画面のエラー文を残す。

4. 初めて実際に音を出す。前回の音響配線（URX44V LINE OUT L → ORANGE CRUSH MINIのINPUT、SM58 → URX44V入力1）と、CH1の全SEND TOがOFFであることを確認する。同じ学校PCで次の1行を1回実行する。P6.1で使用した−36 dBFSの設定で、前無音1秒、20 Hz〜20 kHzのスイープ10秒、後無音4秒を録再する。

   ```powershell
   .\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-p63-devices-01.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode shared --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --output school-p63-level-01
   ```

   `school-p63-level-01/session.json` と、アンプからスイープが聞こえたかを共有する。CH1のメーターも観察できた場合は動きを添える。無音の場合もゲインをそのままにし、保存結果と配線から確認する。

実録再では経路と選択チャンネルの対応、欠損、遅延を別に確認する。ASIOで得た校正値はこの新しい経路へ引き継がない。共有モードの形式照会やopenの成功だけでは、Windowsの処理・再サンプリングの有無は判定できない。

手順1は完了。学校PCで2026-11-24 14:38（日本時間）に取得した一覧は5つのhost API・55件のデバイスを含み、P6.1の一覧と取得日時以外の内容が一致した。Aの入力・出力とも報告既定値は48 kHz。手順2のIDはこの一覧に基づく。[受領したP6.3一覧](research/school-p63-devices-01.json)

手順2も完了。14:41（日本時間）の照会で、入力・出力とも `passed`、全二重は `not_requested` だった。照会時の機器一覧の指紋は手順1と一致した。[受領した個別形式照会結果](research/school-p63-check-01.json)

手順3は14:43（日本時間）に完了。手順2と同じ機器一覧・形式で全二重ストリームを開閉し、`stream_started=false`、`active=false`、終了時エラーなし。APIの報告値は48 kHz、入力22 ms、出力32 msだった。電気的な往復遅延は未測定。[受領した全二重診断結果](research/school-p63-duplex-01.json)

手順4を14:49（日本時間）に実施。利用者はアンプからスイープが聞こえず、機器設定と配線に変更はなかったと報告した。励振配列のピークは−36.00 dBFS。入力は予定した720,000標本すべてがゼロだった。同じ励振条件でP6.1のASIO測定では入力ピークが−31.60 dBFSだった。今回のセッションは終了通知後にストリームの非アクティブ状態を確認できず、`stream_active_after_finished` で失敗した。入力全ゼロの警告との因果関係は未確定。[今回のセッション](research/school-p63-level-01-session.json)／[ASIOでのレベル確認](research/school-p61-level-minus36-01-session.json)

**初回の信号経路**　利用者が確認した本体の **SETUP → Output Patch → USB** は、USB MAIN A/B/CとUSB SUBの全てでSTEREOだった。WASAPI入力Aで録音したのはSTEREOバスの左で、CH1のマイクは従来の設定ではこのバスに送っていない。再生側のWASAPI出力Aは本体のUSB MAIN Aに届く。ASIO用のCH3/4の入力元はUSB DAW 1/2だったため、同じ割り当てのままならAからCH3→STEREO→LINE Lには届かない。入力がゼロでアンプからも聞こえなかったという観察と整合する。[公式ガイドの信号名対照表 p.205](https://jp.yamaha.com/download/files/2926941#page=205)

**初回の録再記録**　rawのmanifestのbundle・録音・streamの各IDはsessionの参照と一致。全1,500回のコールバックで各480標本を取得・提出し、オフセットはいずれも0から719,520まで480ずつ連続した。ストリームは開始し、終了通知も受信したが、`playback_completed=false` で終了理由は `stream_active_after_finished`。PortAudioの入出力過不足フラグは0件。2回目以降の1,499回でADC・DAC両方の報告時刻に不連続の診断があり、これだけで物理的な標本欠損は判定できない。48 kHz・720,000標本のゼロ配列と、設定から再生成した励振を個別にNPY化すると、両方のSHA-256がmanifestの対応する値に一致した。今回受領したのはmanifestで、学校PCの原NPY自体は未読。録再経路を変更した後も終了状態を検査する。[rawのmanifest](research/school-p63-level-01-raw-manifest.json)／[セッション索引](research/school-p63-level-01-session.json)

**手順5　音響経路を割り当てて1回確認する**

1. 本体の **SETUP → Output Patch → USB → USB MAIN A** の `STEREO` をタッチし、`CH 1/2` を選ぶ。これでUSB MAIN Aの左にマイクのCH1が戻る。CH1はMIC/LINE 1のマイク入力、全SEND TOはOFFを維持する。USB MAIN B/C・USB SUBは変更不要。[USB出力パッチ p.64](https://jp.yamaha.com/download/files/2926941#page=64)
2. 再生はHOMEで **CH3 → チャンネルビュー → 左端の入力エリア → INPUT → Input Source** を開き、現在の値を控えてから、CH3/4のペアに `USB MAIN A` を選ぶ。WASAPIの左から既存のCH3→STEREO→LINE OUT Lへ送る。CH1/2の入力元、マイクのゲイン、アンプの設定はそのまま使う。後でASIOに戻すときはCH3/4の入力元を元の設定に戻せる。[入力元の選択 p.111](https://jp.yamaha.com/download/files/2926941#page=111)
3. 学校PCのPyRIRフォルダーで、同じ−36 dBFS・15秒のレベル確認を次の1行で1回実行する。初回の結果を保持するため、新しい保存先を指定する。

   ```powershell
   .\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-p63-devices-01.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode shared --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --output school-p63-level-02
   ```

   `school-p63-level-02/session.json` とアンプからスイープが聞こえたかを共有する。失敗表示でも保存済みの索引を確認し、索引が生成されなかった場合はPowerShellのエラー文を使う。

**2回目の結果（15:02、日本時間）**　利用者はCH3の入力元をUSB MAIN A、D.Gainを0、STEREOへのSENDをON、パンをL63とし、アンプからスイープを確認した。01と同じPyRIR設定で、WASAPI入力Aの第1チャンネルに48 kHz・15秒分の有限な720,000標本が保存されたと索引にある。先頭からの連続ゼロは0標本、入力ピーク−31.90 dBFS、全15秒のRMS −46.74 dBFS、デジタルクリッピング候補0件。P6.1の−36 dBFSでのASIOレベル確認（−31.60／−46.27 dBFS）に近い値だった。録音元がマイクCH1か、再生音を含むSTEREOバスかはレベル値だけでは識別できない。[02のセッション索引](research/school-p63-level-02-session.json)／[ASIOの比較元](research/school-p61-level-minus36-01-session.json)

02も `stream_active_after_finished` で取得は無効となり、先頭・末尾各0.5秒の診断は評価されていない。IR・遅延の結果もない。次は再生を繰り返す前に、**SETUP → Output Patch → USB → USB MAIN A** の現在の録音元の表示を読み取り、02の経路を記録する。終了時のストリーム状態は録音元と独立に調べる。

**手順6　録音元を確認し、更新後の終了判定で一度だけレベル確認する**

1. **SETUP → Output Patch → USB → USB MAIN A** の現在の表示を、変更する前に控える。これが02でPCへ送った録音元の確認に使える。02以降にここを変更した場合はその旨も添える。今回の録音には `CH 1/2` を選ぶ。既にその表示なら変更は不要。CH1の全SEND TOはOFFを維持し、アンプの発音を確認したCH3の入力元USB MAIN A・D.Gain 0・STEREOへのSEND ON・パンL63とゲイン、配線はそのままにする。
2. 学校PCで、前回と同じPyRIRのクローンと編集可能インストール済みの `.venv` を使う。そのフォルダーでPowerShellから次の1行を実行する。

   ```powershell
   git pull --ff-only origin main
   ```

3. 更新に成功したら、以下の1行を**1回**実行する。条件は02と同じ−36 dBFS、保存先は新しい `school-p63-level-03`。01と02の取得記録は無効のまま保持する。

   ```powershell
   .\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-p63-devices-01.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode shared --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --output school-p63-level-03
   ```

4. `school-p63-level-03/session.json` と手順1で控えた表示を共有する。エラーが出た場合はその文面と、索引が生成されていればそのファイルを共有する。

**手順6の結果（15:44開始、日本時間）**　利用者は、変更前からUSB MAIN Aの録音元の表示が `CH 1/2` のままだったと報告した。したがって学校PCが録った左チャンネルは、本体に接続したSM58のCH1に対応する。前回と同じソフト設定で、03の索引は `completed`、`valid`、予定720,000標本の全数を取得、警告・失敗理由ともに0件。D055の修正後、この構成で15秒の正常終了を1回確認した。01・02は当時の無効判定を保持する。03の索引からは終了通知後に何回再照会したかまでは分からない。[03の索引](research/school-p63-level-03-session.json)

03の入力ピークは−31.48 dBFS、全15秒のRMSは−46.73 dBFS。デジタルクリッピング候補・フルスケール超過ともに0標本。冒頭・末尾各0.5秒のRMSはそれぞれ−83.81、−84.82 dBFSで、末尾レベル上昇とDC偏りの候補はなかった。03はレベル確認のためIR・遅延は未計算。

**手順7　追加録再せずに原録音を照合する**　学校PCのPyRIRフォルダーから次の1行を実行し、生成されたZIPを共有する。

```powershell
Compress-Archive -LiteralPath .\school-p63-level-03\raw -DestinationPath .\school-p63-level-03-raw.zip -ErrorAction Stop
```

**手順7の結果**　ZIPの原録音と励振を検証した。コールバック1,500回で計720,000標本を取得・提出した。PortAudioの状態フラグは0件だったが、両方向のAPI時刻には各1,498回の不連続診断があった。保存配列から未補正の全長IRを推定し、−0.1〜1秒での主ピークは85.996 msだった。電気的なI/O基準値は今回の経路では未測定。[結果・周波数応答・再現手順](research/p6-3-school-wasapi-ir.md)

**手順8　同じ条件で音響IRを1回測定する**　03は保存済みのレベル確認からクラウドでIRを計算した。次は学校PCで既存の `audio measure` を使い、別のストリームで録再してIRを計算・保存する。マイク位置、アンプ、ゲイン、USB MAIN Aの割り当てを保ち、同じPyRIRフォルダーで次の1行を1回実行する。ASIO用校正は指定しない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio measure --inventory school-p63-devices-01.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode shared --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --output school-p63-ir-01
```

録再15秒に逆設計・IR計算・保存の時間が加わる。終了後は `school-p63-ir-01/session.json` を共有する。エラーで索引が生成されなかった場合は、PowerShellのエラー文を確認する。

**手順8の結果（16:02開始、日本時間）**　測定01の索引は `mode=measure`、`completed`、`acquisition_status=valid`。予定した720,000標本をすべて取得した。I/O遅延校正の指定はなく、`response_computed=true` で結果バンドルにIRレコード `r_000001` を保存した。録音全体のピークは−31.75 dBFS、RMSは−46.75 dBFSで、レベル確認03との差（01−03）はそれぞれ−0.27 dB、−0.025 dBだった。クリッピング候補と警告は0件。冒頭・末尾各0.5秒のRMSは−79.41、−76.50 dBFSで、差の+2.91 dBは末尾上昇警告のしきい値（+3.01 dB）を下回った。01の主ピーク位置は索引に含まれない。[測定01の索引](research/school-p63-ir-01-session.json)

**手順9　保存した全長IRを共有する**　学校PCのPyRIRフォルダーで、次の4行を上から順に同じPowerShellで実行し、できた `school-p63-ir-01-comparison.zip` を共有する。各録音の違いを見るために必要な、結果マニフェストと測定01の全長IRのNPYだけを取り出す。

```powershell
$dir = '.\school-p63-ir-01\result'
$m = Get-Content -LiteralPath (Join-Path $dir 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$ir = $m.arrays | Where-Object role -eq 'ir'
Compress-Archive -LiteralPath (Join-Path $dir 'manifest.json'),(Join-Path $dir $ir.path) -DestinationPath '.\school-p63-ir-01-comparison.zip' -ErrorAction Stop
```

受領後、結果バンドルID・IRレコードが参照するNPY・SHA-256を照合する。保存時の時間原点を保って03と01の主ピーク位置・振幅を求め、共通の時間窓・周波数軸で振幅応答を比較する。

**手順9の結果**　測定01の結果バンドルIDと全長IRのNPYを照合した。2回とも未補正の主ピークは離散ラグ+4,128標本、補間位置の差は−0.028標本だった。帯域両端では振幅の差が大きかった。[帯域ごとの数値と比較図](research/p6-3-school-wasapi-ir.md#wasapi共有で独立に録音した2回の比較)

**手順10　Windowsの共有モードの設定を読み取る**　同じ学校PCで `Win + R` → `mmsys.cpl` → Enter。「再生」タブで `A (Yamaha URX44V)` のプロパティを開き、「詳細」の「既定の形式」を控える。「録音」タブの同名の機器でも同じ表示を控える。チャンネル数・ビット数・Hzのうち表示される項目を、そのまま文字または画像で共有する。表示が無い項目は「表示なし」とする。これはWindowsが選択している形式の記録であり、設定変更・テスト音再生・再録音は不要。PyRIRが要求した入出力float32・48 kHzと照合する。表示の一致だけでは、内部のすべての信号処理や変換の有無までは分からない。

**手順10の結果（2026-11-25、日本時間）**　利用者が確認したWindowsの共有モードの既定形式は、再生A・録音Aともに「2 チャネル、24 ビット、48000 Hz」。添付の「Aのプロパティ」1画面にも同じ表示がある。11月24日のPyRIRの形式照会と録再では両端に2チャンネル・48 kHzを要求し、それぞれ左チャンネルを使った。24ビットはWindowsの既定形式に表示されたビット深度、float32はPyRIRがPortAudioへ渡す、または受け取る標本の形式である。設定レートは整合する。実行中に共有経路の内部で行われた形式変換や再サンプリングの有無までは、この画面から確定できない。[利用者の記録](history/2026-11-25.md)／[共有モードの個別照会](research/school-p63-check-01.json)

**手順11　同じ端点のWASAPI排他モードを個別に照会する**　学校PCで使ったPyRIRフォルダーから、次の1行を1回実行する。前回の一覧で同じURX44VのA入力・A出力を選び、共有モードから排他モードへ要求を変える。Windowsの既定形式や配線の操作、テスト音再生は不要。`--enable-asio` は保存した一覧と同じDLLで列挙するための指定。確認するhost APIはWindows WASAPIである。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory school-p63-devices-01.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode exclusive --enable-asio --output school-p63-exclusive-check-01.json
```

出力の `school-p63-exclusive-check-01.json` を共有する。形式照会に失敗した場合も結果を残す。ファイルが作成されなければ、表示されたエラー文を共有する。ここでは全二重ストリームの開始や実録再は行わない。

**手順11の経過（2026-11-25）**　画面に `AudioConfigurationError: audio catalog changed; enumerate again and explicitly reselect devices` が表示された。一覧01と今回列挙したhost API・機器の記述が一致せず、入出力の形式照会前に停止した。利用者はPCとインターフェースの再起動が原因と推測している。変化した項目は未確認。[利用者の報告](history/2026-11-25.md)

次は同じ学校PCのPyRIRフォルダーで、現在の一覧を別名で保存する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output school-p63-devices-02.json
```

`school-p63-devices-02.json` を共有し、一覧01との差分と、Windows WASAPIのA入力・A出力の現在の番号を確認する。確認した番号と一覧02を使って手順11を再試行する。排他モードの成否は未判定。

**一覧02の照合結果（11月25日 08:43、日本時間）**　一覧01・02はいずれも5つのhost API、55件のデバイスを含む。機器一覧の差はWindows WDM-KSの8端点（ID 47〜54）の並び替えと、それに伴う同APIの既定入力・出力の番号変更（47→53、48→54）だった。既定の機器名はどちらも従来どおりで、WASAPIの全項目も一致した。再起動が並び替えの原因かは特定できない。一覧02で `Windows WASAPI`（ID 3）の `A (Yamaha URX44V)` を選び直した。入力38・出力29は各2チャンネル、報告既定レートは48 kHz。[一覧01](research/school-p63-devices-01.json)／[一覧02](research/school-p63-devices-02.json)

一覧02を使い、学校PCのPyRIRフォルダーで排他モードの個別形式照会を1回行う。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory school-p63-devices-02.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode exclusive --enable-asio --output school-p63-exclusive-check-02.json
```

結果の `school-p63-exclusive-check-02.json` を共有する。ファイルが作成されない場合は画面のエラー文を共有する。ここでは形式照会のみを行う。

**手順11の結果（2026-11-25、日本時間14:24）**　診断内の機器一覧は一覧02と取得日時以外が一致した。WASAPI排他、A入力38・A出力29、48 kHz・float32・各2チャンネルで入出力とも個別形式照会は `passed`。各ステレオペアの左を選択した。`duplex_probe.status` は `not_requested` で、録再は行っていない。ここでのfloat32はアプリが要求したデータ形式である。[診断02の原本](research/school-p63-exclusive-check-02.json)

**手順12　排他モードで全二重ストリームを開閉する**　同じ1台のURX44Vの入出力を同時に開けるかを確認する。URX44Vを使用中の他の音声アプリを閉じ、学校PCのPyRIRフォルダーで次の1行を実行する。出力先は新規の診断ファイルで、録音・スイープ再生は開始しない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory school-p63-devices-02.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode exclusive --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --probe-duplex --output school-p63-exclusive-duplex-01.json
```

`school-p63-exclusive-duplex-01.json` を共有する。診断ファイルが作成されない場合は画面のエラー文を共有する。

**手順12の結果（2026-11-25、日本時間14:27）**　一覧02と診断内の機器一覧は取得日時以外が一致した。前回と同じ排他モードのA入力38・A出力29を48 kHz・float32・各2チャンネルで同時に開き、正常に閉じた（`passed`、`close_error=null`）。開いた時点で非稼働、`stream_started=false`。API報告のレートは48 kHz、レイテンシは入力19 ms・出力34 ms。共通クロックの根拠は同一機器使用の申告であり、物理的な往復遅延は未測定。[排他モードの診断原本](research/school-p63-exclusive-duplex-01.json)

**手順13　排他モードで最初のレベル確認を1回行う**　再起動後の本体で、共有モードの音響測定と同じ配線・送り・ゲインになっていることを確認する。再生はUSB MAIN A → CH3（STEREOへの送りON・パンL63）→ LINE OUT L → ORANGE CRUSH MINIのINPUT。録音はSM58 → CH1、CH1の全SEND TOはOFF、PCへのUSB MAIN Aの録音元はCH 1/2。URX44Vを使う他の音声アプリを閉じ、学校PCのPyRIRフォルダーで次の1行を1回実行する。前無音1秒、スイープ10秒（20 Hz〜20 kHz、−36 dBFS）、後無音4秒の計15秒を録再する。[使用する設定](research/school-p61-minus36.json)

```powershell
.\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-p63-devices-02.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode exclusive --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --output school-p63-exclusive-level-01
```

`school-p63-exclusive-level-01/session.json` と、アンプからスイープが聞こえたかを共有する。索引が作成されなければエラー文を共有する。

**手順13の結果（2026-11-25、日本時間14:31）**　排他レベル確認01でスイープは聞こえたが、再生中を通じて「バチッ」「ブツッ」という短い音が、およそ1秒に1回、不規則な間隔で聞こえたと利用者が報告した。索引では `completed`・取得 `valid`。予定した720,000標本すべてが有限値で、録音ピーク−31.75 dBFS、全体のRMS−46.71 dBFS、入力クリッピング候補0標本、警告0件。IRは計算していない。同じ励振条件での共有モードのレベル確認03と全体のRMS差は約+0.013 dBで、短い異音の有無や発生時刻はこの平均値から判定できない。取得の判定と聴取所見をともに保持し、排他経路の音質評価は保留する。[排他01の索引](research/school-p63-exclusive-level-01-session.json)／[共有03の索引](research/school-p63-level-03-session.json)／[利用者の原文](history/2026-11-25.md)

**手順14　排他レベル確認01の原録音と取得診断を共有する**　学校PCのPyRIRフォルダーから次の1行で、既存の `raw` フォルダーを圧縮して共有する。追加の録再やゲイン・バッファの変更は不要。

```powershell
Compress-Archive -LiteralPath .\school-p63-exclusive-level-01\raw -DestinationPath .\school-p63-exclusive-level-01-raw.zip -ErrorAction Stop
```

受領後、索引のrawバンドルIDと録音IDを照合し、保存励振とマイク録音を調べる。スイープの周波数変化を考慮して、短い突発成分や欠落の候補を探し、共有03の録音とも比較する。ブロックごとの標本数・状態フラグ・API時刻は別に確認する。保存された励振はアプリの出力用データであり、物理出力を別に録音した波形は含まれない。API時刻の不連続だけで聴取した音の原因とは判断できない。

**手順14の結果**　保存励振は前日の共有03とビット一致。マイク録音の広帯域の突発成分は排他01で9群、共有03で0群。両方ともアプリの取得・提出カウンターは連続し、PortAudioの状態フラグは0件だった。測定日・再起動をまたぐ比較のため、モードとの因果関係は未確定。[スペクトログラム・時刻・照合結果](research/p6-3-exclusive-clicks.md)

**手順15　今の機器状態で共有モードの比較録音を1回行う**　排他01の直後の配線・ゲイン・USBパッチ・バッファ設定を保つ。再起動や機材変更があれば結果に付記する。学校PCのPyRIRフォルダーで、WASAPIだけを共有モードにした同じ−36 dBFS・15秒のレベル確認を1回実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-p63-devices-02.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode shared --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --output school-p63-shared-after-restart-01
```

録音後に次の1行を実行し、できたZIPと、同じパチパチ音が聞こえたかを共有する。録音でエラーが出た場合は、再試行せずエラー表示を共有する。

```powershell
Compress-Archive -LiteralPath .\school-p63-shared-after-restart-01\session.json,.\school-p63-shared-after-restart-01\raw -DestinationPath .\school-p63-shared-after-restart-01-review.zip -ErrorAction Stop
```

**手順15の結果**　11月25日14:51開始の共有01では「パチパチ音は全く聞こえなかった」と利用者が報告した。録音の広帯域スコアは最大3.52 dBで、排他01と同じ12 dB基準で0群だった。励振は排他01とビット一致し、録音ピーク−31.67 dBFS、取得720,000標本、入力クリッピング候補0件。[同日比較の結果と図](research/p6-3-exclusive-clicks.md#11月25日の共有モード対照録音)

**手順16　排他モードに戻して再現性を1回調べる**　同じURX44Vの配線・ゲイン・バッファ設定を保ち、使用中の他の音声アプリを閉じる。学校PCのPyRIRフォルダーで次の1行を実行する。モード以外の録再条件は共有01と同じで、保存先は新しい排他02である。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-p63-devices-02.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode exclusive --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --output school-p63-exclusive-level-02
```

録音後、次の1行で結果をまとめ、ZIPとクリック音が聞こえたかを共有する。録音時にエラーが出た場合は表示を共有する。

```powershell
Compress-Archive -LiteralPath .\school-p63-exclusive-level-02\session.json,.\school-p63-exclusive-level-02\raw -DestinationPath .\school-p63-exclusive-level-02-review.zip -ErrorAction Stop
```

**手順16の結果**　排他02でも利用者にクリック音が聞こえ、マイク録音では同じ12 dB基準で10群を検出した。間の共有01は0群だった。排他02は720,000標本を取得、クリッピング候補は0標本。末尾0.5秒のレベル上昇警告はスイープ中の10群と時間帯が異なる。[3試行の結果と図](research/p6-3-exclusive-clicks.md#排他02での再現確認)

**手順17　要求ブロック長だけを変えて排他モードを1回確認する**　ここまでの2回はブロック長をホストに任せ、実際のコールバックは480標本（10 ms）だった。今回はPyRIR側で960標本（20 ms）を要求する。Windows・ドライバの設定、物理配線・ゲイン・励振、希望遅延は同じ条件を使う。これはアプリに渡すフレーム数の要求で、機器内部のバッファサイズはこの指定だけでは分からない。学校PCのPyRIRフォルダーで以下を1回実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-p63-devices-02.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode exclusive --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --blocksize 960 --output school-p63-exclusive-b960-01
```

録音が完了したら、次の1行で索引とrawをまとめ、ZIPと聴取所見を共有する。開けなかった場合はエラー表示を記録する。この1回で実際のコールバック長、取得状態、同じ検出基準での突発成分を調べる。仮に異音が消えても、1試行での観測として扱う。

```powershell
Compress-Archive -LiteralPath .\school-p63-exclusive-b960-01\session.json,.\school-p63-exclusive-b960-01\raw -DestinationPath .\school-p63-exclusive-b960-01-review.zip -ErrorAction Stop
```

**手順17の結果**　アプリの実コールバックは960標本×750回だった。利用者はスイープを聞き取る前に1回の発音を報告した。マイク録音では先頭無音区間0群、スイープ開始予定から0.559秒の位置に1群、後無音区間0群だった。発音源と聴取の正確な時刻は未確認。[数値と図](research/p6-3-exclusive-clicks.md#960標本での初回録音)

**手順18　960標本の条件を固定してもう1回調べる**　960標本での初回に見られた傾向が、別にストリームを開いた場合にも現れるか確認する。再起動・再配線・ゲイン変更は不要。学校PCのPyRIRフォルダーで次の1行を1回実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-p63-devices-02.json --host-api 3 --input-device 38 --output-device 29 --input-channel 1 --output-channel 1 --input-stream-channels 2 --output-stream-channels 2 --sample-rate 48000 --wasapi-mode exclusive --enable-asio --clock-evidence "USB接続した同じ1台のURX44VのWASAPI入力Aと出力Aを使用" --measurement-config docs/research/school-p61-minus36.json --blocksize 960 --output school-p63-exclusive-b960-02
```

完了後に次の1行を実行し、ZIPと聴取所見を共有する。異音は「スイープを聞き取る前／聞こえている間／終了後」のどこで聞こえたか、あるいは聞こえなかったかを記録する。エラー時は表示を共有する。ここまでの両試行を同じ基準で評価し、結果にかかわらず同設定の反復はここで一区切りとする。

```powershell
Compress-Archive -LiteralPath .\school-p63-exclusive-b960-02\session.json,.\school-p63-exclusive-b960-02\raw -DestinationPath .\school-p63-exclusive-b960-02-review.zip -ErrorAction Stop
```

**手順18の結果・この反復の終了**　960標本の2回目もスイープを聞き取る前に1回の発音があり、利用者の印象では両回とも録音開始前の可能性がある。保存録音の先頭無音は両回とも候補0群。スイープ中は初回が録音開始1.559秒、2回目が1.208秒の各1群で、両回とも後無音は0群だった。どちらも960標本×750回、全720,000標本を取得した。この構成の反復は終了とし、発生源と収録外の時刻は未確定として残す。[両回の比較と図](research/p6-3-exclusive-clicks.md#960標本での追試と結論)

## 7. ユーザーが予定する実機候補（2026-11-11）

ユーザーはWindows 11へUSB接続する候補としてYAMAHA URX44V、AG-03、ZOOM Live track L-8を挙げた。各機器の標準ドライバを使用し、その同じ機器の出力へスピーカー、マイク入力へマイクを接続する計画。全機種で試すかは未定であり、3機種すべての試験を必須にしない。原文は[履歴](history/2026-11-11.md)に保持する。表記は公開製品名のAG03、LiveTrak L-8へ対応付け、AG03は初代として調査した。実物の正確な型番・版はP4.1で確認する。

**2026-11-17、URX44VのWindows 11／ASIO／入力1・出力1／48 kHz・float32／driver 512標本でP4.3を完了。** [反復結果・図](research/p4-3-school-loopback-repeats.md)、[初回結果](research/p4-3-school-loopback-01.md)、[60秒取得結果](research/p4-3-school-loopback-long-01.md)、[中断・新規取得の結果](research/p4-3-school-loopback-cancel-reopen-01.md)を参照。55秒スイープのIR・遅延と、他構成は未評価。この時点で初代Volt 4は一覧・個別形式照会・未開始open／closeまでの確認。12月12日に[連続レベルモニターの実機記録](#p72a-volt4)を追加した。以下の公開仕様を実機成功と混同しない。初期Python環境はWindows x64で、Windows on Armを追加しない。

| 検証候補 | 公開資料で確認した条件 | 初回試験で確認する経路 |
| --- | --- | --- |
| YAMAHA URX44V | [URX公式](https://jp.yamaha.com/audio/music-audio-production/products/interfaces/urx/)に実機名、6アナログ入力／4出力、USB MAIN・SUB、DSPミキサー／エフェクトを記載。USB MAINは18トラック録音／18トラック再生。[Yamaha Steinberg USB Driver](https://jp.yamaha.com/support/updates/yamaha-steinberg-usb-driver-for-win.html)のWindows 11向け配布とURXシリーズへの言及を確認 | USB MAIN、ASIO論理入力1・出力1。案内・ユーザー申告のLINE L→入力1 XLR、CH1の送りoff、USB DAW1/2→CH3/4→STEREO、HA−8で15秒×5回を確認。写真による全経路の同定は未実施。詳細は下記記録と[学校PCの手順](urx44v-first-run.md) |
| YAMAHA AG03（初代として調査） | [公式仕様](https://jp.yamaha.com/audio/streaming-gaming/products/mixers/ag/ag03/specs.html)はUSB 2入力／2出力、最大192 kHz・24 bit、WindowsではYamaha Steinberg USB Driverを使用。[公式録音ガイド](https://jp.yamaha.com/products/contents/music_production/webcasting_mixer/guide/mobile.html)はDRY CH 1-2とMONITOR MUTEの本体経路を説明 | マイクCH1、TO PC＝DRY CH 1-2、MONITOR MUTE onを初回候補にする。マイクをUSB録音へ送り、直接モニターからスピーカーへ戻さない。ソフト側の入力モニターもoff。ガイドの接続例はiPadであり、本体経路の確認とWindows/PyRIR動作確認を区別する |
| ZOOM LiveTrak L-8 | [公式製品](https://zoomcorp.com/en/us/digital-mixer-multi-track-recorders/digital-mixer-recorder/LIVETRAK-L-8/)はUSB 12入力／4出力。[公式サポート](https://zoomcorp.com/en/us/digital-mixer-multi-track-recorders/digital-mixer-recorder/LIVETRAK-L-8/l-8-support/)にWindows 10/11 64-bit用L-8 Driver v1.2.0を掲載。[操作マニュアル](https://zoomcorp.com/media/documents/E_L-8_02.pdf)の印刷76–81ページではUSBオーディオを96 kHzで使用不可と説明 | 44.1／48 kHzで使用し、初回はPyRIR既定48 kHz。USB入力の並びはMASTER L/Rの後にCH1等があるため、録音はマイクの個別入力を選ぶ。PC戻りはCH7/8のUSB選択で出力へ送り、マイクを同じスピーカーへ戻さない。チャンネル番号はP4.1の列挙と端子試験で対応付ける |
| UNIVERSAL AUDIO Volt 4（初代／Gen 1） | [初代公式マニュアル](https://help.uaudio.com/hc/en-us/articles/8588391492372-Volt-4-Hardware-Manual)は4入力／4出力、24-bit、44.1／48／88.2／96／176.4／192 kHz。[公式ASIO導入案内](https://help.uaudio.com/hc/en-us/articles/54032985528212-How-to-Install-the-Volt-ASIO-Driver-for-Windows)は全Voltモデルを対象とする | ユーザー自宅Windows 11で一覧取得と入力1／出力1・48 kHz／float32の個別形式照会・未開始全二重open／close成功を確認。ASIO host API `2`、同一入出力device `24`、最大4入力／4出力。[確認記録](research/p4-1-volt4-checks.md)と[初回手順](volt4-first-run.md)。番号は当時の一覧に限る。その後、[連続モニターの入出力表示と停止後の画面](#p72a-volt4)を確認。単発録再の保存・物理同期・実測遅延は未検証 |

ドライバはメーカーが当該型番・OS向けに配布する公式版を想定する。上記ヤマハ配布ページの確認時タイトルはV2.1.12、Windows 11/10 64-bit。実際の導入版は試験時に記録する。AG03の[公式サポート](https://jp.yamaha.com/audio/streaming-gaming/products/mixers/ag/ag03/support.html)は、USB Driver V2.1.3以降に旧AG DSP Controllerが対応せずAG Controllerを使用する旨を案内している。制御ソフトとドライバを混同しない。

測定経路は、PCの励振→選択した機器の出力→スピーカー→音響経路→マイク→同じ機器の入力→PC。アンプ内蔵スピーカーは適切なライン出力から接続し、パッシブスピーカーならアンプを介する。初期1入力1出力ではスピーカー1台分の出力とマイク1入力を選ぶ。複数インターフェースを接続していても、ある機器の出力と別機器の入力を組み合わせない。

測定時は、意図しないCOMP・EQ・リバーブ・ゲート等を無効／フラットにし、PC再生音を録音へ直接混ぜる配信用ループバックを避ける。AG03の[公式配信ガイド](https://jp.yamaha.com/products/contents/music_production/webcasting_mixer/guide/index.html)ではTO PC＝LOOPBACKにPC再生音が含まれる。これはケーブルで往復遅延を事前計測する電気的ループバックとは別である。また、マイク音を測定スピーカーへ戻す直接／ソフトモニター経路も避ける。発振しない程度でも測定対象の経路を変えるためである。

P4.1当時の記録: 追加回答を受けて、自宅の初代Volt 4で一覧照会を実施。ユーザーのJSONでPython 3.12.10とASIOの4入力／4出力の列挙を確認した。続くJSONで入力1／出力1・48 kHz／float32の個別照会成功を確認した。さらに未開始全二重open／closeが成功し、この構成でP4.1の初回確認を完了した。その後、別依頼のP4.2で録再取得を実装した。

まず使い慣れた1台・48 kHzでP4の録再と電気ループバックを確認し、P5の音響測定へ進む。別機器に切り替える場合は各機器の構成・設定を記録し、必要なループバック校正を取り直す。P4.1で音声ライブラリ・ASIO有効化と照会を実装したが、候補機器の実機結果がそろうまで「対応確認済み」にしない。機器型番を数値コアへ固定する変更は行わず、録再はP4.2以降で進める。

### 2026-11-12: P4.3の最初の候補をURX44Vへ変更

自宅にループバックケーブルがないという追加回答を受け、学校のWindows 11＋URX44Vで新しい一覧から進める。[準備手順と公式資料の確認範囲](urx44v-first-run.md)を参照。USB MAINと本体用電源を使い、DSPのInput Source／Rec Point／Output Patchを確認する。Volt 4のIDや実機成功を流用せず、2026-11-17に学校のURX44Vの一覧01・driver画面を確認した。driver v2.1.11／Standard／512 Samples、一覧時点で44.1 kHz。その後ユーザーが48 kHzへ変更し、一覧02でもASIO host 2／device 28を確認。ASIOの報告既定値は44.1 kHzのままなので、要求48 kHzの未開始openで確認する。[確認記録](research/p4-3-urx44v-checks.md)を参照。この準備時点では未開始open・実録再は未確認だった。単独DriverとTOOLS同梱の版・更新要件を区別する。

2026-11-17、URX44VのASIO 2／device 28／論理入力1出力1／48 kHz／float32で個別形式照会と未開始全二重open／closeに成功。streamは48 kHz、未開始でactive=false、エラーなし。この照会時点では実録再は未検証だった。ユーザー指定の再生先はPHONES 1、入力はch1のXLRを予定し、PHONES側をステレオTRSで片側に分岐する接続を提案している。TS直接挿入の許容をメーカー確認済みとはしない。

その後ユーザーが分岐なし・TRS→XLRオスありと回答してLINEを提案し、今回の電気的確認をOUTPUT LINE L→入力1 XLRへ整理した。スピーカーやヘッドホンは使わない。後でPHONES経路を使う場合は、その経路の遅延・音量・接続を別に確認する。

同日の初回15秒`school-loopback-01`で720,000標本のvalid/complete取得、全1,407 callbackで欠損通知なし、保存・WAV一致を確認。HA−8の申告を記録し、主ピーク遅延33.822673 msを算出した。開始時のゼロ区間とAPI時刻不連続は留意点として残す。物理配線は案内とユーザー申告に基づき、写真や独立した端子同定は未実施。この単発実績を別機器・PHONES経路・別設定・反復安定性へ一般化しない。

### 2026-11-17: URX44Vの15秒×5回を確認

`school-loopback-01`〜`05`の原録音・励振・全長IRを保持し、[反復結果・図](research/p4-3-school-loopback-repeats.md)へ記録した。今回確認した範囲は次のとおり。

| 項目 | 確認結果と範囲 |
| --- | --- |
| 構成 | Windows 11、URX44V、Yamaha Steinberg USB Driver v2.1.11／Standard／512標本、ASIO host 2／入出力device 28／入力1出力1、48 kHz／float32。実励振・測定設定・選択ASIO記述は全回一致 |
| 開始方式 | 各試行で独立したstreamをopen／start／終了／close。5つのstream IDは別。同じopen内でのstop/startや、再接続後の安定性とは区別 |
| 取得・保存 | 全回valid/complete、720,000標本、1,407 callback、標本カウンタ連続、callback欠損通知・クリップ候補なし。原NPYと交換用WAV計10本がビット一致 |
| 遅延の観測安定性 | 中央値1,623.4883294290205標本＝33.82267352977126 ms、全範囲1.1786635923272115e−5標本、標本標準偏差4.777418606913628e−6標本。全5回を含めて事前目標の全範囲≤0.1標本を満たす |
| 一覧変更の履歴 | 初回は一覧02。その後Windows既定出力と他APIの並びが変わり照合で停止。一覧03のASIO記述は初回と全項目一致し、02〜05は同じ一覧03で成功。全OS設定が不変だったとは扱わない |
| 開始部分・API時刻 | 全回で前無音内の冒頭1,024標本ゼロ、API時刻に同様の不連続を観測。開始時の原因は未確定で、音声欠損・クロックドリフトの認定や時刻補正はしない |

遅延の小さいばらつきは今回条件での観測安定性であり、表示桁数の絶対精度や将来の校正値の有効性を保証しない。アナログ段の非飽和・物理クロック精度・音響測定時の原点対応も自動認定しない。この反復確認時点ではP4.4の利用者向け校正統合は未実装だった。

### 2026-11-17: URX44Vの60秒単一stream取得を確認

[60秒取得結果](research/p4-3-school-loopback-long-01.md)は前1秒＋55秒スイープ＋後4秒、公称−20 dBFS、blocksize 0／latency high、診断容量10,000・管理予算256 MiB。全5,625 callbackが512標本、所定2,880,000標本、valid/complete、カウンタ連続、正常終了、クリップ候補なし。選択ASIO・取得設定・一覧fingerprintは反復02〜05と一致し、測定設定の差はスイープ10秒から55秒への変更のみ。録音peak−22.719192 dBFS、末尾57–60秒RMS−113.054 dBFS。指示した`--no-wav`で正本を保存し、WAV製品既定onは変えていない。

前無音内の冒頭1,024標本ゼロとAPI時刻の不連続は引き続き観測し、原因未確定として保持する。55秒励振の逆設計・IR・遅延は未評価で、15秒反復の観測安定性を長時間の遅延評価へ転用しない。この時点では今回構成の60秒の取得・保存までを確認し、中断・再開を次の試験として残していた。その後の結果は下記に分けて記録する。

### 2026-11-17: 中断・部分保存・新規取得を確認し、今回構成のP4.3を完了

[中断・新規取得の結果](research/p4-3-school-loopback-cancel-reopen-01.md)では、538,112標本（11.2106667秒）を取得してCtrl+Cで中断した。状態はinvalid/partial、outcome cancelled、理由keyboard_interruptのみ、取得・後始末エラーなし。部分原録音と全長励振を保存した。続く別streamの15秒取得は720,000標本のvalid/completeで、正常終了・保存を確認した。両試行のWAV offは共有用の指定で、製品既定onを変えていない。

中断回は無効測定として保持し、再取得のIR・遅延比較は同レポートを参照する。既存5回の反復群へ追加せず、その観測安定性を校正の再利用保証にしない。これにより当該Windows 11／URX44V／ASIO／48 kHz／driver 512標本／LINE→INPUT 1構成のP4.3を完了した。API時刻と冒頭ゼロの原因未確定、55秒励振のIR・遅延未評価は残る。物理切断・USB再接続・再起動・同じopen内のstop/start・別設定・別機器の実機成功へ一般化しない。この中断・再取得確認後、別依頼のP4.4で[校正API／CLI](loopback-calibration.md)を実装した。この実装時点では新コマンドのWindows 11実機確認は未実施だった。後続の確認は下記へ分け、以前の取得結果のオフライン再生と新しい録再を区別する。

### 2026-11-17: P4.4校正コマンドの取得から読込みまでを確認

Windows 11＋URX44V／ASIO／48 kHz／Yamaha Steinberg USB Driver v2.1.11・Standard・512標本で、[school-calibration-02](research/p4-4-school-calibration-02.md)の取得→IR解析→校正→保存→読込みという機能フローを確認した。受領した`school-calibration-02-info.json`は先のsessionの全フィールドと一致し、`completed`／全5回採用／`stable_provisional`、`calibration_verified=true`、`bundle_warnings=[]`を報告した。読込みはユーザーPCのloaderによる検査結果であり、クラウドでの再取得や02の配列再解析ではない。

[校正01](research/p4-4-school-calibration-01.md)の2回目に見られた約1標本差は原録音でも確認済みで、原因は未解決。02の安定結果で01を置き換えず、`restart_verified=False`を維持する。今回の機能フロー確認をP4／V3の絶対精度・再利用条件全体の合格へ広げない。追加のローカル操作は求めず、次の開発工程P5.1はユーザー依頼待ちで未実装とする。


### P5.1着手時の音響測定予定と汎用性（2026-11-17）

ユーザーは予定経路をPHONESのヘッドホンから、URX44VのLINE L→小型ギターアンプ→マイクへ変更した。前回の電気ループバックと出力端子は共通だが、受音経路・ゲイン・音響系まで同じとはせず、校正値を自動適用しない。アンプ・スピーカー・マイク・室を含む相対応答を測る予定で、音響測定の実機成功はまだない。アプリは従来どおり同一機器・共通クロックの範囲の汎用実装とし、URX固有の機種判定や固定ID・固定遅延補正を入れない。機種ごとの確認済み範囲はこの表へ分けて記録する。

<a name="p72a-school"></a>

### 2026-12-12　URX44Vの連続レベルモニター（P7.2a）

**初版の動作中。** 学校のWindows 11で「無音で開始」を実行した画面では、入出力ともYamaha Steinberg USB ASIO（ID 28）ch 1、48 kHz。入力はピーク−34.3 dBFS、RMS −42.6 dBFS、開始後の最大ピーク−19.7 dBFS。出力は無音で、クリップ候補は入出力とも0標本だった。この画面の−20 dBFSは反復用の設定で、当時の反復時の出力値は読み取れない。

利用者によると、反復時にアンプから音が出ず、本体のチャンネルの「Input Source」を `USB MAIN A` から `USB DAW 1/2` に替えるとスイープが聞こえた。学校で以前使った再生経路は、[ASIO出力1ではUSB DAW 1 → CH3](research/school-acoustic-setup-d044-3-01.json)、[WASAPI共有の出力AではUSB MAIN A → CH3](research/p6-3-school-wasapi-ir.md)。アプリの出力メーターからは機器内の送り先やアンプでの発音は分からない。

「未取得」の表示は無音開始で約5〜6秒、反復開始で約5秒続いたとの報告。その後は入力の変化を追えた。初版の待ち時間は利用者の体感による。[初回の報告](history/2026-12-12.md#p72a-startup)

**[D067](decisions.md#d067)改訂後の停止画面。** 同じASIO入出力で、対数サインスイープの設定は−20 dBFS、前後無音を含め15秒／回。開始後の最大ピークは入力−35.3 dBFS、出力−20.0 dBFS、クリップ候補は両方とも0標本だった。反復時だけ表示される「測定信号」の準備時間と出力の最大ピークから、反復モードでの結果と判断した。画像だけでは何回再生したか、停止操作から消音まで何秒かかったかは分からない。

初回表示までの目安は **5.61秒**。内訳は起動0.18秒、測定信号0.01秒、機器の確認3.58秒、接続1.71秒、入出力の開始0.00秒、初回の集計0.13秒だった。機器の確認と接続で計5.29秒（約94%）を占めた。各値は画面が通知を受けた時刻から求めた概算で、ドライバ内の処理別の時間や音の往復遅延は特定できない。利用者の体感は改訂前とほぼ同じで、短縮幅を数値で比較できる初版の計時記録はない。[再確認の報告](history/2026-12-12.md#p72a-asio)／[時間の読み方](level-monitor.md#startup)

**[D068](decisions.md#d068)改訂後。** 「無音で開始」の初回表示は利用者の申告で3.40秒。「測定信号を反復」の停止画面では **3.46秒** だった。入出力ともYamaha Steinberg USB ASIO（ID 28）ch 1、48 kHz。反復設定は−20 dBFS、15秒／回。開始後の最大ピークは入力−30.3 dBFS、出力−20.0 dBFSで、クリップ候補は両方とも0標本だった。

反復時の内訳は起動0.26秒、測定信号0.01秒、機器の確認1.36秒、接続1.70秒、入出力の開始0.00秒、初回の集計0.14秒。項目ごとの丸めで合計は3.47秒になる。D067と比べて初回表示が2.15秒、機器の確認が2.22秒短く、接続はほぼ同じだった。改訂前後各1回の比較で、毎回の短縮幅は分からない。[利用者の報告](history/2026-12-12.md#p72a-asio-result)

<a name="p72a-volt4"></a>

### 2026-12-12　初代Universal Audio Volt 4の連続レベルモニター（P7.2a）

自宅PCでGUIの起動に成功し、入力・出力とも開始後の反応が速く快適との[利用者の報告](history/2026-12-12.md#home-volt4)。機種・世代は本人の申告。停止後の画面ではASIOの入出力とも Universal Audio Volt（ID 24）ch 1、48 kHz。対数サインスイープは−20 dBFS、前後の無音を含め15秒／回。開始後の最大ピークは入力−13.3 dBFS、出力−20.0 dBFSで、クリップ候補はどちらも0標本。録音は保存していない。

反復時だけ計時する「測定信号」の欄と出力の最大ピークから、添付の1件を「測定信号を反復」と判断した。[学校のURX44V](#p72a-school)も[D068](decisions.md#d068)改訂後の反復時を使った。両方ともASIO、入出力ch 1、48 kHz、−20 dBFS、15秒／回。Volt 4の無音開始だけの時間は分からない。

| 画面の項目 | 学校・URX44V | 自宅・初代Volt 4 | 差（学校 − 自宅） |
| --- | ---: | ---: | ---: |
| 起動 | 0.26秒 | 0.18秒 | 0.08秒 |
| 測定信号 | 0.01秒 | 0.01秒 | 0.00秒 |
| 機器の確認 | 1.36秒 | 0.16秒 | 1.20秒 |
| 接続 | 1.70秒 | 0.08秒 | 1.62秒 |
| 入出力の開始 | 0.00秒 | 0.00秒 | 0.00秒 |
| 初回の集計 | 0.14秒 | 0.09秒 | 0.05秒 |
| **初回表示までの目安** | **3.46秒** | **0.52秒** | **2.94秒** |

「機器の確認」と「接続」の合計は学校3.06秒、自宅0.24秒。差の2.82秒は初回表示の差の約96%に当たる。各項目と総時間は別々に丸められるため、内訳の差の合計と総時間の差は0.01秒ずれる。

「機器の確認」には音声ライブラリの初期化と機器一覧の照合など、「接続」には選んだ入出力を同時に開いて状態や報告値を調べる処理が含まれる。PC、ドライバ、接続機器が異なる各1件の比較で、機種単独の影響は分離できない。[初回表示の計時](level-monitor.md#startup)はGUIが最初の集計値を受け取るまで。再生音が聞こえた時刻、音声の往復遅延、停止から消音・解放までの時間は分からない。
