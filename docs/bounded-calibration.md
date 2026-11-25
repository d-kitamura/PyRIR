# 上限付きの代表I/O遅延 — 判定・保存・取得・明示適用（D044）

2026-11-19（Asia/Tokyo）。[D044](decisions.md)の固定判定、保存済み校正の評価・候補の保存／読込・明示した時間／位相補正・再解析に加え、D044-3で**明示選択した場合だけ初回5回＋必要時の追加5回を取得する**。通常取得の既定は5回、上限付き取得は既定off。校正03／04の原本や既存の`unstable`判定は保持する。ソフトウェア試験・CIの結果は[現在地](status.md)を参照し、機能説明だけで実機完了と扱わない。

## 判定と全体の安定性を分ける

新しい`pyrir.calibration_policy.assess_bounded_loopback`は、取得順の`LoopbackTrial`をちょうど5回または10回受け取り、`BoundedCalibrationAssessment`を返す。既存の`summarize_loopback`で全試行の取得状態・推定・クリップ候補・構成・block・独立stream・保存実x/q・解析条件を再検査し、全体の校正を`assessment.calibration`へ保持する。単に渡された遅延の多数決だけで有効と認定しない。

`assessment.calibration`の中央値・範囲・MAD・標本標準偏差・全試行・既存の除外理由は従来の集計規則のまま。群外の有効試行は取得失敗の`TrialExclusion`へ入れず、代表値の計算対象からだけ分ける。代表候補が得られても全体は`unstable`、`calibration.can_reference=False`のまま。従来どおり校正だけを指定すれば適用を拒否する。D044-2では、`representative_candidate`のassessmentを別に明示選択した場合だけ、その主群中央値を補正量として使える。全体が安定したという意味へ書き換えない。

## 固定した数値・順序の規則

候補の数値判定は`bounded-representative-v1`。経路の照合は親の校正に記録した規則を使う。旧校正のassessmentを読む場合にも元の判定を保持する。[P54](parameter-guide.md)に固定値の意味・変更の影響、P55に上限付き取得のon/offを記録した。閾値を変更する利用者設定は追加しない。

1. **5回または10回の完全な群を評価する。** 6〜9回を部分成功とせず、11回以上を先頭10回へ切り詰めない。11個目までの読込みで件数違反を検出する。取得順は入力tuple／iterableの順であり、時刻・完全な取得履歴をAPIが自動認証するわけではない。呼出し前に試行を消して渡す行為を検出できる保証もない。D044-2の保存は参照校正の全試行と結び付け、同じ校正の保存値と整合するか再検査する。取得群が実際に欠けなく記録されたことの保証とは区別する。
2. **1回でも取得・推定不成立、クリップ候補等があれば救済しない。** 有効試行間のblock・構成・経路・実x/q・探索条件の不一致、streamの重複も拒否する。P7.1aの新規校正では、経路比較から入力・出力ゲインのメモを除く。計画回数と有効数は別であり、失敗回を除いて8/8にしない。
3. **正常な5回**の全範囲≤0.1標本なら`stable_provisional`。範囲超過だけなら`additional_trials_required`と追加数5を返す。この時点で少数回を外した代表値は返さない。これは取得を始める処理ではない。
4. **正常な10回**では、初回5回の範囲が>0.1でなければ`initial_group_already_stable`で拒否する。先の5回を取り替えず、承認された5＋5の手順に対応する。初回5回を含む全10回の範囲は当然小さくならない。
5. 遅延を数値順に並べ、**最大−最小≤0.1標本に収まる最大個数の集合**を求める。所属試行IDの異なる同数最大集合が複数なら拒否する。中央値から±0.1の範囲や、隣接差だけによる連結ではない。一意な集合が**8回以上**必要。
6. 主群の中央値からの**全群外値の絶対差が0.9〜1.1標本（両端含む）**であることを要求する。主群の両側に1回ずつあれば全体の範囲は約2標本になり得る。全体の変動が最大1標本だと表示しない。
7. 元の取得順で**群外が2回以上連続すれば拒否**する。位置・正負によらず同じ規則で、中間で主群に戻る2連続も拒否する。先頭／末尾の単発は許す。この規則は工学的な制限であり、状態遷移を検出したり、単発が持続的な変化ではないと証明したりするものではない。時間条件に通る別の主群を探し直さない。
8. 以上を満たす場合のみ`representative_candidate`を返す。代表値は主群の中央値で、整数へ丸めない。主群のID・群外のIDをそれぞれ取得順で返す。候補が不成立なら代表値・選択IDは空のままとし、全データと理由は保持する。

