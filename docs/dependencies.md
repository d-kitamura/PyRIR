# Python環境・依存関係と更新方法（P2.1〜P2.5）

更新: 2026-11-10。対象はオフライン数値コアと任意の静的グラフ描画。
標準の`pyproject.toml`、venv、pipを使い、依存版・配布ファイルのハッシュを保存する。
現時点の採用・比較理由はD013、実施した確認の結果は[現在地](status.md)を参照する。
本プロジェクトをPyPIへ公開する設定や、公開配布用LICENSEの選定は行わない。
P2.5の遅延推定・校正・補正は既存のNumPy/SciPyと標準ライブラリを使用し、依存版とlockを変更していない。

## 1. 対象のPythonとOS

初期の対応範囲は**CPython 3.12系、Linux / Windowsのx64**とする。`requires-python`は`>=3.12,<3.13`。
将来、別のPython系統やアーキテクチャを追加する際は、wheelの有無・依存解決・テストを確認して範囲を広げる。

| 用途 | 今回の構成 | 意味・限界 |
| --- | --- | --- |
| クラウド開発 | Linux x64、Python 3.12.14 | P1の数学プローブで使った系統を維持する。P2ではプロジェクト用venvへ依存を入れる |
| Linux CI | `ubuntu-24.04`、Python 3.12.14 | 数値コア・静的描画・パッケージのソフトウェア試験 |
| Windows CI | `windows-2025`、Python 3.12.10 | Windows Server上のソフトウェア試験。Windows 11実機録再の代替ではない |

