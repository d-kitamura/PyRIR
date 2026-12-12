# P3.1–P3.3 — 保存データ仕様 v1

更新: 2026-11-11（Asia/Tokyo）。D028のfloat32 WAV既定on、D029の正本と交換用の成否分離、D030/D031の全長NPY保持・IRごとに1種類のWAV保存形式を選ぶ方針とヘルプを反映。P3.2の保存・読込み契約に、**P3.3の`analysis_run`（schema 1.1.0）と元bundleを保持した派生保存**を追加した。実行済みの試験・OS・未確認事項は[現在地](status.md)で区別し、本書の実装対応・受入れ条件だけから統合試験やCIを完了扱いにしない。
現行オブジェクトの項目対応は[保存フィールド対応表](storage-field-map.md)、形式の限定確認は[確認記録](research/p3-1-format-notes.md)を参照する。
追加回答（2026-11-11）: [D029](decisions.md)の推奨案をユーザーが承認した。WAVだけ失敗しても正常な正本保存を完了し、出力ごとの状態・理由を知らせる。D030/D031は全長NPYを保持し、P33「IRのWAV保存形式」で全長（既定）／①計算遅延Dのみ除去／②Dと事前ループバック遅延の両方を除去、から1種類を選ぶ。全長WAVと処理後WAVは自動併存させない。旧P34は未実装段階でP33の②へ統合し、独立設定や新しい意味へのID再利用はしない。P3.2は全長と①、採用済みの②は数値方式・保存拡張・試験を別小工程で定義して実装する。

D044-2追加（2026-11-19）: 全試行を保持した`bounded_calibration_assessment`と、これを明示参照する補正をschema 1.2.0へ追加する。旧校正の統計・statusと、候補に用いる代表値を分ける。取得フロー・WAV②はこの変更へ含めない。

## 1. 利用者が残すもの

一つの保存フォルダ（bundle）へ、選択した結果と、その結果を説明・再計算するための親データをまとめる。
補正した応答なら、未補正応答・全長IR・原録音・実励振・逆係数・窓条件・選択した校正版・校正の全試行まで同じフォルダに含める。
フォルダ全体を移動しても参照が成立し、他の保存先や「最新の校正」へ暗黙に依存しない。
正本保存時に再設計、DC除去、ピーク正規化、時刻整列、再サンプリング、float64からfloat32への縮小を行わない。交換用WAVだけは、§8の規約でfloat32へ変換する。

正本は **UTF-8のJSON + NumPy NPY**。NPYは既存のNumPyで読め、型・形状と配列を保持できる。
他ソフトで開きやすいfloat32 WAVを既定で併存保存し、不要ならoffにできる。値の厳密な保持・再解析にはJSON＋NPY、波形の確認・交換にはWAVを使う。WAVだけでは複素数、位相の定義マスク、全処理履歴を保持できず、サンプルレートも整数なので、全データの正本にはしない。
非圧縮フォルダは中身を確認しやすく、巨大な単一圧縮ファイルの再作成を避けられる一方、ファイルの一部だけを移すと読めなくなる。共有・バックアップはフォルダ全体を対象とする。

```text
measurement-001/                 # 利用者指定の新しい保存先
  manifest.json                 # 必須。単位・設定・状態・参照・ハッシュ
  arrays/
    a_excitation.npy            # 実float32励振（無音も含む）
    a_recording.npy             # 原録音の数値列
    a_inverse.npy              # 有限逆係数q
    a_ir.npy                   # 全長z。既知Dをmetadataに保持
    ...                        # κ、派生IR、時刻、複素応答、マスク等
  exports/                     # 交換用float32 WAVは既定on。図は任意
```

## 2. 形式・版・識別子

- `format`は`"pyrir-bundle"`。P7.1aの新規の経路照合規則、またはゲインを省略した取得contextを含む保存は `schema_version="1.3.0"`。それ以外でD044-2の `bounded_calibration_assessment` を参照閉包に含む保存は `"1.2.0"`。これらの拡張が不要な場合、`analysis_run` があれば `"1.1.0"`、なければ `"1.0.0"` を使う。schemaはNPYの版・PyRIRの版・算法の版・校正の版・measurement sessionの版とは独立。
- 現readerは**1.0.0／1.1.0／1.2.0／1.3.0**を受け入れる。未知版・未知kind・規定外のキーを黙って無視せず、1.0.0に`analysis_run`、1.0.0／1.1.0に`bounded_calibration_assessment`を混在させた場合も拒否する。旧readerが新recordや新しい補正参照を読めるという意味ではない。互換性のある追加はminor、意味・必須項目・尺度の変更はmajor、意味を変えない文書訂正はpatchとし、対応版は明示的に増やす。
- `bundle_id`は新しいUUID文字列。各record/array/artifactの`id`はbundle内でそれぞれ一意の`[a-z][a-z0-9_]{0,63}`。ファイル名になるarray IDは`a_`、artifact IDは`e_`を必須prefixとし、Windowsの予約名（CON/NUL等）を生成しない。IDは値の等価性や測定の成功を表さない。APIの`trial_id`や`calibration_id`と別の参照用IDである。
- 親への参照は`*_id`、配列への参照は`*_array_id`。循環・欠けた参照・異なるkindへの参照を拒否する。参照解決は必ずbundle内で完結する。
- 校正はAPIの`calibration_id`と正整数`version`も保持する。同じ組に異なる内容を割り当てない。再集計・条件変更は新しい版を作り、古い補正結果の参照先は変えない。
- JSONはUTF-8、BOMなし、重複キーなし。数値は整数または有限のbinary64として往復できる十進表記。整数を浮動小数点へ経由させず、boolを数として受け入れない。`NaN`/`Infinity`という非標準トークンと、`1e400`等の変換後の無限大も拒否する。
- 値が未確定・不明の場合は、許された項目で`null`を使う。理由・状態も保存し、0や空文字へ置き換えない。必須キーの欠落と`null`を区別する。
- 失敗診断の数値に限り、通常の有限数に加え`{"nonfinite":"nan"}`、`{"nonfinite":"positive_infinity"}`、`{"nonfinite":"negative_infinity"}`を許す。成功設定・遅延値へは許さない。JSON scalarのNaN payloadは保証対象外。配列内の非有限値はNPYでビットを保持する。

## 3. manifestの共通契約

以下のキーはすべて必須。リストが空の状態は、対象が存在しない場合に限る。`notes`以外の記述欄も、取得されていない事実を推測して埋めない。

| キー | 型・内容 |
| --- | --- |
| `format`, `schema_version`, `bundle_id` | §2の識別子 |
| `created_at` | 保存開始日時。UTCのRFC3339文字列、末尾Z。測定日時ではない |
| `producer` | 書出しを実行した環境。`pyrir`, `python`, `numpy`, `scipy`, `platform`は版／OS文字列、`implementation_revision`, `dependency_lock_sha256`は文字列または不明ならnull |
| `records` | §5と対応表に従うrecordの配列 |
| `arrays` | §4の配列descriptorの配列 |
| `roots` | 利用者が保存対象に選んだrecord IDの非空リスト。`records`がその親の再帰的な閉包を全て含む。roots自体へ全親を列挙する必要はない |
| `artifacts` | §8の交換用WAV・任意の図の書出し記録。書出し要求ごとの成功・失敗・未実施を保持する。WAVは既定on。off等で要求自体がなければ空リスト |
| `notes` | 利用者の任意注記。既定は空文字。未校正の距離・機材名等を書いても解析設定を変更しない |
| `extensions` | 将来／外部の注釈用object。既定`{}`。キーは組織等で名前を区別し、JSON型だけを含める。計算・必須条件・参照・正本ファイルを追加する目的には使わない |

