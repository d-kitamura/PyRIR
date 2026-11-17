# 電気ループバック校正 API と CLI（P4.4）

更新: 2026-11-17（Asia/Tokyo）。D016-A/B・D019・D027に基づき、取得、全長IRの推定、主ピーク遅延の集計、途中結果の保存をつなぐ。
**初期手順は事前5回、結果は常に暫定参照。** 15秒の既定プロファイルでは録再だけで最低75秒を要し、配線・逆設計・解析・保存の時間は別にかかる。
設計判断は[D037](decisions.md)、数値指標は[遅延仕様](latency-spec.md)と[推定API](delay-estimation.md)、取得契約は[取得ガイド](acquisition.md)、各設定の目安は[パラメータガイド](parameter-guide.md)を参照する。
P4.3の個別取得・解析とは別に、Windows 11＋URX44V／ASIO／48 kHz／driver v2.1.11・Standard・512標本で、P4.4の取得→IR解析→校正→保存→読込みを確認した。[実機結果](research/p4-4-school-calibration-02.md)と[現在地](status.md)に確認範囲を記録する。絶対精度や校正の再利用条件全体を保証するものではない。

## 1. 実行前の準備

最新版を新しいフォルダーへ展開した場合は、そのフォルダーで仮想環境の作成・依存導入・editable導入も行う。ソースの取得だけではPython環境の準備は完了しない。[学校PCの準備手順](urx44v-first-run.md)の§3を参照する。既存フォルダーと`.venv`を引き継ぐ更新とは区別し、別フォルダーの`.venv`をそのままコピーしない。準備後は`audio calibrate --help`で新しいコマンドの表示を確認する。

同一インターフェース・同一ドライバ・共通クロックの入力1chと出力1chを選ぶ。機器仕様に適合するライン出力と入力等を接続し、許容レベル・入力モード・ゲイン・ファンタム電源等を確認する。パワーアンプのスピーカー端子をマイク入力へ直結しない。
入力を出力へ戻すモニター経路は無効にし、意図しない循環経路を作らない。
スピーカー・マイクを使う音響測定の自動実行はこのコマンドに含めない。USBマイクと別の音声出力の組合せも対象外である。

1. `audio devices`で現在の機器一覧を保存し、API・device ID・物理端子に対応するchを確認する。以前のPCや別機種の番号を流用しない。
2. `audio check`で予定レート・ch・モードを照会する。録再には共通クロックの根拠も明示する。
3. 次節の機器・経路申告を記入し、新しい保存先と十分な容量を用意する。
4. 測定設定・出力レベル・前後無音を確認する。逆設計を完了できなければ音を出さない。

### 機器・経路の申告

`LoopbackSetup`／`--setup-json`に次の8項目を明示する。いずれも非空文字列であり、数値やnullを文字列へ暗黙変換しない。
これは機器を操作する命令ではなく、取得条件を照合するための記録である。
setup JSONは8個のキーだけを持つオブジェクトとし、空白だけの値・未知キー・重複キーを受け付けない。setupと測定設定のJSONには各64 KiBの上限を設ける。
利用者自身が確認できない値を「不明（未確認）」と明示することはできる。取得と暫定の数値集計を行えるが、同じ「不明」という記載は設定の同一性を証明しない。ソフトが空・欠落・nullを「不明」で埋めることはせず、実値を推測しない。

| JSONキー | 記録する内容 | 確認の目安 |
| --- | --- | --- |
| `driver` | 使用するドライバ名 | 実際に選択したdriverの表示・設定画面 |
| `driver_version` | ドライバ版 | メーカーの設定画面等。PortAudio版で代用しない |
| `driver_buffer` | driver側のbuffer設定、単位・モード | 例は「512 samples、設定画面で確認」。実際の確認値を記し、callback長から推定しない |
| `input_mode` | 物理入力端子・line／mic等のモード | 接続端子・機器側の設定 |
| `input_gain` | 入力gainの設定と表記単位 | dB値・ノブ位置等、確認できる表記のまま |
| `output_gain` | 出力側のgain／レベル設定 | driver・機器側の設定。励振のdBFSとは別 |
| `dsp` | EQ・ダイナミクス・ルーティング等の処理 | 確認できた有効／無効条件。機器名だけで「なし」と埋めない |
| `connection_id` | 今回の接続・起動条件を区別する識別子 | 再接続・再起動等で新しい値へ更新する |

