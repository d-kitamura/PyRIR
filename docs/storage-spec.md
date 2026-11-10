# P3.1 — 保存データ仕様 v1

更新: 2026-11-11（Asia/Tokyo）。D028による技術選定と、ユーザー提案を採用したfloat32 WAVの既定onを反映。**本書は仕様であり、保存・読込みAPIはP3.2、保存物からの再解析API／CLIはP3.3で実装する。**
現行オブジェクトの項目対応は[保存フィールド対応表](storage-field-map.md)、形式の限定確認は[確認記録](research/p3-1-format-notes.md)を参照する。
再検討レビュー（2026-11-11）: [D029](decisions.md)でWAV単独失敗時の正本保存を変更提案中。本書§7–8は従来の一式保存のままで、未承認の新しい成功状態へ置き換えていない。D030には全長WAVと指定区間WAVの時間原点の具体化案を記録した。

## 1. 利用者が残すもの

一つの保存フォルダー（bundle）へ、選択した結果と、その結果を説明・再計算するための親データをまとめる。
補正した応答なら、未補正応答・全長IR・原録音・実励振・逆係数・窓条件・選択した校正版・校正の全試行まで同じフォルダーに含める。
フォルダー全体を移動しても参照が成立し、他の保存先や「最新の校正」へ暗黙に依存しない。
正本保存時に再設計、DC除去、ピーク正規化、時刻整列、再サンプリング、float64からfloat32への縮小を行わない。交換用WAVだけは、§8の規約でfloat32へ変換する。

正本は **UTF-8のJSON + NumPy NPY**。NPYは既存のNumPyで読め、型・形状と配列を保持できる。
他ソフトで開きやすいfloat32 WAVを既定で併存保存し、不要ならoffにできる。値の厳密な保持・再解析にはJSON＋NPY、波形の確認・交換にはWAVを使う。WAVだけでは複素数、位相の定義マスク、全処理履歴を保持できず、サンプルレートも整数なので、全データの正本にはしない。
非圧縮フォルダーは中身を確認しやすく、巨大な単一圧縮ファイルの再作成を避けられる一方、ファイルの一部だけを移すと読めなくなる。共有・バックアップはフォルダー全体を対象とする。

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

- `format`は`"pyrir-bundle"`、`schema_version`は`"1.0.0"`。NPYの版・PyRIRの版・算法の版・校正の版とは独立。
- 初期readerは**対応を明示したschema versionだけ**を受け入れる。未知版・未知kind・規定外のキーを黙って無視しない。互換性のある追加はminor、意味・必須項目・尺度の変更はmajor、意味を変えない文書訂正はpatchとし、対応版は明示的に増やす。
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
| `artifacts` | §8の交換用WAV・任意の図の書出し記録。WAVは既定on。off等で書出し対象がなければ空リスト |
| `notes` | 利用者の任意注記。既定は空文字。未校正の距離・機材名等を書いても解析設定を変更しない |
| `extensions` | 将来／外部の注釈用object。既定`{}`。キーは組織等で名前を区別し、JSON型だけを含める。計算・必須条件・参照・正本ファイルを追加する目的には使わない |

recordの共通キーは`id`, `kind`, `provenance`と、対応表の各kindのフィールド。
`provenance`は次の固定キーを持つ: `origin`（`computed`/`synthetic`/`imported`/`unknown`）、`processed_at`（UTC日時またはnull）、`software`（producerと同じ環境形式またはnull）、`source_bundle_id`/`source_record_id`（ともに元IDまたはともにnull）。
`origin`は物理測定の品質を証明しない。現在の結果オブジェクトから作成時刻・実行版が分からなければnullとし、保存時のproducerで代用しない。
処理法の版は`inverse_design.method_version="finite-regularized-fir-v1"`、遅延は既存`method_version="finite-sinc-main-peak-v1"`を保持する。他の結果は処理時のPyRIR版／revisionを記録し、不明なら不明のままとする。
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
| `delay_correction` | `view_id`, `estimate_id`, `calibration_id`（record ID）、構成、適合性、補正時刻列・残差。APIの校正名／版は親校正から取得 |
| `corrected_frequency_response` | `response_id`, `correction_id`、補正後複素値・位相。元の周波数／振幅／maskは親を共有 |
| `operation_failure` | `operation`, `error_type`, `message`, `input_ids`, `requested_settings`, `diagnostics`。失敗時の試行履歴・予算不足等を保持し、存在しない成功結果を作らない |