recordの共通キーは`id`, `kind`, `provenance`と、対応表の各kindのフィールド。
`provenance`は次の固定キーを持つ: `origin`（`computed`/`synthetic`/`imported`/`unknown`）、`processed_at`（UTC日時またはnull）、`software`（producerと同じ環境形式またはnull）、`source_bundle_id`/`source_record_id`（ともに元IDまたはともにnull）。
`origin`は物理測定の品質を証明しない。現在の結果オブジェクトから作成時刻・実行版が分からなければnullとし、保存時のproducerで代用しない。
処理法の版は`inverse_design.method_version="finite-regularized-fir-v1"`、遅延は既存`method_version="finite-sinc-main-peak-v1"`を保持する。他の結果は処理時のPyRIR版／revisionを記録し、不明なら不明のままとする。
再解析履歴は`analysis_run.method_version="offline-reanalysis-v1"`を使い、未知版を現行の操作意味へ読み替えない。元結果の処理時環境と、今回の再解析・保存時環境は別に保持する。
`inverse_design.acceptance_criteria_version="inverse-acceptance-v1"`も必須とする。この版は総複素誤差1e−4、正則化偏り1e−5、有限FIR誤差8e−5、M/2M差1e−5、格子細分化差1e−6の固定基準を指す。`PairEvaluation`の合否・理由は保存した評価値と**その版の基準**から導出し、独立した過去判定を追加保存したとは扱わない。候補生成の虚部残差検査は`max(abs(imag))/max(1,max(abs(real)))≤1e−12`で別に照合する。未知の処理法・基準版はtyped loadを拒否し、現行閾値で読み替えない。

## 4. 配列・単位・時間基準

配列descriptorの全必須キー:

| キー | 規約 |
| --- | --- |
| `id`, `path` | `path`は厳密に`arrays/<id>.npy`。絶対パス・URL・親参照・区切りの別表現は不可 |
| `dtype`, `shape` | `<f4`, `<f8`, `<c16`, `\|b1`のいずれか、shapeは`[N]`の1次元。整数N≥0。型を推測しない |
| `role` | `excitation`, `recording`, `inverse`, `kernel`, `ir`, `window`, `time`, `frequency`, `response`, `magnitude_db`, `phase`, `mask`のいずれか。親フィールドとの対応も検査 |
| `nbytes`, `file_size` | 要素byte数×Nと、ヘッダー込み実ファイルbyte数。別の数値として保存 |
| `sha256` | NPYファイル全byteのSHA-256、64文字の小文字hex |

NPY v1.0、C order、単一配列、little endianを正準形式とする。pickle/object/構造化dtype・NPZ・圧縮はv1の対象外。NPYヘッダーの版・dtype・shape・orderとdescriptor、残りのpayload長の一致を確保前に確認する。
NPY v1.0のヘッダー長の制限は、今回の単純な1次元dtypeでは問題にならない。型・endiannessを正準化する際も各値のビット（負の零や許容された非有限payloadを含む）を保持する。配列は一度だけ登録して参照共有できるが、偶然同じ値というだけで異なる取得記録を同一recordへまとめない。

| 数値 | 型・尺度・原点 |
| --- | --- |
| 実励振x | float32、デジタルpeak基準、前後無音を含む。逆設計内の参照xは同じ実値をfloat64化した別配列 |
| 原録音y | 現在のIR APIが保持するfloat64をそのまま保存。取得したfloat32列も呼出し側に残っていれば別配列に保存し、float64への一致を確認。取得時dtype・ADC bits・PCM encodingはyから推測不可 |
| q・κ・全長z・窓後v | float64。`z=y*q`、既知`D=M/2`。vはzの整数ラグ切出し・窓乗算。追加のfs、FFT長、peakによる正規化なし |
| 時間 | float64秒。全長は`(i-D)/fs`、viewは`(a+m)/fs`。補正後は`(a+m)/fs−τ_loop`。負時間を保持 |
| 周波数 | float64 Hz。公称fsは有限正の実数で整数に丸めない。サンプルクロックの実周波数を実測した意味ではない |
| 複素応答 | complex128。元ラグの位相を保持。補正は`H exp(+j2πfτ_loop)`。振幅の正規化なし |
| dB・位相・mask | float64 dB re 1／wrapped rad、bool。零振幅の−∞ dB、未定義位相NaNは正当な値。有効位相マスクと平坦帯域マスクは別 |
| 遅延・統計 | JSONのfloat64相当、samplesと秒を別フィールドへ保持。未確定null。負の残差、暫定状態、全試行を保存 |

解析用の実数・複素波形は有限、成功解析は非空が必要。失敗／中断の取得証拠に限り空列・非有限録音を保存できるが、そのまま成功したIRの入力にはできない。
`AnalysisSignature`の`excitation_sha256`/`coefficients_sha256`は、`ASCII(N)+b":float64-le:"+<f8のC順payload`の指紋であり、**NPY全体のsha256とは別**。双方を別の目的で検査する。

## 5. 保存するrecordと親関係

各クラスのコンストラクタ項目は[対応表](storage-field-map.md)で全項目を指定する。設定は省略せず当時の全フィールドをinline保存し、読込時の新しい既定値で補わない。要求秒数と丸め後標本数、要求FFT長と採用長も区別する。

| kind | 必須の親・内容 |
| --- | --- |
| `excitation` | `output_array_id`の実float32列、`measurement_config`、`sample_counts`、`source`（`provided`または`recovered_from_design`）。後者は保存済みfloat64参照からfloat32→float64のビット一致を確認して復元した場合のみ。設定からの再生成で代用しない |
| `recording` | `samples_array_id`、`acquired_samples_array_id`（取得時列がなければnull）、`excitation_id`（不明ならnull）、`sample_rate_hz`、下記の`acquisition`、`quality`。取得列しかないraw-onlyではsamples自体にfloat32も許す。IRへ使った列は必ずfloat64を指す |
| `inverse_design` | `excitation_id`、実参照x/q/κ、設定、M/D、全attempts・評価点・誤差・ノルム・予定Ny・算法版 |
| `impulse_response` | `recording_id`, `design_id`、全長z、畳み込みFFT長・作業見積もり。原録音をさらに重複保存しない |
| `ir_view` | `source_id`→全長IR、切出し／窓設定、v・窓・時刻、添字・ラグ範囲、変更差ノルム |
| `frequency_response` | `view_id`、FFT／位相設定、周波数・複素値・dB・位相・2種mask、採用FFT長 |
| `peak_delay_estimate` | `source_id`→全長IR、探索設定／実交差、主ピーク・候補・精細化差、状態・理由・算法版。未確定も同じkindで保存 |
| `loopback_trial` | `estimate_id`、APIのtrial ID、取得構成／経路snapshot、取得状態・除外理由 |
| `loopback_calibration` | 全`trial_ids`、設定、校正ID／版、採用ID・除外理由、参照試行・構成・解析指紋・全統計・状態／理由／notice。全試行を含み、採用回だけに絞らない |
| `bounded_calibration_assessment`（1.2.0） | `calibration_id`で全試行の厳格校正を参照。方式版・候補status／理由／notice・初回範囲・主群／群外のID・代表値／秒値／群幅・追加必要数を保持 |
| `delay_correction` | `view_id`, `estimate_id`, `calibration_id`（record ID）、構成、適合性、補正時刻列・残差。候補明示時だけ1.2.0の`assessment_id`を追加。APIの校正名／版は親校正から取得 |
| `corrected_frequency_response` | `response_id`, `correction_id`、補正後複素値・位相。元の周波数／振幅／maskは親を共有 |
| `operation_failure` | `operation`, `error_type`, `message`, `input_ids`, `requested_settings`, `diagnostics`。失敗時の試行履歴・予算不足等を保持し、存在しない成功結果を作らない |
| `analysis_run`（1.1.0） | `operation`, `method_version`, `input_ids`, `output_ids`, `failure_id`, `settings`, `comparisons`。1回の再解析の元入力、新しい結果／完成済み途中結果、失敗と比較を正本の参照グラフへ保持 |

