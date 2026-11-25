# 保存データのオフライン再解析 API／CLI

更新: 2026-11-11（Asia/Tokyo）。P3.3・D033。保存済みの正本を入力し、明示した解析を新しい結果として残す。
音声機器へ接続せず、録音のやり直しやGUI操作は行わない。検証結果と未実施範囲は[現在地](status.md)を参照する。

D044-2追加（2026-11-19）: 保存した代表候補assessment自体の再評価と、補正済み結果が参照する候補の明示選択へ対応する。旧校正の統計・statusは保持し、詳細は[上限付き校正ガイド](bounded-calibration.md)を参照。

## 1. できることと入力

`load_bundle`は保存値の復元と整合性検査だけを行う。再計算は`pyrir.reanalysis.reanalyze`または`pyrir reanalyze`で明示的に開始する。
入力はJSON＋NPYの保存フォルダーで、交換用WAVを解析の正本として読み直す機能ではない。

| 操作 | 使う逆フィルタと目的 |
| --- | --- |
| `reuse_inverse`（既定） | 保存した逆フィルタqをそのまま使う。以前の処理の再確認や、窓・周波数解析・遅延探索範囲を変更する場合 |
| `redesign_inverse` | 保存した実float32励振xからqを設計し直す。正則化係数αを変更する場合や、現在の処理版で設計を再評価する場合 |

どちらも保存済みの録音yを使い、古い結果やq・設計試行履歴を残す。再設計でも励振を生成式から作り直さず、保存した測定設定と予定録音長を使う。
保存データのサンプルレート、スイープ帯域・時間、出力レベル、録音の取得構成は変更しない。それらを変えた測定が必要なら、別の励振・取得が必要になる。

対象はrecord IDで指定する。先頭のrootや最新の結果を暗黙に選ばない。

| 選択できる結果 | 再計算する範囲 |
| --- | --- |
| `InverseDesign` | 既存qの明示参照、または実xからの再設計 |
| `ImpulseResponse` | 保存した録音と選んだqによる全長の線形畳み込み |
| `IRView` / `FrequencyResponse` | 全長IRから切出し・窓、必要なら周波数応答まで |
| `PeakDelayEstimate` / `LoopbackTrial` | 全長IRから指定範囲の主ピークを再推定。trialの取得状態・構成は保持 |
| `LoopbackCalibration` | 保存した全試行を再解析し、新しい版として再集計 |
| `BoundedCalibrationAssessment` | 親校正の全試行を再解析して新しい校正版を作り、その全試行から固定D044規則を再評価。以前の主群IDだけを再利用しない |
| `DelayCorrection` / `CorrectedFrequencyResponse` | 音響側の解析を再計算し、明示した保存済み校正との適合性を確認して座標・位相を補正 |

`Recording`だけの保存物、`StoredExcitation`、失敗記録、`AnalysisRun`自体を対象にして、新しい解析手順を自動で組み立てる機能は含めない。再解析履歴を含む保存物では、その中の数値結果のrecord IDを選ぶ。

## 2. CLIの使い方

[導入手順](dependencies.md)に従ってPyRIRをインストールしたPython環境で実行する。`pyrir`と`python -m pyrir`は同じコマンドである。シェルで別のPythonが選ばれる場合は、仮想環境のPythonを明示する。

```text
python -m pyrir inspect measurement-001
python -m pyrir reanalyze measurement-001 analysis-001 --record RECORD_ID
```

`RECORD_ID`は`inspect`の`records`に表示された対象の`id`へ置き換える。`kind`と`root`も確認できる。保存先`analysis-001`は存在しない名前とし、親フォルダーを用意する。

例えば保存済みの`FrequencyResponse`を対象に、矩形窓へ変更して再解析する場合:

```text
python -m pyrir reanalyze measurement-001 analysis-rectangular --record RECORD_ID --taper-alpha 0
```

この指定では保存済みの切出し始点・終点と周波数解析設定を引き継ぐ。`--fft-length 65536`などを加える場合は、選択したIRの長さ以上であることを確認する。FFT長を増やしても収録時間や物理的な分解能は増えない。

