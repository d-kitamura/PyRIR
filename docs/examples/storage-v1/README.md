# P3.1の小さい保存例

[manifest.json](raw-only/manifest.json)と[arrays/a_recording.npy](raw-only/arrays/a_recording.npy)は、
[保存仕様v1](../../storage-spec.md)のraw-only bundleの例である。
数値は説明用の合成8標本`[0, -0, 0.125, -0.25, 0.5, -0.125, 0.0625, 0]`。
実取得、励振、逆設計、IR推定、校正は行っていない。
取得状態はunknown、励振への参照はnull、その理由もJSONに残す。

公称fsを意図的に48000.5 Hzとし、正本では保持できるが、整数レートのWAVへは無断で丸めない例とした。
2026-11-11にWAVの既定をonへ改訂した後は、この例はP30を明示offとして正本だけを保存する場合に相当する。例の元JSON・NPYは変更していない。
配列はfloat64、64 byteのpayload、NPY v1.0のヘッダー込み192 byte。
負の零も保持する。producerはこの例を書き出した環境、processed_atは合成列の作成時刻であり、captured_atは未取得なのでnull。

以下は標準JSON/NumPyで形式を読むための短い例。製品loaderではなく、不正ファイル検査・参照再構成・メモリ制限を実装しているわけではない。
リポジトリのルートから実行する。

```python
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

folder = Path("docs/examples/storage-v1/raw-only")
manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
descriptor = manifest["arrays"][0]
path = folder / descriptor["path"]
assert sha256(path.read_bytes()).hexdigest() == descriptor["sha256"]
values = np.load(path, allow_pickle=False, max_header_size=4096)
assert values.dtype.str == "<f8"
assert list(values.shape) == descriptor["shape"] == [8]
assert values.nbytes == descriptor["nbytes"] == 64
assert np.signbit(values[1])
print(values)
```

JSONの版・root参照・型・NPYヘッダー・長さ・hashと、上記既知値のビット一致をP3.1の文書例として確認した。
複雑な解析・校正bundleの製品往復はP3.2のS02で試験する。完全なJSON Schema validatorや保存APIをこの例から提供したとは扱わない。