`analysis_run`の共通キー以外の必須項目は次のとおり。JSONからクラス名をimportする方式ではなく、既知の`AnalysisRun`だけへ復元する。

| フィールド | 契約 |
| --- | --- |
| `operation` | `"reuse_inverse"`（保存済みqを使用）または`"redesign_inverse"`（保存済み実励振から逆設計をやり直す） |
| `method_version` | `"offline-reanalysis-v1"`。固定値を照合 |
| `input_ids` | 非空のrecord IDリスト。選択した元結果と、明示選択した校正等への参照 |
| `output_ids` | 今回得た結果のrecord IDリスト。失敗時は完成済みの途中結果だけを含められる。`failure_id=null`のときは非空 |
| `failure_id` | `operation_failure`への参照、または`null`。別kindへの参照は拒否 |
| `settings` | stringキー、有限数・文字列・真偽値・null・リスト・objectだけを含むJSON object。今回の有効設定・入力指紋・処理順・環境等のスナップショット |
| `comparisons` | 同じ有限JSON規約のobject。比較指標・状態・理由を記録し、比較不能な数値はnullと理由で示す。NaN/Infinityを数値として出力せず、失敗診断用の非有限タグを数値へ復号しない |

`AnalysisRun.status`は`failure_id`がnullなら`"success"`、それ以外は`"failed"`と導出し、独立したstatusフィールドを重複保存しない。このsuccessは処理が例外なく終わった意味であり、遅延の確定・校正の成立・取得品質を認定しない。それぞれの結果recordの状態を保持する。必須入力・出力・失敗の参照はこの既知kindで表し、`extensions`や別添JSONのみに逃がさない。

`recording.acquisition`の必須キーは`status`（valid/invalid/unknown）、`completion`（complete/partial/not_started/unknown）、`expected_samples`（非負整数またはnull）、`captured_at`（UTC日時またはnull）、`source_dtype`/`encoding`（文字列またはnull）、`context`（AcquisitionContextまたはnull）、`reasons`（文字列リスト）、`flags`（名前→文字列のsnapshot）。
`samples_array_id=null`は未取得のときだけ許し理由を必須とする。空列・部分列・非有限を成功取得へ見せかけず、保存できたことと解析／取得が成功したことを区別する。
既存IRから保存するだけなら、取得状態・完了状態・原dtypeはunknown/null。配列長だけで欠損なしと判断しない。数値IRが計算できても取得品質は自動的にvalidへ変わらない。
`quality`は`{code, severity, origin, message}`のリスト。severityはinfo/warning/error、originはcaller/software。既知の警告を全て残し、空リストを「SNR／飽和／共通クロック検証済み」の意味にしない。取得層の詳細な自動診断はP4以降。

失敗した設計の全`attempts`、資源不足の必要量／予算、遅延の未確定理由、補正不適合を失敗diagnosticsへ保持する。例外は型名・値として記録し、Pythonの例外やクラス自体を直列化しない。
`requested_settings`は判明している設定のobject、`diagnostics`は対応表の例外項目から成るobject。入力が設定検証にも達していなければ、与えられたJSON型の値だけを残し、任意オブジェクトのrepr／実行可能表現は保存しない。
逆設計失敗の`diagnostics`には`method_version`と`acceptance_criteria_version`も保存し、成功designが存在しなくてもattemptsを当時の固定基準へ対応付ける。

P3.2の保存境界には`StoredExcitation`、`Recording`、`OperationFailure`を用いる。`Recording`は渡された配列を所有する読取専用コピーにし、取得情報を省略するとunknownを保持する。数値IRに取得時の列・状態を結び付ける場合は、`save_bundle(..., recording_sources=[(ir, recording)])`で対応を明示する。対応する`recording.samples`にはIRが使用したfloat64解析列を渡し、取得時のfloat32等が残っていれば`acquired_samples`へ分けて渡す。fs・shape・符号付き零を含む解析列のビットと、既知なら励振の条件・値を照合する。同じ数値の別測定を値比較だけで自動統合しない。明示対応のないIRでは、保存済み解析列と取得unknownの境界レコードを作る。`recording_sources`は保存する親閉包にあるIRだけを指せる。読込済み`LoadedBundle`の再保存では既存の取得対応を維持し、新しい対応を重ねて指定しない。

### D044-2の代表候補と補正参照

`bounded_calibration_assessment`は全試行を保持した親校正を参照する別の正本recordであり、全体の`unstable`や統計を置き換えない。`calibration_id`以外のフィールド名は`BoundedCalibrationAssessment`と同じ。代表算出に使わない有効試行も親校正へ残し、取得失敗の除外へ移さない。候補不成立・追加必要という評価結果も保存できる。

読込みでは親校正の全試行・計画回数と、固定方式版の判定を再照合し、status、IDの所属／順序、代表値・群幅・理由／noticeの矛盾を拒否する。保存されたstatusだけを信じず、勝手に新しい評価値へ置換しない。全長IR・ピーク推定は再計算しない。未知方式版は配列確保前に拒否する。

`delay_correction.assessment_id`は候補を明示選択した場合だけ存在する。省略は従来の厳格校正による補正を意味し、明示nullや別校正のassessment参照は拒否する。選択したassessmentの親と`calibration_id`は同じオブジェクトへ復元する。補正量は選択assessmentの代表値、未選択時は校正全体の中央値。全体のstatusや`can_reference`を改変せず、この明示参照と適合性検査で両経路を区別する。詳細なフィールド対応は[対応表§7–8](storage-field-map.md)を参照する。

## 6. 読込時の検査とオブジェクト再構成

