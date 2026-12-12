# IRの時間・周波数解析と静的な図（P2.4）

更新: 2026-12-13。P2.3で得た全長IRを保持し、切出し・窓処理・周波数応答・静的な図を扱うPython API。
技術選定はD026、設定の選び方は[設定ガイドP23–P28](parameter-guide.md#p23)に記録する。
遅延の推定・電気ループバック校正による座標補正は[P2.5の遅延API](delay-estimation.md)で追加した。測定データのファイル保存はP3、録再はP4、GUIはP7の範囲である。

P7.3のGUIでも、初期状態は全長・矩形窓である。[基本波応答の切り出し](gui-quickstart.md#fundamental)を選んだときだけ、閲覧用に自動または手動の区間へ対称Tukey窓を適用する。以下のAPIと同じ窓・位相原点・FFTの実装を使う。[自動範囲と検証](research/p7-3-fundamental.md)

## 1. 読む順序と小さい使用例

1. [`IRWindowConfig` / `SpectrumConfig`](../src/pyrir/config.py): 単位・既定値・入力条件。
2. [`prepare_impulse_response`](../src/pyrir/windowing.py): 元のラグを保つ切出し、対称窓、原IRとの差。
3. [`frequency_response`](../src/pyrir/analysis.py): 時間原点と尺度を保った有限和、位相と帯域のマスク。
4. [`plot_time_response` / `plot_frequency_response`](../src/pyrir/plotting.py): データを変えずに描く任意の表示層。

以下は実機取得の代わりに「ゲイン0.5・整数遅延13標本」の信号を作る小さい例であり、実測の推奨設定ではない。
既定の48 kHz・15秒条件より小さく、人間が配列や結果を確認しやすい長さにしている。

```python
import numpy as np

from pyrir.analysis import frequency_response
from pyrir.config import IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.windowing import prepare_impulse_response

config = MeasurementConfig(
    sample_rate_hz=1024,
    start_frequency_hz=32,
    passband_start_hz=64,
    passband_stop_hz=400,
    stop_frequency_hz=450,
    sweep_duration_s=256 / 1024,
    pre_silence_s=0,
    post_silence_s=0,
    fade_in_s=2 / 1024,
    fade_out_s=2 / 1024,
)
x = generate_excitation(config)
y = np.pad(0.5 * x.astype(np.float64), (13, 0))
design = design_inverse(x, config, recording_samples=y.size)
original = estimate_impulse_response(y, design)

full = prepare_impulse_response(original)  # 全長、矩形窓: 標本値を変更しない
derived = prepare_impulse_response(
    original,
    IRWindowConfig(start_lag_samples=-32, stop_lag_samples=256, taper_alpha=0.25),
)
response = frequency_response(derived, SpectrumConfig(fft_length=1024))

print(derived.first_lag_samples, derived.stop_lag_samples)  # -32, 256
print(derived.samples.size, response.frequency_spacing_hz)  # 288, 1.0 Hz
print(derived.modification_l1_norm, derived.modification_l2_norm)
print(response.frequencies_hz[response.passband_mask][[0, -1]])  # 64, 400 Hz
```

切出し後の応答は元IRと異なり得るため、上の窓条件で理想ゲイン0.5を保証する例ではない。
比較の基準には`frequency_response(full)`を使い、異なるFFT長の結果を配列添字だけで直接比較せず、同じ周波数で照合する。

描画は任意の`plot` extraで提供する。[依存の導入手順](dependencies.md)に従って導入し、必要な場合だけ描画モジュールを読み込む。

```python
from pyrir.plotting import plot_frequency_response, plot_time_response

time_figure = plot_time_response(derived)
frequency_figure = plot_frequency_response(response, db_floor=-120.0)
# 保存する場合は呼出し側で明示する。数値のセッション保存はP3で実装する。
# time_figure.savefig("ir-time.png", dpi=150)
# frequency_figure.savefig("ir-frequency.png", dpi=150)
```

描画APIはMatplotlibの`Figure`を返す。画面表示・ファイル保存を自動実行せず、GUIも起動しない。
時間図は元の解析原点に対する秒軸と相対IR係数、周波数図は指定評価帯域の対数周波数軸と振幅・wrapped位相を描く。
図の題名で全長未加工IRか、切出し・窓を指定した派生IRかを示す。前者は「録音の生波形」を意味せず、逆処理後の全長IRである。

## 2. 切出し区間・窓と時間原点

元の全長IRを`z[i]`、長さを`Nz`、逆設計の既知オフセットを`D`とする。
配列のラグは`i-D`で、元IRが持つ範囲は`[-D, Nz-D)`である。
`IRWindowConfig`はこのラグの整数標本単位で`[a,b)`を指定する。始点aを含み、終点bを含まない。

```text
N = b - a
v[m] = z[a + D + m] w[m],  0 <= m < N
t[m] = (a + m) / fs
```

`start_lag_samples=None`は元IRの先頭`-D`、`stop_lag_samples=None`は末尾の次`Nz-D`を使う。
負ラグも正規の座標として保持する。前無音の再差引き、主ピークへの移動、電気的な遅延補正を含まない。
空区間・逆順・元IRの範囲外はエラーで、端への切詰め・不足部分のゼロ埋めを行わない。
整数以外、真偽値、`5.0`のような実数は受け付けず、秒からの暗黙丸めも行わない。
これはレビューしやすい初期Python APIの規約であり、将来のGUIが秒入力を提供するか、その丸め規則をどう示すかは別に設計する。

窓はSciPyの対称Tukey窓（`sym=True`）。`taper_alpha`は両端テーパー部分の割合を表し、0は矩形、1は対称Hann窓である。
正の値では選択長Nが3以上必要。Nが1または2の場合は矩形だけを許可する。
非ゼロのテーパーは両端の標本を0へ近づけるため、ピークが端にあるとその成分も弱める。
窓の平均、最大値、RMSによる振幅補正は加えない。任意のIRへ窓を掛けた影響を、単一のcoherent gainで元に戻すことはできない。
励振側のフェードP08/P09と、この推定後IRの窓P25は別の処理である。
極小の正のalphaではSciPy 1.17の右端の計算に桁落ち・overflowが生じ得るため、`alpha*(N-1)<=2`では両端0・内部1という厳密な離散窓を直接作る。標準域はSciPyを使い、指定した窓の数学的定義は変えない。D026と回帰試験に根拠を記録する。

`IRView`は次を保持する。結果の配列は新しい読取専用配列で、元IRの標本値を変更しない。

| 内容 | 属性 |
| --- | --- |
| 元の全長IR・処理条件 | `source`、`config` |
| 処理後の列・窓の重み・時刻 | `samples`、`window_weights`、`times_s` |
| ラグ区間・元配列での区間 | `first_lag_samples`、`stop_lag_samples`、`source_start_index`、`source_stop_index` |
| 元IRとの差のノルム | `modification_l1_norm`、`modification_l2_norm` |
| 資源見積もり | `estimated_workspace_bytes` |
| 参照できるプロパティ | `sample_rate_hz`、`is_modified` |

`is_modified`は切出しやテーパーを指定した状態を表す。元IRが全ゼロで、標本値が結果的に同じでも処理の指定を区別する。
書込みを強制的に有効にして変更した配列は、元の処理条件や検証記録に対応する結果とは扱わない。

## 3. 周波数応答の定義と尺度

周波数応答は、保持したN標本の有限和をラグaに基づく原点で評価する。

```text
H_v(f) = Σ[m=0..N-1] v[m] exp(-j 2π f (a+m) / fs)
f_k = k fs/P,  k = 0, ..., floor(P/2)
```

FFT長PはN以上。既定は`scipy.fft.next_fast_len(N, real=True)`で、指定時はその正整数長をそのまま使う。
計算では作業配列の`(a+m) % P`へ標本を配置してrFFTを行う。
N≤Pなので配置先は重複せず、これはDFT格子上で`exp(-j 2π k a/P) FFT(v)[k]`と同じ有限和になる。
大きな整数ラグの位相を浮動小数点の角度へ直接変換する誤差を避ける規約であり、保存したIRを循環移動・ピーク整列する操作ではない。
全長ではa=−Dとなり、[逆処理仕様](sweep-inverse-spec.md)の既知オフセット除去と一致する。

FFT長Pや保持長N、サンプルレートfsによる除算、一側スペクトルの2倍補正を加えない。
入力・出力のフルスケールを基準にする相対応答であり、実効カーネルKや帯域関数Bで再除算しない。
振幅は`20 log10(abs(H_v))`、基準は単位ゲイン1。0 dBはゲイン1、ゲイン0.5は約−6.0206 dBで、dBFSやSPLとは異なる。
厳密な零の振幅は−∞ dBとして保持する。

`FrequencyResponse`の配列はすべて読取専用で、以下の情報を保持する。

| 内容 | 属性・規約 |
| --- | --- |
| 元の派生IR・設定 | `view`、`config` |
| 周波数・複素応答・振幅dB | `frequencies_hz`、`values`、`magnitude_db` |
| wrapped位相と有効点 | `phase_rad`、`phase_defined` |
| 指定評価帯域 | `passband_mask`。P10≤f≤P11の点がTrue |
| FFT長・資源見積もり | `fft_length`、`estimated_workspace_bytes` |
| FFT格子間隔 | `frequency_spacing_hz = fs/P` |

数値結果はDCからNyquist以下までの全rFFT格子を返す。Pが偶数の場合だけNyquistそのものを含む。
`passband_mask`は指定した評価帯域の表示用情報であり、帯域外の復元や窓処理後の精度を認定するものではない。
帯域内の点がない短いFFTでも数値結果は返すが、周波数図のAPIは空の図を返さずエラーとする。

位相は`abs(H_v) > phase_min_magnitude`の点だけを有効とし、それ以外は`phase_defined=False`、`phase_rad=NaN`とする。
既定閾値0では厳密な零だけを除き、雑音に埋もれた点や数値上の微小値まで自動判定したことにはならない。
位相はrad単位のwrapped値で、unwrap・平滑化・群遅延の計算は含まない。位相のマスクと評価帯域のマスクは別に保持する。

周波数図の`db_floor`は既定−120 dB。−∞を含むそれ以下の値を表示上の下限へ置くが、複素応答・dB配列・位相の有効判定を変更しない。
図の下限に沿う線はその値の応答を測定したことを意味せず、図の題名にも表示下限を記す。

## 4. 有限長・窓・雑音の解釈

切出しや窓は、時間波形を変え、それに対応する周波数応答も変える。
全長IRには逆フィルタと有限帯域による前後の成分もあるため、主ピークの前後だけを残す処理が「不要部分の除去」とは限らない。
短い区間では遅い反射・残響尾部・低域を表す長い変化を失い得る。長い区間では反射や雑音も多く含み得る。
テーパーは端点の急変による広い周波数への影響を抑える場合があるが、目的のIR成分も変える。
窓処理・切出しをSNRの自動改善や、P2.3の逆設計基準をそのまま満たす操作とはしない。

元IRと同じ長さへ派生IRを戻し、選択外を0にした列を`v_embedded`とする。

```text
e = z - v_embedded
modification_l1_norm = Σ |e[i]|
modification_l2_norm = sqrt(Σ |e[i]|²)
|H_original(f) - H_derived(f)| <= modification_l1_norm
```

最後の不等式は三角不等式から得られる任意の周波数での上界で、数値上の丸めは別に考慮する。
L1は変更が周波数応答へ与え得る絶対差の保守的な目安で、位相誤差やdB差の一律上界ではない。
L2は差の標本列のノルムであり、**元IRから取り除かれたエネルギーそのものではない**。
例えば一部を弱めた窓では、`||z||² - ||v_embedded||²`と`||z-v_embedded||²`は通常異なる。
これらは処理前後の差で、真の系に対する測定誤差や雑音量を示すものでもない。

FFT長を増やすゼロ埋めは、同じ有限和の標本点を細かくする。格子間隔fs/Pは狭くなるが、収録済みの情報や観測時間は増えず、近接成分を物理的に分離できる能力が同じ比率で改善するわけではない。
未収録の残響尾部は後から復元できない。録音自体の長さ・P06/P07と、取得後の切出しP23/P24を区別して判断する。

## 5. 資源制約・失敗と確認範囲

P16の`InverseConfig.memory_budget_bytes`を元IRの設計から引き継ぎ、確保前に次の見積もりを検査する。

| 操作 | 作業量見積もり [byte] | 予算超過 |
| --- | --- | --- |
| 窓・切出し | `64*Nz + 64*N` | `WindowingMemoryError` |
| 周波数解析 | `96*P + 32*N` | `SpectrumMemoryError` |

両例外は`MemoryError`の派生型で、見積もりと予算を属性に保持する。
これは各操作の保守的な作業領域見積もりで、原録音・設計・以前の結果・Matplotlibなどを含むプロセス全体のRSS上限ではない。
予算内でも実際の確保が失敗する場合がある。描画が使用するメモリはこの数値コアの見積もりには含まれない。
型不適合は`TypeError`、不正な区間・短すぎるFFT・非有限算術等は`ValueError`として停止し、設定を黙って変更しない。
時間座標が有限float64で表せない場合や、ラグの連続整数を正確に表せない範囲も拒否する。

試験では、直接の有限和・解析的なゲインと遅延・小さい窓の既知係数・同じ周波数でのゼロ埋め比較を独立基準にする。
[既知FIRと雑音を含む合成例](research/p2-4-analysis-notes.md)で、切出し・窓の変更差と、録音尾部の欠落を区別して確認する。IIRやDCの逆処理試験はP2.3の範囲である。データ保持・例外・描画内容も確認する。
実施した試験・OS・未実施事項は[現在地](status.md)に記録する。これらは実機録再や任意の音響環境に対する検証ではない。
本書§1のコードはクラウドのPython 3.12環境で実行し、288標本・格子間隔1 Hz・帯域内64–400 Hzを確認した。差のL1は約0.0242632、L2は約0.00428481で、両FigureのPNG出力も確認した。この数値は例の派生処理による変化であり、測定誤差の合格基準ではない。

式の基礎は[測定理論](measurement-theory.md)、[逆処理仕様](sweep-inverse-spec.md)、[文献台帳](references.md)の既読範囲と対応付ける。
Tukey窓はSciPyの公開定義に従い、時間原点・尺度・差の上界は上記の離散有限和から明示的に定義した。
窓の設定値や−120 dBの表示下限を、文献が保証した音響精度・規格値として扱わない。

## 6. P2.5の遅延推定・校正との接続

`estimate_peak_delay`の入力は`view.source`で参照できる元の全長`ImpulseResponse`であり、窓付きviewそのものではない。
同じ原IRの推定結果と、明示して選んだ暫定校正を`apply_delay_correction`へ渡すと、viewの標本値を保った別の時間座標が得られる。
切出し後のviewへ補正を適用しても、残差指標は全長IRで推定した主ピーク時刻の差である。

`correct_frequency_response`はその補正と同じviewの未補正応答を受け取り、`H_corrected(f)=H_array(f) exp(+j2πfτ_loop)`を返す。
元の`FrequencyResponse`、周波数列、振幅dB、評価帯域・未定義位相のマスクを保持し、複素値とwrapped位相は別の読取専用配列になる。
単位複素数の乗算にも丸めがあるため、複素値から再計算した絶対値が最終bitまで同じとは主張しない。補正の無効化は元結果を使う操作とし、逆方向の補正を繰り返して原データを復元しない。
取得条件・実x/q・解析法等が不適合な校正や、別の原IR／viewを組み合わせた補正は拒否する。通常の解析結果や録音は保持する。
P2.5では`plot_time_response`が`DelayCorrection`、`plot_frequency_response`が`CorrectedFrequencyResponse`も受け取れるように拡張した。補正した時間軸・位相を使い、図の題名に暫定状態と、該当する場合は経路差を表示する。校正ID・版は結果オブジェクトから参照できる。元のview・応答を渡せば未補正の図を作れる。
意味・状態・資源制約と使用例は[遅延API](delay-estimation.md)を参照する。図の表示だけで補正の適合性や実機精度を新たに認定しない。

[GUIでの切替](gui-quickstart.md#phase)でもこの式を使う。保存時の補正に対応する全長・矩形の応答を一度計算し、補正後の位相を求めてから表示点を選ぶ。位相が±180°で折り返す周波数は補正によって変わる。対数周波数の区間ごとに未補正と補正後の両方で極値を拾い、同じ周波数の位置にまとめる。描画用に減らした点の補間や、折り返した角度の平均は行わない。[D069](decisions.md#d069)