作成例の`<...>`は実際の確認内容へ置き換えるための記入欄であり、そのまま使用する機器設定ではない。

```json
{
  "driver": "<使用中のdriver名>",
  "driver_version": "<確認したdriver版>",
  "driver_buffer": "<driver設定画面のbuffer値と単位>",
  "input_mode": "<接続入力端子と入力モード>",
  "input_gain": "<確認した入力gain設定>",
  "output_gain": "<確認した出力gain設定>",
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
| `--repetitions` | 5 | P17。事前の予定回数。正整数で、有効数とは別 |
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

## 3. Python API

```python
from pyrir.config import CalibrationConfig, DelayConfig, InverseConfig
from pyrir.loopback import LoopbackSetup, run_loopback

# excitation: StoredExcitation
# inventory / selection: 現在の一覧と明示した機器・ch・共通クロック根拠
# setup_values: 上記8項目を利用者が記入したdict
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
このAPIは既存の数値・取得・保存APIを統合し、遅延算法を別に実装しない。校正を作っただけで音響測定へ自動適用する操作はない。P5.3の[校正適用ガイド](calibration-application.md)では、通常bundleである`result`の校正recordと継続blockを明示選択し、現在の申告・実取得構成を別途照合する。

返す`LoopbackRunResult`は`status`、`attempts`、`calibration`、保存先・理由・警告を保持し、`to_dict()`で確認できる。全体の完了状態と、`calibration.status`の適合・安定状態は別である。`calibration`は作られていなければNoneとなる。
`calibration_bundle_path`は最終`result`の保存先を示し、校正を作れなかった場合も失敗診断の保存先として返る。校正の有無は`calibration`と`calibration_record_id`で区別する。
`planned_trials`・`attempted_trials`・`analyzed_trials`・`not_run_trials`・`included_trials`を区別し、開始した試行を数値採用できた回数と混同しない。
`control`には`AcquisitionControl`を渡して停止・キャンセルを要求できる。CLIではCtrl+Cを一度押し、原録音の保存と終了を待つ。二度目の割込みやindex自体のI/O失敗は例外となり得るため、既存のcheckpointを保管する。
`progress`はcallback外で呼ぶ進行通知関数。`excitation_provenance`は既知の励振出自を引き継ぐ記録で、機器・時刻を推測して埋める引数ではない。

## 4. 途中結果と保存構成

sessionの保存先は、既存bundleとは異なる進行記録を持つ新規フォルダーである。