1. manifestのbyte上限・JSON構造／深さ／項目数、版、必須キー、型、有限性、IDを確認する。未対応版ならデータを変換せず、保存版と対応版を含むエラーにする。
2. 全参照の存在・kind、親子関係、循環の不存在、rootsの親閉包、未参照record/arrayの不存在を確認する。全校正試行は親関係の一部。列のshape/byte数を安全な整数演算で合計し、読込予算内か確認する。
3. 固定相対パス以外、symlinkやWindowsのjunction/reparse point、正本の通常ファイル以外を拒否する。ファイル境界の外へ読みに行かない。移動可能なフォルダ内のファイルだけを開き、同時変更を検出したら停止する。
4. NPYヘッダーと実ファイル長／descriptorを照合し、hashをストリーミングで確認する。`allow_pickle=False`だけを検査全体の代用にせず、ヘッダー長・dtype・shape・総量を確保前に検査する。
5. 読み込んだ値の分野条件（設定、有限性、長さ、D、ラグ、mask、統計・statusの整合等）を検査する。例: `len(z)=len(y)+len(q)−1`、`D=M/2`、viewの原添字との対応、周波数列長`P//2+1`、校正の採用ID／除外IDと全試行の対応。未知の取得状態を成功へ変更しない。
6. IDごとに一度だけ親から再構成する。`view.source is estimate.source`、`response.view is correction.view`の共有同一性を保持する。配列を持つdataclassの`==`で同一性を判定しない。配列は所有した読取専用列にする。

設定・shape・時刻／maskの整合検査は必要だが、読込だけで逆設計やFFT・遅延推定を再実行しない。保存値を再計算値へ置き換えない。
hashはファイル破損の検出であり、manifestごと改変した第三者の真正性・物理精度・理論的合格を証明する署名ではない。
保存した評価値を当時の固定基準へ照合した結果／保存された暫定状態と、今回のファイル完全性検査結果を分けて返す。正本の不適合なら成功した結果オブジェクトを部分的に返さず、該当ID／ファイル／期待値と実値を知らせる。
artifactは§8の状態に従って別に検査する。`failed`/`skipped`にはファイル参照がないので欠落ファイルを要求しない。`written`なのにファイルがない・長さやhashが違う場合は、交換用の欠落／破損を明示し、そのWAVを正常な出力として返さない。正本の構造・参照・NPYが正常なら、正本オブジェクトは交換用の異常を伴う読込結果として返せる。保存時のartifact状態を読込時の検査結果で書き換えない。不正なパス・型・参照等のmanifest構造違反は、artifact内でも正本の検証失敗とする。
検査で再評価する軽量な時刻式・周波数軸・窓・統計の演算値は、原配列を置換せず別の検査値として扱う。[分野検査の実装](../src/pyrir/_storage_validation.py)では、試験に先立って次の丸め許容値を固定した。`ε=np.finfo(float64).eps`、`η`はfloat64の最小正subnormal、`s`は保存値・検査値の絶対値と式に明示した演算前尺度の最大値、`N`は和・ノルム等の項数とする。

| 検査する軽量な関係 | 丸め許容値 |
| --- | --- |
| 点ごとの時刻・座標・乗算等 | 絶対差 `≤64εs+8η`。桁落ちを絶対尺度1へ置き換えて隠さない |
| 和・ノルム・集計 | 絶対差 `≤256ε(1+ceil(log2(max(1,N))))s+8η` |
| wrapped位相 | 円周上の角度差 `≤64επ` rad |
| dBと保存複素値の絶対値の関係 | 絶対差 `≤128ε max(1,abs(保存dB),abs(検査dB))+8η` |

dtype・shape・添字・参照・状態・非有限の分類は厳密に確認する。実励振とそのfloat64参照、取得列から解析列への正確な昇格は符号付き零を含むビットで照合する。位相定義の閾値付近に限り、保存maskと`abs(H)>threshold`の差が上の点ごとの丸め幅内なら保存maskを維持する。ただし厳密な零振幅の位相は閾値0でも未定義とする。そのmaskとNaN分類、平坦帯域maskと保存周波数の対応は厳密に検査する。保存値は一切置換せず、逆設計・FFT・主ピーク探索を再実行しない。物理遅延精度や逆設計の1e−4を読込整合性へ流用しない。
不完全フォルダからの救出ツール、任意旧版の自動migration、遅延ロード／memmapは初期対象外。救出不能でも元のファイルを消さない。

読込の資源予算は解析のP16と独立した明示引数とする。正整数byteで指定し、bool／floatは拒否する。既定4 GiB、主要配列の確保見積もりは`2*Σ(unique array nbytes)`（読み込みと所有コピー）。実RSSの上限保証ではない。
manifestの上限は16 MiB、深さ32、record/array/artifact合計10万件、NPYヘッダー上限4096 byte、保存時の親参照深さ128をv1の実装防御値とする。byte予算内でも構造上限を超えたら明示エラー。実データに必要となれば版・理由・検証を伴って変更する。

## 7. 書込み・上書き・版の更新

- 保存先は利用者が指定する**存在しないフォルダ**。既存ファイル／空フォルダも上書きしない。追記・in-place編集・`overwrite=True`はv1に設けない。注記や派生結果の追加も新しいbundle ID／保存先を作り、元IDをprovenanceに記録する。
- 全参照を列挙・検査し、正本と交換用それぞれのpayload量・一時領域を見積もってから書き始める。空き容量の事前検査だけで成功を保証せず、途中のdisk full／権限エラーも扱う。
- 同じ親ディレクトリ内の一時フォルダへ正本NPYを先に書き、長さ・hashを確認する。その後、要求されたexportsを個別に作成・検査する。成功・失敗・未実施を反映したmanifestを最後に書き、正本が正常に完結した場合だけ完成フォルダとして公開する。完了公開まで通常のload対象にしない。
- WAV単独の失敗では正本NPYを破棄しない。自分が作った当該artifactの部分ファイルを安全に除去し、その失敗をmanifestへ記録する。以後の要求を実施できない場合も`skipped`と理由を残す。正本の検査・manifestの保存・最終公開まで成立すれば「正本保存済み／WAVの一部または全部が未作成」として返す。利用者にWAVをoffにした正本の再保存を必須にしない。
- 最終公開は**宛先が存在しない場合だけ**成功させる。同時に同名保存を開始した場合も一方だけ成功し、既存データを変更しない。事前の`exists()`と無条件`os.replace()`だけでは満たさない。P3.2ではLinuxの`renameat2(RENAME_NOREPLACE)`とWindowsの`os.rename`を使い、未対応のOS・filesystemでは置換へfallbackせず失敗する。試験範囲は現在地を参照する。
- 正本自体の失敗は一時フォルダの所在と理由を返し、完成品の名を付けない。ディスク故障・容量枯渇等でmanifestを書けない場合や、部分artifactを安全に片付けられず完成条件を満たせない場合も、正本保存成功を保証しない。自身が作った一時物だけを後始末し、利用者の既存宛先を削除しない。renameの可視性と、電源断時の耐久性・ネットワーク共有／同期ソフトの動作保証を混同しない。初期検証はローカルfilesystemを対象とする。

## 8. 既定onのfloat32 WAVと任意の図

WAVは**既定on、IEEE 754 float32**とし、P30でoffにできる。bundleに含む実励振・生録音・IRを対象とし、校正の各試行も含める。各IRのWAVはP33で選んだ保存形式の1種類だけを要求し、全長と処理後を自動併存させない。全長NPY正本はどの保存形式でも保持する。「1種類」はIRごとの規約で、励振・録音・他のIR・校正試行等の別recordのWAVまでbundle内で1ファイルに制限する意味ではない。同じrecordの同じ波形を重複して書き出さず、q・κ・時間軸等は自動対象にしない。窓後／補正後等の派生IRを個別の結果として明示選択する場合も、その出自を記録する。
配列が未取得のrecordから架空のWAVを生成せず、未取得の理由を正本へ保持する。
非整数fs・非有限の取得証拠・変換overflow等でWAVが作れない場合は、正本保存と別の出力失敗として理由を知らせる。要求されたWAVを黙って省略せず、失敗を成功artifactとして登録しない。後から再書出す場合も既存bundleを変更せず、別の保存先へ出し、元bundle・record・配列を特定できる出力記録を伴わせる。

