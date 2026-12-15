# 電気ループバック校正 API と CLI（P4.4）

更新 2026-11-25（Asia/Tokyo）。D016-A/B・D019・D027に基づき、取得、全長IRの推定、主ピーク遅延の集計、途中結果の保存をつなぐ。D044-3で、明示した場合だけ初回5回から追加5回へ進む上限付き取得を加えた。
**通常の既定は事前5回。`--bounded`を選ぶと、初回5回が全て適格で遅延範囲だけが不安定な場合に一度だけ5回を追加し、最大10回で終了する。** 15秒の既定プロファイルでは録再だけで5回75秒、10回150秒を要し、配線・逆設計・解析・保存の時間は別にかかる。いずれの参照値も暫定である。既定の48 kHz・15秒で10回を保存した合成試験では、WAV込みで約1.10 GBを使用した。[検証条件と内訳](research/d044-3-checks.md)
設計判断は[D037](decisions.md)、数値指標は[遅延仕様](latency-spec.md)と[推定API](delay-estimation.md)、取得契約は[取得ガイド](acquisition.md)、各設定の目安は[パラメータガイド](parameter-guide.md)を参照する。
P4.3の個別取得・解析とは別に、Windows 11＋URX44V／ASIO／48 kHz／driver v2.1.11・Standard・512標本で、P4.4の取得→IR解析→校正→保存→読込みを確認した。[実機結果](research/p4-4-school-calibration-02.md)と[現在地](status.md)に確認範囲を記録する。絶対精度や校正の再利用条件全体を保証するものではない。