```text
loopback-001/
  session.json       予定・取得条件・各attempt・保存先・状態のindex
  trial-001/         1回目の原録音と取得診断の通常bundle
  trial-002/         2回目の通常bundle（開始した場合）
  ...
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

## 5. 停止・失敗と校正状態

- 中断、取得無効、クリッピング候補、保存失敗、解析例外が発生した後は、次の録再を開始しない。失敗した回を自動再取得して置き換えない。
- 主ピークが未確定なら、その推定結果と理由を残して次回を開始しない。最終予定回で未確定となった場合は全予定回の結果が揃っているため集計するが、その回は除外理由付きとなり、成功した推定値には変えない。
- 取得失敗・部分録音でも、保存できた原列・診断・理由を保持する。取得の成功、推定の成立、正本保存の成功は別々に判断する。
- 推定結果を作れなかった回は`Recording`・`OperationFailure`とattemptの状態へ残す。偽のIRや0秒の遅延を作って`LoopbackTrial`を埋めない。予定数・実施したattempt・未実施の残りを区別する。
- 全予定回の推定結果が揃った場合だけ、全trialを既存の校正集計へ渡す。推定未確定や明示した除外理由を保持し、有効な外れ値は除かない。途中停止で揃わなければ校正を作らない。
- 校正が作られた場合も、`no_valid_trials`・`incompatible`・`insufficient_count`・`stable_provisional`・`unstable`等の既存状態を保持する。数値集計の完了を、適用可能や実機精度の合格へ置き換えない。
- WAVだけの失敗はD029の警告として正本の成否と分ける。正本を保存できなかった場合は保存失敗であり、成功とは報告しない。

CLIの出力では完了状態だけでなく、校正の有無、採用／除外回数、中央値と全範囲、暫定状態、保存警告を確認する。
sessionの`status`は進行中`running`、予定した取得・解析・保存を終えた`completed`、中断`cancelled`、失敗`failed`を区別する。`completed`でも校正が不安定・回数不足となり得る。保存物の読込みに成功したことも、元の取得・校正の成功とは別である。

| `audio calibrate`の終了コード | 意味 |
| --- | --- |
| `0` | 全予定回と`stable_provisional`の校正を正本へ保存。WAV警告は別に確認する。実機の絶対精度や将来の校正有効性の認定ではない |
| `3` | 中断、保存できた取得／解析失敗、回数不足、不安定等。sessionの理由と子bundleを確認する。中断は保存時の割込みも含めて成功扱いしない |
| `2` | 入力・設定・読込等のエラー |
| `1` | backend、原録音／最終結果の保存、進行indexのI/O等の実行エラー。既に残ったcheckpointは保管する |

`audio calibration-info`は保存物の検査に成功すれば`0`、読込・形式・整合性等のエラーなら`2`。元のsessionが失敗・中断していても正常に読めれば`0`となるので、表示されたsession状態を必ず確認する。

## 6. 再利用条件と検証の範囲

既存の適合性検査は、校正ID・版・ブロック、取得構成、実x/q、測定設定・解析帯域・推定法を照合する。新しいblockの校正を以前のブロックへ自動適用しない。
`connection_id`は再接続・機器再起動等で利用者が更新する。OSの一覧に同じ名前が出ても同じ接続状態とは限らず、このIDだけで物理的な変化を検出できるものではない。
予定した電気→音響の配線切替そのものは失効理由にせず、入力モード・gain・DSP等の差を経路差として記録する。音響側だけの探索範囲変更と、電気側の再解析・校正版更新は区別する。

校正の主ピーク差には経路フィルタ等の影響が残り、純粋な伝搬時間とは限らない。API報告時刻・報告latency・前無音・冒頭のゼロ区間を追加で差し引かない。
既存の座標・位相補正は原IRの標本値を移動しない。P33②のWAV波形変換、P5の音響測定統合、GUI、非同期デバイス対応は今回の実装に含めない。
ソフトウェア試験では各停止経路・全attemptの保持・保存読込み・設定照合・CLI/APIの一致を確認する。[school-calibration-02](research/p4-4-school-calibration-02.md)では、ユーザーPCのloader出力が先のsessionの全フィールドと一致し、`completed`／全5回採用／`stable_provisional`、`calibration_verified=true`、`bundle_warnings=[]`を確認した。これは当該構成での機能フローの確認であり、クラウドでの再取得・02の配列再解析ではない。

[校正01](research/p4-4-school-calibration-01.md)の2回目の約1標本差は原録音でも確認済みで原因未解決。02の安定結果で旧01を置き換えず、`restart_verified=False`を保持する。P4／V3の精度・再利用条件全体の合格にはせず、追加のローカル操作は求めない。この実機確認時点では次のP5.1は依頼待ちだった。その後P5.1/P5.2を実装し、今回の依頼でP5.3の明示適用を接続する。過去の校正02が現在の測定blockへ適合するとの判断ではない。