### 8.1 artifactの成否とファイル参照

`artifacts`の各要素は`id`, `status`, `path`, `media_type`, `source_id`, `quantity`, `encoding`, `file_size`, `sha256`, `parameters`, `diagnostic`を全て持つ。`source_id`は対象の正本record。PNG/SVGの描画設定（dB下限等）もparametersに記録する。図から解析値を逆算しない。

P3.2で書出し・読込みを実装するartifactはWAVのみで、`media_type="audio/wav"`、`encoding="ieee_float32"`を固定する。PNG/SVGの保存APIは後続の対象で、現readerへ未知のquantityやencodingを渡して無視させない。writerは`e_<quantity>_<6桁連番>`のIDと`exports/<id>.wav`を生成する。同じsource recordのWAVを複数登録せず、同じ値でも別recordの出力は統合しない。

| `quantity` | `source_id`のkindと出力 |
| --- | --- |
| `excitation` | `excitation.output_array_id`の全列 |
| `recording` | `recording.samples_array_id`の全列。nullなら要求を作らない。`acquired_samples_array_id`から同じrecordの2本目を自動出力しない |
| `full_ir` | `impulse_response.samples_array_id`の全列 |
| `ir_from_lag_zero` | 同じ全長IRの`[D,len(z))` |
| `ir_view` | rootsへ明示選択した`ir_view.samples_array_id`の全列 |
| `coordinate_corrected_ir` | rootsへ明示選択した`delay_correction`のview列。波形は動かさず補正座標だけを記録 |
| `ir_from_loopback_zero` | APIから未実装の`loopback_corrected`が要求されたことを残す失敗専用のquantity。writtenは不可。②の波形方式・成功出力schemaを定義したものではない |

| status | ファイル情報 | 診断・意味 |
| --- | --- | --- |
| `written` | `path`は`exports/<id>.wav`等の固定相対名、`file_size`・`sha256`は実ファイルと一致 | `diagnostic=null`。ファイルの作成・検査が完了した出力。数値変換の警告はparametersの診断値から別途示す |
| `failed` | `path`, `file_size`, `sha256`は全てnull。部分ファイルは完成bundleに残さない | 実施した要求が不成立。`diagnostic`に理由を記録し、存在しないファイルを参照しない |
| `skipped` | 上の3項目は全てnull | 先行I/Oエラーにより未実施等。要求されたのに実施しなかった理由を記録し、成功扱いしない |

`diagnostic`は必要な場合`{code, message, error_type}`のobject。code/messageは非空文字列、error_typeは例外型名または事前の条件不成立などで例外がなければnull。例外そのものや実行可能な表現は保存しない。
failed/skippedにも要求したmedia_type・quantity・encodingと、判明しているparametersを残す。未計算の変換診断値はnullとし、0誤差を捏造しない。WAVをoffにして要求自体を作らない場合は空のartifactsを許し、意図したoffを失敗・警告として扱わない。P33で選ばなかった保存形式は要求されていないためartifactを作らない。①や②を選んだ場合の未作成の全長WAVをfailed/skippedとせず、同じIRについては選択した1種類だけの出力要求・成否を記録する。
返す保存結果は正本の成否とartifactごとの状態を区別する。正本保存が完了していてもfailed/skippedがあれば未作成の対象・理由・再書出し方法を示し、「すべて成功」とは表示しない。

### 8.2 WAVの数値規約と失敗例

- WAV対象は1chの実数・有限列で、fsが正の整数かつWAVヘッダーのsample/byte rateへ表現可能な場合だけ。非整数fsは丸めず書出しを拒否し、NPY正本は保存可能とする。複素値・mask・非有限表示列はWAVへ書かない。
- float32入力はそのまま、float64入力は最近接・偶数丸めでfloat32へ変換する。正本NPYのdtype・値は変えず、WAVとfloat64正本のビット一致は要求しない。初期の交換用WAVにfloat64の選択、整数PCM量子化、dither、ピーク正規化は設けない。
- 有限入力からの変換結果がInf/NaNになればWAV出力を拒否する。±1を超える有限値もfloat32へ表現できればその尺度を保ち、クリップしない。subnormalへの丸めと非零から零への丸めは許すが、件数を記録し警告する。値を増幅・打切り・正規化して回避しない。
- float32の正規化数の有効桁は24 bit（十進約7桁）。最大／最小正規化数の振幅比は約1529 dBだが、相対精度や測定SNRとは別である。正規化範囲の最近接丸めでは相対誤差の上界が`2**-24`であり、零付近のsubnormalやunderflowへその相対上界を流用しない。WAVの用途を波形交換とし、厳密な値や再解析の正本はNPYに保持する。
- P33で全長を選んだIR WAVはzの順序で、先頭が時刻0ではなく`−D/fs`である。①なら先頭は未補正ラグ0、②なら校正後0秒となり、どの時間基準かを記録する。窓後IRは`a/fs`から始まる。P22の座標補正だけなら同じ波形と補正座標のmetadataを対にし、P33の②を自動適用しない。②の波形出力は§8.4の別の派生処理とする。WAV単独はこの時間原点・校正版・品質を表さない。
- P3.2は既存SciPyのWAV I/Oを採用する。4 GiB級のRIFF境界を超える書出しは拒否し、NPY正本は維持する。RF64・別ライブラリが必要になれば別途選定する。

通常の48 kHz・有限な音声レベルの短い測定で、float32という理由だけで失敗することを想定しているわけではない。主な失敗例は次の通り。

| 例 | 扱い |
| --- | --- |
| WAV追加分の空き容量不足、OSが書込みを拒否、保存先装置の切断、ファイルの作成／close／検査失敗 | artifactの失敗を記録する。正本・manifest・最終公開も成立するか別途確認し、同じ障害でそれも不能なら正本保存は失敗 |
| 非整数fs（合成例の48000.5 Hz等） | NPYでは保持可能でもWAVの整数レートへ丸めず、WAVをfailedとする。通常の機器の48 kHz等とは別の境界条件 |
| 有限float64をfloat32へ変換するとInfになる、または失敗した取得のNaN/Infを保存している | 正本の記録を保持し、当該WAVはfailed。通常の±1や少しの範囲超過を意味せず、±1超でも有限float32ならそのまま書ける |
| 初期版が対象とする通常RIFFのサイズ境界を超える | WAVをfailedとする。WAV系形式全体が大容量を扱えないという意味ではなく、RF64は初期対象外 |

普通のfloat64→float32丸め、非零から零への丸め、subnormal出力は、それだけで保存失敗にはしない。後二者は既定の変換診断・警告へ記録する。整数PCM用のクリッピングを追加しない。

WAV artifactの`parameters`は次の固定キーを全て持ち、未知のキーも拒否する。変換元のfile hashは`source_array_id`から参照する。

