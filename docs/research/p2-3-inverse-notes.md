# P2.3 — 製品の逆設計・IR推定の確認

実施: 2026-11-10、Linuxクラウド。P1の数学プローブを再実行した結果ではなく、インストールした`pyrir`の製品APIを使った確認である。
CIのOS別結果は[現在地](../status.md)、使い方・読む順序は[逆設計ガイド](../inverse-estimation.md)を参照する。物理的な録再・音響測定の試験は含まない。
実装コミット`1f42bd5`の[GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/42829902362)で、Ubuntu 24.04 / Python 3.12.14とWindows Server 2025 / Python 3.12.10の各256テストが通過した。下記の時間・RSSの測定値はローカルLinuxの別実行である。

## 1. 独立基準解による小さな試験

固定した閾値は[数値受入基準](../numerical-acceptance.md)を維持する。試験コードは`tests/test_spectral.py`、`test_convolution.py`、`test_inverse_validation.py`、`test_inverse.py`、`test_ir_estimation.py`、`test_inverse_profiles.py`に分けた。

| 検査 | 期待値と確認内容 |
| --- | --- |
| 8点DFT/逆DFT | 明示した8乗根と`math.fsum`の有限和、最大正規化誤差≤1e−14 |
| 全長畳み込み | 4096以下の入力長の直接和、厳密な零入力、FFTの線形長・尺度。時間領域の正規化最大誤差≤1e−10 |
| 設計評価 | スカラー有限和によるDTFT、M/2M・両格子・直接点、各指標と格子細分化の失敗条件 |
| ゲインと遅延 | ゲイン0.125/−0.75/2、遅延0/13/137の9組合せ。解析式`g exp(-jωd)`とBを比較 |
| FIR | `h[0]=0.8, h[13]=-0.2, h[137]=0.03`の解析応答、直接畳み込みで作ったyとz参照 |
| IIR | `h[n]=(1-a)a^n`、a=0.9/0.99。解析H、打切りのL1尾部a^Lと周波数差ΔH_Lを明示 |
| 雑音/DC | seed0/1/2 × −80/−40/−20 dBの雑音、有限記録の定数DC。`z(y+v)-z(y)=v*q`を直接畳み込みで比較 |
| 尺度と原データ | 励振・録音の同倍率変更、符号、1 FSを超える録音、前後無音、原録音コピー、全長・読取専用性 |
| 失敗と資源 | 全ゼロ励振、不正型・帯域・長さ、λのunder/overflow、未達4候補、途中の予算超過、実際のNyでの再検査 |

既知系の比較は`max(abs(Z_dephased-H_true B))/max(1,norm1(h)) ≤ 1e−4+1e−10`とし、算術の周波数残差`DTFT(z-z_ref)`の1e−10条件も別に確認する。時間領域の正規化誤差から同じ周波数誤差が導けるとは扱わない。
IIRのLは`A_actual a^L norm1(q)≤1e−12`となるよう選び、無限長応答を完全に録音したとはしない。録音尾部を一標本欠いた例も別結果となることを確認し、ゼロ埋めで完全な録音へ戻ったと扱わない。

小さい設計例はfs=1024 Hz、帯域32/64/400/450 Hz、有音256標本・無音0・フェード各2標本・−20 dBFS。M=1024→2048→4096で全設計基準を満たす。
この条件の上記FIRで、直接畳み込みの算術参照に対する時間領域相対L2誤差は約`5.32e−16`、正規化最大誤差は約`7.54e−17`だった。これはFFT算術の比較であり、帯域制限前の物理IRとの差ではない。次の例で再計算できる。

```python
import numpy as np
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response

c = MeasurementConfig(sample_rate_hz=1024, start_frequency_hz=32,
    passband_start_hz=64, passband_stop_hz=400, stop_frequency_hz=450,
    sweep_duration_s=256/1024, pre_silence_s=0, post_silence_s=0,
    fade_in_s=2/1024, fade_out_s=2/1024)
x = generate_excitation(c)
h = np.zeros(138)
h[[0, 13, 137]] = [0.8, -0.2, 0.03]
y = np.convolve(x.astype(np.float64), h)
d = design_inverse(x, c, recording_samples=y.size)
z = estimate_impulse_response(y, d).samples
reference = np.convolve(y, d.coefficients)  # FFTを使わない直接畳み込み
print(np.linalg.norm(z-reference)/np.linalg.norm(reference))
print(np.max(np.abs(z-reference))/(np.linalg.norm(y)*np.linalg.norm(d.coefficients)))
```