閾値比較は与えられた有限floatの差に対する`<=`／`>=`で定義する。`isclose`や暗黙のepsilonを足さないため、十進表記で境界に見えてもfloatの差が境界を超えていれば不成立になり得る。逆に入力floatで境界そのものなら含む。これは丸め前の物理量に対する厳密な保証ではない。

## 戻り値とAPI例

```python
from pyrir.calibration_policy import assess_bounded_loopback

# trialsは取得順の、全5回または全10回のLoopbackTrial。
assessment = assess_bounded_loopback(
    trials, calibration_id="explicit-calibration-id", version=1
)
print(assessment.status, assessment.reasons)
print(assessment.calibration.range_samples)  # 全有効試行の範囲を保持
print(assessment.representative_samples)    # 候補なしならNone
print(assessment.nonrepresentative_trial_ids)
```

| status | 意味 | 代表値／追加数 |
| --- | --- | --- |
| `stable_provisional` | 正常5回が従来の全範囲条件を満たす | 全5回の中央値／0 |
| `additional_trials_required` | 正常5回が範囲超過 | None／5 |
| `representative_candidate` | 正常10回が代表候補の全条件を満たす | 主群中央値／0 |
| `rejected` | 不適格・条件不一致・主群不成立等 | None／0 |

`initial_range_samples`は適格な入力に対する初回5回の範囲。`representative_delay_s`は主群中央値をfsで割った秒値、`representative_range_samples`は主群だけの範囲。全体の範囲と混同しない。`notices`には取得順の呼出し側宣言・音響開始未検証・判定のみで未適用という境界を残す。初期APIの校正IDは呼出し側の明示値であり、評価関数だけでファイルへ保存するわけではない。D044-2では次項の`assess_existing_loopback`で既存校正へ結び付け、別のassessment recordとして保存する。

主な拒否理由は`ineligible_trials`、既存校正の構成不一致理由、`initial_group_already_stable`、`dominant_group_too_small`、`ambiguous_dominant_group`、`nonrepresentative_offset_out_of_range`、`consecutive_deviations`。件数・型・重複trial ID等の入力契約違反は既存APIと同様に例外で伝える。取得／保存の例外から作れなかった試行を架空の推定値で埋めない。

## 保存済み校正を評価して別の保存物へ残す

`assess_existing_loopback(calibration)`は既存の`LoopbackCalibration`を受け取り、その全試行から固定方針を再評価する。校正ID・版・統計・状態を勝手に更新せず、返すassessmentは渡した同じ校正オブジェクトを参照する。計画回数と実際の試行数が一致しなければ`planned_trial_count_mismatch`として候補を成立させない。過去の異なる5回群を合算する機能ではない。

```python
from pyrir.calibration_policy import assess_existing_loopback
from pyrir.storage import load_bundle, save_derived_bundle

source = load_bundle("calibration-source")
calibration = source.records["CALIBRATION_RECORD_ID"]
assessment = assess_existing_loopback(calibration)
saved = save_derived_bundle(
    "calibration-assessed", source, [assessment], wav=False
)
print(assessment.status, assessment.calibration.status)
```

IDは入力bundleのrecord一覧で確認し、出力は存在しないフォルダーを指定する。派生保存では元の全record・配列・取得履歴を保ち、参照校正と全試行をassessmentの親として含める。元フォルダーを更新しない。保存するkindは`bounded_calibration_assessment`、候補recordは1.2.0から対応する。P7.1aのゲインを照合から除く新規校正・補正を含む数値bundleは1.3.0となる。旧1.0.0〜1.2.0も当時の規則に従って読み込む。[版の選択条件](storage.md)

CLIでは次のように明示する。

```text
python -m pyrir inspect calibration-source
python -m pyrir assess-loopback calibration-source calibration-assessed --record CALIBRATION_RECORD_ID --no-wav
python -m pyrir inspect calibration-assessed
```