| キー | 値・意味 |
| --- | --- |
| `source_array_id`, `source_dtype` | 正本descriptorのIDと正準dtype。励振・録音・IRのroleも参照先と照合 |
| `target_dtype`, `rounding`, `normalization` | 順に`"<f4"`, `"nearest_ties_to_even"`, `"none"` |
| `sample_rate_hz` | 元recordまたはdesignの公称fs。非整数fsの失敗時も丸めず保持 |
| `source_start_index`, `source_stop_index` | 参照した配列内の半開区間。全列なら`[0,N)`、①なら全長zの`[D,N)`。派生viewではview配列自身の`[0,N)` |
| `first_lag_samples`, `time_origin_s` | 先頭の未補正整数ラグと出力に対応する秒座標。通常は`first_lag_samples/fs`。座標補正済みなら後者だけから`correction.correction_seconds`を引く（候補選択時は代表値、従来は校正全体中央値） |
| `delay_correction_applied`, `coordinate_correction_applied` | P3.2では両方とも、`coordinate_corrected_ir`だけtrue。それ以外はfalse |
| `waveform_delay_correction_applied` | P3.2では常にfalse。座標補正を②の波形移動として表示しない |
| `calibration_record_id` | 座標補正済み出力が参照した校正record ID。それ以外はnull |
| `requested_ir_wav_format` | 全長IRを対象とする要求では`full` / `lag_zero` / `loopback_corrected`、他のquantityはnull |
| `changed_sample_count`, `max_abs_error`, `underflow_to_zero_count`, `subnormal_count` | 下記の変換診断。未計算時は4項目ともnull |

未実装②の失敗では元の全長IR／配列とstopを残し、未設計の範囲・原点を捏造しないためstart・first_lag・time_originはnull、校正IDもnullとする。変換診断は未計算のまま。座標補正済み出力の`first_lag_samples`は補正前の整数ラグであり、分数の補正座標は`time_origin_s`と校正参照で区別する。WAV単独の再生アプリがこのmetadataを解釈する保証はない。D044-2で候補を用いた座標補正の場合もartifactの既存キーは維持し、`source_id`が指す補正recordの`assessment_id`から選択候補を追跡する。`calibration_record_id`は親の厳格校正を指し、時間原点に引く値は代表値である。
診断は変換後列をfloat64へ正確に昇格して元列と比較する。`changed_sample_count`は数値が異なる標本数、`max_abs_error`は同じ尺度での最大絶対差（空列は0）、`underflow_to_zero_count`は非零から零になった数、`subnormal_count`は非零のfloat32 subnormal出力数。符号付き零は別途保持を確認する。変換不能なら診断値を偽造して完成artifactを作らない。
WAVの再読込列は**変換後のfloat32列とビット一致**を要求する。元float64正本との丸め差は破損ではなく、定義した変換の結果として記録する。通常の微小な丸めだけで警告を乱発せず、表現限界の通知と区別する。

実装はSciPyのmono IEEE float32を使用し、ヘッダー58 byteを含む`file_size=58+4N`を検査する。RIFFの長さ欄には先頭8 byteを含めず、`58+4N−8≤2**32−1`、byte rateには`4fs≤2**32−1`を要求する。全長float32変換を確保する前に形式上限を確認し、有限性・丸め診断と書込み後のbit照合は最大256 Ki標本の区間で走査する。出力を再読込みして型・fs・長さ・ビットを照合し、SHA-256を付けて初めてwrittenとする。失敗した自分の部分ファイルを除去できなければ、任意WAVの警告だけで完成扱いにせず正本の最終公開も停止する。

### 8.3 IRのWAV保存形式（P33）

**全長のfloat64 NPYは常に保持し、IRのWAVは選択した1種類だけを保存する。** 全長WAVは既定の選択肢であり、①や②を選んだときに全長WAVを別ファイルとして自動追加しない。これは新しい保存要求の内容を選ぶ規約で、保存済みファイルの上書き許可ではない。形式変更後の保存も§7の新しい保存先を使う。

| P33の保存形式 | 保存するIR WAV | 先頭の時間基準 |
| --- | --- | --- |
| 全長（既定） | 全長zをfloat32へ変換した1ファイル | 未補正IRの`−D/fs` |
| ① インパルス応答の計算で発生する遅延を除去 | 元の全長zから`z[D:]`をfloat32へ変換した1ファイル | 未補正IRのラグ0 |
| ② 計算遅延と事前計測したループバック遅延を除去 | 元の全長zへDと明示選択した事前校正を反映する1ファイル | 校正後0秒。数値方式は§8.4の別小工程 |

この「形式」はIRの時間基準と処理内容を選ぶ意味であり、いずれもWAVのencodingはfloat32のまま。P30 offではWAVを要求しない。旧P33/P34の二つのon/offはこの3択へ統合し、旧P34を独立した操作として案内しない。

①では既知整数D=M/2だけを除き、`w[n]=z[D+n]`として元の末尾まで保存する。整数切出しだけを行い、循環移動・零詰め・フェード・主ピークへの整列・分数再標本化は行わない。全長と①のartifactは、実際に選択した側だけを次の規約で記録する。

| quantity | sourceと範囲 | 先頭の未補正IR時刻 |
| --- | --- | --- |
| `full_ir` | `source_id`は全長IR、`source_array_id`は全長z。元添字`[0, len(z))` | `−D/fs` |
| `ir_from_lag_zero` | 同じ全長IRとzを参照。元添字`[D, len(z))` | `0` |

選択したartifactのparametersへ`source_start_index`, `source_stop_index`, `first_lag_samples`, `time_origin_s`, `delay_correction_applied`を保存する。full_irは`0, len(z), −D, −D/fs, false`、ir_from_lag_zeroは`D, len(z), 0, 0, false`。ファイル名にも保存形式を示し、固定path規則とartifact IDの一意性を守る。
①のためだけに正本のコピーや架空のIRViewを作らず、元配列IDと半開区間で出自を表す。変換診断は実際に書き出す区間のfloat64値に対して計算する。
①は**ループバック校正値を引く操作ではない**。入出力の開始対応・システム遅延、音響伝搬やスピーカー／マイク／DSP等の応答は残る。主ピーク時刻を純粋な距離／音速だけの値とはしない。
①ではラグ0より前の成分がWAVから失われるため、非線形応答等の確認には全長NPY正本を使う。必要なら全長形式を別の保存要求で選べるが、①の保存時に全長WAVも自動生成する要件にはしない。主ピーク前の成分が全て非線形歪みとは限らず、有限帯域核の裾・リンギング・雑音等も含み得る。初期の通常ESS＋正則化有限逆FIRから、高調波応答の定量的な分離が保証されたとは扱わない。
選択した窓後・校正後のIRView等を個別に書き出す場合は、その派生処理を記録し、この未補正ラグ0の形式と混ぜない。全長IRのNPY保存値・校正オブジェクト・解析結果は不変。
座標補正済みの結果を書き出しても、その座標を通常のWAVアプリが解釈する保証はなく、現APIは波形を移動していない。I/O校正遅延を標本列へ反映する②は次項の採用済み機能で、数値仕様は未設計。既存の派生出力で実現済みとは扱わない。

### 8.4 ②の事前計測条件・ヘルプと未実装範囲

[D030/D031](decisions.md)と[P33のヘルプ](parameter-guide.md)を共通の意味に保つ。②は事前のループバック遅延が計測済みで、その適合する校正を明示選択した場合だけ選べる。未計測・未選択・不適合・数値方式未実装なら選択不可にする。選択肢の意味と利用できない理由を見える形で示し、未計測の場合は次を表示する。

