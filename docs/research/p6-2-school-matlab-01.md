# P6.2　学校のMATLABで取得した1回目の音響IR

2026-11-24 12:13:21（日本時間）、MATLAB R2025aのImpulse Response Measurerで1件を取得した。測定後に申告された室温は20.2 ℃。MATファイルの `measurementData` は1行17列で、行名 `ir_20261124_121321` は取得後の画面と一致した。原本は `school-p62-matlab-01.mat`、7,021,320 bytes、SHA-256 `fa32bfec9b14a26059e4f1a46b7b8b937f120eee046d44aacb3ae12b68b48a1f`。時刻は画面の現地表示を記録した。[比較条件 D051](../decisions.md#d051--p62のスイープと入出力の比較条件)

## 条件と取得品質

機器はYamaha Steinberg USB ASIO、再生・録音ともチャンネル1、48 kHz、アプリのフレーム長1024。スイープ正弦波は20〜20,000 Hz、10秒、−30 dBFSで、終端無音4秒を含む1実行は14秒。初回待機・実行間の一時停止・ウォームアップはいずれも0。画面はレイテンシ補償なし、MATの `DeviceLatencyInSamples` はNaN（未測定）。`SamplesDropped` は0。原データの `Underruns` と `Overruns` も各659個の値がすべて0だった。

| MAT内のデータ | 原配列で確認した値 |
|---|---|
| 励振 `RawAudioData.ExcitationSignal` | 672,000標本。ピーク−30.00 dBFS。最後の192,000標本（4秒）はすべて0 |
| 録音 `RawAudioData.RecordedSignal` | 672,000標本。ピーク−26.09 dBFS、全14秒のRMS −40.31 dBFS、末尾0.5秒のRMS −80.56 dBFS |
| デジタル入力のクリッピング候補 | 録音の絶対値が1以上の標本は0 |
| IR `ImpulseResponse.Amplitude` | 192,000標本（4秒）。絶対値が最大の標本は先頭を0として1168、振幅+0.199701。MATの `Time` 軸では24.333 ms |

励振・録音・IR・IR時間軸はすべて有限値。アプリの保存した振幅応答16,384点も検算した。IR全192,000標本を196,608点に末尾ゼロ詰めしてFFTし、保存された周波数に対応するビンの振幅をdBに換算すると、保存値との最大絶対差は1.1×10⁻⁸ dB未満だった。これは同じキャプチャに含まれる二つの表現の整合検査である。

## 再確認

以下は原本と同じディレクトリでの例。クラウドでは研究用の一時環境で `mat-io==1.0.2` によりMATLABのtableを読み、SciPyから取り出した同じ名前の構造体フィールドとも数値を照合した。ファイル名を変更した場合も、指定する行名で1回目を識別できる。

```python
import numpy as np
from matio import load_from_mat

table = load_from_mat("school-p62-matlab-01.mat")["measurementData"]
row = table.loc["ir_20261124_121321"]
recording = row["RawAudioData"]["RecordedSignal"].item()[:, 0]
ir = row["ImpulseResponse"]["Amplitude"].item()[:, 0]
peak_dbfs = 20 * np.log10(np.max(np.abs(recording)))
rms_dbfs = 10 * np.log10(np.mean(recording**2))
print(row["SamplesDropped"], recording.size, peak_dbfs, rms_dbfs)
print(ir.size, np.argmax(np.abs(ir)))
```

## 比較の現在地

MATLABの保存軸で読んだ24.333 msには、音響伝搬時間としての解釈を付けない。PyRIRとの位相・遅延比較には両者のラグ0の対応付けが必要になる。室温20.2 ℃は今回の観測値であり、PyRIR再配置後に温度を記録できたのは1回目（17.7 ℃）である。

D051で比較元に定めたPyRIRの `school-p61-return-01` 〜 `03` の全長IRは学校PCに保存されている。クラウドで受領したP6.1の比較JSONには組ごとの差と要約統計が入っており、個々のIRの全振幅スペクトルは含まれない。方式間の周波数差は学校PCの保存物から別途算出する。次の実機操作は同一配置・同一ゲインでのMATLABの2回目の独立キャプチャである。[PyRIRの比較元](../p6-1-level-comparison.md#マイク再配置前後の実測結果)