`--record`は既存の校正recordを指定する。`--no-wav`は交換用WAVを省略する指定で、省略時のWAV規則は通常の保存に従う。このコマンドは音声機器を開かず、全長IRや遅延ピークを再推定しない。JSON出力の`assessment_record_id`、`status`、全体の厳格な状態／範囲、`representative_samples`、代表算出対象IDと対象外IDを確認する。**終了値0は評価結果を保存できた意味で、`rejected`や`additional_trials_required`でも0となる。** 使用可否はstatusと理由を読む。

読込み時は固定方式版、親校正、全試行、所属ID、代表値、理由／noticeが固定規則と整合するか確認する。保存された`representative_candidate`という文字列だけで補正を許可しない。不正な値を新しい判定で黙って置換せず、整合しない保存物を拒否する。全試行統計・原配列は保存値を保持し、ピーク推定・FFT・逆設計をload時にやり直さない。

## 新しく上限付きの校正を取得する

APIは`run_loopback(..., bounded=True)`、CLIは`audio calibrate --bounded`で選ぶ。通常の校正引数と現在の機器一覧・setup・保存先を指定し、`--repetitions`は既定の5だけを使う。省略時の`bounded=False`では従来の取得・停止条件を維持する。具体的な準備は[校正ガイド](loopback-calibration.md)を参照する。この操作は実際に励振を出して録音する。

初回5回が全て適格で安定なら5回で終える。全回適格で遅延範囲だけが不安定なら、初回5回の校正とassessmentを`initial/`へ保存してから、同じblock・取得設定・実x/qで5回を追加する。全10回を固定規則で評価し、候補の成否にかかわらず終了する。追加は一度だけで、以前の校正へ追記したり、異なる群を合算したりしない。

取得無効・クリップ候補・推定未確定・解析／保存失敗・中断の後は次を開始しない。追加側の途中で止まれば、初回の保存物と各attempt・原録音・理由を残し、6–9回を代表候補にしない。初回の不安定5回を最終候補の代わりに採用しない。取得の成功と、候補の成立、正本保存の成功、音響側への適用は別々に確認する。

15秒の既定プロファイルでは初回の録再75秒、追加するとさらに75秒、最大150秒になる。開始停止・逆設計・解析・保存は別で、これを総終了時間の上限とはしない。初回で終わる場合も、音出し前の保持配列見積もりは最大10回分で行う。checkpointと最終bundleに原データが重複し得るため、5回分の保存容量だけを用意する運用にはしない。予算超過時に履歴や試行を削って続けない。

P7.1aの新規校正sessionは1.2.0。通常と上限付きは `settings.bounded` で区別する。旧sessionは通常1.0.0・上限付き1.1.0として読む。`planned_trials`は5から追加決定時に10へ変わり、`settings.calibration.repetitions=5`は初回の指定値として残る。`bounded.initial_bundle`は追加を決めたときだけ作る初回保存の参照、`bounded.assessment_record_id`／`bounded.assessment`は最終評価のID／要約である。進捗はAPIの`progress`、CLIの標準エラーへ出し、開始した回・予定回数・処理段階を区別する。

`audio calibration-info SESSION`は原保存と索引を照合する。`initial_assessment_verified`と`bounded_assessment_verified`はそれぞれの保存参照の検査結果で、物理精度の合格判定ではない。最終保存に失敗した場合は評価要約があっても最終IDがnullとなり得る。候補の文字列だけを見て、保存済み・利用可能と判断しない。

`audio calibrate`の終了値0は、安定した通常校正または保存済みの代表候補を得た場合。後者の親校正は`unstable`のままなので判定欄を読む。中断・候補不成立等は3、入力エラー2、正本保存等の実行エラー1。`calibration-info`の0は検査できた意味で、元の取得や候補が成功した意味ではない。完成した候補も次項のID指定で明示選択し、音響測定へ自動適用しない。

## 候補を明示して時間・位相へ適用する

`representative_candidate`のassessmentを、元校正と同じオブジェクトに結び付けて渡す。`stable_provisional`のassessmentはこの候補専用経路へ渡さず、その親の安定校正を従来どおり指定する。

```python
from pyrir.correction import apply_delay_correction, correct_frequency_response

# view・estimateは同じ音響IR、contextは今回の取得条件。
correction = apply_delay_correction(
    view, estimate, assessment.calibration, context, assessment=assessment
)
corrected_response = correct_frequency_response(response, correction)
```

