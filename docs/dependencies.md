# Python環境・依存関係と更新方法

2026-12-25 更新。数値コア・描画・音声・GUIのソース版と[Windowsテスト版](#windows-bundle)を対象とする。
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
| 任意の音声照会・取得 | sounddevice 0.5.6 | NumPy配列とPortAudioを接続する`audio` extra。P4.1は列挙・設定照会・未開始open確認まで | MIT / [PyPI](https://pypi.org/pypi/sounddevice/0.5.6/json) |
| 任意の描画 | Matplotlib 3.10.8 | 科学技術分野で広く使われる時間・周波数グラフ。`plot` extraとして採用 | PSFライセンスを基にしたMatplotlibライセンス / [PyPI](https://pypi.org/pypi/matplotlib/3.10.8/json) |
| 任意のGUI | PySide6-Essentials 6.12.0 | Qt Widgetsによる画面・キーボード操作とMatplotlibのQtキャンバス | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only / [PyPI](https://pypi.org/pypi/PySide6-Essentials/6.12.0/json) |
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
P7.1で選んだPySide6 Widgetsを、P7.2で任意の`gui`依存に加えた。[D017](decisions.md#d017-gui)

P7.1のオフライン画面見本にはNoto Sans CJK JP 2.004のRegular／Boldを、見本に使う文字を収録したWOFF2として埋め込んだ。HTMLの `font-license` に著作権表示、SIL Open Font License 1.1の全文と再生成手順がある。[見本の原本](design/p7-1-preview.html)

P7.2のWindows GUIはPCにインストールされたメイリオを優先する。メイリオがない環境には、日本語・英数字の判読性に配慮したBIZ UDPゴシック（Regular 1.051）を同梱する。配布するwheelには上流のフォント、出典、SHA-256とSIL Open Font License 1.1の全文を収録する。[フォントの出典](../src/pyrir/gui/assets/BIZUDPGothic-source.txt)／[利用条件](../src/pyrir/gui/assets/BIZUDPGothic-OFL.txt)

数値解析のみの利用では`plot`・`audio`・`gui` extraを省略できる。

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

### 2.1 P4.1の音声バックエンド

sounddevice **0.5.6**を任意の`audio`依存として採用した。既存のNumPy配列と接続しやすく、PortAudioのhost API・デバイス・形式照会を共通のPython APIで扱えることが理由である。同じPortAudioを使うPyAudioも候補だが、今回必要なNumPy接続・公開の照会機能を別のラッパーで重複実装する利点が小さいため追加しない。sounddeviceを音響研究全体の唯一の標準とは位置付けない。

Python条件はsounddeviceが`>=3.7`、cffiが`>=3.10`、pycparserが`>=3.11`で、採用するCPython 3.12に対応する。PyRIRの数値コア・保存・再解析をimportするだけではsounddeviceを読み込まず、機器照会の明示呼出しで初めて初期化する。

| 新しい推移依存 | 用途 | 本体のライセンス / 確認元 |
| --- | --- | --- |
| cffi 2.1.1 | PythonからPortAudioのC APIへ接続 | MIT-0 / [PyPI](https://pypi.org/pypi/cffi/2.1.1/json)・Windows wheel METADATA/LICENSE |
| pycparser 3.12 | CPythonでcffiが要求するC宣言の解析 | BSD-3-Clause / [PyPI](https://pypi.org/pypi/pycparser/3.12/json)・wheel METADATA/LICENSE |

既存の直接・推移依存の版は維持した。開発lockに上記2件とsounddeviceだけを追加し、実行専用の`requirements-audio.lock`を開発lockの制約で生成する。数値コアと描画のlockは変更しない。
Windows amd64向けのCPython 3.12用audio lock全体を、`pip download --require-hashes --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312`で取得してハッシュ照合した。これはWindows上で実行したという意味ではない。主な新しいwheelは以下のとおり。

```text
sounddevice-0.5.6-py3-none-win_amd64.whl
7f4162f514f007b0bf25a3ccfed3f1705bc2ec311888a90232729eec4f57a4f4

cffi-2.1.1-cp312-cp312-win_amd64.whl
f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a
```

Windowsのpip wheelにはASIOあり／なしのPortAudio DLLが同梱される。ASIOを使う場合はsounddeviceの最初のimportより前に`SD_ENABLE_ASIO`を設定する必要があり、PyRIRの明示オプションで扱う。環境変数は値ではなく存在による判定なので、`0`も無効化を意味しない。PATH上の独自PortAudioやconda由来の導入では同じDLLとは限らず、実際の版・host APIを照会する。DLLが読めることと、対象メーカーのASIOドライバが導入済みで使えることは別である。

Linuxの汎用wheelにはPortAudio本体が含まれず、Debian/Ubuntuでは`libportaudio2`等が別途必要になる。CIはUbuntuのOSパッケージとして導入し、Windowsは同梱DLLを使う。CIの音声smokeは版・host API・デバイスの列挙だけで、ストリームを開いたり開始したりしない。WindowsはASIO有効化の別プロセスでも同じ確認を行い、機器が0台でもそれだけで失敗にしない。

公開資料・DLLの版／由来・形式照会の限界は[音声バックエンド調査](research/p4-1-audio-sources.md)を参照する。ソフトウェアと実機の確認結果は[現在地](status.md)へ分けて記録する。

### 2.2 P7.2のGUI

Qt Core・Gui・WidgetsとMatplotlibのQtキャンバスを使うため、`PySide6-Essentials`を採用した。`gui`には測定時に使うsounddeviceと、結果表示に使うMatplotlibを既存の固定版で含める。新しい推移依存はPythonとQtを接続する`shiboken6==6.12.0`だけ。両パッケージのPython条件は`>=3.10,<3.16`で、CPython 3.12に対応する。ライセンスの表記は両wheelのMETADATAで確認した。P8で配布する場合は同梱するQtライブラリ・プラグインごとに通知と利用条件も確認する。[shiboken6](https://pypi.org/pypi/shiboken6/6.12.0/json)／[Qt for Pythonの利用条件](https://doc.qt.io/qtforpython-6/licenses.html)

Windows x64向けのGUI依存一式をCPython 3.12指定で取得し、lockのハッシュを照合した。Qtのwheelは安定ABIを使うため、ファイル名に`cp310-abi3`と付く。Linux x64ではGUI lockから導入したQtで標準ウィジェットを表示できた。CIのGUI試験は2つのOSで`offscreen`を使う。実機のモニター拡大率・ナレーター・録再経路の確認結果は[現在地](status.md)に記録する。

| Windows x64 wheel | 確認したSHA-256 |
| --- | --- |
| `pyside6_essentials-6.12.0-cp310-abi3-win_amd64.whl` | `c9a95102aa23c1f86516a30d5a9be37552d324eee7e567eb7508973f1218cb42` |
| `shiboken6-6.12.0-cp310-abi3-win_amd64.whl` | `a1906cb8116869178c64b6bab52623bbc8b4ceed7b30bfc3c9aa0f6e67f6438e` |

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
| [pyproject.toml](../pyproject.toml) | パッケージ情報、Python範囲、直接依存・任意の描画／音声／GUI依存・開発依存、ビルド方式、検査設定 |
| [requirements.lock](../requirements.lock) | 数値コアの実行依存とその推移依存の版・ハッシュ。P2.4では変更なし |
| [requirements-plot.lock](../requirements-plot.lock) | 数値コアと任意の描画依存、その推移依存の版・ハッシュ |
| [requirements-audio.lock](../requirements-audio.lock) | 数値コアと任意の音声依存、その推移依存の版・ハッシュ |
| [requirements-gui.lock](../requirements-gui.lock) | GUIの起動・結果表示・録再に使う外部依存一式の版・ハッシュ |
| [requirements-dev.lock](../requirements-dev.lock) | 数値コア・描画・音声・GUIを含む開発・ビルド依存とその推移依存の版・ハッシュ |

lockは外部依存の記録で、PyRIR自身のソースをPyPIから取得する指定ではない。
第三者依存はwheelだけから導入し、利用できるwheelがない構成では黙ってソースビルドへ切り替えない。
この方針は、独自の科学技術ライブラリのコンパイル環境を初期条件に加えないためである。

## 4. 開発環境の導入

リポジトリのルートで実行する。既存の環境を流用せず、Python 3.12のプロジェクト用`.venv`を作る。
有効化スクリプトに依存せず、使うPythonをパスで指定する。

Linux（音声照会も行う場合はOSのPortAudioランタイムが必要。Debian/Ubuntuでは管理者が`libportaudio2`を導入する）:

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
描画も使う実行環境では`requirements-plot.lock`、音声照会・取得を使う実行環境では`requirements-audio.lock`を使う。両方を使う場合は両lockを指定でき、共通依存の版は揃えている。
いずれも`pip install --require-hashes --only-binary=:all: -r <lockファイル>`で外部依存を導入した後、ローカルでビルドしたPyRIRのwheelを`pip install --no-deps <wheelファイル>`で導入する。
開発lockは描画・音声依存も含むため、開発者やCIは別途これらのlockを追加導入する必要がない。Python依存の導入と、PortAudio本体・メーカー製ドライバの導入は区別する。

Windowsで既存の開発用`.venv`をP7.2へ更新する場合は、上のPowerShell手順の2〜4行目を実行する。GUIは `.\.venv\Scripts\python.exe -m pyrir gui` または `.\.venv\Scripts\pyrir-gui.exe` で起動できる。ビルド済みのwheelを実行するだけの環境なら、外部依存に `requirements-gui.lock` を選ぶ。

LinuxのGUI試験では `QT_QPA_PLATFORM=offscreen` を使う。UbuntuのCIには `libgl1`・`libegl1`・`libxkbcommon0` を導入する。LinuxデスクトップのX11で実際にウィンドウを表示する場合は、Qtのxcbプラグインが使う `libxcb-cursor0` なども必要になる。[QtのX11要件](https://doc.qt.io/qt-6/linux-requirements.html)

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
直接依存の変更を`pyproject.toml`へ記録し、uv **0.13.5**でlockを生成する。
`uv --version`で版を確認した上で、リポジトリルートから実行する。

```sh
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes --no-strip-markers --index-url https://pypi.org/simple --output-file requirements.lock
uv pip compile pyproject.toml --extra dev --extra plot --extra audio --extra gui --universal --python-version 3.12 --generate-hashes --no-strip-markers --index-url https://pypi.org/simple --output-file requirements-dev.lock
uv pip compile pyproject.toml --extra plot --constraint requirements-dev.lock --universal --python-version 3.12 --generate-hashes --no-strip-markers --index-url https://pypi.org/simple --output-file requirements-plot.lock
uv pip compile pyproject.toml --extra audio --constraint requirements-dev.lock --universal --python-version 3.12 --generate-hashes --no-strip-markers --index-url https://pypi.org/simple --output-file requirements-audio.lock
uv pip compile pyproject.toml --extra gui --constraint requirements-dev.lock --universal --python-version 3.12 --generate-hashes --no-strip-markers --index-url https://pypi.org/simple --output-file requirements-gui.lock
```

描画・音声・GUIのlockは開発lockの後に生成し、それを制約にして共有する依存版を揃える。
既存lockがあると、その版を維持して解決する。特定の推移依存を更新する場合は`--upgrade-package PACKAGE`等を明示し、変更理由と差分をレビューする。無関係な全依存の更新を通常の変更へ混ぜない。
生成後はLinux/Windowsでハッシュ付き導入、`pip check`、テスト、静的検査、パッケージビルド・wheel導入を確認する。
lockの版と`pyproject.toml`の直接依存、Windows専用markerが一致することも確認し、成功したOS・Python版を残す。
科学計算依存を変える場合は、影響する数値基準・独立期待値で再検証し、過去の実機成功を新しい版へ無条件に転用しない。

## 6. 利用条件と後続工程

ライセンス表は各プロジェクト本体の宣言を示す。NumPy/SciPyの配布メタデータには、OpenBLAS（BSD-3-Clause）、LAPACK（BSD-3-Clause-Open-MPI）、GCC runtime（GPL-3.0-or-later WITH GCC-exception-3.1）、libquadmath（LGPL-2.1-or-later）等の別通知も含まれる。
全ファイルを本体のBSDライセンス一種類だけで説明せず、実際に配布するOS別バイナリの通知を保持する。
Matplotlibの通知には同梱フォント等の別ライセンスも含まれる。fonttoolsにも外部フォントの通知があるため、本体ライセンス欄だけを配布時の通知一覧に転用しない。
Windowsテスト版での同梱ファイルと通知は以下を参照。

MatplotlibはP2.4で任意の描画依存に追加し、sounddevice/PortAudioはP4.1で音声バックエンドに選定した。GUIにはP7.2でPySide6を導入した。音声本体と同梱PortAudio/ASIO関連の通知は別に確認し、PythonパッケージのMIT宣言だけで配布バイナリ全体を説明しない。
各導入工程で採用版・wheel・利用条件・Windowsでの動作を確認し、[パラメータガイド](parameter-guide.md)や対応表への影響も記録する。

<a name="windows-bundle"></a>

## Windows x64テスト版（P8.1）

- [ビルド手順](windows-test.md#build)ではWindows版CPython 3.12 x64を使う。CIの版は3.12.10。配布先では同梱の実行環境を使う。新しい仮想環境へ[GUIの17パッケージ](../requirements-gui.lock)と[ビルド用依存](../tools/windows/requirements.lock)をwheel限定・ハッシュ必須で導入する。本体のインストール後に `pip check` で整合を確認する。
- [PyInstaller 6.22.3の設定](../tools/windows/PyRIR.spec)でGUIと録再用の子プロセスを別の実行ファイルにし、DLLを共有する。測定用の機器ドライバーは同梱しない。Windows用PortAudioは標準版とASIO対応版の64ビットDLLを同梱し、別々の子プロセスで列挙を検査する。
- [通知の収集](../tools/windows/notices.py)では、実際のインストール先からパッケージの版と通知を取得する。配布先では `licenses/THIRD-PARTY-NOTICES.txt` が一覧。CPython、NumPy・SciPyの同梱ライブラリ、Matplotlib、PyInstallerの起動部分の例外規定、Qt・PySide・Shiboken、PortAudio、BIZ UDPGothic等の通知を含む。Qtは動的に読み込み、LGPLの条件、ソースの参照先とライブラリ交換についても記載する。
- PortAudioのDLLが報告する版はV19.7.0-develで、リビジョンと使用したASIO SDKの版は特定できていない。対象はD012の個人・研究室内の試用。配布範囲を広げる場合は、ASIO関連を含むバイナリの由来・条件や、対応するソースの提供方法を改めて確認する。
- 更新時にはビルド用lockも確認し、[Windows上の展開試験](../.github/workflows/windows-test.yml)と[実機での確認](windows-test.md#checks)を行う。
