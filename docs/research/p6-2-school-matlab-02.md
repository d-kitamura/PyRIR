# P6.2　MATLABの2回目の取得と初回との反復差

2026-11-24の学校実測。受領した `school-p62-matlab-02.mat` は14,035,772 bytes、SHA-256 `b482c252ae1d6b11fcfd2c0c58c138254ae3f47cabf6424ae4b6b8a07399122a`。MATの `measurementData` は2行17列だった。1行目 `ir_20261124_121321` の励振・録音・IR・時間軸は初回のMAT原本とビット一致した。新しい取得は2行目 `ir_20261124_122136`（日本時間12:21:36）の1件。初回測定後の申告室温は20.2 ℃、2回目の室温は未申告。[初回の記録](p6-2-school-matlab-01.md)

## 録音とIR

両回ともYamaha Steinberg USB ASIO、出力1・入力1、48 kHz、フレーム長1024、実行数1。20〜20,000 Hzのスイープ10秒、−30 dBFS、終端無音4秒の実励振は両回でビット一致した。初回待機・実行間の一時停止・ウォームアップ回数はすべて0。両回の `DeviceLatencyInSamples` はNaNで、I/O遅延は未測定。

| 原配列・診断から求めた値 | 初回 | 2回目 |
|---|---:|---:|
| 録音長 | 672,000標本 | 672,000標本 |
| 入力ピーク（dBFS） | −26.09 | −25.71 |
| 全14秒の入力RMS（dBFS） | −40.31 | −40.37 |
| 末尾0.5秒の入力RMS（dBFS） | −80.56 | −81.22 |
| 絶対値が1以上の録音標本数 | 0 | 0 |
| 破棄標本数／アンダーラン／オーバーラン | 0／0／0 | 0／0／0 |
| 全長IRの最大絶対値を取る標本（先頭を0とする） | 1168 | 1168 |
| 同標本のIR振幅 | +0.199701 | +0.198126 |

2回目の破棄標本数は `SamplesDropped` を読み、`RawAudioData.Underruns` と `Overruns` は各659個の値すべてを確認した。録音とIRは初回とは異なる有限値の配列だった。保存IRは両回とも192,000標本で、主ピークはMATLABの保存時間軸上で24.333 msにある。2回目も全長IRを196,608点にゼロ詰めしてFFTし、MATに保存された16,384周波数点の振幅応答を最大絶対差2.5×10⁻⁹ dB未満で再現した。

## 25 Hz〜18 kHzの振幅差

各回の全長IRにP6.1と同じ2,834,352点のFFTを適用した。追加の窓・平滑化・レベル正規化・ピーク合わせは行わず、25 Hz〜18 kHzに入る1,061,406点すべてで「2回目 − 初回」の振幅差をdBで評価した（除外0点）。符号付き中央値は **−0.094 dB**、差の絶対値の中央値は **0.356 dB**、95パーセンタイルは **2.838 dB** だった。[比較条件 D051](../decisions.md#d051--p62のスイープと入出力の比較条件)

![MATLABで取得した2回のIR振幅応答と、周波数ごとの2回目から初回を引いた差](school-p62-matlab-01-02.png)

上段は両回の振幅応答、下段は符号付きの差。図には対数間隔で選んだ601点の最寄りのFFTビンを表示した。下段の帯は±2.838 dBで、上記の分位点には表示を間引く前の全有効ビンを用いた。

今回得たのは、同じソフトで2回測ったときの1組の差である。3回目を加えるとMATLAB内で3組を比較できる。MATLABとPyRIRの方式間の差は、学校PCにあるPyRIRの再配置後3回の全長IRを使って別途求める。主ピークの絶対遅延と位相の方式間比較には、両IRのラグ0の対応付けが必要になる。

### MAT原本での検算

研究用の `mat-io==1.0.2` とNumPyを使う例。行名で各回を指定し、周波数格子上でdB差を取る。

```python
import numpy as np
from matio import load_from_mat

rows = load_from_mat("school-p62-matlab-02.mat")["measurementData"]
fft_length = 2_834_352
freq = np.fft.rfftfreq(fft_length, d=1 / 48_000)
band = (25 <= freq) & (freq <= 18_000)

def band_magnitude(capture):
    impulse = rows.at[capture, "ImpulseResponse"]["Amplitude"].item()[:, 0]
    return np.abs(np.fft.rfft(impulse, n=fft_length))[band]

first = band_magnitude("ir_20261124_121321")
second = band_magnitude("ir_20261124_122136")
assert np.all(np.isfinite(first) & np.isfinite(second) & (first > 0) & (second > 0))
delta = 20 * np.log10(second) - 20 * np.log10(first)
print(delta.size, np.median(delta), np.percentile(np.abs(delta), [50, 95]))
```
