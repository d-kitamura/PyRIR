# P2.2 — 励振信号の生成

更新: 2026-11-10。[P1.2の位相・フェード・配列規約](sweep-inverse-spec.md)を、音声機器から独立したPython関数として実装する。
承認済みの既定値と設定項目は維持し、通常ESSの出力波形を生成する。逆フィルタとIR推定は[P2.3](inverse-estimation.md)、推定IRの切出し・窓・時間/周波数解析と静的な図は[P2.4](response-analysis.md)、主ピーク推定・暫定校正・座標補正は[P2.5](delay-estimation.md)で実装した。録再、保存、CLI・GUIはそれぞれ後続工程で扱う。

## 1. APIと小さな使用例

[`pyrir.excitation.generate_excitation`](../src/pyrir/excitation.py)は、検査済みの`MeasurementConfig`を受け取り、前無音・有音スイープ・後無音を含む一つの配列を返す。
配列は形状`(Npre + Ns + Npost,)`、native byte orderのfloat32、C連続で、呼出しごとに独立した書込み可能なメモリを所有する。
関数を呼んでも音声デバイスの選択や再生は始まらない。

```python
import numpy as np

from pyrir.arrays import excitation_reference
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation

config = MeasurementConfig()
counts = config.sample_counts()
output_samples = generate_excitation(config)
reference_samples = excitation_reference(output_samples)

print(output_samples.shape, output_samples.dtype)  # (720000,) float32
print(counts.sweep_samples / config.sample_rate_hz)  # 10.0秒
print(config.amplitude)  # 量子化前の公称上限: 0.1
print(float(np.max(np.abs(output_samples))))  # 量子化後の実peak [FS]
print(reference_samples.dtype)  # float64
```

`reference_samples`は実際のfloat32配列を正確にfloat64へ昇格した独立コピーである。
生成途中のfloat64波形を参照として返さず、前後のゼロも取り除かない。後続の逆設計には、この実出力に対応する参照を渡す。
コピー後に`output_samples`を書き換えると参照との対応が失われるため、再生予定の値を確定してから参照を作る。意図して出力を変更した場合は参照も作り直す。
設定・要求秒数・標本数・実波形・実peakの保存形式はP3で実装する。この例自体はファイル保存を行わない。

設定を変更するときは`dataclasses.replace(config, sweep_duration_s=6.0)`等で新しい設定を作り、再検査してから再生成する。
選び方・測定への影響は[設定ガイド](parameter-guide.md)、型・丸め・帯域の検査は[基盤実装ガイド](software-foundation.md)を参照する。

## 2. 数式とコードの対応

整数化した有音長を`Ns`、サンプルレートを`fs`とし、実区間長は`T=Ns/fs`とする。
要求秒数そのものを位相式の長さに使わず、`n=0,...,Ns-1`を評価する。区間の終端`T`は含めない。

```text
g = log(fhi/flo)
phase[n] = 2π (flo/fs) (Ns/g) expm1(g n/Ns)
sweep[n] = A × fade[n] × sin(phase[n])
output = float32([zeros(Npre), sweep, zeros(Npost)])
```