`recording.acquisition`の必須キーは`status`（valid/invalid/unknown）、`completion`（complete/partial/not_started/unknown）、`expected_samples`（非負整数またはnull）、`captured_at`（UTC日時またはnull）、`source_dtype`/`encoding`（文字列またはnull）、`context`（AcquisitionContextまたはnull）、`reasons`（文字列リスト）、`flags`（名前→文字列のsnapshot）。
`samples_array_id=null`は未取得のときだけ許し理由を必須とする。空列・部分列・非有限を成功取得へ見せかけず、保存できたことと解析／取得が成功したことを区別する。
既存IRから保存するだけなら、取得状態・完了状態・原dtypeはunknown/null。配列長だけで欠損なしと判断しない。数値IRが計算できても取得品質は自動的にvalidへ変わらない。
`quality`は`{code, severity, origin, message}`のリスト。severityはinfo/warning/error、originはcaller/software。既知の警告を全て残し、空リストを「SNR／飽和／共通クロック検証済み」の意味にしない。取得層の詳細な自動診断はP4以降。

失敗した設計の全`attempts`、資源不足の必要量／予算、遅延の未確定理由、補正不適合を失敗diagnosticsへ保持する。例外は型名・値として記録し、Pythonの例外やクラス自体を直列化しない。
`requested_settings`は判明している設定のobject、`diagnostics`は対応表の例外項目から成るobject。入力が設定検証にも達していなければ、与えられたJSON型の値だけを残し、任意オブジェクトのrepr／実行可能表現は保存しない。
逆設計失敗の`diagnostics`には`method_version`と`acceptance_criteria_version`も保存し、成功designが存在しなくてもattemptsを当時の固定基準へ対応付ける。

## 6. 読込時の検査とオブジェクト再構成

1. manifestのbyte上限・JSON構造／深さ／項目数、版、必須キー、型、有限性、IDを確認する。未対応版ならデータを変換せず、保存版と対応版を含むエラーにする。
2. 全参照の存在・kind、親子関係、循環の不存在、rootsの親閉包、未参照record/arrayの不存在を確認する。全校正試行は親関係の一部。列のshape/byte数を安全な整数演算で合計し、読込予算内か確認する。
3. 固定相対パス以外、symlinkやWindowsのjunction/reparse point、正本の通常ファイル以外を拒否する。ファイル境界の外へ読みに行かない。移動可能なフォルダー内のファイルだけを開き、同時変更を検出したら停止する。
4. NPYヘッダーと実ファイル長／descriptorを照合し、hashをストリーミングで確認する。`allow_pickle=False`だけを検査全体の代用にせず、ヘッダー長・dtype・shape・総量を確保前に検査する。
5. 読み込んだ値の分野条件（設定、有限性、長さ、D、ラグ、mask、統計・statusの整合等）を検査する。例: `len(z)=len(y)+len(q)−1`、`D=M/2`、viewの原添字との対応、周波数列長`P//2+1`、校正の採用ID／除外IDと全試行の対応。未知の取得状態を成功へ変更しない。
6. IDごとに一度だけ親から再構成する。`view.source is estimate.source`、`response.view is correction.view`の共有同一性を保持する。配列を持つdataclassの`==`で同一性を判定しない。配列は所有した読取専用列にする。

設定・shape・時刻／maskの整合検査は必要だが、読込だけで逆設計やFFT・遅延推定を再実行しない。保存値を再計算値へ置き換えない。
hashはファイル破損の検出であり、manifestごと改変した第三者の真正性・物理精度・理論的合格を証明する署名ではない。
保存した評価値を当時の固定基準へ照合した結果／保存された暫定状態と、今回のファイル完全性検査結果を分けて返す。不適合なら成功した結果オブジェクトを部分的に返さず、該当ID／ファイル／期待値と実値を知らせる。
検査で再評価する軽量な時刻式・周波数軸・窓・統計の演算値は、原配列を置換せず別の検査値として扱う。型・整数・参照・長さ・非有限分類は厳密、浮動小数点の式の整合はP3.2の試験前に項目別の丸め許容値を固定する。位相閾値ちょうど付近の丸めとmask保存値を区別し、異OSでの演算の最下位bitだけを理由に保存値を改変しない。物理遅延精度や逆設計の1e−4を読込整合性へ流用しない。
不完全フォルダーからの救出ツール、任意旧版の自動migration、遅延ロード／memmapは初期対象外。救出不能でも元のファイルを消さない。

