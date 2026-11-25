# P3.1–P3.3 — 数値API・保存境界と保存項目の対応

更新: 2026-11-11。P2.5の数値コンテナの棚卸しに、P3.2の保存境界・codec・WAV出力と、P3.3の再解析履歴・派生保存の対応を追記した。公開APIは[pyrir.storage](../src/pyrir/storage.py)、符号化／共有参照の復元は[_storage_codec.py](../src/pyrir/_storage_codec.py)を参照する。実行済み試験の範囲・OSは[現在地](status.md)へ記録し、本対応表から統合試験やCIの完了を推定しない。
形式・版・単位・検証・失敗時の扱いは[保存仕様](storage-spec.md)を正本とする。
ここでは現在のオブジェクトが持つ情報を落とさず、何を参照し、何を再導出できるかを示す。

D044-2追加（2026-11-19）: `BoundedCalibrationAssessment`のschema 1.2.0対応と、`DelayCorrection.assessment`の任意参照を追加した。P3.1時点の棚卸し件数は過去の母数として維持する。

## 1. 対応表の読み方

`records` は `id` と `kind` を持つレコードの配列、`arrays` は NPY ファイルの記述子の配列とする。
オブジェクト参照を `*_id`、数値配列の参照を `*_array_id` として保存する。
設定・試行評価・取得条件・適合性は JSON の入れ子スナップショットであり、それぞれ独立したレコード ID を要求しない。
下表で「同名」とした項目は、対応するレコードまたは入れ子内に Python のフィールド名を維持する。
すべての kind に共通の `provenance` を付ける。`origin`, `processed_at`, `software`, `source_bundle_id`, `source_record_id` の意味・nullable 条件は[保存仕様 §3](storage-spec.md#3-manifestの共通契約)に従う。

P3.1で行ったP2.5数値コアの棚卸しの母数は **28 dataclass・173 constructor フィールド出現数**。P3.2で追加した保存境界型とP3.3の再解析履歴型は次項で別に対応付け、この過去の母数へ混ぜない。
これには内部 `Candidate` と共通演算の `ConvolutionResult` も含む。すべてを独立した保存レコードにするという意味ではなく、直接保存しない項目の取込み先・限界も以下に記載する。

| 保存するもの | 扱い |
| --- | --- |
| constructor のスカラー・文字列・真偽値・タプル | 全項目を保存する。タプルは順序付き JSON 配列、`None` は明示的な `null` とする |
| constructor の NumPy 配列 | 全配列を NPY として保存する。派生座標・マスクも省略して読込み時に再計算する方式にはしない |
| 他の結果オブジェクト | ID で参照し、同じ ID のオブジェクトは一度だけ復元する |
| `@property` 等の導出値 | 以下に示す元項目から導出する。別の正本値として重複保存しない |
| 出力に残らない一時配列・作業キャッシュ | 保存対象にしない。残らなかった情報を保存済みとは扱わない |

NPY は v1.0、1 次元 C order、little endian の `<f4` / `<f8` / `<c16` と `|b1` を使用する。
各配列の `dtype`・`shape`・`role`・`path`・`nbytes`・`file_size`・`sha256` は記述子で検査する。
本書の「原データ」は配列値を保持する意味であり、数値コアが取得していない機器情報まで証明する意味ではない。
2026-11-11のD028改訂で、交換用float32 WAVを既定onとした。本表の完全な型・値の保持はNPY正本に対する規約であり、WAVは変換元配列への参照と丸め診断を伴う別のartifactとする。WAVの丸め済み値で本表の正本を置き換えない。

### 1.1 P3.2の保存境界型

[_storage_models.py](../src/pyrir/_storage_models.py)の型は、数値コアが持たない取得情報・出自・失敗を明示的に受け取る。`pyrir.storage`からimportする。

| 境界型・フィールド | record／返却値との対応 |
| --- | --- |
| `StoredExcitation(samples, measurement_config, source, sample_counts)` | `excitation`。samplesを`output_array_id`へ、他は同名。sample_countsを省略した場合だけ指定設定から整数化し、実出力列の長さと照合 |
| `Recording(samples, sample_rate_hz, excitation, acquired_samples, acquisition, quality)` | `recording`。配列2種を`*_array_id`、励振を`excitation_id`へ。他は同名。Noneのsamplesは未取得の理由付き境界として保持 |
| `OperationFailure(operation, error_type, message, inputs, requested_settings, diagnostics)` | `operation_failure`。inputsを`input_ids`へ、他は同名。`from_exception`は既知例外のattempts・資源数値・適合性を取り込む。例外オブジェクト自体は保存しない |
| `RecordMetadata(result, provenance)` | resultのidentityに対応するrecordの`provenance`。独立recordは作らない |
| `SaveResult(path, bundle_id, artifacts, warnings, size_estimate, root_ids)` | 完成保存の返却値。pathは返却情報でありmanifestの外部参照にしない。`all_wavs_written`は各artifactのstatusから導出。`root_ids`は保存したrootのrecord IDを返す |
| `StorageSizeEstimate(npy_bytes, wav_bytes, manifest_reserve_bytes, available_bytes)` | 書込み前の容量見積り。`total_bytes`は先頭3項目の和。返却情報でありschemaの必須recordには追加しない |
| `LoadedBundle(path, manifest, records, roots, warnings, arrays)` | 復元オブジェクト・読取専用配列のID写像と元manifest。rootsは同じrecordsのオブジェクトを参照。再保存時は元bundle/recordをprovenanceに記録 |
| `StorageWarning(artifact_id, code, message)` | 保存／読込時の交換用出力の診断。保存時のartifact状態と読込時の欠落診断を混同しない |
| `WavFormatChoice(value, label, available, help_text, reason)` | `ir_wav_formats`が返す保存形式・ヘルプ・利用不可の理由。GUI/CLI向けの説明用で、数値recordにしない |

保存前に境界へ渡した配列は所有する読取専用コピーにし、codecも確定した配列スナップショットを登録する。同じオブジェクトの参照共有は保持するが、同値の独立した測定や取得情報を同じrecordへ自動統合しない。

### 1.2 P3.3の`AnalysisRun` → `analysis_run`

`pyrir.storage.AnalysisRun`は再解析1回の必須履歴を参照グラフへ載せるfrozen dataclass。schema 1.1.0で追加し、1.0.0にこのkindを混ぜた保存物や未知の方法版は拒否する。1.0.0の読込みは維持する。P7.1aの新しい経路照合規則やゲインを省略したcontextの保存には1.3.0を使う。従来の内容だけならD044-2のassessmentありで1.2.0、`analysis_run`ありで1.1.0、それ以外は1.0.0を出力する。既存1.0.0専用readerへ1.1.0の互換読込みを約束するものではない。

| constructorフィールド | 保存先・条件 |
| --- | --- |
| `operation` | 同名。`reuse_inverse`／`redesign_inverse`のいずれか |
| `inputs` | 非空タプルを順序付き`input_ids`へ。選択した元結果・選択校正等のrecord参照 |
| `outputs` | 順序付き`output_ids`へ。今回完成した結果を参照し、失敗時の途中結果も保持。failureなしなら非空 |
| `failure` | `failure_id` → `operation_failure`、またはnull。入力・診断・途中結果との共有参照を維持 |
| `settings` | 同名のJSON object。全設定・入力指紋・処理順・処理環境等のスナップショット |
| `comparisons` | 同名のJSON object。比較指標、状態、比較不能の理由。数値が定義できない箇所はnull |
| `method_version` | 同名。`offline-reanalysis-v1`のみ受入れ |

`settings`と`comparisons`はstringキー、有限数、文字列、真偽値、null、JSONリスト・objectだけを許す。NumPy scalarやタプル等を暗黙に許可せず、NaN/Infinityは拒否する。失敗用非有限タグの数値復号をこの2項目へ適用しない。`status`は保存せず、`failure is None`から`success`／`failed`を導出する。結果record自身の未確定状態・校正不成立・取得unknownは、この処理statusとは別に保つ。

`AnalysisRun`は`extensions`や外部JSONに依存しない既知recordである。`input_ids`／`output_ids`／`failure_id`は通常の閉包・参照先kind・循環検査を受け、必須履歴として正本に含める。再解析APIの`ReanalysisResult`は呼出し側へ返す補助容器であり、そのPythonオブジェクト自体を任意クラスとして保存する方式ではない。

`save_derived_bundle`は元のrecord/array IDを維持したグラフに新しい閉包を追記する。元のroots・全record・配列・取得情報・notes・extensionsを保持し、同一identityの親参照を共有する。元provenanceの処理時情報を保ちながら`source_bundle_id`／`source_record_id`を直前の元bundle／recordへ向ける。さらに前の来歴は元bundleからたどる。新しいmetadataで元recordの出自を置換する指定は拒否し、新IRだけの`recording_sources`を明示する。sourceのファイル、manifest、配列は変更しない。

## 2. 設定と標本数

設定は既定値だけでも全項目を保存する。読込み時点の既定値で欠落項目を埋めると、将来の既定変更で元の条件を失う。
要求秒数と整数化後の標本数、要求 FFT 長と実際に選ばれた FFT 長を区別する。

| 現在の型 | 同名で保存する全フィールド | 保存先・注意 |
| --- | --- | --- |
| `MeasurementConfig` | `sample_rate_hz`, `start_frequency_hz`, `stop_frequency_hz`, `passband_start_hz`, `passband_stop_hz`, `sweep_duration_s`, `pre_silence_s`, `post_silence_s`, `output_level_dbfs`, `fade_in_s`, `fade_out_s` | `excitation` / `inverse_design` の `measurement_config`、校正の `analysis_signature.measurement_config`。共有元を表す箇所は相互一致を検査する |
| `SampleCounts` | `sweep_samples`, `pre_silence_samples`, `post_silence_samples`, `fade_in_samples`, `fade_out_samples` | `excitation.sample_counts`。要求時間から半上げで得た実標本数を保存する |
| `InverseConfig` | `regularization_alpha`, `memory_budget_bytes` | `inverse_design.inverse_config`。資源予算も実行条件の履歴として保持する |
| `DelayConfig` | `search_start_s`, `search_stop_s` | `peak_delay_estimate.config`。元の指定秒数を保持し、結果内の実探索ラグと混同しない |
| `CalibrationConfig` | `repetitions` | `loopback_calibration.config`。予定回数であり、全試行数や有効回数と一致を強制しない |
| `IRWindowConfig` | `start_lag_samples`, `stop_lag_samples`, `taper_alpha` | `ir_view.config`。端点の `null` は元 IR の端までという指定を表す |
| `SpectrumConfig` | `fft_length`, `phase_min_magnitude` | `frequency_response.config`。`fft_length=null` は自動選択という指定を表す |

`MeasurementConfig.amplitude` は `10**(output_level_dbfs/20)`、`SampleCounts.total_samples` は前無音・スイープ・後無音の和から導出する。
実際の区間秒数は保存した標本数を `sample_rate_hz` で割る。フェード標本数は有音スイープの内側であり、全長へ加算しない。
現 API の `sample_rate_hz` は正の有限な **float** を許容する。WAV の整数レート制約を正本 NPY の設定へ逆流させない。
設定の意味・範囲は[設定ガイド](parameter-guide.md)、検証条件は [config.py](../src/pyrir/config.py)を参照する。

## 3. 励振と生録音

`generate_excitation` の戻り値は設定を内包しない float32 配列である。保存する側で、確定した出力値と生成条件を結び付ける。
理想式から再生成した波形で、保存される実出力値を代用しない。

| 現在の値・出自 | 保存先 | 保持する意味 |
| --- | --- | --- |
| `generate_excitation(config)` の確定した戻り値 | `excitation.output_array_id` → `<f4` 配列 | 前後無音を含むアプリ出力値。実際の DAC 出力を測った値とは扱わない |
| 生成時の設定と `config.sample_counts()` | `excitation.measurement_config`, `excitation.sample_counts` | 公称振幅・要求時間と実配列長を分ける。実 peak 等の診断は実配列から得る |
| `ImpulseResponse.recording` | `recording.samples_array_id` → `<f8` 配列 | 解析へ使った y のコピー。IR の親では必ず float64 を指し、原録音を IR レコード内へ重複保存しない |
| 解析へ渡す前に取得・受領した録音が残っている場合 | `recording.acquired_samples_array_id` → `<f4` / `<f8` 配列 | 元の浮動小数点値・dtype を保持し、float64 解析コピーとの一致を検査する。残っていなければ `null` |
| IR の親ではなく、録音だけを保存する場合 | `recording.samples_array_id` → `<f4` / `<f8` 配列 | 取得した列をそのまま保持できる。空列・非有限・未取得の扱いは取得状態と合わせて保存仕様に従う |

励振レコードの `source` は、渡された実 float32 出力なら `provided`、保存済み設計の参照から厳密に復元した場合だけ `recovered_from_design` とする。
録音には `excitation_id`（不明なら `null`）、`sample_rate_hz`、`acquisition`、`quality` も必要である。
`acquisition` の `status`, `completion`, `expected_samples`, `captured_at`, `source_dtype`, `encoding`, `context`, `reasons`, `flags`、および `quality` 各要素の `code`, `severity`, `origin`, `message` は[保存仕様 §5](storage-spec.md#5-保存するrecordと親関係)に従う。
これらは現在の数値コンテナにない保存境界の情報であり、IR から取得成功や元 dtype を推測して補わない。

`to_analysis_samples` と `excitation_reference` は dtype 変換・独立コピーを行うだけで、取得日時や機器情報を付けない。
後で保存した時刻 `created_at` を取得日時へ流用しない。未知の形式・機器情報は未知として残す。
保存処理の Python / PyRIR / NumPy / SciPy の版だけから、以前の生成・解析で使用した版を推測しない。処理時の provenance を呼出し側が保持していなければ、その不足を記録する。
現在の生成配列は可変なので、出力確定後に変更されていないことを確認して参照 x と照合する。

`InverseDesign.excitation` は実 float32 出力を float64 へ正確に昇格した参照である。
それしか残っていない場合、float32 への変換と float64 への再昇格で符号付き零を含む元値のビット一致を検査する。生成コードの再実行で実出力を推測しない。
生録音 y の float64 コピーにはこの float32 由来の保証がないため、同じ推測を適用しない。元の float32/float64 の区別・PCM encoding・ADC 分解能は復元不能である。
境界の生録音と解析コピーを両方保持できる場合は役割を区別し、正確な昇格・同一値の関係を検査する。すでに同じ float64 配列なら、仕様に従って配列参照を共有できる。

P3.2の明示対応は`save_bundle(..., recording_sources=[(ir, recording)])`で渡す。`recording.samples`にIRが保持するfloat64解析列、残っている取得時列を`recording.acquired_samples`にする。codec内部ではIRのidentityからRecordingへの対応を作り、fs・shape・解析列のビットを検査する。励振も指定されていれば、その設定とfloat64へ昇格した実値がdesignに一致することを確認する。未参照IRへの対応や、1つのIRへの二重指定は拒否する。単に`Recording`をrootsへ追加して同じ値を渡しても、独立コピーの取得情報をIRへ推測で結び付けない。

明示対応なしで数値IRだけを保存する場合は、IR内の解析列と取得unknownのRecordingを作る。float64から取得元dtypeを推測しない。読込済み`LoadedBundle`を再保存する場合は、元のrecording/acquisition/acquired_samples参照を保持し、`recording_sources`を追加指定しない。`StoredExcitation.source="recovered_from_design"`は正確な昇格関係を検査した実値の復元を示し、励振生成を再実行した意味ではない。

## 4. 逆フィルタ設計と受入試行

### 4.1 `InverseDesign` → `inverse_design`

| 現フィールド | 保存先・表現 | 注意 |
| --- | --- | --- |
| `measurement_config`, `inverse_config` | 同名の設定スナップショット | 励振側の測定設定と照合する |
| `excitation` | `excitation_array_id` → `<f8` | 解析参照 x。`excitation_id` が指す実出力 float32 と正確な昇格関係を検査する |
| `coefficients` | `coefficients_array_id` → `<f8` | q の全係数。長さは `fft_length` |
| `effective_kernel` | `effective_kernel_array_id` → `<f8` | 完全な κ=x*q。長さは `len(x)+len(q)-1`、末尾を削らない |
| `fft_length`, `offset_samples`, `kernel_fft_length` | 同名の整数 | 順に設計 M、既知 D=M/2、κ の線形畳み込み用 P。互いを代用しない |
| `excitation_energy`, `regularization_lambda` | 同名の数値 | 実 x のエネルギー Ex と λ=αEx。公称振幅から計算し直して上書きしない |
| `planned_recording_samples` | 同名の整数 | 設計時の予定 Ny。後で保存する実録音長とは別 |
| `attempts` | 順序付き `DesignAttempt` スナップショット配列 | 不採用の試行も残す。採用候補だけを保存しない |
| `coefficient_l1_norm`, `coefficient_l2_norm` | 同名の数値 | q のノルム |
| `kernel_tail_l1_norm`, `kernel_tail_l2_norm` | 同名の数値 | κ の `fft_length` 以降のノルム。κ の切捨てを許す値ではない |

`folding_l1_bound=2*kernel_tail_l1_norm`、`folding_l2_bound=sqrt(2)*kernel_tail_l2_norm` は導出値。
q・κ は再計算可能でも、今回採用した有限係数と計算結果の正本配列として保存する。
読込み時に逆設計を再実行して異なる q へ入れ替えない。
現 `InverseDesign` の constructor にはない `method_version="finite-regularized-fir-v1"` と `acceptance_criteria_version="inverse-acceptance-v1"` も保存レコードへ付け、方式と受入基準の版を明示する。

### 4.2 評価の入れ子構造

| 現在の型 | 同名で保存する全フィールド | 関係・順序 |
| --- | --- | --- |
| `DesignAttempt` | `fft_length`, `estimated_workspace_bytes`, `evaluation`, `small_imaginary_residual_ratio`, `large_imaginary_residual_ratio` | 一つの M と 2M の比較。小・大候補の虚部残差を残す |
| `PairEvaluation` | `coarse`, `fine`, `direct`, `small_refinement`, `large_refinement` | 前二者は `GridEvaluation`、`direct` は `DirectEvaluation`、末二者は `ErrorMetrics` |
| `GridEvaluation` | `grid_length`, `small`, `large`, `convergence_difference` | 小・大候補を同じ評価グリッドで比較した結果 |
| `DirectEvaluation` | `frequencies_hz`, `small`, `large`, `convergence_differences` | 周波数の順序を維持し、各配列の同じ添字を対応させる。全長一致を検査する |
| `ErrorMetrics` | `total_complex_error`, `regularization_bias`, `finite_fir_error` | 単位ゲイン尺度の絶対誤差。相対誤差へ読み替えない |

`DirectEvaluation.small_maximum` / `large_maximum` / `convergence_difference` は上記の各点から導出する。
`PairEvaluation.regularization_bias_failed` / `failure_reasons` / `passed` は固定閾値を使う判定であり、算術値だけから時代を超えて同一の意味が決まるものではない。
方式版 `finite-regularized-fir-v1` と基準版 `inverse-acceptance-v1` に結び付く当時の固定基準で、保存した誤差からこれらの property を導出する。新しい既定の基準へ黙って差し替えず、未知の方式版・基準版の型付き読込みは受け入れない。
新しい基準や処理版での再評価は別の解析履歴にする。保存値の完全性確認を、数値設計全体を再実行した合格確認とは扱わない。
候補生成時の虚部残差は `PairEvaluation.passed` と別に確認する条件であり、小・大候補の `*_imaginary_residual_ratio` も固定基準に照合する。

失敗試行では誤差診断が非有限になり得る。JSON の診断数値は有限な number、または
`{"nonfinite":"nan"}` / `{"nonfinite":"positive_infinity"}` / `{"nonfinite":"negative_infinity"}` とする。
未定義の `null`、数値 0、不合格理由の自由文と混同しない。標準 JSON に裸の `NaN` / `Infinity` を出力しない。

内部 `Candidate.coefficients` / `imaginary_residual_ratio` は設計途中の容器で、独立した保存レコードは定義しない。
採用 q と試行ごとの残差は上記へ残るが、不採用 q や比較専用 2M 係数は現在の戻り値に残らない。
保存からそれらの全配列を復元できるとは主張しない。

## 5. 未加工 IR、切出し・窓、周波数応答

### 5.1 `ImpulseResponse` → `impulse_response`

| 現フィールド | 保存先・表現 |
| --- | --- |
| `samples` | `samples_array_id` → `<f8`。全長 z=y*q を保持し、長さ `Ny+M-1` を検査する |
| `recording` | `recording_id` → 上記 `recording`。`<f8` の解析コピーを保持し、境界の録音があればその値との関係も検査する |
| `design` | `design_id` → `inverse_design` |
| `fft_length`, `estimated_workspace_bytes` | 同名。z の適用用 P と実 Ny に対する事前作業領域見積もり |

`offset_samples` / `sample_rate_hz` は design から導出する。未補正ラグは `i-D`、秒軸は `(i-D)/fs`。
ピーク整列・前無音除去・校正による座標変更をこの正本配列へ適用しない。
一般の `ConvolutionResult.samples` / `fft_length` / `estimated_workspace_bytes` は共通演算の戻り値であり、IR 計算時には全項目が上表へ取り込まれる。
κ 計算時は `samples` → `effective_kernel`、`fft_length` → `kernel_fft_length` が設計へ残るが、その畳み込み固有の `estimated_workspace_bytes` は現 `InverseDesign` に残らない。保存可能な事前設計見積もり `attempts[].estimated_workspace_bytes` と混同しない。
入力の意味が不明な汎用畳み込み結果を、録音・IR と推測して保存するレコードは P3.1 では定義しない。

### 5.2 `IRView` → `ir_view`

| 現フィールド | 保存先・表現 | 注意 |
| --- | --- | --- |
| `source`, `config` | `source_id` → `impulse_response`、同名の設定 | 元の全長 IR を保持する |
| `samples`, `window_weights`, `times_s` | 同名に `_array_id` を付けた参照、すべて `<f8` | 派生 v、対称窓、未補正秒軸。配列長を揃える |
| `first_lag_samples`, `stop_lag_samples` | 同名の整数 | 実際の区間 `[a,b)`。要求設定の `null` と置換しない |
| `source_start_index`, `source_stop_index` | 同名の整数 | 元 z の区間 `[a+D,b+D)` |
| `modification_l1_norm`, `modification_l2_norm` | 同名の数値 | 元 IR と、区間外を 0 とした派生列の差のノルム |
| `estimated_workspace_bytes` | 同名の整数 | 実 RSS や OS 空きメモリの保証ではない |

`sample_rate_hz` は source から、`is_modified` は実区間・窓の指定から導出する。
`is_modified` は波形値の偶然の一致だけで false にしない。
`times_s[m]=(first_lag_samples+m)/fs` を検査し、保存値を読込み時に別の時間原点へ変換しない。
v・窓・秒軸は派生データだが、今回の出力配列として保存する。元の逆設計の受入判定を窓付き結果へ引き継がない。

### 5.3 `FrequencyResponse` → `frequency_response`

| 現フィールド | 保存先・表現 | 注意 |
| --- | --- | --- |
| `view`, `config` | `view_id` → `ir_view`、同名の設定 | 元の切出し・窓と時間原点へ結び付ける |
| `values` | `values_array_id` → `<c16` | 実ラグ基準の複素 H。片側 2 倍・FFT 長除算・fs 除算を加えない |
| `frequencies_hz`, `magnitude_db`, `phase_rad` | 同名に `_array_id` を付けた参照、`<f8` | 周波数軸、ゲイン基準 1 の dB、wrapped 位相 |
| `phase_defined`, `passband_mask` | 同名に `_array_id` を付けた参照、`\|b1` | 位相定義と設計評価帯域は別。SNR 合格マスクではない |
| `fft_length`, `estimated_workspace_bytes` | 同名の整数 | 実際に使用した P と作業見積もり |

すべての配列長は `P//2+1`。偶数 P のときのみ最終点が Nyquist になる。
`frequency_spacing_hz=fs/P` は導出値で、情報としての周波数分解能とは区別する。
`magnitude_db` の厳密な零に対応する `-inf`、`phase_defined=False` に対応する `phase_rad` の `NaN` は、NPY 内で保持する定義済み表示値である。
それ以外の非有限値を正常な表示として受理しない。描画下限で配列を切り詰めず、`values`・マスクとの整合を検査する。

## 6. 主ピーク遅延

`PeakDelayEstimate` は `peak_delay_estimate`、`PeakCandidate` はその `candidates` 内へ保存する。

| 現フィールド | 保存先・表現 | 注意 |
| --- | --- | --- |
| `source`, `config` | `source_id` → 全長の `impulse_response`、同名の設定 | 窓付き view を source としない |
| `status`, `reason`, `method_version` | 同名の文字列 | 成否と推定方式を保持する。理由から status を推測しない |
| `lag_samples`, `delay_s`, `integer_lag_samples`, `fractional_offset_samples`, `peak_value` | 同名の数値または `null` | 採用遅延と診断用離散位置を分ける。失敗を 0 秒へ変換しない |
| `candidates` | 順序付き入れ子配列 | 各 `PeakCandidate` の `lag_samples`, `value`, `relative_magnitude`, `distance_from_selected_samples` を全保存 |
| `grid_difference_samples`, `tied_sample_count` | 同名の値 | 補間格子の差、同率点数。`null` と 0 を区別する |
| `search_start_lag_samples`, `search_stop_lag_samples` | 同名の数値 | 元 IR と交差した連続探索区間、両端を含む |
| `estimated_workspace_bytes` | 同名の整数 | 全係数による推定の作業見積もり |

`insufficient_search_interval` では交差区間の始点が終点を超える場合がある。失敗診断として正当な値を、成功区間の制約で消さない。
失敗時にも整数候補・候補列・格子差が残る場合がある。各 status の nullable 項目を [delay.py](../src/pyrir/delay.py) と照合する。
「推定成功」は指定範囲の主ピーク指標の成立であり、直接音・伝搬時間・取得正常性を認定する保存ラベルにはしない。

## 7. 取得条件、全ループバック試行と暫定校正

### 7.1 `AcquisitionContext` と `LoopbackTrial`

| 現在の型 | 同名で保存する項目・参照 | 注意 |
| --- | --- | --- |
| `AcquisitionContext` | `block_id`, `stream_id`, `configuration`, `path`, `restart_verified` | trial / calibration / correction の `context`、または録音の `acquisition.context` へ入れ子保存する。呼出し側の宣言であり、実機が確認済みとはしない |
| `LoopbackTrial` → `loopback_trial` | `trial_id`, `acquisition_status`, `rejection_reasons`、`estimate` → `estimate_id`、`context` | 成功・不明・無効・不採用をすべて保持する。保存レコード `id` と業務上の `trial_id` は区別する |
| `TrialExclusion` | `trial_id`, `reasons` | calibration の `exclusions` に順序付きで保存する |

`configuration` は `os`, `driver`, `driver_version`, `audio_library`, `audio_library_version`, `host_api`, `host_mode`, `device`, `input_channel`, `output_channel`, `buffer`, `lifecycle`, `clock`, `conversion` を必須キーとする。
`path` は `input_mode`, `dsp` を必須キーとする。P7.1a以降は `input_gain`, `output_gain` をそれぞれ任意のメモとして記録する。旧版で記録された値は保持する。
現在の snapshot は文字列キー・文字列値の組である。JSON オブジェクトへ写し、読込み時に重複キーを拒否してキー順を正準化する。
追加キーを捨てず、値を小文字化したり数値へ自動変換したりしない。遅延参照のための経路比較は、任意の入出力ゲインを除き追加項目も含めて行う。同じ取得の索引と原録音を照合するときには記録したゲインも検査する。
`restart_verified=False`、`acquisition_status="unknown"` は未知を示す明示値で、保存や再読込みによって true / valid へ昇格しない。

### 7.2 `AnalysisSignature`

`loopback_calibration.analysis_signature` へ、`measurement_config`, `regularization_alpha`, `fft_length`, `offset_samples`, `excitation_sha256`, `coefficients_sha256`, `inverse_method_version`, `delay_method_version` を同名で保存する。
作業予算・予定 Ny は現 signature の比較対象に含まれないが、元 design には保持する。

ここでの配列ハッシュは **標本数の ASCII + `:float64-le:` + little endian float64 の C order 値**に対する SHA-256 である。
NPY ヘッダまで含める `arrays[].sha256` とは別の定義であり、相互に代用しない。
現在の方式名は `finite-regularized-fir-v1` と `finite-sinc-main-peak-v1`。ハッシュは値の一致検査であり、取得装置や測定者の認証署名ではない。

### 7.3 `LoopbackCalibration` → `loopback_calibration`

| 現フィールド | 保存先・表現 | 注意 |
| --- | --- | --- |
| `path_policy_version` | 校正試行間の経路照合規則。新規は `gain-independent-v1` | 旧recordはこのキーを持たず、従来規則 `full-path-v1` で照合する。派生保存でも旧recordにキーを追記しない |
| `calibration_id`, `version`, `config` | 同名。config は上記設定 | 校正版 `version` は保存形式の `schema_version` と区別する |
| `trials` | `trial_ids` → 全 `loopback_trial` レコードへの順序付き参照 | 無効・不採用を含み、予定回数で切り詰めない |
| `included_trial_ids`, `exclusions`, `reference_trial_id` | 同名。exclusions は上記入れ子 | これらの trial ID は `LoopbackTrial.trial_id` を指す。存在・重複・採否の関係を検査する |
| `context`, `analysis_signature` | 同名の入れ子または `null` | reference trial と一致を検査する。参照がない場合に捏造しない |
| `sample_rate_hz`, `median_samples`, `delay_s`, `minimum_samples`, `maximum_samples`, `range_samples`, `mad_samples`, `sample_std_samples` | 同名の数値または `null` | 全有効値の統計。MAD は無換算、標本標準偏差は 1 回なら `null` |
| `status`, `reasons`, `notices` | 同名。理由・注意は順序付き文字列配列 | `stable_provisional` / `insufficient_count` / `unstable` / `no_valid_trials` / `incompatible` を区別する |

`valid_count=len(included_trial_ids)`、`provisional=True`、`stable` / `can_reference` は状態から導出する。
有効候補があっても構成不一致なら `incompatible` となり、採用候補 ID は残って統計が `null` になる。`valid_count` だけで利用可能と判定しない。
現方式では 5 回以上・全範囲 0.1 標本以下でも事前校正は暫定である。`config.repetitions` が別の値でもこの安定判定下限を変更しない。
有効な外れ値を保存時に削除しない。音響側と電気側の探索条件・block/stream の関係を保持する。

### 7.4 `BoundedCalibrationAssessment` → `bounded_calibration_assessment`

D044-2でschema 1.2.0へ追加する。固定方式の代表候補と全体の厳格校正は別recordで保持し、元校正の全統計・試行を省略しない。

| constructorフィールド | 保存先・検査 |
| --- | --- |
| `calibration` | `calibration_id` → 親の`loopback_calibration`。全試行の閉包と共有identityを保持 |
| `method_version`, `status`, `reasons`, `notices` | 同名。固定方式版と全試行からの判定結果を照合し、未知版・状態の捏造を拒否 |
| `initial_range_samples` | 同名。初回5回の範囲、計算できない場合はnull |
| `representative_trial_ids`, `nonrepresentative_trial_ids` | 同名の順序付きJSON配列。親校正のtrial IDに対応し、所属・取得順を検査 |
| `representative_samples`, `representative_delay_s`, `representative_range_samples` | 同名の有限値またはnull。主群中央値・秒値・主群全幅であり、全試行統計とは分ける |
| `additional_trials` | 同名の整数。固定規則による追加必要数で、自動取得済みの回数ではない |

書込み・読込みでは保存された判定文字列だけに依存せず、元校正と固定方式の再評価で全フィールドを照合する。親の計画回数不一致や条件不成立を記録したassessmentも保存できるが、補正に使えるとは限らない。原IRのピークを再探索したり、全体の`unstable`を変更したりしない。少数の有効試行を`TrialExclusion`へ移さない。

## 8. 明示した時間・位相補正

### 8.1 `CalibrationCompatibility` と `DelayCorrection`

`CalibrationCompatibility` は `can_apply`, `reasons`, `path_difference`, `notices` を同名で `compatibility` へ保存する。
同じ記録には、その判定へ渡した校正版・音響推定・取得条件を結び付ける。読込みだけで過去の照合結果を更新しない。
経路差がある参考差分と、構成不一致で適用不可の場合を区別する。

| `DelayCorrection` の現フィールド | `delay_correction` の保存先 |
| --- | --- |
| `view`, `estimate`, `calibration` | `view_id`, `estimate_id`, `calibration_id` → 対応レコード。参照先の業務上の校正 ID・版も検査する |
| `assessment` | 候補明示時だけ`assessment_id` → `bounded_calibration_assessment`。省略はNoneの旧経路。明示nullは拒否し、親校正の同一参照を検査 |
| `context`, `compatibility` | 同名の入れ子 |
| `path_policy_version` | 補正を計算した際の経路照合規則。親校正と独立に記録し、旧版のゲイン差だけの注意も当時の規則で検査する |
| `times_s` | `times_s_array_id` → `<f8`。`view.times_s-correction.correction_seconds` の派生座標 |
| `residual_delay_samples`, `residual_delay_s`, `estimated_workspace_bytes` | 同名の数値・整数 |

`samples` は view の同じ配列を参照し、別コピーや移動済み波形を保存しない。
`correction_samples` / `correction_seconds` はassessmentなしなら校正全体の中央値・秒値、明示した候補があればその代表値・秒値から導出する。負の残差は保持し、親校正の中央値や厳格statusを上書きしない。
補正前の全長 IR のピーク差であり、窓付き v でピークを再推定した結果ではない。
校正版 ID・版・暫定状態、経路差の注意を結果の説明から落とさない。

### 8.2 `CorrectedFrequencyResponse` → `corrected_frequency_response`

| 現フィールド | 保存先・表現 |
| --- | --- |
| `response`, `correction` | `response_id` → `frequency_response`、`correction_id` → `delay_correction` |
| `values`, `phase_rad` | `values_array_id` → `<c16`、`phase_rad_array_id` → `<f8`。今回計算した補正後の出力を保存する |
| `estimated_workspace_bytes` | 同名の整数 |

`frequencies_hz`, `magnitude_db`, `phase_defined`, `passband_mask` は元 response の配列への参照から導出する。
振幅表示を補正後 `values` の絶対値から再計算して、元の dB 値へ上書きしない。位相乗算の丸めで複素値の絶対値の最下位 bit が変わり得るためである。
H'=H exp(+j2πfτ_loop) の符号・単位・原点を保持し、既知 D・前無音・API 報告遅延を二重に差し引かない。

## 9. 失敗と資源診断

失敗した処理は `operation_failure` の `operation`, `input_ids`, `requested_settings`, `error_type`, `message`, `diagnostics` に、処理種別・入力への参照・要求条件・例外型・メッセージ・得られた診断を記録する。
入力や途中結果を取得できなかった項目は欠如の理由を残す。成功オブジェクトを架空に組み立てない。
逆設計の失敗では `diagnostics.method_version="finite-regularized-fir-v1"` と `diagnostics.acceptance_criteria_version="inverse-acceptance-v1"` も記録する。成功した design が存在しなくても、attempts の判定方式を後の基準と混同しない。

| 現在の例外・状態 | 保持できる診断 | 保存時の注意 |
| --- | --- | --- |
| `InverseDesignError` | 例外メッセージ、`attempts` | 合格 q がない。試行の非有限誤差も明示型で残す |
| `InverseResourceError` | メッセージ、`required_bytes`, `budget_bytes`, `attempts` | 初回評価前なら attempts は空。空を欠損と扱わない |
| `ConvolutionMemoryError`, `WindowingMemoryError`, `SpectrumMemoryError`, `DelayMemoryError`, `CorrectionMemoryError` | メッセージ、`estimated_workspace_bytes`, `memory_budget_bytes` | 計画した見積もりであり実使用量ではない。例外の元フィールド名も保持する |
| `CorrectionError` | メッセージ、`compatibility` または `null` | 正常な原録音・未補正 IR を捨てず、補正不成立を別に記録する |
| 通常の `TypeError`, `ValueError`, `MemoryError` | 例外型とメッセージ、呼出し側が保持する要求・入力参照 | 例外に存在しない資源数値を作らない。入力不正で通常配列として保存不能なら理由を明示する |
| 不成立の `PeakDelayEstimate` / `LoopbackCalibration` | 上記の結果レコード自体 | 値を伴う診断結果として保持する。すべてを例外に変換しない |

内部 `_EstimationFailure.status` / `reason` は公開 `PeakDelayEstimate` の status / reason へ取り込まれるため、別レコードは不要。
内部 `FiniteSinc` の計算キャッシュ、FFT 作業配列、Matplotlib の Figure は保存正本に含めない。
図の書出しを添付する場合は `artifacts` として数値結果との関係を記録する。
警告・取得不明・未処理・解析失敗を、ゼロ波形・空配列・0 秒という正常値で代用しない。

## 10. P3.2 の復元時に守る関係

1. 参照グラフと配列記述子を検証してから型を復元する。同じレコード ID から同じ Python オブジェクトを得るキャッシュを用意する。
2. `view.source is estimate.source` と `response.view is correction.view` を満たす。値が等しい独立コピーでは現補正 API の identity 条件を満たさない。
3. ndarray を持つ dataclass 全体の `==` を使って照合しない。配列比較で真偽が曖昧になるため、型・ID・明示スカラー・定義済みハッシュ・配列値をそれぞれ比較する。
4. `block_id`, `stream_id`, `trial_id`, 業務上の `calibration_id` と版を保持する。読込みのたびに新規取得や別校正として採番し直さない。保存レコード ID と取り違えない。
5. 全長 x/y/q/κ/z と派生 v/H/補正座標を区別する。保存した出力配列の復元と、原データからの新しい再解析を別の操作にする。
6. 配列値と dtype の往復、符号付き零、定義済み NaN マスク、nullable 診断を確認する。非有限入力を表示用の NaN として受け入れない。
7. 数値コアの読取専用配列を復元し、設定・時間原点・尺度の不一致を成功結果として通さない。ファイルハッシュ一致だけでは数値関係が正しいとは限らない。

復元時の軽量な数式照合は[_storage_validation.py](../src/pyrir/_storage_validation.py)と[保存仕様§6](storage-spec.md#6-読込時の検査とオブジェクト再構成)の事前固定した丸め幅に従う。点ごと64ε、和・ノルムは256ε×`(1+ceil(log2(max(1,N))))`を演算尺度へ掛け、最小subnormalの8倍を加える。位相は円周差64επ、dBは128ε×`max(1,abs(dB))`を用いる。整数・参照・型・非有限分類は厳密で、保存値を検査値へ置換しない。逆設計・FFT・主ピーク探索の再実行による出力保証はこの整合検査の対象外。

実機のコールバック時刻・取得中断区間・デバイス状態を新たに取得する処理はP4の対象。P3.3の[再解析API](reanalysis.md)は保存入力から新しい結果を作り、§1.2の履歴とともに別bundleへ保存する。読込みの軽量整合検査とは別の明示操作である。

## 11. WAV artifactへの対応

[_storage_wav.py](../src/pyrir/_storage_wav.py)が、正本を変更せず交換用float32 WAVを作る。`export_wavs`は出力ごとのwritten/failed/skippedを返し、`validate_artifacts`はrecord／descriptorとの構造・参照・時間原点を検査する。実ファイルの長さ・hash確認はI/O層が別に行い、後日のWAV欠落とmanifest構造違反を区別する。

| 元record／配列 | quantityと出力対象 |
| --- | --- |
| `excitation.output_array_id` | `excitation`、全列を自動対象 |
| `recording.samples_array_id` | `recording`、取得済み列を自動対象。nullは架空のWAVにしない。acquired_samplesから2本目を自動追加しない |
| `impulse_response.samples_array_id` | 選んだ`full_ir`か`ir_from_lag_zero`の1本だけ。後者は正本zの添字`[D,N)`で、NPYに負ラグを保持 |
| rootsに明示された`ir_view.samples_array_id` | `ir_view`。view自身の全列と元のfirst_lagを保持 |
| rootsに明示された`delay_correction.view_id`のview列 | `coordinate_corrected_ir`。波形は不変、時間原点はviewの原点からcorrection_secondsを引く。候補明示時は主群代表値 |
| 全長IRへの未実装`loopback_corrected`要求 | `ir_from_loopback_zero`の失敗専用記録。writtenや他形式へのfallbackは作らない |

artifactの固定キーは`id`, `status`, `path`, `media_type`, `source_id`, `quantity`, `encoding`, `file_size`, `sha256`, `parameters`, `diagnostic`。パラメータ全キーとnullable条件は[保存仕様§8.2](storage-spec.md#82-wavの数値規約と失敗例)を参照する。`source_array_id`は実際の変換元へ、`source_start_index`/`source_stop_index`はその配列内の区間へ対応する。viewでは全長zの添字に見せかけず、view配列の`[0,N)`を指す。

`coordinate_corrected_ir`だけ`delay_correction_applied=true`、`coordinate_correction_applied=true`、`calibration_record_id`あり。それでも`waveform_delay_correction_applied=false`であり、P33②の波形移動を適用したとは扱わない。他の現行出力では3つの補正flagはfalse、校正IDはnull。D044-2の候補参照はartifactの`source_id`が指す補正recordの`assessment_id`から追跡し、artifactキーは増やさない。親校正IDは全試行の厳格校正を指し、実際に引く代表値と混同しない。通常の丸め差は変換診断へ、零丸め・subnormalは件数と警告へ、出力不能は診断付きfailed/skippedへ分ける。IRの全長float64正本を含め、正本配列の値・dtype・長さ・参照は変更しない。

P3.3の`ReanalysisResult.save`は成功時に`analysis_run`と利用者が選んだ最終結果をrootsへ追加する。その最終結果が`ir_view`／`delay_correction`なら上表の明示対象となる。runが参照する全途中viewをWAVへ自動展開するわけではなく、周波数応答の複素配列もWAVにはしない。派生保存のWAVは今回の保存設定から作り、元artifactのファイルをコピーする契約ではない。
