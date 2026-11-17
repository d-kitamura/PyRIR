# P4.3 — URX44V 初回15秒録再の確認

実施日: 2026-11-17（Asia/Tokyo）。**単発録再とオフラインIR解析を確認。同条件5回・長時間・中断後再開は未完了。**

その後の5回の結果は[反復確認](p4-3-school-loopback-repeats.md)を参照。この文書は初回の観測と当時の判断を保持する。

## 入力と実機条件

ユーザー提供`school-loopback-01.zip`（7,931,561 byte）。ZIP SHA-256:
`cad3d96c45a6427f64a338416aa936e855f1fecefd81e1582eeb0dda6384a554`。
manifest SHA-256: `becb8c86bdada705af1b3f42bb539b548780663a54b711c4b8736099a0df978e`。
bundle ID: `9dd51527-2696-4c3c-9ea6-4324bf0b6f5c`、原録音`r_000001`、実励振`r_000002`。

- 保存記録: Windows-11-10.0.26300-SP0、Python 3.12.10、PyRIR 0.1.0.dev0、NumPy 2.3.5、SciPy 1.17.0、sounddevice 0.5.6、PortAudio V19.7.0-devel。取得時commit/lock指紋は未記録なので推定しない。
- ASIO host 2、同一device 28、論理入力1／出力1、48 kHz・float32、blocksize=0、latency=high。メーカーdriver v2.1.11／Standard／512 Samplesは先行するユーザー申告。
- 予定・案内経路: USB DAW 1/2→CH3/4、CH3→STEREO→OUTPUT LINE L→TRS–XLR→入力1。CH1の全送りoff。ユーザーは設定完了を申告したが、写真や独立した物理端子同定は実施していない。
- ユーザー報告: 実行中のSTEREO／CH1メーターは中央程度、CH1のHA表示は−8。公式[URXガイド](https://jp.yamaha.com/download/files/2926941#page=196)p113・196でA.Gainはアナログゲイン、MIC INPUTの範囲は−8〜+70 dB。今回のXLR入力の最小ゲイン−8 dBに整合する。メーター値や録音ピークの−8 dBFSという意味ではない。
- ソフト開始要求時刻: 2026-11-17 **12:18:53.819201 JST**。完了時刻12:19:08.899899 JST。これはADCの第1標本の実時刻とは区別する。

原ZIPはattachments、展開原本と派生bundleは`/workspace/analysis/`に保持。リポジトリには集計・再実行コード・診断図を保存し、原ZIPをユーザーにも保管してもらう。将来のクラウド初期化後は原ZIPの再提供が必要な場合がある。

## 録再・保存・原波形

| 確認項目 | 結果 |
| --- | --- |
| 正本読込み | `load_bundle`成功、警告なし。全5ファイルのハッシュを解析前後に照合し変更なし |
| 取得 | completed / valid / complete、予定・取得・提出とも720,000標本（15秒） |
| callback | 1,407回、各512 frame。最後は128標本採用、余剰384 frameを正本へ含めない |
| 連続性 | 全sequence・標本offset・取得／提出offsetが連続。全status flags空、errors/reasons空 |
| 終了 | stream_started、playback_completed、finished_callback_receivedはtrue。正常終了と保存を確認 |
| WAV | 励振・録音とも48 kHz／float32。NPYとビット一致、WAV警告なし |
| 励振peak | −19.99999987 dBFS（float32丸め）、既定前1秒＋スイープ10秒＋後4秒 |
| 録音peak | **−22.72201891 dBFS**（0.0730969161 FS） |
| 録音RMS（全15秒） | −27.52970094 dBFS。DCを引かない計算 |
| 録音平均 | −4.2228×10⁻⁸ FS。自動DC除去なし |
| クリップ候補・非有限 | −0.1 dBFS以上の標本0、NaN/Inf 0 |
| 前無音0〜0.8秒RMS | −113.16321963 dBFS。冒頭の完全ゼロも含む観測値 |
| 尾部12〜15秒RMS | −113.04186992 dBFS。最後14〜15秒も約−113.057 dBFS、末尾ゼロ埋めなし |

これらはデジタル原録音と取得通知の検査で、アナログ段の非飽和・十分なSNR・ケーブル経路・物理同期を単独で証明するものではない。前後の雑音から規格に基づくSNRを認定しない。

## 開始部分とAPI時刻の留意点

冒頭`y[0:1024]`（21.333 ms、最初の2 callback）は完全ゼロ。それ以降は連続2標本以上の完全ゼロ区間なし。励振の前無音1秒の範囲内だが、実ADC入力がその期間ゼロだったのか、driver等が埋めたのかは判別していない。

ADC／DAC時刻の全1,406遷移に`discontinuous`診断がある。差分の分布は9/10/11/12/13 msが51/592/557/182/23件、42 msが1件。42 msはsequence 1→2（標本offset 512→1,024）の開始部分にある。ADCとDACは全件でそれぞれcurrent_time−14.6667 ms、current_time＋17.6667 msと整合し、3種類の時刻差分も一致する。

時刻と標本カウンタ/fsの差は初期の42 ms間隔で約31.7 msになり、その後は概ね31〜34 ms、末尾で33.6667 ms。この観測から33.7 ms分の音声欠損やクロックドリフトを結論しない。API時刻を独立した高精度の標本時計として扱わず、波形補正・遅延推定に使用しない。開始時のゼロと時刻跳びの機構は未確定として残し、反復で再現性を調べる。

## 全長IRと往復遅延

保存された実float32励振から、既存`design_inverse`の既定条件で設計。M=2,097,152、D=1,048,576、全長IRは2,817,151標本。M/2M・両格子・直接点の全受入基準を満たした。細格子での採用qの総誤差は約2.69977×10⁻⁶で、実機応答の精度保証とは区別する。

`estimate_peak_delay`の既定探索範囲−0.1〜1.0秒、全係数の有限sincによる主ピーク推定:

- 状態: success。
- 整数候補: 1,623標本。分数補間: +0.48832612825標本。
- 採用ラグ: **1,623.48832612825標本 = 33.8226734610 ms**。
- 局所格子細分化差: 約1.41×10⁻¹²標本（計算内部の整合性であり実測精度ではない）。

配列添字から既知の計算オフセットDだけを引いたラグ。前無音1秒やAPI報告latencyを追加で差し引かず、IRを主ピークへ整列しない。API報告の入出力latency合計32.3333 msとは約1.48934 ms異なるが、差を個別のハードウェア遅延に分解できたとは扱わない。

全長・窓なしIRの振幅応答は、1 kHzで約−2.72675 dB、25 Hzで−2.86272 dB、18 kHzで−2.87049 dB（基準ゲイン1）。この経路の相対応答であり、HAゲインやADC/DACの個別特性を分離した値ではない。周波数応答の一律の合否閾値は追加しない。

![初回録音のピーク包絡・IR主ピーク・相対周波数応答](p4-3-school-loopback-01.png)

図上段は表示だけ50 ms区間の最大絶対値。中段の点は離散IR、破線は分数推定時刻。下段は25 Hz〜18 kHzの全長IR応答で、縦軸を拡大している。平滑化・ゲイン正規化・遅延補正は行っていない。全長IR・逆FIR・原float32と解析float64・取得診断を派生bundleに保持し、再読込みのビット一致も確認した。

## 再確認方法と次の作業

[解析スクリプト](p4_3_review_capture.py)と[機械可読の集計](p4-3-school-loopback-01-summary.json)で、処理revision・スクリプトSHA・原ファイルSHA・数値結果を保存する。展開済み原bundleから、リポジトリのvenvとplot依存で実行する（例の出力先は未存在であること）。

```bash
MPLCONFIGDIR=/workspace/.cache/matplotlib XDG_CACHE_HOME=/workspace/.cache .venv/bin/python docs/research/p4_3_review_capture.py /workspace/analysis/p43-school-loopback-01-original/school-loopback-01 /workspace/analysis/review-new
```

独立レビューでも正本/WAV一致、全callback、原波形、時刻の特徴を確認。既定取得条件を緩める変更や製品コード変更はない。スクリプトを実データで実行し、Ruffと差分検査を行った。クラウドからWindows機器を操作したものではない。

同条件の残り4回へ進む。初回後に配線・ゲイン・driver・本体設定等を変えていなければ今回を5回中の1回に含め、変更した場合は別群にする。取得状態、開始部分、全有効主ピーク遅延の範囲≤0.1標本を評価し、有効な外れ値を除外しない。5回確認後に資源条件を定めた長時間連続・中断／再開を行う。P4.3全体とP4.4の校正統合は未完了。