> このオプション選択はI/O遅延の事前測定が必要です

機器・経路・fs・バッファ・開始手順等の適合性を照合し、校正ID・補正量（ms／標本）・反復ばらつき・事前5回の暫定状態を表示する。APIからの要求でも同じ条件を検証し、不成立の②を0遅延・補正成功にしたり、全長や①へ黙って代替したりしない。選択後に校正条件が変わって不成立となった場合も、そのWAVの未作成理由を通知する。正本が正常に完成可能ならD029に従って正本保存とWAV要求の成否を分ける。P30 offではWAVを要求せず、②を適用済みとは表示しない。

元の全長IRから校正後の0秒に対応する標本列を生成し、音響伝搬・スピーカー／マイク等の遅延を残す。①で一度切り詰めた列を入力にする前提を置かず、先に必要な係数を失わない。主ピーク整列、API報告遅延や前無音の二重控除、機器の振幅・位相特性全体の補償は行わない。分数標本の移動・有限区間・負時刻・出力長・誤差基準は、実装前の別小工程で定義する。校正のばらつきと数値補間誤差を混同しない。

後続の保存契約には、元の全長IR／配列、D、校正ID／版・値・条件・暫定状態、出力の時間基準、波形処理法／版・範囲・端点処理を含める。全長／①／②のどれを選んだかをファイル名と記録で識別する。分数時刻の移動を§8.3の整数添字だけで表したり、float32丸め誤差へ混ぜたりしない。②のquantity・schema拡張は数値方式と併せて定義し、現在の§8.3の契約を未設計の波形出力へ流用しない。

短いヘルプはユーザー指定の文面を採用する。②の原文中の「遅延遅延」は重複として「遅延」に整え、原文は要求履歴に保持する。

- ①: 「インパルス応答の計算で発生する遅延を除去してwavファイルを保存します。このオプションを選択しても、入出力システムのループバック遅延は残ります。」
- ②: 「インパルス応答の計算で発生する遅延と事前計測した入出力システムのループバック遅延の両方を除去してwavファイルを保存します。このオプションの選択にはループバック遅延の事前計測が必要です。」

詳細ヘルプでは目的・除く量／残す量・必要な校正・全長NPYの保持・先行成分が処理後WAVから失われる可能性を説明する。全長IRの歪み確認と再解析にはNPY正本を使える。UIの具体配置はP7で定める。P3.2は全長と①を対象とし、②は採用済み機能として別小工程で数値方式・保存契約・独立試験を定義して実装する。未実装の間は利用可能な操作として案内しない。

変更履歴: 2026-11-10の「既定off・元dtypeのfloat32/64を維持」を、2026-11-11のユーザー提案により変更した。同日のD029承認で正本と交換用の成否を分けた。当初の全長WAVと処理後WAVを併存する整理を、ユーザーの訂正によりIRごとに選んだ1種類のWAVだけを保存する方針へ変更した。旧P34はP33の②へ統合し、未計測時の選択不可と理由表示、指定ヘルプ文面を反映した。製品未実装のv1仕様と後続機能要件の整理で、既存NPY正本・原配列の形式は変更していない。過去に行ったfloat64 WAVのライブラリ確認は、採用形式の指定とは区別して保持する。

## 9. 保存往復と再解析の一致条件

| 比較 | 必要な一致・扱い |
| --- | --- |
| 正本の保存→読込 | 配列のdtype/shape/正準payload byteが完全一致。±0、NaN payloadを含む。有限JSON scalarはbinary64値と零の符号、整数・文字列・null・列順・参照を保持。非有限診断scalarは分類を保持。読込で算法は再実行しない |
| WAV書出し→読込 | 元列を規定通りfloat32へ丸めた後の値・型・符号付き零とビット一致。元float64列との丸め差は変換診断へ保存し、正本の完全一致と分ける |
| 再保存 | 新しいbundle ID／保存日時は変わる。原配列payloadは不変。NPYヘッダーの空白等によりファイルhashが変わってもpayloadを別途照合する。旧bundleは変更しない |
| 既存qで再解析 | 同じ保存x/y/q、設定、原点、処理順、算法版を使い、まず入力payloadの一致を確認する。結果の比較と誤差は新しい結果として残す |
| 逆設計からやり直す | 別の明示操作。αだけでなく実x、評価規則、M/2M候補、FFT長、版・予算・予定Nyを記録。新版の結果で保存済みq・合格履歴を置換しない |
| 条件／窓／校正版を変える | 新しい派生解析。元結果との完全一致を求めず、何を変えたか・適用条件・新しい結果IDを保持 |

再解析はOS・依存・FFTの違いを含むため、一般のbitwise再現は約束しない。P3.3の受入れでは既存の[数値基準](numerical-acceptance.md)を維持する。
具体的な回帰fixtureを結果を見る前に固定し、入力・共有参照・状態・maskは厳密、浮動小数点の演算値は項目別の事前基準で照合する。保存誤差へ逆設計の1e−4を流用して精度を落とさない。
初期fixtureの比較方針は、既知タップのz／有限和スペクトルを既存P2の基準へ、有限sinc遅延を無雑音≤1e−3標本・並進／倍率≤1e−8標本へ対応させる。wrapped位相は複素位相で比較、零／未定義の分類は厳密。任意データ向けの万能な再計算許容差は定義しない。

### 9.1 P3.3の派生保存と来歴

`save_derived_bundle(destination, source, roots, ...)`は読込済み`LoadedBundle`を元に、新しい保存先だけへ書き出す。選択した結果の親に限らず、**元bundleの全record・全正本配列・取得情報・不明値を保持**し、新しい結果の閉包を追記する。元record/arrayのIDを維持し、新しいIDは既存IDと衝突させない。同じ元オブジェクトを親に持つ結果は同じrecordを参照する。値が一致する別の録音を統合しない。

新bundleのrootsは元のrootsと今回渡したrootsの順にまとめ、同じオブジェクトの重複を除く。元IRとRecordingの関係は保存済みの参照を保持し、新IRの取得情報は`recording_sources`で対応を明示する。`acquired_samples`、取得構成、qualityを元IRから再推測しない。元のnotesは上書き指定がなければ保持し、extensionsも保持する。

元recordの`origin`・`processed_at`・`software`はそのままにし、`source_bundle_id`/`source_record_id`を**直前の元bundle／同じrecord ID**にする。さらに前の出自はその元bundleからたどる来歴であり、過去の処理日時やunknownを今回のcomputedへ書き換えない。今回の結果のprovenanceは`RecordMetadata`で付け、派生保存のmetadataで元recordのprovenanceを上書きする指定は拒否する。数値・親参照の復元は新bundle内で完結するため、来歴の参照先が手元になくても新bundleの読込みに支障はない。

元のフォルダ・読込済みmanifest・配列は変更しない。再解析を重ねたbundleや、その`LoadedBundle`の通常再保存でも履歴を維持する。WAVは元artifactを無検査でコピーせず、今回の選択から出力状態・診断を新しく作る。正本の検査・一時フォルダ・同名競合拒否・WAV失敗分離は通常保存と共通の処理を使う。

## 10. P3.2・P3.3へ渡す受入れ条件

P3.1で形式・全現行項目・検査規約・未実装境界を定義し、製品試験に先立って以下の受入れ条件を固定した。

