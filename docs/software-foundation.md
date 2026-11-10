# P2.1 — パッケージ・設定・配列の実装規約

更新: 2026-11-10。P2.1で、インストール可能な`pyrir`パッケージ、設定の検査、数値コアへ渡す配列の境界を実装した。
P2.2で[励振生成](excitation-generation.md)、P2.3で[逆フィルタ設計・IR推定](inverse-estimation.md)、P2.4で[切出し・窓・時間/周波数解析と静的な図](response-analysis.md)、P2.5で[主ピーク推定・暫定校正・座標補正](delay-estimation.md)を追加した。音声取得・GUIは後続工程。設定を作成したりパッケージをimportしたりしても録再は始まらない。
導入・依存固定・対応するPythonの条件は[依存関係と開発環境](dependencies.md)、測定上の選び方は[設定ガイド](parameter-guide.md)を参照する。

## 1. コードを読む順序

| ファイル | 役割と確認する点 |
| --- | --- |
| [pyproject.toml](../pyproject.toml) | パッケージ名・Python・直接依存、build backend、pytestとRuffの設定 |
| [src/pyrir/__init__.py](../src/pyrir/__init__.py) | パッケージの範囲。importだけで設定選択・録再を行わない |
| [src/pyrir/config.py](../src/pyrir/config.py) | 既定値、単位、丸め、数値の成立条件。機器対応の判定とは分ける |
| [src/pyrir/arrays.py](../src/pyrir/arrays.py) | 1次元・型・有限値の検査と、原配列から独立したコピー |
| [tests/test_config.py](../tests/test_config.py) | 既定値、半標本丸め、帯域・フェード、異常値、変更時の再検査 |
| [tests/test_arrays.py](../tests/test_arrays.py) | 配列の値・形状・所有関係、実出力からの参照、異常入力 |
| [src/pyrir/windowing.py](../src/pyrir/windowing.py) / [src/pyrir/analysis.py](../src/pyrir/analysis.py) | 未加工IRを保持する切出し・対称窓と、時間原点・尺度を保つ周波数応答 |
| [tests/test_analysis_config.py](../tests/test_analysis_config.py) | P2.4の整数ラグ・窓・FFT・位相閾値の設定境界 |
| [src/pyrir/delay.py](../src/pyrir/delay.py) / [src/pyrir/_sinc.py](../src/pyrir/_sinc.py) | 全長有限sincによる主ピーク、探索範囲・候補・未確定理由 |
| [src/pyrir/calibration.py](../src/pyrir/calibration.py) / [src/pyrir/correction.py](../src/pyrir/correction.py) | 全試行と宣言条件を保持する暫定校正、原波形を動かさない時間・位相補正 |

`src/`配下のコードをパッケージとしてインストールして使用する。研究用の`docs/research/`スクリプトを製品APIへそのまま取り込まない。
英語の識別子に単位を含め、日本語のdocstringとコメントで前提・式・判断理由を説明する。D013/D014の選定経緯は[Decisions](decisions.md)に記録する。
型注釈と`py.typed`は型情報を示すものであり、実行時の検査を置き換えるものではない。

## 2. 設定クラスと単位

設定は標準ライブラリの`dataclass`を使う。公開クラスはキーワード引数で構築し、構築後の属性を書き換えない`frozen=True`の設定とする。
変更時は`dataclasses.replace`等で別の設定を作り、全条件を再検査する。過去の測定に使った設定を後から変更する操作とは分ける。

| クラス | 実装した内容 | この設定クラスでは行わない処理 |
| --- | --- | --- |
| `MeasurementConfig` | Hz・秒・peak dBFSの要求値、帯域の順序、振幅上限、標本数とフェード条件 | スイープの生成、デバイスが受け付けるレートの照会 |
| `SampleCounts` | 有音・前後無音・前後フェードの整数長と合計標本数 | 配列確保、取得、保存スキーマの作成 |
| `InverseConfig` | `regularization_alpha`と`memory_budget_bytes` | 実波形からのλ、M/G/Dの決定、作業メモリ見積もり、逆設計の合格判定 |
| `DelayConfig` | 未補正の配列ラグによる探索下限・上限[s] | IR内の探索範囲・近傍の検査、主ピークの推定、補正 |
| `CalibrationConfig` | 事前ループバック回数。既定5回、正整数 | 反復実行、中央値等の集計、校正の適合状態の判定 |
| `IRWindowConfig` | `start_lag_samples` / `stop_lag_samples`の整数・半開区間、`taper_alpha`の有限な0〜1。既定は全長・矩形 | 原IRの長さに対する範囲検査・窓適用・時間座標の作成は`prepare_impulse_response`で行う |
| `SpectrumConfig` | `fft_length`の任意指定と正整数、`phase_min_magnitude`の有限な非負値。既定は自動FFT長・閾値0 | 保持列より短いFFTの拒否・応答計算・位相と帯域のマスク作成は`frequency_response`で行う |