逆設計からやり直す場合:

```text
python -m pyrir reanalyze measurement-001 analysis-redesign --record RECORD_ID --inverse-mode redesign_inverse
```

αを変更する場合だけ`--regularization-alpha`へ有限の正値を追加する。適切な値は対象ごとに評価し、指定値で逆設計が合格する保証はない。再設計の数値基準・探索上限は自動で緩めない。

| CLI引数 | 意味・省略時 |
| --- | --- |
| `--record` | 必須。再解析対象のrecord ID（P35） |
| `--inverse-mode` | `reuse_inverse`／`redesign_inverse`。既定は再利用（P36） |
| `--regularization-alpha` / `--memory-budget-bytes` | P15/P16。再設計時だけ指定可。省略した項目は元の逆設定を保持 |
| `--start-lag-samples` / `--stop-lag-samples` / `--taper-alpha` | P23–P25。窓を含む対象の切出し・対称Tukey窓。省略値は元の窓設定を保持 |
| `--fft-length` / `--phase-min-magnitude` | P26/P27。周波数応答を含む対象で使用。省略値は元の設定を保持 |
| `--search-start-s` / `--search-stop-s` | P19/P20。遅延推定を含む対象の未補正ラグの秒範囲。省略値は元の設定を保持 |
| `--calibration-record` | P21。補正済み結果を再解析するときに使う、同じ保存物内の通常校正または成立したassessmentのrecord ID。省略時は元の補正が参照した選択を保持 |
| `--load-memory-budget-bytes` | P32。正整数byte、既定4294967296。読込み用で、解析のP16とは独立 |
| `--no-wav` | P30。今回の保存先でWAVの生成を省略。省略時はfloat32 WAVも保存 |
| `--ir-wav-format` | P33。`full`（既定）または`lag_zero`。IRごとに選んだ1種類だけを保存 |

使用しない種類の設定を指定すると、黙って無視せず入力エラーになる。例えば全長`ImpulseResponse`だけを対象に`--taper-alpha`を渡しても、自動で窓後の結果へ変更しない。窓を含む結果のIDを選ぶ。
CLIの数値オプションを省略すると元の値を引き継ぐ。窓端やFFT長を明示的に`None`へ戻す場合はPython APIを使う。

標準出力にはJSONで保存先、bundle ID、再解析の状態、出力の種類、比較結果、失敗、入力のWAV警告と今回の保存警告を返す。正本が完成した場合でも、WAV警告と個々の解析結果の状態を確認する。

| 終了コード | 意味 |
| --- | --- |
| 0 | 再解析操作と正本保存が完了。WAVの警告がある場合も0なので、JSONの警告を確認する |
| 1 | 保存先競合、容量・書込み等によって正本を完成できなかった |
| 2 | 引数・対象・設定が不正、または入力正本を読み込めなかった |
| 3 | 数値処理等が失敗し、失敗理由と残った結果を新しい正本へ保存した |

## 3. Python API

```python
from pyrir.reanalysis import reanalyze
from pyrir.storage import load_bundle

bundle = load_bundle("measurement-001")
for record_id, record in bundle.records.items():
    print(record_id, type(record).__name__)

# 一覧で確認したFrequencyResponseのIDへ置き換える。
result = reanalyze(
    bundle,
    record_id="RECORD_ID",
    window_config={"taper_alpha": 0.0},
)
# 数値処理が失敗した場合も、元データ・部分結果・失敗理由を保存できる。
saved = result.save("analysis-001", notes="元の切出し範囲を保ち、矩形窓と比較")
print(result.run.status, result.run.failure)
print(result.run.comparisons)
for warning in saved.warnings:
    print(warning.code, warning.message)
```

公開API:

```python
reanalyze(
    bundle,
    record_id,
    *,
    inverse_mode="reuse_inverse",
    inverse_config=None,
    window_config=None,
    spectrum_config=None,
    delay_config=None,
    calibration_record_id=None,
)
result.save(destination, *, wav=True, ir_wav_format="full", notes=None)
```