| ID | 製品試験の受入れ要件 |
| --- | --- |
| S01 | 正負零・極小値・float32/64・complex128・bool・NaN/−infの許容箇所のbitwise往復。禁止箇所の非有限は拒否 |
| S02 | 実励振→IR→窓→応答→遅延→全校正試行→補正までの全項目／共有identity往復。暫定状態、負残差、取得unknownを維持 |
| S03 | 零・同率・境界の未確定、回数不足／不適合校正、資源不足の全attempts・除外理由、raw-only／未取得／部分取得の保存 |
| S04 | JSON重複キー、未知版／kind、不正型・bool整数、参照欠損／循環、長さ・尺度・mask不整合、欠落ファイル・改変hash・末尾余剰の拒否 |
| S05 | パス逸脱・symlink/reparse・object dtype・過大ヘッダー／shape／総量を大量確保前に拒否。readonlyと元データ不変を確認 |
| S06 | 既存宛先・同名競合、途中停止・容量不足・権限エラーで原保存物が不変。WAV単独失敗・一部成功・残り未実施を正本失敗と区別し、部分artifactを除いて正確な診断を伴う正本を公開できることを確認。正本／manifest／公開自体の失敗は成功扱いせず、未完成フォルダを成功loadしない。Linux/Windows両方 |
| S07 | WAV既定on/off・P33の全長既定と①の選択、各IRに選んだ1種類だけを書き出し未選択形式のartifactは作らないこと、float32直接往復とfloat64→float32の偶数丸め、変換後のbitwise往復、符号付き零・±1超の尺度、subnormal／零丸めの診断、overflow／非整数fs／非有限／複素／容量境界の明示失敗。①は厳密にz[D:]で、負ラグを全長NPY正本に保持し、既知Dだけを除き実遅延・校正値を除かない。範囲・時間原点・artifact状態と変換診断を検査。正本は不変 |
| S08 | フォルダ全体の移動、校正元フォルダなしでも閉包完結。正本欠損は失敗、failed/skipped artifactの未作成は記録通りとして扱う。written artifactだけの欠落／破損は出力異常を明示し、正常な正本は復元可能とする。必要ファイル・IDを説明し元を変更しない |
| S09 | P3.3で保存入力・当時の設定からオフライン再解析。既存qの適用と逆設計やり直しを区別し、事前fixtureと項目別基準・版差を記録 |

S07のP33は全長と①の範囲。採用済みの②は別小工程で数値仕様と受入値を定義し、未計測／未選択／不適合／未実装時の選択不可と理由表示、API側の条件検証と無断代替禁止、補正の符号・整数／分数遅延・端点／負時刻・伝搬遅延の保持・全長NPY不変・選択した1種類だけの出力／保存履歴・指定ヘルプと実動作の一致を検証する。
S01–S08はP3.2、S09はP3.3の受入れ要件であり、この表は試験結果の一覧ではない。実行した製品試験・OSと未確認の範囲は[現在地](status.md)に記録する。標準形式の限定確認を製品試験の代わりにせず、Windows ServerのソフトウェアCIとWindows 11実機の音声取得・物理精度も区別する。

小さい[raw-only保存例](examples/storage-v1/README.md)には、実際に読めるJSONとNPYを添付する。形式をレビューするための合成8標本であり、測定結果・逆設計の合格例ではない。

## 11. P3.2／P3.3の実装との対応

公開境界は[pyrir.storage](../src/pyrir/storage.py)の`save_bundle`、`save_derived_bundle`、`load_bundle`、`ir_wav_formats`。保存は`SaveResult`の正本パスとartifact／warningsを返し、読込は`LoadedBundle`のroots・共有record・配列・元manifest・warningsを返す。WAVの後日の欠落や破損はwarningsへ追加し、保存時のartifact状態を上書きしない。`ir_wav_formats`は指定ヘルプと利用可否の理由を返す共通データであり、GUI画面自体ではない。

| 内部実装 | 本書との対応 |
| --- | --- |
| [_storage_models.py](../src/pyrir/_storage_models.py) | 取得境界・失敗・再解析履歴・保存結果・警告を運ぶ型 |
| [_storage_codec.py](../src/pyrir/_storage_codec.py) | 全フィールドの符号化、参照閉包、明示した録音対応、共有identityの復元、派生保存の元ID保持 |
| [_storage_io.py](../src/pyrir/_storage_io.py) | JSON／NPYの制限・固定パス・hash・読込予算・既存宛先を置換しない公開 |
| [_storage_validation.py](../src/pyrir/_storage_validation.py) | §6の分野条件と軽量な数式の丸め幅。数値解析の再実行はしない |
| [_storage_wav.py](../src/pyrir/_storage_wav.py) | §8の選択した1種類のWAVと成否記録、artifact構造・参照・原点の検査 |

保存物からの新しいIR／周波数応答／遅延解析はP3.3の[pyrir.reanalysis](../src/pyrir/reanalysis.py)が明示的に行い、この保存境界へ結果と履歴を渡す。`load_bundle`自体では再解析しない。利用方法は[再解析API／CLI](reanalysis.md)を参照する。GUIと音声機器の録再は後続工程で扱う。


## 音響測定sessionからの参照（P5.3）

P5.3のmeasurement session 1.2.0は、既存の数値bundleを`raw`・`result`・選択時の`delay-analysis`として参照する。これは上記`pyrir-bundle`のschemaとは別の索引形式であり、数値bundleの対応版を増やした意味ではない。新規のmeasurement sessionはP7.1aで1.4.0に更新した。旧1.0.0〜1.3.0も専用readerで読む。

派生遅延bundleは選択した校正の元graph・取得来歴を保持し、現在の原録音と未補正IRへの関係を検査する。元フォルダへの外部参照だけに頼らず数値正本を保存し、WAVは追加生成しない。通常result保存後の適合・推定・派生保存失敗でもraw/resultを保持する。詳細な選択・版・失敗状態は[校正適用ガイド](calibration-application.md)を参照する。session rootは通常の`load_bundle`ではなく`load_measurement_session`／`audio measurement-info`で検査する。

### P7.3　スイープを連続再生したときの測定と平均波形

[D072](decisions.md#d072)の対象は測定セッションと取得診断。数値bundle自体の版は変更しない。1回なら従来の測定セッション1.4.0、2回以上なら1.5.0を使用し、セッション直下の `repetitions` に正整数の回数を記録する。単発レベル確認と電気ループバックの試行には適用しない。

- `raw` に全回の連続録音と1回分の実励振を保持する。取得診断1.1.0は回数、1回の標本数、各コールバックの共通の列名と各行の値を保持する。中断や欠損も全録音の状態として残す。
- `result` では全録音と、全回がそろったときの平均波形から推定したIRを区別する。IRの親は1回分のfloat64平均波形。平均波形には元の録音の識別情報、回数、周期長と演算方法を記録する。読み戻しでは全回の録音と取得診断を検査し、再計算した平均と一致することを確認する。校正を使ったときは派生したIRの親にも同じ関係を要求する。
- 測定内の全録音の長さ、平均波形の長さ、IRのラグ原点を区別する。交換用WAVがある場合も、数値の照合にはNPYを使う。[測定セッションの読込](acoustic-measurement.md#repetitions)／[照合試験](../tests/test_measurement_repetitions.py)
