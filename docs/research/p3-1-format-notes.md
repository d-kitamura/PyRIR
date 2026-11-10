# P3.1 保存形式の資料確認と小規模確認

確認日: 2026-11-10。対象は保存**仕様**の選定であり、PyRIRの保存・読込APIの実装試験ではない。
実行環境はリポジトリの`.venv`、CPython 3.12.14、NumPy 2.3.5、SciPy 1.17.0、Linux。
新しい依存は導入していない。採用規約は[保存仕様](../storage-spec.md)を参照する。

## 1. 実際に確認した資料

今回読んだものは導入済みライブラリの公開API説明と、必要箇所の公開ソースである。
以下のWebリンクは同じAPIを調べるための入口として示し、今回Web本文を取得・照合したとは扱わない。

| 対象 | 今回の確認箇所 | 保存仕様への意味 |
| --- | --- | --- |
| NumPy `numpy.lib.format` | 導入済み`format.py`のモジュール説明: NPYの能力、型・shape・byte order、v1.0ヘッダ、object配列のpickle格納 | NPYは実数・複素数・boolを元の幅で保持できる。PyRIRでは許可する型を絞り、object配列を禁止する。NPY自身の版はPyRIRのschema版やNumPy版と別。 |
| NumPy `numpy.load` | 導入済み関数docstring: `allow_pickle=False`、`max_header_size`、戻り値、メモリマップ | pickleを有効にしない。ヘッダ上限だけでデータ全体の資源制限になるわけではなく、shape・dtype・実ファイル長も別に検査する。 |
| SciPy `scipy.io.wavfile.write` | 導入済み関数docstring: `rate: int`、dtypeによるPCM/float選択。公開ソースの`allowed_dtypes`とWAVヘッダ作成箇所 | 実装はfloat32とfloat64を受け付ける。WAVのサンプルレートは整数であり、非整数レートを許す現在の数値APIの値を黙って丸めて保存できない。 |
| Python `json.loads` / `json.dumps` | 導入済み関数docstring: `object_pairs_hook`、`parse_constant`、`allow_nan` | JSONの重複キー、非標準NaN/Infinityトークン、変換後の非有限値を明示的に拒否する必要がある。 |

資料入口:

- [NumPy 2.3 NPY形式](https://numpy.org/doc/2.3/reference/generated/numpy.lib.format.html)
- [NumPy 2.3 `load`](https://numpy.org/doc/2.3/reference/generated/numpy.load.html)
- [SciPy 1.17.0 `wavfile.write`](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.io.wavfile.write.html)
- [Python 3.12 `json`](https://docs.python.org/3.12/library/json.html)

ローカルの参照元は`.venv/lib/python3.12/site-packages/numpy/lib/format.py`、
`numpy/lib/_npyio_impl.py`、`scipy/io/wavfile.py`および実行Pythonの標準`json`モジュール。
SciPy docstringの「Common data types」の表はfloat32を例示しているが、その表だけを根拠にfloat64非対応とは判断しなかった。

## 2. BytesIOによる限定確認

ディスクの保存実装を作らず、メモリ内の小配列で次を確認した。
NPYはv1.0を明示した。浮動小数点比較で`NaN != NaN`となる影響を避け、
元と読込後の`dtype`、`shape`、配列バイト列を照合した。
float64の特殊値では、負の零、負の無限大、明示したNaN payloadを含めた。

| 確認 | 結果 |
| --- | --- |
| NPY `<f4`、4標本 | v1.0、dtype/shape/バイト列一致 |
| NPY `<f8`、3標本、`-0.0`・`-inf`・NaN payloadを含む | v1.0、dtype/shape/バイト列一致 |
| NPY `<c16`、2標本、虚部の負の零を含む | v1.0、dtype/shape/バイト列一致 |
| NPY `\|b1`、3標本 | v1.0、dtype/shape/バイト列一致 |
| WAV float32 / float64、48000 Hz、各4標本、`±2`・負の零を含む | 両型ともレート・dtype・バイト列一致。このSciPy往復では正規化・クリップされなかった |
| WAV 48000.5 Hz | 整数が必要という`struct.error`。PyRIR側で無断の整数化をすべきでないことを確認 |
| `json.dumps(..., allow_nan=False)`でNaNを書込む | `ValueError` |
| 標準`json.loads`で重複キーを読込む | 既定では後の値を採用。重複検出を別に実装する必要がある |
| 標準`json.loads('1e400')` | `inf`。非標準トークン拒否だけでなく、変換後のfinite検査が必要 |

実行した確認の再現用コード:

```python
from io import BytesIO
import json

import numpy as np
from scipy.io import wavfile

arrays = {
    "float32": np.array([0.0, -0.0, 0.1, -1.0], dtype="<f4"),
    "float64_special": np.array(
        [0x8000000000000000, 0xFFF0000000000000, 0x7FF8000000000042],
        dtype="<u8",
    ).view("<f8"),
    "complex128": np.array([complex(0.0, -0.0), complex(1.0, 2.0)], dtype="<c16"),
    "bool": np.array([False, True, False], dtype="|b1"),
}
for name, data in arrays.items():
    stream = BytesIO()
    np.lib.format.write_array(stream, data, version=(1, 0), allow_pickle=False)
    content = stream.getvalue()
    stream.seek(0)
    loaded = np.load(stream, allow_pickle=False, max_header_size=4096)
    print(
        "NPY", name, "version", tuple(content[6:8]),
        "dtype", loaded.dtype.str, "shape", loaded.shape,
        "same_bits", data.tobytes() == loaded.tobytes(),
    )

for dtype in ("<f4", "<f8"):
    data = np.array([0.0, -0.0, 2.0, -2.0], dtype=dtype)
    stream = BytesIO()
    wavfile.write(stream, 48000, data)
    stream.seek(0)
    rate, loaded = wavfile.read(stream)
    print(
        "WAV", dtype, "rate", rate, "dtype", loaded.dtype.str,
        "same_bits", data.tobytes() == loaded.tobytes(),
    )

try:
    wavfile.write(BytesIO(), 48000.5, np.array([0.0], dtype="<f4"))
except Exception as exc:
    print("WAV noninteger rate", type(exc).__name__, str(exc))
try:
    json.dumps({"value": float("nan")}, allow_nan=False)
except ValueError as exc:
    print("JSON reject NaN", type(exc).__name__)
print("JSON default duplicate", json.loads('{"a":1,"a":2}'))
print("JSON exponent_overflow", json.loads("1e400"))
```

## 3. この確認から言える範囲

非圧縮NPYは現在の公開結果が持つfloat32/float64/complex128/boolを格納でき、
JSONと組み合わせれば新しい依存を加えずに型・精度・参照関係を明示できる。
WAVは相互運用用として有用だが、整数レート、複素配列、マスク、時間原点や校正条件を含む
全結果の正本をWAV単体へ収めることはできない。

NPYが非有限値を格納できることと、測定波形や解析入力に非有限値を許すことは別である。
現在の正常な励振・録音・IRはfiniteを要し、スペクトルの零のdBや未定義位相は個別の規約を持つ。
失敗した逆設計の診断には非有限スカラーがあり得るため、JSONでは明示した状態タグで表す。

この確認は、破損検出、参照グラフの復元、同時書込み、上書き防止、大容量時のメモリ、
Windows上の公開手順、他の音響ソフトのWAV互換性、PyRIR APIの保存往復を検証したものではない。
それらは保存仕様の受入項目としてP3.2以降に残す。保存したバイト列の一致と、異なるOS・
ライブラリで再計算した浮動小数点結果の一致も別に検証する。

## 4. 仕様と文書例の照合

- 現行のdataclass 28個・フィールド出現173件（非公開の途中容器も含む）をASTで棚卸しし、[対応表](../storage-field-map.md)に名前の記載漏れがないことを確認した。項目の保存先・非保存理由は文書レビューで照合した。名前の網羅だけをserializerの正しさの証明にしない。
- [合成8標本のraw-only例](../examples/storage-v1/README.md)のJSON重複キー／非標準定数の不存在、固定トップキー・版・root／配列参照、NPY v1.0・dtype・shape・file size・nbytes・SHA-256、既知の配列payloadとのビット一致を確認した。
- 本書と形式例のPythonコードを実行し、記載結果との一致を確認した。新文書の相対リンクとMarkdown表を確認した。数値コア・lockの変更はなく、既存の大規模数値プローブは再実行していない。
- 独立レビューでWindows予約名を避けるID prefix、成功／失敗の逆設計に対応する固定基準版、保存往復と読込整合検査の丸め規約を具体化した。OS別のno-clobber公開手順と具体的な読込丸め許容値はP3.2の試験前に定義する。

P3.1は仕様・対応表・形式例・レビューを完了。完全なJSON Schema validatorやPyRIRの保存／読込APIはこの工程で追加していない。

## 5. float32 WAV併存への仕様変更と限定確認

確認日: **2026-11-11（Asia/Tokyo）**。ユーザーの提案を受け、D028を「NPYは値を厳密に保持し、交換用WAVは既定onのIEEE float32」とする。
§2のfloat64 WAV確認は当時のライブラリ機能の確認として残す。float64 WAVを初期の出力形式として採用し続ける意味ではない。
正本の型・値・解析条件は変えず、float64からfloat32への丸めはWAV派生ファイルだけに適用する。

### 5.1 表現できる振幅範囲と、有効桁の違い

導入済みNumPyの`finfo(np.float32)`とIEEE binary32の構成を照合した。
24 bitの有効仮数（通常値の暗黙の先頭bitを含む）は十進で約7桁であり、正規化数の範囲で最近接・偶数丸めを行うと相対丸め誤差の上界は`2**-24 ≈ 5.96e-8`となる。
これは丸め操作の性質であって、音響測定のSNRやFFT・逆処理全体の誤差上界ではない。
非正規化数の領域では相対精度が低下し、十分小さい非零値は零へ丸められる。

| 振幅比の定義 | `20 log10`で換算した値 |
| --- | --- |
| 最大有限値／最小正規化正数 | 約1529.23 dB |
| 最大有限値／最小非正規化正数 | 約1667.71 dB |

「1500 dB超」は表現範囲の説明として妥当だが、各標本が1500 dB相当の有効桁を持つ意味ではない。
float32 WAVを通常の波形確認・交換用に選ぶことと、厳密な再解析へNPYを使うことは両立する。
任意の後処理・極端な倍率・悪条件の計算までWAVの精度が十分と一律に認定するものではない。

### 5.2 変換とWAVの小さい確認

CPython 3.12.14 / NumPy 2.3.5 / SciPy 1.17.0、Linuxの同じ環境で次を実行した。
最近接偶数丸めの期待値は隣接するfloat32のビット列から定め、WAV読込後を**変換後のfloat32列**と照合する。
元float64列とのビット一致をWAVへ要求しない。

```python
from io import BytesIO
import math

import numpy as np
from scipy.io import wavfile

limits = np.finfo(np.float32)
print("normal_range_db", 20 * (math.log10(float(limits.max))
                                - math.log10(float(limits.tiny))))
print("including_subnormal_range_db", 20 * (math.log10(float(limits.max))
                                             - math.log10(float(limits.smallest_subnormal))))

# 1近傍の二つの中点と、最小非正規化数近傍の中点を含める。
source = np.array([
    0.0, -0.0, 1 + 2**-24, 1 + 3 * 2**-24,
    2.0, -2.0, 2**-150, 3 * 2**-150, 2**-149,
], dtype="<f8")
source_bytes = source.tobytes()
with np.errstate(under="ignore"):
    converted = source.astype("<f4")
expected_bits = np.array([
    0x00000000, 0x80000000, 0x3F800000, 0x3F800002,
    0x40000000, 0xC0000000, 0x00000000, 0x00000002, 0x00000001,
], dtype="<u4")
assert converted.tobytes() == expected_bits.tobytes()
assert source.tobytes() == source_bytes

stream = BytesIO()
wavfile.write(stream, 48000, converted)
stream.seek(0)
rate, loaded = wavfile.read(stream)
assert rate == 48000 and loaded.dtype == np.dtype("float32")
assert loaded.tobytes() == converted.tobytes()
assert np.signbit(loaded[1])
assert loaded[4] == 2.0 and loaded[5] == -2.0

promoted = converted.astype(np.float64)
print("changed_sample_count", int(np.count_nonzero(source != promoted)))
print("max_abs_error", float(np.max(np.abs(source - promoted))))
print("underflow_to_zero_count", int(np.count_nonzero((source != 0) & (converted == 0))))
print("subnormal_count", int(np.count_nonzero(
    (converted != 0) & (np.abs(converted) < limits.tiny))))

# 製品の拒否処理ではなく、非有限変換を検出する必要性の確認。
with np.errstate(over="ignore"):
    overflowed = np.array([float(limits.max) * 2], dtype="<f8").astype("<f4")
assert not np.all(np.isfinite(overflowed))
print("conversion_overflow_detected", True)
```

結果は、通常範囲約1529.232377 dB、非正規化数込み約1667.706175 dB、変更標本数4、最大絶対差`5.960464477539063e-8`、非零から零への丸め1標本、非正規化出力2標本。
負の零と±2のWAV往復は変換後のビットを保持し、元配列は不変だった。大きな有限float64から非有限float32になる例も検出した。

P3.2ではWAVの元配列ID・元dtype・出力dtype・丸め・正規化なし・変換誤差と件数をmetadataへ残す。
零への丸め・非正規化出力は診断し、非有限への変換は成功書出しとして扱わない。±1へ切り詰めたり、成功させるためにピーク正規化したりしない。
この確認は標準ライブラリの小規模な変換・メモリ内WAV往復であり、既定onの製品API、metadata保存、全ファイルの一括公開、Windowsや他アプリとの互換性は未実装・未検証である。