各`*_config`は、対応する`InverseConfig`／`IRWindowConfig`／`SpectrumConfig`／`DelayConfig`、または変更項目だけのdictを受け取る。引数全体が`None`なら、その段階で保存した設定を引き継ぐ。dictも記載した項目だけ変更し、残りは元の設定を保持する。設定オブジェクトを渡した場合は、その全フィールドを明示指定した扱いになる。

例えば`spectrum_config={"fft_length": None}`はFFT長を自動選択へ戻す明示変更であり、引数`spectrum_config=None`の「元の設定を保持」と異なる。`window_config={"start_lag_samples": None}`も、始点だけを元の全長IRの先頭へ戻す指定である。引き継ぐ終点・FFT長との整合性は別に検査する。

`result.run`は`AnalysisRun`で、操作、入力、生成結果、設定、比較、失敗、処理方式版を保持する。成功時の`outputs`の最後が指定対象の再解析結果である。失敗時の`outputs`は、それまでに完成した部分結果であり、最終結果が存在するとは限らない。
不正な要求は計算前の`TypeError`／`ValueError`等で拒否する。数値設計・資源・補正不適合等の計算中の失敗は`OperationFailure`として残す。読み込んだ取得状態が`unknown`なら、再計算できても取得成功へ書き換えない。
指定した主ピーク推定・trialが未確定なら、その結果を残した上で再解析は失敗扱いにする。一方、校正の集計対象に失敗した試行がある場合は、それも除外理由付きで集計する。集計の完了と、校正が参照可能であることは別であり、`run.status`だけで安定性・測定の妥当性を判断しない。

## 4. 校正の扱い

補正済み結果を対象にした場合は、元の結果が明示参照した校正と、候補を使っていた場合はassessmentも保持する。`calibration_record_id`／`--calibration-record`で同じbundle内の通常校正またはassessment recordを明示選択できるが、固定候補判定・親校正と今回条件の適合性を再確認する。通常校正を指定すれば全試行中央値の従来経路、`representative_candidate`のassessmentを指定すれば主群代表値の経路になる。候補を自動選択しない。record IDと、親校正の`calibration_id`・`version`は別の識別子である。
逆設計を変更すると、保存した電気側のx/q・解析条件と合わなくなる場合がある。その際は失敗と理由を残し、似た校正への自動切替や、校正の黙った再集計で回避しない。

電気側も再解析する場合は、まず`LoopbackCalibration`のrecord IDを対象にする。除外された試行も含めて保存済みの全試行を再解析し、同じ`calibration_id`について入力bundleにある最大の`version`に1を加えた版として集計する。元の版・全試行は保持する。新しい版番号は取得日時が新しいことや、校正が成立したことを表さない。
その結果を保存・読み込み直して、明示した新しい校正record IDを音響側の再解析に指定する。条件が合わなければ、ここでも補正は拒否する。
D044の候補も更新したい場合は、`BoundedCalibrationAssessment`のrecord IDを再解析対象にする。親校正の全試行から新しい校正版を作り、その結果に固定規則を再適用して新assessmentを残す。元の主群・代表値・厳格statusを上書きせず、新しい候補が不成立ならそのstatusと理由を読む。評価処理の完了を、候補成立や補正適用の成功と同一視しない。

```text
python -m pyrir reanalyze calibration-assessed calibration-reanalyzed --record ASSESSMENT_RECORD_ID --no-wav
python -m pyrir reanalyze measurement-source analysis-with-candidate --record CORRECTION_RECORD_ID --calibration-record ASSESSMENT_RECORD_ID --no-wav
```

後者の2つのIDは同じ入力bundle内に存在する必要がある。異なる保存物から最新候補を探して流用する指定ではない。音響側の補正だけを再解析する場合は選択した保存assessmentを使い、親の電気側を黙って再集計しない。

