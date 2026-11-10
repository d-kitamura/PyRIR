# P2.3 — 逆フィルタ設計とIR推定

更新: 2026-11-10。[P1.2の式・尺度・時間原点](sweep-inverse-spec.md)と[P1.3の数値受入基準](numerical-acceptance.md)を、機器から独立したPython APIとして実装する。
実際のfloat32励振から有限逆FIRを設計し、録音へ完全な線形畳み込みを適用する。数値設計の成立と、録音の完全性・実機・音響測定の成立は別である。

## 1. 小さな使用例

以下は既知のゲイン0.5・遅延13標本を持つ合成系の例で、音は出さない。短時間でコードを確認するための帯域・長さであり、実測の推奨設定を変更するものではない。

```python
import numpy as np

from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response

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
output = generate_excitation(config)
recording = np.pad(0.5 * output.astype(np.float64), (13, 0))
design = design_inverse(
    output, config, InverseConfig(), recording_samples=recording.size
)
result = estimate_impulse_response(recording, design)

print(design.fft_length, design.offset_samples)  # 有限FIR長Mと既知オフセットD
print(result.samples.size)  # Ny + M - 1: 全長を保持する
print(result.fft_length)  # 畳み込み用FFT長P
print(design.attempts[-1].evaluation.passed)  # 採用候補の数値判定
```

`result.samples`は有限帯域のIR推定値zであり、帯域制限前の理想デルタそのものにはならない。
配列添字iのラグは`i - design.offset_samples`、秒ではそれを`config.sample_rate_hz`で割る。Dを除くことと、実機の往復遅延を校正することは別である。
前無音を追加で差し引いたり、主ピークを0へ移動したりしない。表示・切出しは[P2.4の解析API](response-analysis.md)、主ピーク推定と校正による座標補正は[P2.5の遅延API](delay-estimation.md)で実装した。

既定の`MeasurementConfig()`は前後無音を含む720000標本となり、逆設計・検証に数GiB規模の資源を使う。空きメモリを確認して実行する。実施した条件とOS、結果は[現在地](status.md)へ記録する。

## 2. APIの入力・出力

| API | 入力と責務 | 出力 |
| --- | --- | --- |
| `design_inverse(output_samples, measurement_config, inverse_config=None, *, recording_samples)` | 実際のfloat32出力と測定条件から逆FIRを設計・評価する。省略した逆設定には`InverseConfig()`を使う | 基準を満たした`InverseDesign` |
| `estimate_impulse_response(recording, design)` | float32/64の原録音と採用済み設計を受け、全長の線形畳み込みを行う | 原録音を保持した`ImpulseResponse` |
| `linear_convolution(signal, kernel, *, memory_budget_bytes=4*2**30)` | `pyrir.convolution`の低水準関数。有限なfloat32/64列を完全に畳み込む | `ConvolutionResult(samples, fft_length, estimated_workspace_bytes)` |

配列の形状は1次元・非空で、素のNumPy ndarrayを使う。多チャンネルの平坦化・整数PCMの暗黙換算を行わず、型の規約は[配列基盤](software-foundation.md)と共通とする。
設計の励振は非ゼロ、有限、`[-1,1]`FS内のfloat32で、長さが測定設定の前無音＋有音＋後無音と一致する必要がある。理想的なfloat64生成波形へ置き換えない。
逆設計は渡された実波形を参照xとして使う。設定だけから波形を再生成して置き換える処理ではない。

`recording_samples`は設計時に見込む録音長Ny [sample]を明示する正整数であり、録音デバイスを制御する時間設定ではない。
録音前なら取得計画の標本数、録音後なら実際の配列長を渡す。適用時は実Nyから資源量を再計算し、計画値に合わせて録音を切り詰めたりゼロ埋めしたりしない。
Nyや配列長の一致だけでは応答尾部が完全に録音されたことを証明できない。取得欠損・途中停止・必要な残響時間は後続の取得・診断機能と実測条件で判断する。

`InverseDesign`は測定条件・逆設定、実励振x、係数q、実効カーネルκ、M/D、カーネル計算のFFT長、Ex/λ、予定Ny、候補ごとの評価を保持する。
qのL1/L2ノルム、κのM以降の尾部ノルム、循環折返しとの差に関する上界も保持する。主な属性名は以下を使う。