位相は`2π ∫[0,t] f(u) du`を解析的に積分した式で、[P1.2 §3](sweep-inverse-spec.md#3-通常の-ess-の位相と標本化)の`2π flo L expm1(t/L)`と同じである。
`f(t_n)`を単純に足し合わせる矩形積分にはしない。`expm1`は小さい引数で`exp(u)-1`の桁落ちを避けるために使う。
周波数比の対数は`log1p((fhi-flo)/flo)`で評価し、開始・終了周波数が近い場合にも比から1を引く精度を保つ。
開始位相は0で、SSSの高調波位相同期に合わせた長さの調整は行わない。

フェードインは先頭`Fin`標本へ`sin²(π n / (2(Fin-1)))`、フェードアウトは末尾`Fout`標本へ逆向きの同じ包絡を掛ける。
それぞれ0なら掛けず、2以上なら端点を含めて0から1、または1から0へ変化する。`Fin+Fout<=Ns`で重複を禁止し、有音長にフェード長を追加しない。
既定の48 kHz・10 msは480標本で、その最初と最後の間隔は479/fs秒となる。

位相・正弦・フェード・振幅をfloat64で計算し、完成した標本値を出力へ一度だけfloat32変換する。
公称上限`A=10**(output_level_dbfs/20)`へ実peakを合わせる正規化や、平均値を引くDC補正は行わない。
最近接丸めによってfloat32の実peakが公称Aを丸め幅の範囲で上回ることはあり、量子化前後の値を同一視しない。
有限長・フェード済みの波形は、瞬時周波数がNyquist未満でも厳密な帯域制限信号とは限らない。

`passband_start_hz` / `passband_stop_hz`は設定全体の整合性検査には使うが、生成波形へ帯域フィルタを掛ける設定ではない。
同じ励振条件のまま有効な平坦帯域だけを変更しても出力は変わらず、P2.3の逆設計でその違いを扱う。
P2.4のIR窓は推定後の別処理であり、本節の励振フェードとは対象も影響も異なる。IRの窓・切出しによって、生成済みの励振や逆設計の条件を変更したり、実効カーネルの影響を取り除いたりしない。
P2.5の遅延推定も、前無音を含めた実xと既知Dの時間原点を使う。前無音を重ねて差し引かず、校正との照合には実x/qと測定設定を含める。時間座標の補正で生成済みの励振を移動・再標本化しない。

## 3. 失敗時の扱いと資源

設定クラス以外を渡した場合は`TypeError`、位相の数値表現が成立しない場合や実出力が全ゼロの場合は`ValueError`とする。
公称Aがfloat64で正でも、float32化・標本位置・フェードの結果すべて0になることがあるため、実波形の非ゼロ条件も確認する。
一部の微小標本が0へ丸められる通常の量子化と、励振全体が失われる場合は区別する。

数学上の帯域・標本数の条件を満たす設定が、すべて有限精度・実メモリで生成できるとは限らない。
極端な周波数比や`flo/fs`の有効桁不足、float64で整数添字を正確に表せない有音長では明示的に停止し、帯域・長さ・出力精度を黙って変更しない。
配列のbyte数がプラットフォーム上限を超える場合やメモリ確保失敗は`MemoryError`とし、短い波形や部分結果へ切り替えない。プラットフォーム上限の検査は空きメモリの保証ではない。
P16の4 GiBは後続の逆設計の作業予算であり、励振生成のメモリ予算として転用しない。

## 4. レビューと検証の観点

[`tests/test_excitation.py`](../tests/test_excitation.py)では、生成と同じ`expm1`式を期待値として複製せず、瞬時周波数の独立した数値積分から位相・波形を照合する。
フェードの期待値には`(1-cos)/2`の形も用いる。float32の半ULPと、数値積分・float64算術の誤差を区別して比較する。
標本値の算術予算は`A × (求積の位相誤差推定 + 64 eps64 max(1, abs(phase)))`で、これにfloat32の半ULPを加える。`abs(sin(a)-sin(b))<=abs(a-b)`による伝播と事前に定めた丸め予算であり、任意設定の厳密誤差上界とはしない。位相差の比較では両端の位相の丸めを含める。
量子化前の理想波形との一律の1e−10一致を要求せず、出力形式へ変換した値を後続処理の基準とする。
[`tests/test_excitation_numerics.py`](../tests/test_excitation_numerics.py)は、数値範囲外・配列表現限界の事前拒否と確保失敗の伝播、狭帯域の積分上下界、非ゼロのfloat32非正規化数を保持する条件を検査する。巨大な実配列の確保は試験せず、確保が呼ばれる前に停止することを検査する。

確認対象は次のとおり。実行結果と対応OSは[現在地](status.md)へ記録する。

- 承認済み既定値の全長・型・有限性・前後無音・振幅、および実出力からの参照コピー。
- 既定値から一つずつ変えた44.1/48/96 kHz、6/10/30秒、−40/−20/−6 dBFSの代表点。全組合せ・任意設定の保証とはしない。
- 整数化後の時間、終端除外、位相と周波数変化、0・2標本・非対称・和の境界を含むフェード。
- 自動peak正規化・DC補正をしないこと、平坦帯域だけの変更で励振が変わらないこと。
- 設定の型違い、float32化で全ゼロになる極端なレベル、フェード等によって有効な励振が残らない場合。

これらはデジタル励振生成の確認であり、逆設計とIR推定の確認は[P2.3の製品検証](research/p2-3-inverse-notes.md)に分けて記録する。機器の再生波形、録音、SNRやWindows 11実機の測定精度の確認は後続工程となる。
