# 音響測定へ事前ループバックを明示適用する（P5.3）

**GUIでの操作**　次のRIR測定で機器や信号などの条件を照合して補正結果を記録するには、[測定画面の手順4](gui-quickstart.md#rir-delay)を使う。保存済みのRIRでは[「結果」→「位相応答」から別のI/O遅延を指定](gui-quickstart.md#phase-delay)できる。後者は利用者の判断で選んだ秒数を使い、測定条件の照合や保存内容の変更を行わない。以下のAPIとCLIの手順は従来どおり。

D044追加（2026-11-19）: [固定規則で成立した代表候補](bounded-calibration.md)を保存し、assessment recordを明示選択して補正できる。全体の不安定判定・全試行統計を保持し、通常校正だけを指定する従来経路は維持する。D044-3の`audio calibrate --bounded`は必要時だけ5回を追加して最大10回で終了するが、候補を音響測定へ自動適用しない。

更新 2026-11-25。D040に基づく単発測定の拡張。学校のWindows 11・URX44V・ASIOで、同一ブロック内の音響測定3回に事前校正が適用されたことを確認した。[校正再利用の検証結果](research/p6-3-calibration-reuse.md)／[現在地](status.md)

`audio measure`で保存済みの事前校正を明示選択すると、音響側の総主ピーク遅延、ループバックの参照値、その差分と派生時間軸を保存できる。通常校正は全試行中央値、明示したD044候補は主群中央値を使い、全体の統計も別に残す。**差分はそれぞれの指定範囲の主ピーク時刻の差であり、純粋な空気伝搬時間や直接音の到来を認定する値ではない。** 事前5回が安定していても、各音響試行の開始対応は未確認のままで、補正は常に暫定である。

**電気ループバックで校正するのはI/Oの時間遅延のみ。** 校正時と音響測定時でHAや出力ゲインを変えてよい。P7.1a以降、両者の入出力ゲインは任意のメモで、ゲイン差や未記録だけで遅延参照の適合性や注意表示が変わることはない。これはゲイン変更がI/O遅延推定に影響しないという運用上の仮定である。実際の増幅量・SNR・歪みは各測定で変わり得る。I/Oの周波数特性や増幅量の補正機能は提供していない。[D042の判断と適用範囲](research/p5-4-loopback-gain-policy.md)

校正を選ばない`measure`と`level-check`は[通常の測定手順](acoustic-measurement.md)のまま使える。校正の自動選択、現在の設定の自動補完、波形の移動やピーク正規化はしない。

## 1. 適用できる測定ブロックを用意する

1. 現在の機器・host API・チャンネル・レート・driver buffer・励振条件を確認し、必要なら先にレベル確認を行う。
2. [電気ループバック手順](loopback-calibration.md)で、その測定ブロックの事前校正を新しいsessionへ保存する。既定は独立したstreamによる5回。全試行と取得診断を保持する。
3. 同じ機器・起動／接続条件を継続し、予定した電気接続からスピーカー／マイクへの配線切替を行う。現在の入力モード・DSPを記録する。入力・出力ゲインは後で振幅条件を比較したい場合に記録する。予定した配線切替は校正の手順に含まれ、入力モード・DSP等の違いは参考差分として表示する。
4. 校正の保存物を読み、校正recordとblockを明示指定して音響測定する。

機器やPCの再起動・USB再接続、ホストAPI、WASAPIの共有／排他、入出力チャンネル、ドライバ・レート・バッファ、PyRIRの要求ブロック長等の変更後は、I/O遅延を除きたい場合に新しい校正を取得する。以前のsessionと同じ`connection_id`やblock IDを書いても状態の連続性は証明できない。経過時間だけの有効期限は設けないが、以前の状態を継続していると確認できなければ、過去の安定結果を使い回さない。

学校で確認した音響経路はURX44VのLINE L→小型ギターアンプ→マイク。利用する機種や実際の接続に応じて端子と入出力チャンネルを選ぶ。WASAPI共有の実機記録は未補正で、排他でのクリックの発生条件とともに対応表に記録した。[機器・モード別の実機結果](audio-support-matrix.md)

## 2. 保存したIDを確認して選ぶ

以下はPowerShellの例。`calibration-current`は今回のブロックで取得した校正session、`HOST_API_ID`等は現在の一覧で確認した整数へ置き換える。コマンドは各1行で実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio calibration-info calibration-current
.\.venv\Scripts\python.exe -m pyrir inspect calibration-current/result
```

`calibration-info`のトップレベルにある`calibration_record_id`と`block_id`を使う。`--calibration-bundle`にはsessionルートではなく、その`result`子フォルダを指定する。`calibration_verified=true`は保存された正本と索引の整合性であり、安定性・物理精度・現在の適合性の認定ではない。必要なら`inspect`のrecord一覧で実励振の`excitation` IDも確認する。

D044の候補を使う場合は、元校正を評価した別bundleと、その`assessment_record_id`を選ぶ。

```text
python -m pyrir assess-loopback calibration-current/result calibration-assessed --record CALIBRATION_RECORD_ID --no-wav
python -m pyrir inspect calibration-assessed
```

`status=representative_candidate`を確認した場合だけ、後述の測定コマンドの`--calibration-bundle`を`calibration-assessed`、`--calibration-record`を`ASSESSMENT_RECORD_ID`へ置き換える。`--continue-block`は親校正のblockを用い、現在の条件との適合性も検査する。`additional_trials_required`や`rejected`は候補として適用できない。`stable_provisional`のassessmentなら、その親の安定校正を従来どおり指定する。評価CLIの終了値0は保存完了であり、候補成立や適用成功を意味しない。これは既存の完全な5回／10回の校正を評価する例で、今ここで新しい実機取得を始める手順ではない。

上限付き取得から選ぶ場合は、`audio calibration-info`で完了状態と最終assessmentを確認し、そのsessionの`result`bundleと候補record IDを明示する。追加前の`initial`は初回の不安定5回を保持するcheckpointで、最終候補の代わりには使わない。5回で安定して終わった場合は通常校正のIDを選ぶ。途中停止・候補不成立・保存未完了を、以前の安定校正への自動切替で補わない。

次の6項目を音響測定時の値で`acoustic-setup.json`へ記入する。`<...>`は置換する記入欄で、ソフトの既定値ではない。driver bufferとアプリの`--blocksize`は異なる。ゲインを記録する場合だけ、例えば `"input_gain": "HA表示 +35"` を追加する。入力・出力はどちらか一方だけでもよい。

```json
{
  "driver": "<現在のdriver名>",
  "driver_version": "<現在の版>",
  "driver_buffer": "<driver設定値と単位>",
  "input_mode": "<現在の端子とline/mic等のモード>",
  "dsp": "<現在のDSP・routingの設定>",
  "connection_id": "<校正から継続している接続・起動の識別子>"
}
```

必須6項目の欠落・空・空白のみ・nullは拒否する。任意のゲインは省略またはnullで未記録となり、記入する場合は非空文字列にする。利用者が明示する「不明（未確認）」は受理するが、ソフトが補完したり、その文字列から機器状態を認証したりはしない。同じ申告でも物理的な同一性や校正の再利用を保証しない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio measure --inventory devices.json --host-api HOST_API_ID --input-device INPUT_DEVICE_ID --output-device OUTPUT_DEVICE_ID --input-channel 1 --output-channel 1 --sample-rate 48000 --clock-evidence "<今回の共通クロックの根拠>" --enable-asio --excitation-bundle calibration-current/result --excitation-record EXCITATION_RECORD_ID --setup-json acoustic-setup.json --calibration-bundle calibration-current/result --calibration-record CALIBRATION_RECORD_ID --continue-block BLOCK_ID --output measurement-calibrated-001
.\.venv\Scripts\python.exe -m pyrir audio measurement-info measurement-calibrated-001
```

ASIO以外では対応するhost API・モードを選ぶ。この例は保存した実励振を使い、機器設定・取得引数は利用者が今回の値を明示する。校正で`--blocksize`／`--latency`等を変更した場合は、今回も同じ条件を指定する。現在の実x・測定設定・αが校正と一致しなければ、校正の値へ黙って置き換えず拒否する。校正のαが既定1e−8と異なる場合は今回も同じ値を指定する。

| 引数 | 既定・意味 | 決め方と影響 |
| --- | --- | --- |
| `--calibration-bundle`／`--calibration-record` | 未指定。通常bundle内の特定校正または候補assessmentを選ぶ | P21/P54。IDと版・全試行・状態を確認する。最新結果への自動切替はない。大小は非該当 |
| `--continue-block` | 未指定。校正と同じblock IDの明示宣言 | P53。三つの校正選択引数を同時指定する。現在の測定sessionやstream IDとは別。IDの長さや新しさは精度を表さない |
| `--setup-json` | 校正未選択時は任意、選択時は必須6項目と任意の入出力ゲイン | P49/P50/P52。機器を制御する設定ではなく申告。過去値からの自動コピーはしない |
| `--delay-search-start`／`--delay-search-stop` | 校正選択時は−0.1／1.0秒 | P19/P20。未補正配列ラグの閉区間。下限＜上限の有限秒。狭いとピークを含まず、広いと強い反射等を選び得る。録音時間や直接音検出の設定ではない |
| `--analysis-memory-budget-bytes` | 4294967296 byte（4 GiB） | P16。保存qを保ったまま作業予算を指定する。保存された逆設計履歴の見積もり未満は取得前に拒否する。大きくしても精度や実RAMは増えない |

音響側の探索区間だけを変更でき、電気側は保存された区間を保持する。探索引数だけを校正なしで指定したり、校正選択を`level-check`へ指定したりはできない。CLI引数・APIと詳細ヘルプの対応は[設定ガイド](parameter-guide.md)に継続記録する。

## 3. 計算と適合性の意味

音出し前に、校正の状態、明示block、現在の静的な取得構成、実励振・設定・αを検査する。校正の基準試行の保存q・実効カーネル・設計結果を使うため、別OSで再設計したqの丸め差を近似一致として通す必要はない。作業予算の変更は配列値や数値受入基準を変更しない。

現在の保存形式は逆設計履歴と後段処理で同じ予算を保持する。このため、qの再使用時も、保存された逆設計の全試行と実効カーネル畳み込みの作業見積もりを下回る予算は取得前に拒否する。逆設計を再実行するという意味ではない。予算の自動増額や設計履歴の削除は行わない。

録再後は原録音を保存して未補正の全長IRを計算する。実際のstream ID・reported timingを含む現在のcontextで照合し、全長IRの主ピークを既存の有限sinc推定で求める。推定未確定の0秒への置換、API報告latency・前無音・既知Dの二重控除はしない。

```text
総主ピーク遅延     = 音響側の指定範囲で推定した未補正ラグ / fs
ループバック遅延   = 選択した参照値 / fs（通常は全試行中央値、候補なら主群中央値）
差分               = 総主ピーク遅延 − ループバック遅延
派生時間軸 t′      = 元の時間軸 t − ループバック遅延
```

負の差分・負時間もそのまま保持する。原IRの値・長さは変えず、派生時間軸を別に保存する。P5.3では周波数応答の自動計算・位相図追加を行わない。必要な派生解析は既存の[遅延・補正API](delay-estimation.md)で別に指定する。

| 状態 | 今回の扱い |
| --- | --- |
| `stable_provisional` | 明示適用できる。事前5回以上・範囲≤0.1標本の観測であり、絶対精度は未認定 |
| `insufficient_count` | 回数不足のnotice付きで明示的な暫定参照として使える。5回の安定性評価へ格上げしない |
| `unstable`／`incompatible`／`no_valid_trials`の通常校正 | 通常適用しない。校正だけの指定では従来どおり拒否する |
| D044の`representative_candidate` assessmentを明示選択 | 固定判定・親校正・現在条件を検査して代表値を使う。親は`unstable`のまま、開始位置のばらつきnoticeを残す。候補がなければ通常校正の拒否を迂回しない |
| 取得後の構成不一致・主ピーク未確定 | 補正未完了と理由を記録する。原録音・未補正IRは保存して残す |
| path差 | 入力モード・DSP等の差を参考差分として付記する。入出力ゲインだけに差があっても `path_difference_reference_only` は出ない。旧保存物は当時の診断を表示する |

`restart_verified=False`、`caller_declared_context`、`acoustic_start_unverified`等を保持する。共通クロックと独立stream開始時の原点一致は別であり、校正01の約1標本差の原因も未解決である。デジタル上の非クリップ、低い末尾RMS、計算完了によってこれらを確認済みにしない。

## 4. Python API

```python
from pyrir.config import DelayConfig
from pyrir.measurement import load_measurement_calibration, run_measurement

selected = load_measurement_calibration(
    "calibration-current/result", "CALIBRATION_RECORD_ID",
    continue_block_id="BLOCK_ID",
)
# excitationは校正と同一の保存実励振。inventory / selectionは現在の選択。
# current_setupは上記6項目を音響測定の条件で記入したdict。ゲインメモは任意。
result = run_measurement(
    "measurement-calibrated-001", excitation, inventory, selection,
    setup=current_setup, calibration_selection=selected,
    delay_config=DelayConfig(search_start_s=-0.1, search_stop_s=1.0),
)
print(result.to_dict())
```

`load_measurement_calibration`は通常bundleを読み、指定した通常校正または候補assessmentと依存graphを保持する`MeasurementCalibration`を返す。候補のrecord IDを渡しても元校正のstatusや中央値を変更せず、同じ親校正を選択assessmentとともに保持する。型とloaderは`pyrir.measurement`から公開する。`run_measurement`の`calibration_selection`は既定None。選択時に`delay_config`を省略すると既存`DelayConfig`の既定を使い、未選択時には指定できない。`setup`のAPI型はdictのままだが、選択時は`LoopbackSetup`に従って必須6項目と提供された任意ゲインを検査する。

結果とsessionの`calibration_selection`に明示選択を、`delay_analysis`に解析状態・数値・保存参照・失敗理由を残す。適用済みは`applied`、計算／適合不成立は`unavailable`として区別する。取得・IR・通常result保存後の補正失敗では、トップレベルの`failure`がNoneでも、`status`はfailedとなり得る。詳細は`delay_analysis`とその子bundleの失敗recordで確認する。未選択ではピーク推定を追加せず、両追加欄はNoneのまま。

## 5. 原データ・派生結果・失敗を保存する

```text
measurement-calibrated-001/
  session.json       選択ID・継続block・現在の申告・取得と解析の状態
  raw/               先に保存する原録音と現在の取得context
  result/            未補正IR・原録音・取得診断の通常bundle
  delay-analysis/    選択校正の全履歴・主ピーク推定・派生時間軸または失敗
```

解析用子bundleには校正の依存グラフと来歴を保持し、元の校正フォルダへ可変参照だけを残す方式にはしない。元校正と現在の原録音は書き換えず、保存量の増加を伴う。既存の構造・読込・演算予算を超えた場合は停止し、履歴を削って成功扱いしない。`delay-analysis`は`wav=False`の数値正本だけを保存し、校正試行や現在のIRのWAVを追加生成しない。取得後に増えるcallback診断等の実manifestも構造上限で検査するが、事前見積もりは実RSS・全ディスク容量・全保存成功の保証ではない。

P7.1aの新しいmeasurement sessionは1.4.0。校正を選んだ場合は、記入したゲインをそのまま照合用contextへ保存し、未記録の値は加えない。旧session 1.0.0〜1.3.0は当時の入力と診断を保持して読み込む。旧版でゲイン差を理由に付いた注意も保存したとおりに読める。適合する旧校正を明示して新しく補正するときは、新規補正に現行の照合規則を記録する。数値bundleとsession索引の版は個別に管理する。
候補選択時の`calibration_selection.record_id`は明示したassessment ID、追加の`calibration_record_id`は親の厳格校正ID。`calibration`は全試行統計と不安定状態、`assessment`は親参照を除く候補判定のsnapshotとして別に保持する。`delay_analysis.reference`も全体統計を残し、`reference_delay_samples`／`reference_delay_s`へ実際に参照する代表値を記録する。`record_ids.calibration`／`record_ids.assessment`は別の参照であり、補正recordと失敗の入力も選択assessmentへ結び付ける。
要求した補正が不成立でも選択した参照値自体は残せる。`status=unavailable`・残差nullと適用成功を区別し、参照値が保存されているだけで補正済みとは表示しない。`audio measurement-info`は新しい参照関係を検査するが、録再・IR／ピーク再推定や物理的精度の認証は行わない。

取得後の構成不一致・未確定・解析失敗は、保存できた未補正結果を残して全体をfailed（CLI終了値3）とする。入力・校正選択の不成立は終了値2。`save_raw`／`save_result`／`save_delay_analysis`で記録された正本保存エラーや索引I/O等の実行エラーは終了値1、中断は終了値3を優先する。保存整合検査の終了値0は、元の測定や補正が成功した意味ではない。

IR WAVの`full`／`lag_zero`は従来の未補正IRから選ぶ1種類のまま。`lag_zero`は既知Dだけを除き、ループバック遅延は残る。P5.3の派生時間軸を、WAV②の分数標本移動・端点処理として扱わない。②は別の小工程で定義・検証する。