| 内容 | 属性 |
| --- | --- |
| 参照x・逆FIR q・κ=x*q | `excitation`、`coefficients`、`effective_kernel` |
| 設計長・既知オフセット・κのFFT長 | `fft_length`、`offset_samples`、`kernel_fft_length` |
| 励振エネルギー・正則化尺度 | `excitation_energy`、`regularization_lambda` |
| qのL1/L2ノルム | `coefficient_l1_norm`、`coefficient_l2_norm` |
| κの尾部L1/L2ノルムと折返し上界 | `kernel_tail_l1_norm`、`kernel_tail_l2_norm`、`folding_l1_bound`、`folding_l2_bound` |
| 設定・予定Ny・探索履歴 | `measurement_config`、`inverse_config`、`planned_recording_samples`、`attempts` |

`ImpulseResponse.samples`は全長z、`recording`は原録音のfloat64コピー、`design`は使用した設計、`fft_length`と`estimated_workspace_bytes`は適用時の記録である。
戻り値の配列は入力と独立した読取専用配列とし、設定・評価記録との偶発的な不一致を避ける。書込みを強制的に有効にして変更すれば、採用時の検証との対応は失われる。
ファイルへの保存・再読込と版管理はP3で実装する。この段階の保持はPythonの結果オブジェクト上である。

## 3. 設計・採用の手順

1. 実出力をfloat64の参照xへ昇格し、`Ex = sum(x[n]**2)`、`λ = α Ex`を計算する。Exとλは有限かつ正を要求する。
2. `M0 = pow2ceil(2Nx+1)`から始め、Mと2Mについてそれぞれ`B conj(X) / (abs(X)**2+λ)`を逆FFTし、既知のD=M/2だけ循環移動して有限係数qを配置する。適用を循環畳み込みにする操作ではない。
3. 複素逆FFTの虚部残差を`max(1, max(abs(real)))`に対して1e−12以下と確認してから実数係数を採る。全M係数を保持し、独自の窓・切捨てを加えない。
4. 同じx・B・αから作った両候補を、設計格子とは別の8M・16M格子と直接DTFTで評価する。下表をすべて満たした場合に小さいMを採用する。
5. 有限FIR・収束等が未達ならMを倍増する。正則化の偏りが観測点で上限を超える場合は、同じx・B・λのままMを増やしても解消しないため、その時点で不成立とする。探索は初期を含む最大4候補、候補M≤2^23、比較用2M≤2^24とし、各回の資源見積もりを先に確認する。

| 指標 | 上限 |
| --- | --- |
| 総誤差 `max(abs(K-B))` | 1e−4 |
| 正則化の偏り `max(abs(R-B))` | 1e−5 |
| 有限FIR誤差 `max(abs(K-R))` | 8e−5 |
| Mと2Mの実効応答の差 | 1e−5 |
| 8Mと16Mでの上記3最大誤差の変化 | 各1e−6 |

ここで`K=exp(jωD) X Q_FIR`、`R=B abs(X)**2/(abs(X)**2+λ)`とする。BはP10/P11の帯域目標、Rは正則化を含む目標、Kは実際の有限配列から得られる応答で、三者を区別する。
格子はDCからNyquistまでを含む。直接DTFTは有限配列の指数和をブロック計算し、FFTの格子補間で代用しない。評価周波数は結果を見る前に選び、帯域端も残す。
評価記録には各候補の総誤差・偏り・有限FIR誤差、倍増差、格子細分化差、直接評価周波数を保持する。有限個の評価点の合格を、連続全周波数の最大誤差の厳密な証明とは扱わない。

## 4. IRの尺度・全長・時間原点

適用は`z = y*q`、実効カーネルは`κ = x*q`で、追加のfs・1/fs・Mを掛けない。FFT長Pは線形畳み込みの全長以上とし、有限qをPで改めて変換する。
`len(z)=Ny+M-1`、`len(κ)=Nx+M-1`を保持し、`same`や`valid`による切出し、ピーク正規化、平均値の減算、時間整列を行わない。
単位ゲインの応答でも、有限帯域のκのピークが1になるとは限らない。既知のゲイン・整数遅延・FIR等の解析式と比較して尺度を確認する。
原録音のDCや雑音はそのままフィルタへ伝わる。波形が計算できたことをSNRの保証や、取得が成功したとの判定にはしない。

