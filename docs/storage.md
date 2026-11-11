# P3.2 — 保存・読込み API

更新: 2026-11-11（Asia/Tokyo）。[`pyrir.storage`](../src/pyrir/storage.py)で、JSON＋NPY正本の保存・復元と、交換用float32 WAVの書出しを実装した。保存形式は[仕様](storage-spec.md)、現行の数値結果との対応は[全項目対応表](storage-field-map.md)、設定の選び方は[設定ガイド P29–P33](parameter-guide.md#8-保存読込みの設定)を参照する。

P3.2は保存された値と参照関係の復元までを扱う。保存物から条件を変えて再解析するAPI／CLIはP3.3、録音再生はP4、GUIはP7の工程である。P33の全長と①計算遅延除去は使用できる。②事前ループバック遅延を波形から除く形式は、別工程で数値方式と境界条件を検証して実装する。

## 1. 録音だけを保存する最小例

```python
import numpy as np

from pyrir.storage import Recording, load_bundle, save_bundle

# この例は説明用の数値列。実機で取得成功したという情報は付けない。
recording = Recording(
    samples=np.array([0.0, 0.125, -0.25, -0.0], dtype=np.float64),
    sample_rate_hz=48000.0,
)
saved = save_bundle("measurement-001", [recording], notes="保存APIの動作確認")
for warning in saved.warnings:
    print(warning.artifact_id, warning.code, warning.message)

loaded = load_bundle(saved.path)
restored = loaded.roots[0]
assert restored.samples.dtype == recording.samples.dtype
assert restored.samples.tobytes() == recording.samples.tobytes()
assert not restored.samples.flags.writeable
```

`measurement-001`の親フォルダーはあらかじめ存在し、宛先自体は存在していない必要がある。空フォルダーを含め、既存の宛先は上書きしない。同じ例を再実行するときは新しい名前を指定する。

`manifest.json`に設定・状態・参照・ハッシュを、`arrays/`に型と値を保持したNPYを保存する。既定では`exports/`にfloat32 WAVも作る。フォルダー全体を移動・保管する。ファイル名やrecord IDは保存処理が割り当てるため、取得には`LoadedBundle.roots`や`records`、ファイルの確認にはmanifestの参照を使う。

この例の録音状態は`unknown`である。数値配列や長さだけから、欠損なし・同期済み・実機取得成功を推定しない。

## 2. 公開 API と戻り値

```python
save_bundle(
    destination,
    roots,
    *,
    wav=True,
    ir_wav_format="full",
    notes=None,
    extensions=None,
    metadata=(),
    recording_sources=(),
)
load_bundle(source, *, memory_budget_bytes=4 * 2**30)
ir_wav_formats(calibration=None)
```

| 引数・戻り値 | 意味 |
| --- | --- |
| `destination` / `source` | 保存先／読込み元のパス。保存先には新しいフォルダー名を指定する |
| `roots` | 保存対象の非空の列、または読込み済みの`LoadedBundle`。親データは自動的に含める |
| `wav` | 真偽値、既定`True`。`False`ではWAVの要求自体を作らず、警告にしない |
| `ir_wav_format` | `"full"`、`"lag_zero"`、`"loopback_corrected"`。最後の形式はP3.2では未実装で、対象IRのWAVを作らず理由を返す |
| `notes` | 任意の注記。通常の新規保存で`None`なら空文字。`LoadedBundle`の再保存では`None`なら元の注記を保持する |
| `extensions` | JSON型だけで表す注釈用dict。通常は空、`LoadedBundle`の再保存で省略すれば元の値を保持する。解析条件や必須参照の追加には使わない |
| `metadata` | `RecordMetadata(result, provenance)`の列。保存対象と同じオブジェクトを明示して出自を付ける |
| `recording_sources` | `(ImpulseResponse, Recording)`の組の列。IRに対応する取得列・取得情報を明示する。詳細は§3 |
| `memory_budget_bytes` | 読込み用配列の見積もり上限。正整数byte、既定4 GiB。解析のメモリ予算とは独立 |
| `SaveResult` | 完成した`path`、新しい`bundle_id`、出力ごとの`artifacts`、`warnings`、保存前の容量見積もり`size_estimate` |
| `LoadedBundle` | `manifest`、IDから復元オブジェクトへの`records`、選択順の`roots`、正本配列の`arrays`、`warnings`。共有参照も復元する |

`roots`には`StoredExcitation`、`Recording`、`OperationFailure`に加え、P2.3–P2.5の結果を渡せる。対応する数値結果は`InverseDesign`、`ImpulseResponse`、`IRView`、`FrequencyResponse`、`PeakDelayEstimate`、`LoopbackTrial`、`LoopbackCalibration`、`DelayCorrection`、`CorrectedFrequencyResponse`である。任意のPythonオブジェクトを保存するAPIではない。

例えば補正済みの周波数応答をrootにすると、補正前応答、窓、全長IR、録音、実励振、逆設計、校正の全試行まで含める。除外された校正回も保持する。同じ親を共有していた結果は読込み後も同じ親オブジェクトを参照する。値が偶然一致する別の測定を自動的に一つへまとめない。

## 3. 実励振・取得情報・処理時の出自

`StoredExcitation(output_float32, measurement_config)`は、実際に用いたfloat32励振と条件を結び付ける。既存の`InverseDesign`しかない場合は、保存済みfloat64参照からfloat32へ戻して再昇格し、符号付き零を含むビット一致を確認して実励振を復元する。生成式の再実行で代用しない。

`Recording`には`sample_rate_hz`と解析用`samples`に加え、必要に応じて次を指定する。

| 項目 | 用途・省略時 |
| --- | --- |
| `excitation` | 対応する`StoredExcitation`。不明なら`None` |
| `acquired_samples` | 解析前のfloat32／float64列が実際に残っている場合に渡す。省略時に元dtypeやADC分解能を推定しない |
| `acquisition` | 状態、完了状態、予定長、取得日時、元dtype、encoding、取得構成、理由、flags。省略時はunknown／null。全キーと型は[保存仕様§5](storage-spec.md#5-保存するrecordと親関係)に従う |
| `quality` | `{code, severity, origin, message}`の列。既知の警告を保持する。空でもSNRや非飽和を証明しない |

IRの`recording`フィールドはfloat64列であり、元の取得dtypeや機器情報を持たない。それらも保存するには、対応を明示する。次は`ir`、`raw_float32`、`output_float32`、`measurement_config`、`acquisition`が実際の処理から得られている場合の例である。

```python
from pyrir.storage import Recording, StoredExcitation, save_bundle

recording = Recording(
    samples=ir.recording,
    sample_rate_hz=measurement_config.sample_rate_hz,
    excitation=StoredExcitation(output_float32, measurement_config),
    acquired_samples=raw_float32,
    acquisition=acquisition,
)
saved = save_bundle(
    "measurement-002",
    [ir],
    recording_sources=[(ir, recording)],
    ir_wav_format="lag_zero",
)
```

この対応はオブジェクトの同一性で指定する。IRの親閉包にない対象、重複指定、録音のfs・標本値の不一致は拒否する。元取得列はfloat64解析列と正確に対応している必要がある。元の列を失った場合は、推測でfloat32列を作って`acquired_samples`へ入れない。対応を省略したIRも保存できるが、取得情報はunknownとして残る。

保存境界の配列は通常の`numpy.ndarray`を使う。マスク付き配列や独自subclassの意味を、通常の標本列へ黙って落として保存しない。raw-onlyでは1次元のfloat32／float64を保持できるが、IRに結び付ける解析列はfloat64とする。

`RecordMetadata`の`provenance`は`origin`、`processed_at`、`software`、`source_bundle_id`、`source_record_id`の固定キーを持つ。例えば説明用合成データなら`origin="synthetic"`、日時・処理環境が不明なら該当値は`None`とする。保存時の環境`manifest.producer`や`created_at`は自動記録するが、過去の処理日時・測定日時として流用しない。未知のrevisionやlock指紋も推測で補わない。

## 4. IR WAV の内容を選ぶ

全長NPY正本は常に保持する。WAVを有効にした場合、IRごとに次のうち選んだ1種類だけを保存する。

| 設定 | P3.2の動作 | 先頭の元IR時刻・残る遅延 |
| --- | --- | --- |
| `"full"`（既定） | 全長`z`をfloat32 WAVへ保存 | `−D/fs`。既知の計算オフセットD、I/O遅延、音響経路の遅延を保持 |
| `"lag_zero"` | `z[D:]`をfloat32 WAVへ保存 | 未補正ラグ0。I/O遅延と音響経路の遅延を保持 |
| `"loopback_corrected"` | 未実装。対象IRのWAVを`failed`として理由を記録 | 事前ループバック遅延を引いた波形をP3.2で生成しない |

①は整数切出しであり、ピーク整列、前無音の二重控除、窓、循環移動を加えない。先行成分の確認には全長NPYを使うか、全長形式を選ぶ。主ピーク前の成分すべてを非線形歪みと判定する機能ではない。

実励振・録音・他のIRは別recordなので、それぞれのWAVも作る。窓後IRや座標補正結果を`roots`に明示すると、それらの交換用WAVも対象になる。座標補正結果のWAVは標本列を移動せず、補正した時間原点をmanifestへ記録する。これは未実装の②とは異なる処理である。

`ir_wav_formats()`は選択肢の値・ラベル・`available`・指定ヘルプ・選択できない`reason`を返す。校正を渡さない②の理由は「このオプション選択はI/O遅延の事前測定が必要です」。P3.2では参照可能な校正を渡しても②を利用可能にせず、未実装という理由を返す。このヘルパーだけで本測定との適合性や実機同期を認定しない。具体的なGUIはまだない。

WAVはIEEE float32、最近接・偶数丸め。±1を超える有限値も保持し、クリッピング、ピーク正規化、dither、再サンプリングは加えない。変換元・元区間・時間原点・丸め方法・最大絶対差・変更標本数・零丸め数・subnormal数を記録する。WAV単体ではこれらの情報を保持できないため、正本フォルダーと組にして扱う。

## 5. 正本の成功と WAV の警告を分ける

`save_bundle`が`SaveResult`を返した時点で、正本は指定先へ完成している。WAVがすべて作成できたかは`artifacts`と`warnings`を確認する。`all_wavs_written`は要求されたartifactがすべて`written`であれば真で、`wav=False`の空集合でも真となる。WAV作成を要求したかどうかは`artifacts`も合わせて確認する。

非整数fs、float32変換overflow、RIFF容量境界、書込み・検証の失敗などはWAVの診断に残す。正本・正確なmanifest・保存先への完成処理が可能なら、WAVだけの失敗で正本を捨てない。未対応の②を指定した場合も全長や①へ無断変更せず、当該WAVが未作成という警告を返す。

未取得録音には波形もWAV要求も作らず、recordの取得状態を保持する。

artifactの`status`は`written`／`failed`／`skipped`。読込み時にWAVだけが欠落・破損していれば警告付きで正常な正本を復元し、過去の保存時statusは書き換えない。原NPYの欠落・破損やmanifestの不正は読込み失敗とする。

| 例外 | 主な意味 |
| --- | --- |
| `FileExistsError` | 宛先が既存、または完成処理の直前に他処理が同名宛先を作った。既存物は変更しない |
| `StorageWriteError` | 正本の書込みや完成処理ができなかった。`staging_path`があれば一時保存先の診断に使える |
| `StorageError` | manifest・参照・配列・結果の整合が不正。部分的な成功オブジェクトは返さない |
| `StorageResourceError` | 読込み配列の資源予算を超えた。元の値を削ったり低精度化したりして回避しない |

一時保存先は同じ親の`.pyrir-pending-`で始まるフォルダーで、完成済みとして読み込まない。保存に失敗した一時物を元データへ上書きしない。入力の型・選択値自体が不正なら`TypeError`／`ValueError`も生じる。

保存前に容量も見積もり、完了後は`SaveResult.size_estimate`から参照できる。`npy_bytes`はヘッダーを含む正本配列のbyte数、`wav_bytes`は選択したWAVのヘッダー＋float32標本列の容量枠、`manifest_reserve_bytes`はmanifest上限16 MiBの保守的な余裕、`available_bytes`は確認時の空き容量、`total_bytes`は前3項目の合計である。WAVの不成立により実ファイルが作られない場合や、manifestが小さい場合は実使用量が少なくなる。同じ親の一時フォルダーを完成名へ移すため、完成処理用に正本を丸ごともう一つコピーする見積もりではない。ファイルシステムの管理領域・割当単位・他処理による容量変動までは保証しない。正本の最低必要量さえ不足する場合は失敗とし、WAV追加分だけの不足はD029に従って対象別の診断へ残す。

解析の失敗は`OperationFailure.from_exception(operation, error, inputs=..., requested_settings=...)`で値として保存できる。既知の逆設計例外の全試行・資源不足・補正の不適合を保持する。Python例外オブジェクトをpickle保存する機能ではない。未取得は`Recording(None, sample_rate_hz)`、部分取得は実際に残った列と対応する取得状態で表し、成功録音を捏造しない。

## 6. 読込みの検査と再保存

読込みでは対応schema、必須キー、JSONの有限数・重複キー、ID・親閉包・循環、固定相対パス、NPYヘッダー・dtype・shape・長さ・SHA-256を検査する。symlink／junction／reparse pointを通した正本読込みは拒否する。全配列のヘッダー・総量を先に検査し、確保予算に収まる場合だけロードする。

配列予算は`2 × Σ(固有配列payloadのbyte数)`の見積もりであり、Pythonオブジェクト・manifest・ライブラリ・OSを含むRSS全体の上限ではない。manifest 16 MiB、深さ32、record／array／artifact合計10万件、NPYヘッダー4096 byteも別に制限する。保存時の親参照の深さは128以内とする。

読込み後は、長さ・既知D・時刻式・窓・マスク・校正統計などの整合も検査する。逆設計、畳み込み、FFT、主ピーク探索を再実行して保存値を置換しない。NPY往復のビット保持と、軽量な式の整合検査に用いる浮動小数点許容値は別の規約である。検査の詳細は[保存仕様§6](storage-spec.md#6-読込時の検査とオブジェクト再構成)を参照する。

SHA-256と構造検査は破損・矛盾の検出に使う。manifestごと変更したデータの真正性や、実機測定・理論モデルの正しさを認定するものではない。

```python
loaded = load_bundle("measurement-001")
resaved = save_bundle(
    "measurement-001-with-note",
    loaded,
    notes="配置の補足を追記",
    wav=False,
)
```

`LoadedBundle`を直接渡すと、元の取得情報・不明値・全recordを保持し、新しいbundle IDと保存時環境を付ける。各recordには元bundle／recordの出自を残す。WAVは元のファイルを無検査でコピーせず、今回の`wav`／`ir_wav_format`で生成する。省略時は通常どおり`wav=True`、`ir_wav_format="full"`なので、元の保存時選択を自動継承する指定ではない。読込み結果を外部で変更せず、そのまま再保存する使い方を基本とする。

## 7. 確認範囲

保存の受入条件S01–S08は、厳密な数値・全項目・共有参照の往復、取得失敗と解析失敗、WAV選択と丸め、WAV単独失敗、移動・破損、資源上限、同名競合を対象とする。実行結果とLinux／Windowsの区別は[現在地](status.md)へ記録する。P3.2の統合・wheel試験はLinux／Windows CIで完了した。

WindowsのソフトウェアCIはWindows 11実機の録再試験ではない。実機I/O・SNR・取得タイミングの検証、②の分数標本波形移動、保存物からの再解析API／CLIはそれぞれ後続工程に残る。