読込の資源予算は解析のP16と独立した明示引数とする。正整数byteで指定し、bool／floatは拒否する。既定4 GiB、主要配列の確保見積もりは`2*Σ(unique array nbytes)`（読み込みと所有コピー）。実RSSの上限保証ではない。
manifestの上限は16 MiB、深さ32、record/array/artifact合計10万件、NPYヘッダー上限4096 byteをv1の実装防御値とする。byte予算内でも構造上限を超えたら明示エラー。実データに必要となれば版・理由・検証を伴って変更する。

## 7. 書込み・上書き・版の更新

- 保存先は利用者が指定する**存在しないフォルダー**。既存ファイル／空フォルダーも上書きしない。追記・in-place編集・`overwrite=True`はv1に設けない。注記や派生結果の追加も新しいbundle ID／保存先を作り、元IDをprovenanceに記録する。
- 全参照を列挙・検査し、必要なpayload量と一時領域を見積もってから書き始める。空き容量の事前検査だけで成功を保証せず、途中のdisk full／権限エラーも扱う。
- 同じ親ディレクトリ内の一時フォルダーへ配列・任意exportsを書き、長さ・hashを確認したmanifestを最後に書く。完了公開まで通常のload対象にしない。
- 最終公開は**宛先が存在しない場合だけ**成功させる。同時に同名保存を開始した場合も一方だけ成功し、既存データを変更しない。事前の`exists()`と無条件`os.replace()`だけでは満たさない。OS別のno-clobber公開手順はP3.2で実装・競合試験する。
- 失敗は一時フォルダーの所在と理由を返し、完成品の名を付けない。自身が作った一時物だけを後始末し、利用者の既存宛先を削除しない。renameの可視性と、電源断時の耐久性・ネットワーク共有／同期ソフトの動作保証を混同しない。初期検証はローカルfilesystemを対象とする。

## 8. 既定onのfloat32 WAVと任意の図

WAVは**既定on、IEEE 754 float32**とし、P30でoffにできる。bundleに含む実励振・生録音・未加工の全長IRを対象とし、校正の各試行も含める。同じrecordの同じ波形を重複して書き出す必要はない。q・κ・時間軸等は自動対象にせず、窓後／補正後等の派生IRは明示選択したものを追加する。
配列が未取得のrecordから架空のWAVを生成せず、未取得の理由を正本へ保持する。
正本保存と同じbundle内に含めるなら、失敗したartifactを成功扱いしたmanifestを公開しない。非整数fs・非有限の取得証拠・変換overflow等でWAVが作れない場合は理由とP30をoffにして正本だけ保存する方法を知らせる。要求されたWAVを黙って省略しない。後から書出す場合も既存bundleを変更せず別の保存先へ出す。
`artifacts`の各要素は`id`, `path`, `media_type`, `source_id`, `quantity`, `encoding`, `file_size`, `sha256`, `parameters`を持つ。pathは`exports/<id>.wav`等の固定相対名。PNG/SVGの描画設定（dB下限等）もparametersに記録する。図から解析値を逆算しない。

- WAV対象は1chの実数・有限列で、fsが正の整数かつWAVヘッダーのsample/byte rateへ表現可能な場合だけ。非整数fsは丸めず書出しを拒否し、NPY正本は保存可能とする。複素値・mask・非有限表示列はWAVへ書かない。
- float32入力はそのまま、float64入力は最近接・偶数丸めでfloat32へ変換する。正本NPYのdtype・値は変えず、WAVとfloat64正本のビット一致は要求しない。初期の交換用WAVにfloat64の選択、整数PCM量子化、dither、ピーク正規化は設けない。
- 有限入力からの変換結果がInf/NaNになればWAV出力を拒否する。±1を超える有限値もfloat32へ表現できればその尺度を保ち、クリップしない。subnormalへの丸めと非零から零への丸めは許すが、件数を記録し警告する。値を増幅・打切り・正規化して回避しない。
- float32の正規化数の有効桁は24 bit（十進約7桁）。最大／最小正規化数の振幅比は約1529 dBだが、相対精度や測定SNRとは別である。正規化範囲の最近接丸めでは相対誤差の上界が`2**-24`であり、零付近のsubnormalやunderflowへその相対上界を流用しない。WAVの用途を波形交換とし、厳密な値や再解析の正本はNPYに保持する。
- 原IRのWAVは全長zの順序で、先頭が時刻0ではなく`−D/fs`である。窓後IRは`a/fs`から始まる。補正後も同じ波形と補正座標のmetadataを対にする。WAV単独はこの時間原点・校正版・品質を表さない。
- P3.2では既存SciPyのWAV I/Oを第一候補にする。4 GiB級のRIFF境界を超える書出しは拒否し、NPY正本は維持する。RF64・別ライブラリが必要になれば別途選定する。