**GUIから測る場合**　[画面でのI/O遅延測定の手順](gui-quickstart.md#loopback)を参照。GUIでは[機器設定の記入はすべて任意](decisions.md#d088)。接続名を省略すると、次のRIR測定で照合するために現在の接続にのみ有効な識別子を付ける。今測った結果が「安定」なら[手順4の「RIR測定への反映」に自動でチェックが入る](decisions.md#d089)。以下のPython APIとCLIでは、従来どおり機器設定と使用する結果を明示する。

**保存したRIRの位相だけを補正する場合**　[「結果」→「位相応答」でI/O遅延を選ぶ](gui-quickstart.md#phase-delay)。RIRの録音後に測った遅延も選べる。この表示では機器やサンプルレートなどを自動で照合しないため、測定条件を確認してから使う。保存済みの記録は変わらない。

## 1. 実行前の準備

最新版を新しいフォルダへ展開した場合は、そのフォルダで仮想環境の作成・依存導入・editable導入も行う。ソースの取得だけではPython環境の準備は完了しない。[学校PCの準備手順](urx44v-first-run.md)の§3を参照する。既存フォルダと`.venv`を引き継ぐ更新とは区別し、別フォルダの`.venv`をそのままコピーしない。準備後は`audio calibrate --help`で新しいコマンドの表示を確認する。

同一インターフェース・同一ドライバ・共通クロックの入力1chと出力1chを選ぶ。機器仕様に適合するライン出力と入力等を接続し、許容レベル・入力モード・ゲイン・ファンタム電源等を確認する。パワーアンプのスピーカー端子をマイク入力へ直結しない。
入力を出力へ戻すモニター経路は無効にし、意図しない循環経路を作らない。
スピーカー・マイクを使う音響測定の自動実行はこのコマンドに含めない。USBマイクと別の音声出力の組合せも対象外である。

1. `audio devices`で現在の機器一覧を保存し、API・device ID・物理端子に対応するchを確認する。以前のPCや別機種の番号を流用しない。
2. `audio check`で予定レート・ch・モードを照会する。録再には共通クロックの根拠も明示する。
3. 次節の機器・経路申告を記入し、新しい保存先と十分な容量を用意する。
4. 測定設定・出力レベル・前後無音を確認する。逆設計を完了できなければ音を出さない。

### 機器・経路の申告

**校正には6項目を記入する。** ドライバ名・版・バッファ、入力モード、DSP、接続の識別子で、同じブロックの校正と音響測定の条件を照合する。入力・出力ゲインはそれぞれ任意の実験メモ。校正用に入力ゲインを下げ、音響測定時に上げる場合も、変更の申告は不要である。ゲインは振幅・雑音・飽和に影響するため、それぞれの配線でレベルを確認する。

`LoopbackSetup`／`--setup-json`には下表のキーを使う。必須値と記入するゲインは空白だけでない文字列とする。任意のゲインは片方ずつ省略でき、`null`も未記録として扱う。必須項目には、確認できない旨を文字列で明示できる。同じ申告値だけで実機条件の一致は証明できない。未知キー・重複キー・数値の暗黙変換は受け付けず、JSONは各64 KiBまで。

| JSONキー | 記録する内容 | 確認の目安 |
| --- | --- | --- |
| `driver` | 使用するドライバ名 | 実際に選択したdriverの表示・設定画面 |
| `driver_version` | ドライバ版 | メーカーの設定画面等。PortAudio版で代用しない |
| `driver_buffer` | driver側のbuffer設定、単位・モード | 例は「512 samples、設定画面で確認」。実際の確認値を記し、callback長から推定しない |
| `input_mode` | 物理入力端子・line／mic等のモード | 接続端子・機器側の設定 |
| `input_gain` | 任意。入力ゲインの設定と表記単位 | dB値・ノブ位置等、確認できる表記のまま |
| `output_gain` | 任意。出力側のゲイン／レベル設定 | driver・機器側の設定。励振のdBFSとは別 |
| `dsp` | EQ・ダイナミクス・ルーティング等の処理 | 確認できた有効／無効条件。機器名だけで「なし」と埋めない |
| `connection_id` | 今回の接続・起動条件を区別する識別子 | 再接続・再起動等で新しい値へ更新する |

作成例の`<...>`は実際の確認内容へ置き換えるための記入欄であり、そのまま使用する機器設定ではない。

```json
{
  "driver": "<使用中のdriver名>",
  "driver_version": "<確認したdriver版>",
  "driver_buffer": "<driver設定画面のbuffer値と単位>",
  "input_mode": "<接続入力端子と入力モード>",
  "dsp": "<確認したDSPとルーティングの状態>",
  "connection_id": "<今回の接続・起動を区別する名前>"
}
```

OS・sounddevice／PortAudioの版、選択したAPI／device、streamの構成、要求したblocksize／latency等は取得情報から記録する。申告値と自動取得値を区別し、同じ文字列が並ぶことだけで物理的な一致を認定しない。
`block_id`・`calibration_id`は新しい識別子を作り、各回の実取得`stream_id`を保持する。`restart_verified`はFalseのままとし、P4.3の成功をすべての構成へ転用しない。
校正には利用者申告に基づくcontextと再開始未確認の注意情報を保持する。申告値の自然言語表現から、ソフトが機器設定の既知／未知を認定するものではない。

## 2. CLIでの実行

`audio calibrate`は**選択した物理出力から励振を再生して録音する**。`audio calibration-info`は保存物の読込みだけを行う。
次はPowerShellでの構成例。`HOST_API_ID`等は現在の一覧で確認した整数へ、`<共通クロックの根拠>`は今回の構成の説明へ置き換える。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio calibrate --inventory devices.json --host-api HOST_API_ID --input-device INPUT_DEVICE_ID --output-device OUTPUT_DEVICE_ID --input-channel 1 --output-channel 1 --sample-rate 48000 --clock-evidence "<共通クロックの根拠>" --setup-json loopback-setup.json --enable-asio --output loopback-001
.\.venv\Scripts\python.exe -m pyrir audio calibration-info loopback-001
```

`--enable-asio`はWindowsでASIOを使う場合の明示要求であり、他のhost APIに必須の指定ではない。WASAPIの場合は共有／排他モードも明示する。入出力chは1始まり、host API／device IDは一覧の0始まりIDである。

### 励振の選び方

| 指定 | 使用する励振・条件 |
| --- | --- |
| 励振の追加指定なし | 選択したsample rateで`MeasurementConfig`を構築し、他はD015の既定値から実float32励振を生成 |
| `--measurement-config FILE` | `MeasurementConfig`のキーを持つJSONオブジェクトから生成。帯域・時間・レベル・フェード等の条件を検査する |
| `--excitation-bundle DIR --excitation-record ID` | 保存済み`StoredExcitation`の実波形と測定設定を使う。再生成・正規化しない |

測定設定JSONと保存済み励振の指定は排他。bundleとrecord IDは両方を指定する。選択レートと励振のレートの不一致を、自動再サンプリングで解消しない。
JSONのキーは`sample_rate_hz`、`start_frequency_hz`、`stop_frequency_hz`、`passband_start_hz`、`passband_stop_hz`、`sweep_duration_s`、`pre_silence_s`、`post_silence_s`、`output_level_dbfs`、`fade_in_s`、`fade_out_s`。意味と範囲はP01–P11に従う。
既定帯域が選択レートのNyquist内に収まらない場合は、目的に合わせて条件を明示し直す。帯域を黙って狭めない。

### 主な変更項目

| CLI | 既定値 | 対応・注意 |
| --- | --- | --- |
| `--repetitions` | 5 | P17。通常取得の予定回数。正整数で、有効数とは別。`--bounded`併用時は5のみ |
| `--bounded` | off | P55。初回5回がP54の追加条件を満たした場合だけ5回を追加。上限10回、追加は一度だけ |
| `--regularization-alpha` | 1e−8 | P15。有限正値。変更後の実励振で数値基準を再評価 |
| `--analysis-memory-budget-bytes` | 4294967296 | P16。逆設計・IR・主ピーク推定の作業予算 |
| `--search-start-s` / `--search-stop-s` | −0.1 / 1.0 | P19/P20。未補正配列ラグの有限秒、下限<上限 |
| `--blocksize` / `--latency` | 0 / high | P43/P44。要求値、driverのbuffer値とは別 |
| `--timeout` | 各回の録再時間＋10秒 | P45。ネイティブ呼出しや全解析の強制中断期限ではない |
| `--max-callback-records` | 10000 | P46。各取得の診断容量 |
| `--memory-budget-bytes` | 268435456 | P47。取得作業予算。数値処理予算と別 |
| `--no-wav` | 未指定でWAV on | P30。交換用float32 WAVだけをoffにする |

CLIで新しく励振を生成する場合も、標本数から既存の取得領域見積り16N＋4096Cを検査し、取得予算を超える巨大配列は生成前に拒否する。

回数を増やすと録再・解析・保存量が増える。5回未満では回数不足とし、5回以上で観測範囲≤0.1標本でも補正は暫定のままである。値の選び方・過不足の影響は各P番号の説明を参照する。

### 上限付き取得を選ぶ場合

現在の一覧・配線・設定を確認した上で、上の校正コマンドへ`--bounded`を加える。`--repetitions`は省略して既定5を使うか、明示するなら5にする。10を指定して取得を始める方式ではない。`--bounded`なしのコマンドは従来どおりで、過去の5回群へ追加する機能や途中再開は提供しない。

1. 初回5回が全て適格で全範囲≤0.1標本なら、5回で終了する。
2. 初回5回が全て適格で、範囲超過だけが不成立理由なら、その5回を保存して同じblock・設定・実x/qで5回を追加する。
3. 全10回で[P54の固定規則](bounded-calibration.md)を評価して終了する。代表候補が得られても全体の校正は`unstable`のまま。候補がなくても11回目を始めない。

取得無効・クリップ候補・推定未確定・解析／保存失敗・中断からの救済として追加しない。追加中も同じ停止条件を使い、失敗回を消したり取り直したりしない。既定5回で終わる場合でも、開始前に最大10回分の保持配列を見積もる。必要な録再時間は最大`10 × 励振全長/fs`で、各回の解析・保存やdriver処理を含む総終了時間の上限ではない。

## 3. Python API

```python
from pyrir.config import CalibrationConfig, DelayConfig, InverseConfig
from pyrir.loopback import LoopbackSetup, run_loopback

# excitation: StoredExcitation
# inventory / selection: 現在の一覧と明示した機器・ch・共通クロック根拠
# setup_values: 上のJSON例と同じ6項目を記入したdict。ゲインは必要に応じて追加できる
setup = LoopbackSetup(**setup_values)
session = run_loopback(
    "loopback-001",
    excitation,
    inventory,
    selection,
    setup=setup,
    calibration_config=CalibrationConfig(repetitions=5),
    inverse_config=InverseConfig(),
    delay_config=DelayConfig(),
    enable_asio=True,
    wav=True,
)
```

`acquisition_config`へ既存の`AcquisitionConfig`を渡せる。省略時の取得設定と数値設定は上表の既定値である。
上限付き取得は`run_loopback(..., bounded=True)`で明示する。`bounded`は真偽値で既定False、`calibration_config.repetitions`は5に限る。固定閾値を変更する引数は設けない。
このAPIは既存の数値・取得・保存APIを統合し、遅延算法を別に実装しない。校正を作っただけで音響測定へ自動適用する操作はない。P5.3の[校正適用ガイド](calibration-application.md)では、通常bundleである`result`の校正recordと継続blockを明示選択し、現在の申告・実取得構成を別途照合する。

返す`LoopbackRunResult`は`status`、`attempts`、`calibration`、保存先・理由・警告を保持し、`to_dict()`で確認できる。上限付き取得は`assessment`と`assessment_record_id`も保持する。全体の完了状態、`calibration.status`の厳格な適合・安定状態、assessmentの候補成立は別である。最終校正・評価が作られていなければ対応する値はNoneとなる。
`calibration_bundle_path`は最終`result`の保存先を示し、校正を作れなかった場合も失敗診断の保存先として返る。校正の有無は`calibration`と`calibration_record_id`で区別する。
`planned_trials`・`attempted_trials`・`analyzed_trials`・`not_run_trials`・`included_trials`を区別し、開始した試行を数値採用できた回数と混同しない。
`control`には`AcquisitionControl`を渡して停止・キャンセルを要求できる。CLIではCtrl+Cを一度押し、原録音の保存と終了を待つ。二度目の割込みやindex自体のI/O失敗は例外となり得るため、既存のcheckpointを保管する。
`progress`はcallback外で呼ぶ進行通知関数で、CLIでは標準エラーへJSONを出す。上限付き取得では`assess_initial`、`save_initial`、`additional_trials`を区別し、初回の永続保存後に追加へ進む。`planned_trials`は追加決定時に10へ変わるので、初めから必ず10回行う表示にはしない。`excitation_provenance`は既知の励振出自を引き継ぐ記録で、機器・時刻を推測して埋める引数ではない。

## 4. 途中結果と保存構成

sessionの保存先は、既存bundleとは異なる進行記録を持つ新規フォルダである。

```text
loopback-001/
  session.json       予定・取得条件・各attempt・保存先・状態のindex
  trial-001/         1回目の原録音と取得診断の通常bundle
  trial-002/         2回目の通常bundle（開始した場合）
  ...
  initial/           上限付きで追加を決めた場合だけ、初回5回の校正と評価
  result/            最終の解析結果・失敗・校正等の通常bundle
```

各回は取得を終えてから原録音を保存し、その後にIR・主ピークを計算する。逆フィルタの設計は音出し前に1回行い、同じ実励振・条件の各回へ使う。
checkpointと最終結果には同じ原データが含まれ得る。途中の解析失敗から原録音を守るための重複であり、保存容量へ含めて見積もる。原録音・診断・失敗を削って容量制限に合わせない。

session全体は`load_loopback_session`または`audio calibration-info`で確認し、`load_bundle("loopback-001")`へ直接渡さない。個々の`trial-001`等や完成した`result`は通常bundleとして読める。
`from pyrir.loopback import load_loopback_session`で読み込み、戻り値のdictにある状態・attempt・子bundle参照を確認する。読込みは参照する正本を検査し、録再・IR再計算・途中取得の自動再開は行わない。
`calibration_verified`は、保存された校正正本と索引の照合を完了できたかを示す。物理的な遅延精度や校正値の再利用を検証した意味ではない。
通常のbundleと同じく、既存宛先の上書き・他のsessionへの追記は行わない。保存先を別に選び直しても、旧sessionの失敗履歴を成功へ書き換えない。
進行indexの存在や一つの子bundleの保存成功だけでは、予定された校正全体の完了を意味しない。未完了の記録は未完了として確認する。電源断やネイティブdriverのハングからの完全な回復は保証しない。

各正本manifestとsession indexにはそれぞれ16 MiBの上限を維持する。各数値処理の作業予算に加えて、予定した全試行の保持配列も音出し前に見積もり、P16の予算を超えれば停止する。これはOS・driver・Pythonオブジェクト・保存作業を含む総RSSや空きディスク容量の保証ではない。

P7.1aから校正sessionは1.2.0。通常／上限付きは `settings.bounded` で区別する。未記録のゲインはsetupと取得contextから省略する。従来の1.0.0（通常）・1.1.0（上限付き）も当時の必須8項目で検査し、記録されたゲインを保持する。sessionと通常bundleの版は個別に管理する。追加を決めたときだけ`initial/`へ初回5回の校正・assessment・全試行を保存する。最終`result/`には完了した群の厳格校正とassessmentを残す。`session.json`の`bounded.initial_bundle`はその初回保存先とID、`bounded.assessment_record_id`と`bounded.assessment`は最終評価のIDと要約で、未作成時はnullとなる。

`planned_trials`は開始時5、追加決定時10に変わる。一方、`settings.calibration.repetitions=5`は利用者が指定した初回回数として保持する。実施数・未実施数と区別し、初回保存を終えた時点で全10回の完了や候補成立と表示しない。途中で停止した場合は、完成した初回群、追加側のattempt・原録音と失敗理由を保持し、不完全な6–9回から代表候補を作らない。

読込み後の`initial_assessment_verified`／`bounded_assessment_verified`は、初回／最終評価の正本と索引を照合できたかを示す。最終保存失敗では評価要約が存在しても最終record IDはnullとなり得るため、候補statusだけで保存完了と判断しない。初回のみの保存成功を、最終候補への参照許可に置き換えない。

## 5. 停止・失敗と校正状態

- 中断、取得無効、クリッピング候補、保存失敗、解析例外が発生した後は、次の録再を開始しない。失敗した回を自動再取得して置き換えない。
- 主ピークが未確定なら、その推定結果と理由を残して次回を開始しない。最終予定回で未確定となった場合は全予定回の結果が揃っているため集計するが、その回は除外理由付きとなり、成功した推定値には変えない。
- 取得失敗・部分録音でも、保存できた原列・診断・理由を保持する。取得の成功、推定の成立、正本保存の成功は別々に判断する。
- 推定結果を作れなかった回は`Recording`・`OperationFailure`とattemptの状態へ残す。偽のIRや0秒の遅延を作って`LoopbackTrial`を埋めない。予定数・実施したattempt・未実施の残りを区別する。
- 全予定回の推定結果が揃った場合だけ、全trialを既存の校正集計へ渡す。推定未確定や明示した除外理由を保持し、有効な外れ値は除かない。途中停止で揃わなければ最終校正を作らない。上限付き取得で保存済みの初回5回は別のcheckpointへ保持し、追加側が不完全なら最終calibration／assessmentはNoneのままとする。
- 校正が作られた場合も、`no_valid_trials`・`incompatible`・`insufficient_count`・`stable_provisional`・`unstable`等の既存状態を保持する。数値集計の完了を、適用可能や実機精度の合格へ置き換えない。
- WAVだけの失敗はD029の警告として正本の成否と分ける。正本を保存できなかった場合は保存失敗であり、成功とは報告しない。

CLIの出力では完了状態だけでなく、校正の有無、採用／除外回数、中央値と全範囲、暫定状態、保存警告を確認する。
sessionの`status`は進行中`running`、予定した取得・解析・保存を終えた`completed`、中断`cancelled`、失敗`failed`を区別する。`completed`でも校正が不安定・回数不足となり得る。保存物の読込みに成功したことも、元の取得・校正の成功とは別である。

| `audio calibrate`の終了コード | 意味 |
| --- | --- |
| `0` | 通常の`stable_provisional`校正、または`--bounded`で成立した`representative_candidate`を正本へ保存。候補の親校正は`unstable`なので判定欄で区別する。WAV警告は別に確認する。物理精度・将来の有効性を認定する値ではない |
| `3` | 中断、保存できた取得／解析失敗、回数不足、通常校正の不安定、上限付きの候補不成立等。sessionの理由と子bundleを確認する。中断は保存時の割込みも含めて成功扱いしない |
| `2` | 入力・設定・読込等のエラー |
| `1` | backend、原録音／最終結果の保存、進行indexのI/O等の実行エラー。既に残ったcheckpointは保管する |

`audio calibration-info`は保存物の検査に成功すれば`0`、読込・形式・整合性等のエラーなら`2`。元のsessionが失敗・中断していても正常に読めれば`0`となるので、表示されたsession状態を必ず確認する。

## 6. 再利用条件と検証の範囲

既存の適合性検査は、校正ID・版・ブロック、取得構成、実x/q、測定設定・解析帯域・推定法を照合する。新しいblockの校正を以前のブロックへ自動適用しない。
`connection_id`は再接続・機器再起動等で利用者が更新する。OSの一覧に同じ名前が出ても同じ接続状態とは限らず、このIDだけで物理的な変化を検出できるものではない。
予定した電気→音響の配線切替そのものは失効理由にせず、入力モードやDSP等の差を経路差として記録する。P7.1a以降、入出力ゲインだけの相違や未記録は遅延参照の採否にも経路差の注意にも含めない。記録した値と、旧版で保存した経路差の診断は読み戻せる。音響側だけの探索範囲変更と、電気側の再解析・校正版更新は区別する。

校正の主ピーク差には経路フィルタ等の影響が残り、純粋な伝搬時間とは限らない。API報告時刻・報告latency・前無音・冒頭のゼロ区間を追加で差し引かない。
既存の座標・位相補正は原IRの標本値を移動しない。P5.3／D044-2の[音響測定への明示適用](calibration-application.md)では、通常校正と候補のIDを区別する。上限付き取得が候補を自動適用することはない。P33②のWAV波形変換、GUI、非同期デバイス対応はこの取得機能に含めない。
ソフトウェア試験では各停止経路・全attemptの保持・保存読込み・設定照合・CLI/APIの一致を確認する。[school-calibration-02](research/p4-4-school-calibration-02.md)では、ユーザーPCのloader出力が先のsessionの全フィールドと一致し、`completed`／全5回採用／`stable_provisional`、`calibration_verified=true`、`bundle_warnings=[]`を確認した。これは当該構成での機能フローの確認であり、クラウドでの再取得・02の配列再解析ではない。

[校正01](research/p4-4-school-calibration-01.md)の2回目の約1標本差は原録音でも確認済みで原因未解決。02の安定結果で旧01を置き換えず、`restart_verified=False`を保持する。この実機確認時点ではP4／V3の精度・再利用条件全体の合格にはせず、追加のローカル操作を求めなかった。その後P5.1/P5.2、P5.3の明示適用、D044の上限付き取得を接続した。過去の校正02が現在の測定blockへ適合するとの判断ではない。現在の学校実機の一段階は[音響検証手順](acoustic-validation.md)を参照する。