各利用者設定と実装属性の対応は[設定ガイド§1.1](parameter-guide.md#11-p21で実装した設定との対応)に示す。
`MeasurementConfig`の実数設定は、`numbers.Real`に当てはまる数値を受け取り、Pythonの`float`へ揃える。真偽値・文字列・複素数を暗黙に数値化しない。
整数設定は`numbers.Integral`を受け取り、真偽値や`5.0`を回数・byte数へ自動変換しない。
型の不適合は`TypeError`、非有限値・範囲・項目間の条件違反は`ValueError`とし、設定を黙って修正しない。

P2.4の切出し端点は秒数の丸めではなく、既知Dを除いた符号付き整数ラグで指定する。省略した端点は元IRの端とし、指定した両端は`start<stop`を要求する。型のboolや実数値`5.0`を標本添字へ変換しない。
窓・周波数解析の配列は独立した読取専用のfloat64/complex128/boolで、元IRと設定への参照も保持する。応答の厳密な零に対する−∞ dB、未定義位相のNaNは、有限入力の検査とは別の明示した表示規約である。

P2.5では`DelayConfig`の秒単位の探索境界を、実数ラグとして全長IRの範囲と交差させる。未確定結果の採用遅延は`None`とし、0秒を失敗の代用にしない。`CalibrationConfig.repetitions`は事前取得の予定数で、集計で有効値を切り詰める上限ではない。5回という安定性評価の下限も、予定数に合わせて変更しない。
取得条件は`AcquisitionContext`の不変スナップショットに明示し、必須キー・非空文字列・一意IDを検査する。値の一致は実機検証の代替ではない。校正の状態・適合理由と補正結果の参照関係は[遅延API](delay-estimation.md)に記載する。

周波数の条件は`0 < start < passband_start < passband_stop < stop < sample_rate_hz/2`。
レベルは有限かつ0 dBFS以下で、公称振幅上限は`amplitude = 10**(output_level_dbfs/20)`とする。
この計算がfloat64相当の`float`で0へunderflowする設定は拒否する。一方、実際に生成・フェード・float32化した励振が非ゼロかどうかは設定だけでは分からず、P2.2の実波形と配列境界で改めて確認する。
このレベルの規約は音圧の校正や、生成波形の実peakの正規化ではない。

## 3. 秒数・標本数・フェード

要求時間は`MeasurementConfig`へ秒で保持する。`sample_counts()`はその時間を標本数へ変換し、検査した`SampleCounts`を返す。
このメソッドは波形配列を作らず、録音を開始しない。

```text
Ns    = floor(sweep_duration_s × sample_rate_hz + 1/2)
Npre  = floor(pre_silence_s × sample_rate_hz + 1/2)
Npost = floor(post_silence_s × sample_rate_hz + 1/2)
Fin / Foutも同じ規則で変換
Nx = Ns + Npre + Npost
```

丸めは半標本を切り上げる。Pythonの`round`による偶数丸めを使わない。
実装では積の整数部と小数部に分けて評価し、大きな整数へ`0.5`を加算したときの浮動小数点丸めによる1標本の増加も避ける。
これは有限精度で受け取った要求値と積に対する規約であり、十進文字列の任意精度演算を導入したものではない。

- 要求秒数は非負、有音スイープは整数化後に2標本以上。
- フェードは整数化後に0または2標本以上で、`Fin+Fout<=Ns`。1標本ではフェード式の分母が0になるため拒否する。
- 無音0・フェード0は許容する。診断用区間の不足や波形端点の影響は、後の診断・信号生成で区別する。
- 各長さと`Nx`は`sys.maxsize`以下とする。これはプラットフォームの標本添字の表現上限で、実メモリ・処理時間・逆設計の成立を保証する上限ではない。
- 要求時間と、整数化後の実区間長`Ns/fs`等を区別する。P3の保存スキーマは今後定義する。

フェードはスイープ内の標本へ掛けるため、`total_samples`へ追加しない。F標本の区間長`F/fs`と、最初と最後の間隔`(F−1)/fs`も区別する。

## 4. 小さなレビュー例

以下はインストール後に設定と標本数だけを確認する例であり、音は出さない。

```python
from dataclasses import replace

from pyrir.config import MeasurementConfig

config = MeasurementConfig()
counts = config.sample_counts()
print(counts.sweep_samples)  # 480000: 48 kHz × 10秒
print(counts.total_samples)  # 720000: 前1秒＋有音10秒＋後4秒
print(config.amplitude)  # 0.1: 公称−20 dBFS

shorter = replace(config, sweep_duration_s=6.0)
print(shorter.sample_counts().sweep_samples)  # 288000
print(shorter.sample_counts().total_samples)  # 528000
print(config.sweep_duration_s)  # 元の設定は10.0秒のまま
```

`replace(config, sample_rate_hz=32000)`は既定の上端20 kHzがNyquistを超えるため`ValueError`になる。
周波数帯域も明示して整合させる必要があり、アプリが黙って帯域やレートを変更することはない。

## 5. 配列の境界

[P1.2](sweep-inverse-spec.md)のx/y/q/zは1次元の実数列として扱う。数値コア境界の実装はCPU上の素の`numpy.ndarray`を受け取り、返す配列はnative byte orderのC連続float64とする。
`MaskedArray`・`memmap`等の派生型や、GPU配列・Pythonのlistを暗黙に変換しない。マスクや別の格納・実行規約を捨てないため、呼出し側が意味を確認して明示変換する。

| 関数 | 入力の条件 | 出力と保存する性質 |
| --- | --- | --- |
| `to_analysis_samples(samples, *, name="samples")` | 素のndarray、float32またはfloat64、形状`(N,)`、N>0、全値有限 | 独立したfloat64コピー。ゼロ列・符号・長さ・1 FSを超える録音値も保持する |
| `excitation_reference(output_samples)` | 上記のうちfloat32だけ。実出力の値が`[-1,1]`FS内で非ゼロ | 量子化済みの出力を正確にfloat64へ昇格した参照x。前後のゼロも保持する |

入力のbyte order、非連続スライス、読取専用配列は受け付け、出力と入力のメモリは共有しない。出力を変更しても元の配列へ波及しない。
形状`(N,1)`や`(N,channels)`をflattenしない。取得層が明示的にチャンネルを選択してから渡す。
整数PCM、float16、複素数、object、boolの配列を受理しない。PCMからFSへの換算は保存・取得層で形式の意味とともに行う。

原配列の書換え、DC減算、ピーク正規化、クリッピング値の切詰め、無音の削除、時間整列は行わない。
`to_analysis_samples`の成功は取得成功の判定ではなく、ゼロ録音・飽和候補等の診断は後続の機能で扱う。
`excitation_reference`は機器へ渡すデジタル配列に対する検査であり、実際のDAC出力やOS内部の変換を測定する関数ではない。
両関数とも型の不適合は`TypeError`、形状・空列・非有限値等は`ValueError`とする。メモリ確保失敗時に低精度や部分コピーへ自動切替しない。

## 6. 後続工程との境界

P2.1のテストは設定と配列境界の検証であり、P1で定義したIR精度の達成やWindows実機録再の確認ではない。Linux/WindowsのソフトウェアCIも、物理機器の試験とは分けて記録する。
実行コマンドと環境の再現は[依存関係](dependencies.md)、実施済み・未実施の最新状態は[現在地](status.md)を参照する。

- P2.2（実装済み）: [励振生成](excitation-generation.md)で、設定からESS・フェード・実出力波形を生成し、実波形の条件を検査する。
- P2.3（実装済み）: [有限逆FIRとIR推定](inverse-estimation.md)で、完全な線形畳み込み、実効カーネル、数値基準と資源見積もりを実装した。
- P2.4（実装済み）: [切出し・窓と応答解析](response-analysis.md)で、派生IR、時間原点を保つ複素周波数応答、任意のMatplotlib依存による静的な図を実装した。
- P2.5（実装済み）: [主ピーク推定・暫定校正・座標補正](delay-estimation.md)。全長IRで推定し、適合性を確認した明示参照を別の時間軸・位相へ適用する。実機取得・保存形式は後続工程へ残す。
- P3/P4: 保存スキーマと再解析、デバイスの選択・録再・時刻・取得異常・実機校正を実装する。
- P7: このガイドと設定の規約をGUIヘルプへつなぐ。

設定の実装を追加・変更する際は、コード、テスト、[設定ガイド](parameter-guide.md)、関連する仕様を同じ変更で更新する（D023）。