通常取得の既定5回と、暫定参照・主ピーク指標というD016の意味は維持する。D044の候補を選んでも絶対精度や次の音響試行の開始原点を保証しない。時間座標・位相の補正は、WAVの標本列を移動するP33の②とは別であり、今回②は実装しない。

## 5. 保存する履歴と比較の読み方

`result.save`は入力bundle内の全recordと正本配列を保持し、新しい結果・親関係・再解析記録を加えて別の保存先へ完成する。処理済み結果だけを抜き出し、元の取得情報を失う保存にはしない。元の日時・dtype・取得状態の不明値を推測で補わない。
必須の再解析履歴は`analysis_run` recordとして保存する。今回の処理環境、元bundleの保存時環境（`source_bundle_producer`）、元計算の出自を区別し、不明な処理版を保存時環境から推測しない。新しく集計した校正・計算した補正は、入力／出力ゲインだけの差を適合性や経路差の注意に含めない。数値bundle 1.3.0にその規則を記録する。旧校正・旧補正は当時の規則で読め、元のゲイン・診断・全試行も派生保存に残る。ゲイン差で不適合になっていた旧校正を現行規則で改めて集計するには、その校正を対象に再解析する。元recordと別に校正版が増え、履歴の `settings.method_versions.delay_path` に今回の規則が残る。新しい規則を必要としないデータの版選択は[保存ガイド](storage.md)を参照。

比較は各結果の配列や設定・状態について、ビット一致、有限／非有限の分類、値の差、形状・FFT長等の違いを記録する。wrapped位相は複素位相でも比較する。長さが異なる配列を黙って整列・切詰めして一致させない。比較不能な指標は理由とともに記録し、任意の測定結果へ万能の合格閾値を適用しない。配列は同じ添字で比較するため、切出し始点やDが変わった場合は同じ物理時刻の比較とは限らない。校正の除外一覧・主ピーク候補等のタプル構造は比較要約に含めず、新旧の結果自体に全件を保持する。

正本の保存往復は元のビットを保持する。一方、再解析は現在の数値処理を実行するため、OS・NumPy/SciPy・FFT・処理版の差で丸めが変わり得る。`fft_length=None`の自動選択は、要求設定が同じでも実FFT長が変わり得るため、実際の結果も確認する。変更した窓・q・校正版の結果に、元と完全一致することは要求しない。
S09の回帰試験では、独立した短い畳み込みの直接和・有限Fourier和など、事前に定めた項目別基準で確認する。[保存仕様§9](storage-spec.md#9-保存往復と再解析の一致条件)と[検証計画](validation-plan.md)を参照する。

WAVの設定は今回の保存要求に従い、元のartifact選択を自動継承しない。既定はfloat32 WAVあり・全長で、`wav=False`なら作成しない。P33の①は既知Dだけを除く`z[D:]`であり、入出力のループバック遅延は残る。
成功時は再解析履歴と選択した最終結果を新しいrootに加える。選択対象が窓後IR・座標補正結果なら、その交換用WAVも[保存API](storage.md#4-ir-wav-の内容を選ぶ)の規則に従って出力する。全中間窓を自動でrootへ追加する操作ではない。元と新しい全長IRは別recordなので、それぞれ選んだ1種類のWAVを持ち得る。これは同一IRから全長と①を併存出力する意味ではない。複素周波数応答はWAVへ変換しない。

## 6. 資源と検証の境界

P32は読込み時の配列確保予算、P16は数値処理の各操作の作業見積もりである。どちらも、読み込んだ全データと追加結果を含むプロセス全体のRSS上限ではない。元の全履歴を保持して派生を重ねるほど、読込メモリ・保存容量・manifestが増える。予算を増やす前に空きメモリと保存先容量を確認する。
再利用では保存したP16を維持する。P16を変更する場合は再設計を明示し、数値処理の条件として記録する。失敗した設計を通すために精度基準を下げたり、データを低精度化したりしない。

今回の確認対象は保存物に対するソフトウェアの再解析である。Windows 11の機器・ドライバ・録再の成立はP4以降、実測の音響精度やMATLABとの比較は後続の工程で確認する。