WAV artifactの`encoding`は`"ieee_float32"`。`parameters`には`source_array_id`（正本descriptorへの参照）、`source_dtype`、`target_dtype="<f4"`、`rounding="nearest_ties_to_even"`、`normalization="none"`と、変換診断`changed_sample_count`, `max_abs_error`, `underflow_to_zero_count`, `subnormal_count`を保存する。変換元のfile hashはそのarray IDから参照する。
診断は変換後列をfloat64へ正確に昇格して元列と比較する。`changed_sample_count`は数値が異なる標本数、`max_abs_error`は同じ尺度での最大絶対差（空列は0）、`underflow_to_zero_count`は非零から零になった数、`subnormal_count`は非零のfloat32 subnormal出力数。符号付き零は別途保持を確認する。変換不能なら診断値を偽造して完成artifactを作らない。
WAVの再読込列は**変換後のfloat32列とビット一致**を要求する。元float64正本との丸め差は破損ではなく、定義した変換の結果として記録する。通常の微小な丸めだけで警告を乱発せず、表現限界の通知と区別する。

変更履歴: 2026-11-10の「既定off・元dtypeのfloat32/64を維持」を、2026-11-11のユーザー提案により上記へ変更した。製品未実装のv1仕様を具体化したもので、既存NPY正本・原配列の形式は変更していない。過去に行ったfloat64 WAVのライブラリ確認は、採用形式の指定とは区別して保持する。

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

## 10. P3.2・P3.3へ渡す受入れ条件

P3.1の完了は、形式・全現行項目・検査規約・未実装境界の定義とレビュー。次工程の製品試験に先立って以下を固定する。

| ID | 次工程で実施する試験 |
| --- | --- |
| S01 | 正負零・極小値・float32/64・complex128・bool・NaN/−infの許容箇所のbitwise往復。禁止箇所の非有限は拒否 |
| S02 | 実励振→IR→窓→応答→遅延→全校正試行→補正までの全項目／共有identity往復。暫定状態、負残差、取得unknownを維持 |
| S03 | 零・同率・境界の未確定、回数不足／不適合校正、資源不足の全attempts・除外理由、raw-only／未取得／部分取得の保存 |
| S04 | JSON重複キー、未知版／kind、不正型・bool整数、参照欠損／循環、長さ・尺度・mask不整合、欠落ファイル・改変hash・末尾余剰の拒否 |
| S05 | パス逸脱・symlink/reparse・object dtype・過大ヘッダー／shape／総量を大量確保前に拒否。readonlyと元データ不変を確認 |
| S06 | 既存宛先・同名競合、途中停止・容量不足・権限エラーで原保存物が不変。未完成フォルダーを成功loadしない。Linux/Windows両方 |
| S07 | WAV既定on/off・自動対象／追加選択、float32直接往復とfloat64→float32の偶数丸め、変換後のbitwise往復、符号付き零・±1超の尺度、subnormal／零丸めの警告・変換診断、overflow／非整数fs／非有限／複素／容量境界の明示拒否、負時間metadata。正本は不変で、WAVだけを再解析正本と誤認しない |
| S08 | フォルダー全体の移動、校正元フォルダーなしでも閉包完結。欠損時に必要ファイル・IDを説明し元を変更しない |
| S09 | P3.3で保存入力・当時の設定からオフライン再解析。既存qの適用と逆設計やり直しを区別し、事前fixtureと項目別基準・版差を記録 |

現在はS01–S09の**製品保存APIでの試験は未実施**。標準形式の限定確認は実装完了の代わりにしない。Windows 11実機の音声取得・物理精度もこの工程の対象ではない。

小さい[raw-only保存例](examples/storage-v1/README.md)には、実際に読めるJSONとNPYを添付する。形式をレビューするための合成8標本であり、測定結果・逆設計の合格例ではない。