`actions/python-versions`の[公開manifest](https://raw.githubusercontent.com/actions/python-versions/main/versions-manifest.json)で、3.12.14にはLinux x64、3.12.10にはWindows x64の配布を確認した。確認時点で3.12.11以降のWindows配布は掲載されていなかったため、Windowsへ3.12.14を要求しない。
これはCI用Python配布の確認であり、PyRIRのWindows試験合格を表すものではない。
実行時にはPython・依存の実バージョンを記録し、OS・Pythonパッチ・ネイティブ数値ライブラリの差による最終桁の違いと、アルゴリズムの許容誤差を区別する。

## 2. 採用した直接依存

以下の版はPyPIの当該版メタデータで実在・Python条件・配布ファイルを確認した。
既存の数学プローブと同じNumPy/SciPyを起点にし、測定用I/OやGUIの依存は、その機能を導入する工程で追加する。

| 区分 | パッケージ・版 | 用途・選定理由 | 本体のライセンス / 参照 |
| --- | --- | --- | --- |
| 実行 | NumPy 2.3.5 | 配列・型・基本数値処理。科学技術Pythonの標準的基盤 | BSD-3-Clause / [PyPI](https://pypi.org/pypi/numpy/2.3.5/json) |
| 実行 | SciPy 1.17.0 | 後続工程のFFT・畳み込み・信号処理・最適化。P1の確認環境と揃える | BSD-3-Clause / [PyPI](https://pypi.org/pypi/scipy/1.17.0/json) |
| 任意の描画 | Matplotlib 3.10.8 | 科学技術分野で広く使われる時間・周波数グラフ。`plot` extraとして採用 | PSFライセンスを基にしたMatplotlibライセンス / [PyPI](https://pypi.org/pypi/matplotlib/3.10.8/json) |
| 開発 | pytest 9.2.0 | 仕様の境界条件・独立した期待値・失敗経路を検証 | MIT / [PyPI](https://pypi.org/pypi/pytest/9.2.0/json) |
| 開発 | Ruff 0.17.4 | 静的検査と整形。既存開発環境の版を維持 | MIT / [PyPI](https://pypi.org/pypi/ruff/0.17.4/json) |
| 開発 | build 1.6.1 | 標準のビルドフロントエンド | MIT / [PyPI](https://pypi.org/pypi/build/1.6.1/json) |
| ビルド・開発 | setuptools 84.2.1 | `pyproject.toml`からパッケージとeditable環境を構築 | MIT / [PyPI](https://pypi.org/pypi/setuptools/84.2.1/json) |
| ロック更新時のみ | uv 0.13.5 | OS依存のmarkerを含む依存解決とハッシュ付きrequirements生成 | MIT OR Apache-2.0 / [PyPI](https://pypi.org/pypi/uv/0.13.5/json) |

NumPy/SciPyはPython `>=3.11`、Matplotlib/pytestは`>=3.10`、Ruffは`>=3.7`、build/setuptoolsは`>=3.10`、uvは`>=3.8`を宣言している。
SciPy 1.17.0の通常のNumPy依存は`>=1.26.4,<2.7`で、採用する2.3.5はこの範囲に入る。ライブラリ側がより広いPythonを受け付けても、PyRIRの確認範囲が自動で広がるわけではない。
Matplotlib 3.10.8のNumPy依存は`>=1.23`で、数値コアのNumPy/SciPyを更新せずに導入できる。

P2.4では保存・共有できる静的な科学技術グラフが目的なので、Matplotlibを選ぶ。
Plotlyのブラウザ上の対話機能や、Qt等のGUIフレームワークはこの工程では必要としない。
GUIの採用判断は後続工程で行い、Matplotlibの導入をGUIフレームワークの選定と混同しない。
数値解析のみの利用では`plot` extraを省略できる。

P3.1/D028の保存正本は標準ライブラリのJSONと、既存NumPyのNPYで定義した。
2026-11-11のD028改訂で、交換用WAVは既定onのfloat32（offも可）とした。書出しは既存SciPyを第一候補とする。[形式・丸めの限定確認](research/p3-1-format-notes.md)を実施したが、製品の保存・読込・Windows試験はP3.2で行う。
この仕様段階で新しいライブラリを追加したり、依存版・lockを変更したりしない。soundfile/libsndfileやHDF5の必要性が生じた場合は、その要件と配布負担を改めて比較する。

NumPy/SciPyにはcp312用のLinux x86_64とWindows amd64 wheelが掲載されている。pytest/build/setuptoolsは汎用wheel、RuffにはWindows amd64 wheelがある。
例えば、PyPIに掲載されたWindowsファイルとSHA-256は次のとおり。

```text
numpy-2.3.5-cp312-cp312-win_amd64.whl
86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa

scipy-1.17.0-cp312-cp312-win_amd64.whl
0937a0b0d8d593a198cededd4c439a0ea216a3f36653901ea1f3e4be949056f8

matplotlib-3.10.8-cp312-cp312-win_amd64.whl
dd80ecb295460a5d9d260df63c43f4afbdd832d725a531f008dad1664f458adf
```

上記は公開メタデータの確認記録。実際に導入を許可するハッシュはリポジトリのlockを正本とする。
推移依存もlockに固定し、例えばpytest/buildがWindowsで要求する`colorama`をOS条件付きで保持する。
PyPIメタデータにある`test`・`doc`等のextrasを、SciPyの通常実行依存として追加しない。

MatplotlibのLinux用`matplotlib-3.10.8-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl`も確認した。
SHA-256は`3ab4aabc72de4ff77b3ec33a6d78a68227bf1123465887f9905ba79184a1cc04`。
Linuxではハッシュ照合付きwheel導入、`pip check`、AggでのPNG生成を確認した。
Windowsについては描画lock全体のcp312/amd64用wheel取得とハッシュ照合、Matplotlib wheel内のメタデータを確認した。これはWindows上の実行試験とは区別する。

P2.4で新たに加えた推移依存は以下。版はlockを正本とし、ライセンス欄は導入したwheelのメタデータ・通知を参照した。
既存の開発lockにあった12パッケージの版・OS条件は維持した。

| パッケージ・版 | 本体のライセンス |
| --- | --- |
| contourpy 1.4.0 | BSD-3-Clause |
| cycler 0.12.1 | BSD-3-Clause |
| fonttools 4.68.0 | MIT |
| kiwisolver 1.5.1 | BSD-3-Clause |
| Pillow 13.0.0 | MIT-CMU |
| pyparsing 3.3.3 | MIT |
| python-dateutil 4.0.0 | BSD-3-Clause |
| tzdata 2026.6 | Apache-2.0 |

`packaging`は既存の開発依存26.3を描画lockにも保持する。`tzdata`はpython-dateutilの依存として導入される。

## 3. 管理方法の比較と採用

| 選択肢 | 利点 | 今回の判断 |
| --- | --- | --- |
| **venv/pip＋uvで生成するハッシュ付きrequirements** | 通常の導入は標準的なpipで済む。universal解決でWindows専用依存も残せる | 採用。uvは保守時の生成ツールとして固定し、利用者の実行依存にしない |
| uvを全利用者の環境・lock管理に使用 | `uv sync`等で手順を統一できる | 今回は選ばない。利用者の導入に追加ツールを要求せず、venv/pipを基本にする |
| pip-toolsでOS別のlockを生成 | pipと同じ環境を基に解決し、各OSの依存を明示できる | 比較候補。Linuxだけで生成するとWindows専用依存を落とし得るため、OS別生成・確認の管理が必要 |

比較時に[pip-tools 7.6.2](https://pypi.org/pypi/pip-tools/7.6.2/json)の存在とBSD-3-Clauseの宣言を確認したが、採用依存へは追加しない。
採用したuv 0.13.5では`pip compile`の`--universal`、`--generate-hashes`、`--no-strip-markers`を確認した。
universal lockの生成は、全OS・全アーキテクチャでPyRIRを試験済みという意味ではない。

| ファイル | 役割 |
| --- | --- |
| [pyproject.toml](../pyproject.toml) | パッケージ情報、Python範囲、直接依存・任意の描画依存・開発依存、ビルド方式、検査設定 |
| [requirements.lock](../requirements.lock) | 数値コアの実行依存とその推移依存の版・ハッシュ。P2.4では変更なし |
| [requirements-plot.lock](../requirements-plot.lock) | 数値コアと任意の描画依存、その推移依存の版・ハッシュ |
| [requirements-dev.lock](../requirements-dev.lock) | 数値コア・描画を含む開発・ビルド依存とその推移依存の版・ハッシュ |

lockは外部依存の記録で、PyRIR自身のソースをPyPIから取得する指定ではない。
第三者依存はwheelだけから導入し、利用できるwheelがない構成では黙ってソースビルドへ切り替えない。
この方針は、独自の科学技術ライブラリのコンパイル環境を初期条件に加えないためである。

## 4. 開発環境の導入

リポジトリのルートで実行する。既存の環境を流用せず、Python 3.12のプロジェクト用`.venv`を作る。
有効化スクリプトに依存せず、使うPythonをパスで指定する。

Linux:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
.venv/bin/python -m pip install --no-deps --no-build-isolation -e .
.venv/bin/python -m pip check
.venv/bin/python -m pytest
```

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe -m pytest
```

先にlockの依存を導入し、その後でローカルのPyRIRをeditableとして導入する。
`--no-deps --no-build-isolation`により、この二段目で別の依存版やビルド用setuptoolsを取り直さない。必要なビルドバックエンドは開発lockに含める。
editableはソースの変更をそのまま読み込む開発方式。配布物の確認は、別途ビルドしたwheelを導入して行う。
実行専用の環境では`requirements.lock`が外部依存を定めるが、それだけではPyRIR本体の導入は完了しない。将来の配布手順と開発用editableを混同しない。
描画も使う実行環境では、代わりに`requirements-plot.lock`を使う。
いずれも`pip install --require-hashes --only-binary=:all: -r <lockファイル>`で外部依存を導入した後、ローカルでビルドしたPyRIRのwheelを`pip install --no-deps <wheelファイル>`で導入する。
開発lockは描画依存も含むため、開発者やCIは別途描画lockを追加導入する必要がない。

ホームディレクトリへ書き込めないクラウド環境では、導入・描画の前に書き込み可能なキャッシュ先を設定する。
以下は今回の`/workspace`環境用の例で、一般のWindows利用者にこのパスを要求するものではない。

```sh
export PIP_CACHE_DIR=/workspace/.cache/pip
export UV_CACHE_DIR=/workspace/.cache/uv
export MPLCONFIGDIR=/workspace/.cache/matplotlib
export XDG_CACHE_HOME=/workspace/.cache
```

`MPLCONFIGDIR`はMatplotlibの設定・フォントキャッシュ、`XDG_CACHE_HOME`はLinuxのfontconfig等のキャッシュ先を定める。

## 5. lockの更新と確認

更新は必要な依存を明示して行い、通常の導入時に最新へ自動更新しない。
直接依存の変更を`pyproject.toml`へ記録し、uv **0.13.5**で3つのlockを生成する。
`uv --version`で版を確認した上で、リポジトリルートから実行する。

```sh
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes --no-strip-markers --index-url https://pypi.org/simple --output-file requirements.lock
uv pip compile pyproject.toml --extra dev --extra plot --universal --python-version 3.12 --generate-hashes --no-strip-markers --index-url https://pypi.org/simple --output-file requirements-dev.lock
uv pip compile pyproject.toml --extra plot --constraint requirements-dev.lock --universal --python-version 3.12 --generate-hashes --no-strip-markers --index-url https://pypi.org/simple --output-file requirements-plot.lock
```

描画lockを最後に生成し、開発lockを制約にして共有する依存版を揃える。
既存lockがあると、その版を維持して解決する。特定の推移依存を更新する場合は`--upgrade-package PACKAGE`等を明示し、変更理由と差分をレビューする。無関係な全依存の更新を通常の変更へ混ぜない。
生成後はLinux/Windowsでハッシュ付き導入、`pip check`、テスト、静的検査、パッケージビルド・wheel導入を確認する。
lockの版と`pyproject.toml`の直接依存、Windows専用markerが一致することも確認し、成功したOS・Python版を残す。
科学計算依存を変える場合は、影響する数値基準・独立期待値で再検証し、過去の実機成功を新しい版へ無条件に転用しない。

## 6. 利用条件と後続工程

ライセンス表は各プロジェクト本体の宣言を示す。NumPy/SciPyの配布メタデータには、OpenBLAS（BSD-3-Clause）、LAPACK（BSD-3-Clause-Open-MPI）、GCC runtime（GPL-3.0-or-later WITH GCC-exception-3.1）、libquadmath（LGPL-2.1-or-later）等の別通知も含まれる。
全ファイルを本体のBSDライセンス一種類だけで説明せず、実際に配布するOS別バイナリの通知を保持する。
Matplotlibの通知には同梱フォント等の別ライセンスも含まれる。fonttoolsにも外部フォントの通知があるため、本体ライセンス欄だけを配布時の通知一覧に転用しない。
今回は通常の依存導入と数値コア・描画の選定まで。exeへの同梱ファイル・通知・配布条件の確認はP8で行う。

MatplotlibはP2.4で任意の描画依存に追加した。sounddevice/PortAudio、soundfile/libsndfile、GUI、PyInstallerは後続工程で選定する。
各導入工程で採用版・wheel・利用条件・Windowsでの動作を確認し、[パラメータガイド](parameter-guide.md)や対応表への影響も記録する。
