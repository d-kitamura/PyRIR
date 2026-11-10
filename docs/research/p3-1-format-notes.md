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