`assessment=`を省略した従来の呼出しは元の厳格な校正条件のまま。明示した場合も、固定方針の再検査と親校正との対応、block・取得構成・実x/q・解析条件等の適合性を検査する。候補不成立や別校正のassessmentを使って拒否条件を迂回しない。候補が成立したことと、今回の音響測定へ適用できることは別である。

補正量はassessmentの代表値、既存校正の全試行中央値は別の値として残す。`DelayCorrection`は親校正と選択assessmentをともに参照し、波形を動かさず時間原点を移す。周波数位相も同じ補正量で`exp(+j 2πfτ)`を掛ける。原IR・未補正座標・元の振幅を保持し、開始位置のばらつきと暫定性のnoticeを引き継ぐ。WAV②の波形移動や機器周波数特性の逆補償ではない。

候補を用いた静的な時間・周波数診断図にも、例えば`8/10 trials, observed start variation`と表示し、代表値の算出対象数と開始位置のばらつきを残す。図の補正座標を、全試行が安定していた結果や将来の開始位置まで保証された結果として読まない。

音響測定への接続では、[適用ガイド](calibration-application.md)の既存選択引数を使い、`--calibration-bundle calibration-assessed --calibration-record ASSESSMENT_RECORD_ID`と明示する。校正recordを指定する従来経路と区別し、最新assessmentを自動採用しない。現在の機器申告・継続block・同じ実x/q等の条件を照合する。適合する旧候補を新しく音響測定へ適用するときは、親と候補の当時の判定を保ち、今回の経路比較からは入出力ゲインを除く。

## 検証の範囲と限界

[D044-1の検証結果](research/d044-1-policy-checks.md)に固定判定の実行環境と件数を記録した。[専用試験](../tests/test_calibration_policy.py)は小さな製品IRを参照する明示的な合成遅延で、数値判定をピーク推定精度と分離して確認する。最大集合の探索は、独立した全部分集合列挙を基準に比較する。境界の直内／直外、一意性、群の必要数、正負の別位置、時間順、失敗と構成不一致、旧補正拒否と原列保持を対象にする。保存・再読込・明示補正・再解析・CLI・診断図の接続確認は、[D044-2の検証記録](research/d044-2-checks.md)へ分けて残す。

初回5回での終了、保存後の追加5回、候補不成立、途中停止、初回／最終保存失敗、CLI進捗・終了値、旧sessionと上限付きsessionの読込みは[D044-3の検証記録](research/d044-3-checks.md)へ記録する。模擬backendでの成功を、Windows 11で新しい5＋5の録再に成功した証拠にはしない。

校正03／04の保存された5遅延を数値例として使っても、結果は追加5回が必要という判定にとどまり、代表候補は返さない。これを実機で新しい10回校正を実施した証拠にしない。両群を合算して8/10を作らない。

補正後の時間には`実際の音響試行のI/O遅延 − 代表I/O遅延`が残り得る。48 kHzで1標本は約20.833 µs、10 kHzの位相では75°。少数群の発生率、未来の誤差上限、同期・絶対精度は保証しない。UI表示候補「I/O遅延：測定済み（開始位置のばらつきあり）」の接続は後続工程である。

## 小工程と実機確認の境界

- **D044-1（実装済み）:** 固定規則、判定API、独立した合成検証、パラメータ説明。
- **D044-2（実装済み）:** 全試行と代表値選択を結び付ける保存・読込・再解析・適合性検査と、明示した候補の時間／位相補正への接続。旧保存物の状態を上書きせず、方式版・ID・理由を保持する。
- **D044-3（今回）:** 同じblock・設定・実x/qの初回5＋追加固定5、途中失敗時の停止、総上限と進捗、CLI／ヘルプを接続する。保存・キャンセル・失敗を含むソフトウェア検証と、Windows 11実機での確認を区別する。

学校実機ではD044-3校正02が初回5回で終了し、原録音と最終判定の読み戻しまで確認した。追加5回が発生する分岐の検証は現時点では模擬録再による。次はP5.4の音響配線への復帰と本測定である。[学校PCの検査結果](acoustic-validation.md#校正02の実機結果と保存物の確認)