## 2. 実測用プロファイルの製品逆設計

[実行スクリプト](p2_3_inverse_profiles.py)と[全結果JSON](p2-3-inverse-results.json)を保存した。既定条件から一つずつ変更し、予定Ny=Nxを明示した。測定条件の全組合せではない。
環境はCPython 3.12.14、NumPy 2.3.5、SciPy 1.17.0、Linux x64。実行例:

```bash
.venv/bin/python docs/research/p2_3_inverse_profiles.py > /tmp/p23-profiles.json
.venv/bin/python -m pytest
```

合格には表の一つの値だけでなく、両M・両格子・直接点の全誤差、倍増差、格子細分化差を要求した。α=1e−8、予算4 GiB、誤差上限は変更していない。

| 変更条件 | 結果 | 採用M | 細格子での採用qの総誤差 |
| --- | --- | --- | --- |
| 既定48 kHz・10秒・−20 dBFS | 全設計基準を満たす | 2097152 | 2.69977e−6 |
| 44.1 kHz | 全設計基準を満たす | 2097152 | 2.29373e−6 |
| 96 kHz | 予算超過、設計未完了 | — | 未評価 |
| 有音6秒 | 全設計基準を満たす | 2097152 | 2.70754e−6 |
| 有音30秒 | 予算超過、設計未完了 | — | 未評価 |
| −40 dBFS | 全設計基準を満たす | 2097152 | 2.69977e−6 |
| −6 dBFS | 全設計基準を満たす | 2097152 | 2.69977e−6 |

既定条件はD=1048576、κ長2817151、完全な線形畳み込みのFFT長P=2834352となった。PはSciPyの`next_fast_len(..., real=True)`で全長以上から選び、設計用Mのスペクトルを流用しない。
`κ[D]≈0.790729145`を保持し、1へ正規化していない。正則化偏りは約`5.18e−8`、M倍増差は約`2.63e−6`、折返し差のL1上界は約`4.91e−7`。折返し上界をK−Bの全周波数誤差上界には使わない。

96 kHzは初期見積もり5016158208 byte、30秒は5046878208 byteとなり、4294967296 byteの予算を超えた。候補FFTを始める前に拒否したことをCI試験でも検査する。
これらは「設計が合格した」ケースではなく、「資源不足で未完了を明示した」ケースである。予算を明示的に増やした場合の成立や最大対応条件は今回検証していない。

合格5条件の生成＋設計はこの実行で各約6.5–7.0秒。逐次実行プロセス全体の最大RSSは1937342464 byte（約1.804 GiB）だった。
RSSはLinuxの`resource.getrusage(RUSAGE_SELF)`によるプロセス開始以来の累積最大値で、各条件単独のピークやWindowsの実測値ではない。事前見積もり、実RSS、必要なOSの空き容量を区別する。時間・RSS・最終桁の再実行一致は要求しない。

## 3. 検査中に修正した点と限界

- レビューで、正則化偏りに関する文字列判定が、格子細分化差の失敗まで早期停止させる問題を見つけた。絶対偏りと細分化差を型付きの評価値で分け、旧処理で失敗・修正後に通過する回帰試験を追加した。
- 評価器の試験で理論最大値1を厳密等号で比較していた一箇所を、同じ試験で事前に定めた2e−15の算術予算で比較するよう修正した。製品の受入閾値は変更していない。
- P2.3は有限配列のオフライン処理で、連続全周波数の厳密な誤差証明、任意設定の合格、録音尾部・同期・SNR、実測の研究用途全般を保証するものではない。
- 表示・IR窓と切出しはP2.4、分数遅延推定と校正補正はP2.5、保存はP3、録再・Windows 11実機はP4以降。取得のキャンセル・欠損・クリッピング診断は今回の配列計算と区別する。