P2.4の`prepare_impulse_response(result)`はこの全長・尺度を保つ派生`IRView`を作り、`frequency_response(view)`は元のラグに対する有限和を計算する。
P2.5の`estimate_peak_delay(result)`は全長IRの離散絶対主ピーク近傍を全係数で補間する。切出し・窓による別の推定量へ暗黙に切り替えない。校正補正も元の標本値を保持し、同じ原IRに由来するviewの時間座標・位相へ適用する。
明示して切出し・窓を指定した場合も、原`ImpulseResponse`は保持し、切出し位置を新たな時刻0にはしない。周波数応答をKやBで再除算せず、FS入力／FS出力の相対尺度を維持する。
元IRとの差のノルムは処理による変更量として記録する。窓・切出しにより振幅・位相は変わり得るため、逆設計の合格をそのまま処理後の応答にも適用しない。FFTのゼロ埋めで欠落した録音尾部を回復できない点も共通である。

折返し上界はκのM以降の尾部に対する`2 norm1(tail)`、`sqrt(2) norm2(tail)`で、有限係数列の循環折返しとの差を説明する値である。
これをK−Bの全周波数誤差上界へ読み替えない。qのノルムも、雑音・打切り誤差の伝播を評価するための値であり、実測の誤差保証そのものではない。

## 5. 資源と失敗時の扱い

設計・評価の事前見積もりは`64 G_fine + 64(Nx+Ny+2M)` byte、`G_fine=16M`とする。設計時のNyには明示した`recording_samples`を使う。
線形畳み込みは、入力長Na・Nb、出力長Nout、実際に選ぶFFT長Pに対し`64P + 32(Na+Nb+Nout)` byteを見積もる。逆設計の予算はIR適用時にも使い、実際の録音長で再検査する。
これらはFFT作業領域等に余裕を持たせた技術的な見積もりで、実RSSの厳密な上界や空きメモリを保証する値ではない。予算4 GiBの設定は、RAM 4 GiBのPCで動くという意味ではない。

型・形状・不正な数値は`TypeError`または`ValueError`、採用基準を満たせない設計は`InverseDesignError`として停止する。
設計資源の超過は`InverseResourceError`、畳み込みの予算超過は`ConvolutionMemoryError`で、いずれも`MemoryError`の派生型である。実際の確保失敗は元の`MemoryError`を伝える。
`InverseDesignError`と`InverseResourceError`には、それまでの候補評価を`attempts`として保持する。初回の資源検査で停止した場合は評価前なので空となる。基準を満たさないqを成功結果として返さない。
α・帯域・長さ・計算精度を自動で変更しない。資源不足なら空きメモリと見積もりを確認し、変更の意味を理解した上で明示的に設定を変えて再設計する。設定変更時の目安と大小の注意は[設定ガイドP15/P16](parameter-guide.md#5-詳細な解析資源設定)を参照する。

## 6. レビューする順序と検証範囲

[`inverse.py`](../src/pyrir/inverse.py)で入力・探索・結果保持、[`_spectral.py`](../src/pyrir/_spectral.py)で帯域・有限和・候補係数、[`_inverse_validation.py`](../src/pyrir/_inverse_validation.py)で採用判定、[`convolution.py`](../src/pyrir/convolution.py)で全長畳み込みと資源検査を確認する。
テストでは8点DFTの有限和、直接畳み込み、既知ゲイン・整数遅延・FIR/IIRの解析応答、雑音・有限記録DCの伝播を使い、同じ逆フィルタから生成したκだけを正解にしない。
小さな独立試験と、既定・変更プロファイルでの資源を含む確認は分ける。結果・未達・未実施は[現在地](status.md)に記録し、後から試験の許容差を緩めて合格にしない。
P2.3はオフラインの設計と推定の段階である。P2.4の周波数解析・IR切出し・窓・静的な図の規約と検証は[解析ガイド](response-analysis.md)と[数値基準§6](numerical-acceptance.md#6-p24--切出し窓周波数応答の独立基準)、P2.5の分数遅延推定・暫定校正・座標補正は[遅延API](delay-estimation.md)と[数値基準§7](numerical-acceptance.md#7-p25--主ピーク遅延暫定校正座標補正の基準)を参照する。保存、音声取得、GUI/exeは対応する後続工程で進める。
