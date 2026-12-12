# 音響測定のレベル確認・測定・スイープの反復

初版 2026-11-17。2026-12-12に[スイープの反復](#repetitions)を追加。[D038–D040](decisions.md)と[D072](decisions.md#d072)に基づき、励振・録音・全長IRの推定・保存と原録音の品質診断をつなぐ。測定条件の決め方は[設定パラメータガイド](parameter-guide.md)、数値処理は[逆設計・IR推定](inverse-estimation.md)、取得状態は[録再ガイド](acquisition.md)を参照する。

`audio level-check`で1回の録再後にレベルを確認し、同じ設定の`audio measure`で全長IRを保存できる。どちらも選択した出力から実際に音を出す。**単発のレベル確認は、既定では15秒の録再を終えてから結果を示す。** 保存せずに音量を調整しながら見たいときは、[GUIの連続レベルモニター](gui-quickstart.md#monitor)か[モニターAPI](level-monitor.md)を使う。`audio measurement-info`は保存物を読むだけで音を出さない。
両取得コマンドは原保存後に[品質診断](measurement-quality.md)も行う。前後各0.5秒の平均・RMS等、クリッピング候補の詳細、DC／低域偏り候補と末尾レベルの注意を保存する。品質診断専用のCLI引数はなく、警告をSNRや尾部収録完了の合否としない。
P5.3では`measure`に[事前校正の明示選択](calibration-application.md)を追加する。未選択時は以下の未補正測定のままで、校正値や現在の機器設定を自動適用しない。

特定機種に依存しない1入力・1出力の実装で、同一インターフェース・同一ドライバ・共通クロックを対象とする。URX44Vは実機確認に使っている機種の一つであり、必須機種ではない。学校のWindows 11・URX44V・ASIOで、1回ずつ測定したときの録再・保存・再解析を確認した。反復をまとめる測定は[実機確認の計画](validation-plan.md#sweep-averaging)を参照する。初めて測定するときは、導入とデバイス選択も含む[ソース版の手順](source-measurement-guide.md)を参照する。

## 1. 配線とレベルの準備

1. 使用する機器の出力をアンプ／スピーカーへ、マイクを同じ機器の入力へ接続する。各機器の許容入力・入力モード・必要な電源設定を確認し、アンプと出力側の音量を下げた状態から始める。
2. マイク入力を測定出力へ戻すモニター送りを無効にする。音響的な循環ができると、スイープ以外の音やハウリングを測ることになる。
3. [機器照会ガイド](audio-devices.md)の`audio devices`と`audio check`で、現在のhost API・device ID・ch・レートを確認する。別PCや以前の一覧の番号を流用しない。
4. 励振の帯域・時間・出力レベル、前後無音を決め、レベル確認を行う。機器のゲインを調整したら、その状態で改めて確認する。必要なSNR、アンプやスピーカーの非線形性の許容判断は利用者が行う。

学校で確認した経路は、**URX44VのLINE L → ORANGE CRUSH MINI → SM58 → URX44V入力1**である。機材設定は測定セッションごとに記録した。[実測記録](research/p5-4-school-acoustic-ir-repeats.md)

LINE Lが電気ループバック時と同じでも、アンプ・スピーカー・空間・マイクが測定対象へ加わり、入力ゲイン等も異なり得る。以前のループバック値を自動で差し引かず、未補正の全長IRを保存する。

<a name="repetitions"></a>

### 同じ場所で何回か鳴らして、1件の結果にまとめる

周囲の雑音が気になるときは、同じスイープを何回か鳴らし、録音した波形を平均できます。まず1回でレベルや響きの長さを確認してください。

1. 「測定」→「測定条件」で[本測定のスイープ回数](parameter-guide.md#p57)に**1以上の整数**を入力します。初期設定は1回です。レベル確認は常に1回です。モニターの反復や校正の試行数も変わりません。
2. 「本測定の録音時間」を確認します。初期設定は前の無音1秒、スイープ10秒、後ろの無音4秒で1回15秒です。例えば4回なら録音は60秒です。次の回まで響きが残りそうなときは、後ろの無音を長くしてください。
3. 音量と保存先を確認し、「測定開始（音が出ます）」を押します。全回が終わるまでマイクやスピーカーの位置、音量を変えないでください。途中で停止したり録音が欠けたりすると、取得できた回だけで平均することはありません。
4. 「結果」の測定履歴に、まとめて1件として並びます。反復してインパルス応答が得られたとき、「録音信号」には平均した1回分の波形が表示されます。入力のピークやクリップ候補は平均前の録音全体で確認できます。別の測定にもチェックを付けると、その結果を平均に含めずにグラフを重ねて比較できます。

**平均のしくみ**　機器の入出力を一度だけ開始し、前後の無音を含めて同じ信号を続けて再生します。1回目からすべての録音を使い、各回の開始から同じ時刻の値を符号付きのまま足して、回数で割ります。これが同期加算平均です。平均した波形に共通の逆フィルタを1回かけてインパルス応答を求め、そこから振幅と位相を計算します。各回のピーク位置を動かしたり、振幅のdB値や位相角を平均したりはしません。

**効果の目安**　同じ応答が毎回得られ、雑音が平均ゼロ、同じ電力で、回ごとに無相関なら、4回の平均で雑音の標準偏差は半分、期待電力は4分の1になります。理論上のS/N改善は約6 dBです。毎回同じように混じる音や機器のひずみは残ります。音の到着時刻が少しずれるだけで、高い音が打ち消し合って弱く見えることがあります。詳しくは[同期加算平均の根拠と限界](research/p7-3-sweep-averaging.md)を参照してください。

## 2. CLIでレベルを確認して測定する

以下はPowerShell用の構成例。`HOST_API_ID`、`INPUT_DEVICE_ID`、`OUTPUT_DEVICE_ID`は現在の一覧の整数へ置き換える。chは1始まりで、物理端子との対応を確認して選ぶ。`--enable-asio`はWindowsでASIOを使う場合だけ付け、WASAPI等では選択モードに応じた引数を使う。

出力レベルの既定は−20 dBFSのままである。低い値から確認する例として、次の内容を`measurement-config.json`に保存できる。**−30 dBFSは利用者が明示変更する例で、音圧や機材の適切なレベルを保証する値ではない。** 省略した項目は既定値を使う。

```json
{
  "output_level_dbfs": -30
}
```

レベル確認を1回行い、新しいフォルダへ保存する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio level-check --inventory devices.json --host-api HOST_API_ID --input-device INPUT_DEVICE_ID --output-device OUTPUT_DEVICE_ID --input-channel 1 --output-channel 1 --sample-rate 48000 --clock-evidence "<同じ機器の共通クロックで入出力する根拠>" --enable-asio --measurement-config measurement-config.json --output level-check-001
```

取得状態・警告と後述のレベル要約を確認する。出力設定を変えたいときは、同じ保存先を上書きせず、新しい名前で再確認する。自動増幅・自動再測定は行わない。

条件が決まったら、同じ励振条件・機器設定で1回測定する。レベル確認の保存物から自動で設定を引き継ぐ機能ではないため、引数と設定ファイルを揃える。レベル確認の先行実行をソフトが必須にするものでもない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio measure --inventory devices.json --host-api HOST_API_ID --input-device INPUT_DEVICE_ID --output-device OUTPUT_DEVICE_ID --input-channel 1 --output-channel 1 --sample-rate 48000 --clock-evidence "<同じ機器の共通クロックで入出力する根拠>" --enable-asio --measurement-config measurement-config.json --output measurement-001
.\.venv\Scripts\python.exe -m pyrir audio measurement-info measurement-001
```

上の例ではスイープを1回鳴らす。4回分を1件にまとめる場合は、`audio measure`の行の末尾を`--repetitions 4 --output measurement-004`とし、次の`audio measurement-info`にも同じ保存先`measurement-004`を指定する。回数は本測定の引数で指定し、`measurement-config.json`には書かない。

各コマンドは1行として実行する。校正未選択の`measure`は音出し前に逆フィルタを設計し、録再後に原録音を保存してからIRを計算するため、全回の録再時間に設計・解析・保存時間が加わる。処理に失敗したときに数値基準・レベル・帯域を自動で変更しない。

### 励振と設定の指定

| 指定 | 動作 |
| --- | --- |
| 励振の追加指定なし | 選択したレートと`MeasurementConfig`の他の既定値から実float32励振を生成 |
| `--measurement-config FILE` | `MeasurementConfig`の既知キーを持つJSONから生成。省略キーは既定値 |
| `--excitation-bundle DIR --excitation-record ID` | 保存した実励振をそのまま使用。再生成・正規化しない |
| `--setup-json FILE` | 校正未選択時は任意の機器・経路等の申告。校正を選択する場合は現在のドライバ・経路・接続の6項目が必須。入力・出力ゲインは各々任意。機器を操作する設定ではない |

測定設定と保存実励振の指定は排他で、bundleとrecord IDは両方が必要。選択レートと励振レートを一致させ、自動再サンプリングは行わない。低いレートで既定帯域が成立しなければ、目的に合わせて周波数条件を明示する。

設定JSONは各64 KiB以内のオブジェクトとし、重複キーや非有限値を拒否する。校正を選ばない場合のsetupは自由な実験メモで、未指定`None`と空の`{}`も使える。キーと値は非空文字列を使う。任意ゲインの `input_gain` と `output_gain` に限り、いずれも未記録を表すnullを渡せる。例えば実際に確認したゲイン、アンプ／マイクの名称、位置や距離を単位とともに記録できる。未確認値をソフトが補完せず、省略は「情報を記録していない」という意味になる。

### 主な変更項目

| 設定 | 既定値 | 対応・影響 |
| --- | --- | --- |
| 信号条件 | 48 kHz、20–20000 Hz、スイープ10秒＋前1秒＋後4秒、−20 dBFS、各10 msフェード | P01–P11。機器・目的に合う範囲を明示変更 |
| `--repetitions` | 1 | [P57](parameter-guide.md#p57)。`measure`で鳴らす回数。前後無音を含む1回の時間に回数を掛けた分を連続録音 |
| `--blocksize` / `--latency` | `0` / `high` | P43/P44。driver側のbuffer設定とは別の要求値 |
| `--timeout` | 全回の録再予定時間＋10秒 | P45。全設計・保存の所要時間やnative呼出しを強制終了する期限ではない |
| `--max-callback-records` | 10000 | P46。診断容量の超過は取得無効 |
| `--memory-budget-bytes` | 268435456 | P47。取得作業予算 |
| `--regularization-alpha` | 1e−8 | P15。`measure`の逆設計で使用 |
| `--analysis-memory-budget-bytes` | 4294967296 | P16。`measure`の逆設計・IR作業予算 |
| `--no-wav` | 未指定でWAV on | P30。交換用float32 WAVだけをoffにする |
| `--ir-wav-format` | `full` | P33。`measure`で`full`／`lag_zero`を選ぶ。全長NPYは保持 |

回数を増やすときは[診断件数とメモリの上限](parameter-guide.md#p46)に注意する。固定ブロック長なら、全回の標本数をブロック長で割って切り上げた件数が少なくとも必要になる。例えば48 kHzで15秒を4回、256標本ずつ録音すると11,250件で、CLIの既定10,000件を超える。この場合は`--max-callback-records 12000`などを指定する。上限を増やすと必要なメモリと保存する診断の容量も増える。

P33の`lag_zero`は全長IRの既知オフセットDだけを除く`z[D:]`であり、入出力システムや音響伝搬の遅延は残る。IRごとのWAVは選んだ1種類だけで、`full`を自動併存させない。事前ループバック遅延も除く②は未実装。`level-check`にはIRがないため、この選択は設けない。

## 3. レベル要約と結果の読み方

- 出力peak／RMSは、前後無音を含む**計画した励振1回分**の値である。反復しても同じ信号なので、全回分で計算したpeak／RMSと一致する。DAC端子の電圧・出力音圧・途中中断時の全再生完了を示さない。
- 入力peak／RMSは、前後無音を含む**実際に取得した全録音**の値である。部分取得ならその部分が対象となり、未取得分をゼロで埋めない。無音を除いたスイープ区間のRMS、SPL、背景雑音やSNRの推定ではない。
- 線形値はFS基準で、dBFSは基準1に対する`20 log10(値)`。peakは絶対値の最大、RMSは二乗平均平方根。未取得・空録音・非有限値・全ゼロを区別し、全ゼロの録音は警告する。
- 録音のクリッピング候補は平均前の全録音で調べる。1回だけ入力が大きすぎた場合も、平均で隠れないよう警告を残す。取得が有効なら警告付きのIRを保存できるが、録音が非クリップでもアナログ段やアンプ・スピーカーの非線形性がないとは言えない。

保存するレベル情報は`levels.output`／`levels.input`に分かれる。原保存や要約計算の途中で失敗した場合は、`levels.input`全体のnullを「未計算」として残す。計算済みの要約の`state`は`missing`（未取得）、`empty`（空）、`nonfinite`（非有限値を含む）、`zero`（全ゼロ）、`finite`を区別する。ゼロの線形値は0、dBFSはJSONの`null`であり、数学上の−∞を不正なJSON数値として書かない。非有限値が混じる場合は有限部分だけで値を作らず、要約値をnullにする。計算はfloat64でスケーリングして二乗のoverflowを避ける。極小値のRMSが線形表現で0へunderflowした場合は`rms_underflow=true`と有限なdBFSを残すが、通常の実float32音声で想定する状態ではない。

通常測定のクリッピング候補を、校正の試行採用条件と混同しない。`audio calibrate`ではその後の反復を停止するが、本測定では反復回数にかかわらず、クリッピング候補だけで取得を無効にせず、原録音と警告を残す。中断・欠損・非有限値・終了処理失敗による無効取得からは、正常なIRを生成しない。

### 前後区間と品質診断

反復時の前後区間は、**最初の回の先頭と最後の回の末尾**を使う。各回の境目に残った響きはこの診断だけで判断できない。`quality_diagnostics`には、固定した先頭／予定末尾各0.5秒の平均・RMS・peak、前後レベル比較、クリッピング候補の個数・最長連続数・最初の位置等を記録する。valid／completeの所定長で、窓が前後の実励振ゼロ区間に収まる場合だけ窓を評価する。短い無音・部分取得・非有限値等では理由付きで評価不可となり、窓を短縮したり、冒頭ゼロを飛ばしたりしない。

前区間の平均の絶対値が1e−3 FS以上ならDC／低域偏り候補、前RMSが正で末尾RMSがsqrt(2)倍以上なら末尾レベル上昇の注意を示す。前RMSが0なら別状態を残す。どれも固定の工学的な目安で、前段の非飽和・尾部収録完了・SNRは保証しない。原録音の取得状態・警告・数値を読み合わせる。詳細と出典は[品質診断ガイド](measurement-quality.md)を参照する。

IRは相対尺度で、全長のまま保存する。自動DC除去、ピーク正規化、主ピークの原点への整列、ループバック遅延の自動控除は行わない。P5.3で明示選択する場合も、未補正の全長IRを保持して別の時間軸を作る。保存した正本からの切出し・窓・周波数解析等は[再解析ガイド](reanalysis.md)へ進める。

## 4. Python APIと保存

```python
from pyrir.measurement import run_measurement, load_measurement_session

# excitation: 準備したStoredExcitation
# inventory / selection: 現在の一覧と明示した機器・ch・共通クロック根拠
# 同じexcitationを2操作へ渡す。機器側の設定も利用者が揃える。
levels = run_measurement(
    "level-check-001", excitation, inventory, selection,
    mode="level_check", enable_asio=True,
)
print(levels.to_dict())
```

レベル要約・取得状態・警告を確認してから、同じ励振と機器設定で次を実行する。

```python
measurement = run_measurement(
    "measurement-001", excitation, inventory, selection,
    mode="measure", enable_asio=True, wav=True, ir_wav_format="full",
    repetitions=1,  # 例えば4なら同じスイープを4回鳴らし、1件にまとめる
)
saved = load_measurement_session("measurement-001")
```

APIの`repetitions`は正の整数を指定する。`level_check`では1のみ使用できる。既定modeは`measure`。`setup`は任意の辞書で、Pythonの`None`は上記のJSONのnullに対応する。`acquisition_config`は既存の`AcquisitionConfig`、`inverse_config`は`measure`で既存の`InverseConfig`を指定できる。`level_check`では`inverse_config=None`と`ir_wav_format="full"`の既定のままとし、逆設計やIR書出し形式の指定をしない。校正未選択時のsetupはsessionと録音の取得flagsにsnapshotとして保持し、`Recording.acquisition["context"]`はNoneのままにする。校正を明示選択した場合の必須6項目・任意のゲイン・継続block・現在の取得contextと追加APIは[校正適用ガイド](calibration-application.md)を参照する。

戻り値は状態`status`・`mode`・`session_id`、取得結果`outcome`、原録音`recording`、IR`response`、失敗`failure`、`levels`、`quality_diagnostics`、P5.3の`calibration_selection`と`delay_analysis`、保存先とrecord ID、理由・警告を保持し、`to_dict()`で確認できる。level-checkや取得失敗ではIRがないため`response`はNoneとなる。取得・IRの成立・正本保存を別々に判断する。校正選択時は通常resultの保存後にも派生解析が続くため、補正の失敗では`response`を保持したまま全体がfailedとなり得る。トップレベル`failure`だけでなく`delay_analysis`と理由を確認する。

`control`で停止・キャンセルを要求でき、`progress`は録音callback外の進行通知として使う。CLIの中断はCtrl+Cを一度押して保存を待つ。保存や終了中の二度目の割込み、電源断、native driverのハングからの完全な回復は保証しない。`excitation_provenance`は既知の出自を引き継ぐ記録で、未知の取得時刻や機器を推定する指定ではない。

保存先は新しいsessionフォルダとし、原録音のcheckpointと解析後の結果bundleを分ける。JSON＋NPYを正本とし、値・dtype・実励振・取得診断を保持する。交換用float32 WAVは既定onで、WAVだけの失敗は正本の保存成否と分けて警告する。途中の解析や最終保存で失敗しても、保存済みの原録音を削除しない。

```text
measurement-001/
  session.json   mode・設定・状態・保存先・レベル要約・品質診断
  raw/           取得後に先に保存する原録音・診断の通常bundle
  result/        最終結果・失敗を保存する通常bundle
```

2回以上の本測定では、保存する信号の長さを次のように区別する。1回分は前後無音を含む `L` 標本、回数は `R`、逆フィルタは `M` 標本とする。

| 保存する信号 | 正常終了時の長さ | 用途 |
| --- | --- | --- |
| 実際に再生する信号 | `L` 標本 | 毎回同じfloat32信号を再生。校正との整合性も1回分の信号と逆フィルタで調べる |
| `raw/`と`result/`の原録音 | `R × L` 標本 | 全回を連続で収録したfloat32の値。レベルと品質の診断に使用 |
| `result/`でIRに結び付く解析用録音 | `L` 標本 | 各回を順にfloat64で足し、最後に回数で割ったfloat64の平均波形 |
| 全長IR | `L + M − 1` 標本 | 平均波形と逆フィルタの線形畳み込み。校正を選んだ場合も未補正の全長を保持 |

反復測定でWAVの書出しが成功した場合、`raw/`に連続した原録音、`result/`に原録音・平均波形・平均波形から求めたIRがある。いずれも交換用のfloat32ファイルなので、平均波形の全桁が必要な解析にはNPYを使う。

「IRのWAVが1種類」は、session内のWAV総数が1本という意味ではない。励振・原録音・解析用録音は別レコードとしてWAVを持ち、原保存と最終結果の間にも重複がある。[保存済みデータでの確認例](research/p5-1-measurement-replay.md)では、`level_check`は計5本（raw 2本＋result 3本）、`measure`は計8本（raw 2本＋result 6本）で、後者のIR WAVは選んだ形式の1本だけだった。全長IRのNPYを保持し、同じIRの全長WAVと`lag_zero` WAVを一緒には書き出さない。

`level-check`も原保存と最終結果を分ける。取得前の逆設計失敗や保存自体の失敗では、一部の子bundleが作られない場合がある。ファイルの存在だけで成功扱いにせず、索引の状態と理由を確認する。各正本manifestとsession索引は16 MiBの構造上限を持つ。取得領域は既存の16N＋4096C byte（Nは全回を合わせた予定標本数、Cはcallback診断容量）の見積もりを確認し、`measure`は主要保持配列も音出し前に解析予算と照合する。これらはプロセス全体のRSSや空きディスク容量の保証ではない。

session全体は`load_measurement_session`／`audio measurement-info`で確認し、通常の`load_bundle`へsessionルートを直接渡さない。子bundleは既存の保存APIで読み込める。読込みは保存整合性の検査で、録再・IR再計算や中断測定の自動再開を行わない。戻り値の`result_verified`は最終正本と索引の照合結果、`bundle_warnings`は子bundleの読込警告である。これらから物理測定精度を認定しない。

P5.2で導入したsession schema 1.1.0は、`quality_diagnostics`を必須欄として持つ。診断未計算の失敗ではNoneを保持し、正常完了時には診断を保存する。この追加診断はsession metadataに置くため、`raw`／`result`だけを取り出さずフォルダ全体を保管する。数値bundleや原録音のqualityは変更しない。旧session 1.0.0はそのまま読めるが、当時の保存物へ診断を自動追加しない。読込み時には新しい診断を原録音と照合し、保存値の丸め許容とIRの数値基準を区別する。P5.3の1.2.0は校正選択と派生解析、D044の1.3.0は候補選択の参照を加えた。1回の取得はP7.1aの1.4.0で保存する。旧1.0.0〜1.3.0は当時の設定・診断とともに読み込む。

2回以上の本測定は1.5.0で保存し、`session.json`の`repetitions`に回数を記録する。原録音に反復回数と1回の標本数を、平均波形には計算法・回数・1回の標本数・原録音のSHA-256を記録する。読込時は原録音から平均波形を再計算して、IRに結び付く解析用録音と照合する。

| 実行コマンドの終了値 | 意味 |
| --- | --- |
| `0` | 要求した録再・解析・正本保存が完了。警告を含む場合があり、物理測定精度の認定ではない |
| `1` | backendや原録音／最終結果／派生遅延解析／索引の正本保存等の実行エラー。中断は3を優先し、残った保存物は保管する |
| `2` | 入力・設定・読込等のエラー |
| `3` | 保存できた取得・解析失敗や中断。理由と部分結果を確認する |

`audio measurement-info`は保存物の読込検査に成功すれば`0`、読込・形式・整合性等のエラーなら`2`。元の測定が中断・失敗していても読める場合があるので、終了値だけで測定成功と判断しない。

## 5. 実装と検証の経緯

P5.1は1回のレベル確認と未補正の音響IR測定をつなぎ、P5.2は固定の原録音品質診断、P5.3は明示選択した事前校正による主ピーク差分・派生時間軸を追加する。P7.3で本測定にスイープの反復と同期加算平均を追加した。SNR値や尾部収録完了の自動判定、WAV形式②は含めない。電気ループバックでの実機実績を音響測定へ流用せず、ソフトウェア試験とWindows 11の音響測定結果を[現在地](status.md)へ分けて記録する。

[保存済み録音のオフライン確認](research/p5-1-measurement-replay.md)では、レベル確認、全長IR WAV、`lag_zero` WAVの3操作で保存・復元まで確認した。取得関数へ過去の電気ループバック録音を渡す試験であり、新しい機器操作や音響測定ではない。
