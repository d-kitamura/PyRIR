# P5.1 — 保存済み録音による測定統合の確認

対象は`run_measurement`の`level_check`／`measure`と、保存物を検査する`load_measurement_session`。**過去のP4.3電気ループバック録音を再使用するオフライン試験であり、新しい音響測定やWindows 11録再の成功ではない。** ユーザーが予定するLINE L→ギターアンプ→マイクの音響経路は、この試験では操作・検証していない。

[再現スクリプト](p5_1_replay_measurement.py)は、[P4.3初回](p4-3-school-loopback-01.md)の実float32励振・録音・全取得診断から`AcquisitionResult`を復元し、取得関数だけをその保存済み結果へ置き換える。数値関数には処理順を確認するwrapperを付け、元の実装・設定・戻り値をそのまま使う。機器一覧の現在値照合、streamの開閉、再生・録音は行わず、sounddeviceも読み込まない。

## 確認結果

同じ保存済み15秒・48 kHzの電気ループバックデータを、別々の新規sessionへ渡す。

| 操作 | 結果 |
| --- | --- |
| `level_check` | `completed`。取得1回、原録音保存、全区間のpeak／RMS、読込み成功。逆設計・IR演算の呼出しは0回 |
| `measure`、WAV `full` | `completed`。逆設計完了→取得1回→原録音の保存完了→全長IR→結果保存・読込みを確認。全長IR WAVを1本保存 |
| `measure`、WAV `lag_zero` | `completed`。同じ全長IR・NPYを維持し、IR WAVだけ既知オフセットDからの`z[D:]`を1本保存 |

両測定の全長IRは**2,817,151標本**、逆フィルタのオフセットDは**1,048,576標本**。全長IRと逆FIR係数は、既存P4.3派生bundleの値にビット一致した。`full`のIR WAVは2,817,151標本、`lag_zero`は1,768,575標本で、それぞれ正本の対応範囲をfloat32へ丸めた値とビット一致した。これは別々のsessionで選択肢を確認したもので、1測定に2種類のIR WAVを同時保存する仕様ではない。

保存済み入力の全区間peakは−22.722018906232393 dBFS、RMSは−27.529700942254443 dBFS。計画励振のpeakは−19.99999987057016 dBFS、RMSは−24.775086297132617 dBFSだった。独立計算とのRMS差は入力・出力とも6.938893903907228×10⁻¹⁸ FSで、下記の丸め許容差以内だった。これらは過去の電気測定データの値で、現在の音響経路のレベルを示さない。

レベルは前後無音を含む全720,000標本を対象とし、別実装の直接二乗から計算したRMSとも照合する。製品は大きな有限値でのoverflowを避けるため尺度を変えてから二乗するので、加算・丸め順の差について相対2×10⁻¹⁵、絶対0の許容差を使う。この比較はデジタル演算の検査であり、SPLやSNRの合格基準ではない。peakは独立計算と厳密一致を検査する。

既存のP4.3派生bundleと、全長IR・逆FIR係数をビット比較する。主ピーク推定や校正集計を追加で呼ばず、それらのrecordが新しい測定結果に作られていないことも検査する。IRや録音の整列、正規化、DC除去、I/O遅延補正は行わない。

## 保存と出自

`raw` checkpointと最終`result`の正本を読込み、取得float32の型と全ビット、解析用float64録音に結び付いた原取得列、原励振の来歴、全callback診断を照合する。任意のsetupにはオフライン再使用を示す説明だけを保存し、新しい機器・ゲイン・配置を確認したとは記録しない。校正用contextはNoneを維持する。

各WAVは対応するNPYの指定範囲をfloat32へ丸めた値とビット比較する。`lag_zero`では全長NPYを置き換えず、計算上のオフセットだけを除く。音響伝搬遅延や事前測定したI/O遅延を除く機能ではない。

全子bundleとsessionの読込みは警告なしで成功した。WAVは`level_check`で計5本（rawの励振・録音各1、resultの励振2・録音1）、各`measure`で計8本（rawの励振・録音各1、resultの励振3・録音2・IR1）。異なる親レコードに同じ値が含まれても、原データの関係を保って保存する。今回の最終result manifestは約0.59 MB／1.18 MB、session全体はレベル確認約30 MB、全長WAV測定約127 MB、`lag_zero`測定約123 MBだった。任意の長さ・callback数の保存容量を保証する値ではない。

[確認結果JSON](p5-1-measurement-replay-summary.json)へ、使用bundle ID、元ファイル・実装・スクリプトのSHA-256、実行環境、各操作の処理順・レベル・保存量・実行時間を残す。元の取得bundleと既存派生bundleは処理前後に全ファイルのハッシュを照合し、変更していないことを確認する。

最終実行の処理時間はレベル確認約0.21秒、全長WAV測定約8.33秒、`lag_zero`測定約7.86秒だった。録再の待ち時間を含まず、クラウド上での保存済みデータ処理の観測値である。実機や別スペックPCの所要時間を保証しない。対象の実装5ファイルは実行前後に不変で、実行後に導入済みwheel内の同じ5ファイルとのSHA-256一致も確認した。ソフトウェアの全テスト・wheel／CIの結果は[現在地](../status.md)で区別して記録する。

## 再実行

リポジトリのルートから、未使用の出力先を指定する。この研究スクリプトはP4.4の復元helperを再使用するLinux向けの確認用コードで、製品のWindows API／CLIとは区別する。元ファイルがクラウド環境に残っていない場合は、保管済みP4.3原ZIPと、その原録音から作成した派生bundleが必要になる。

```bash
.venv/bin/python docs/research/p5_1_replay_measurement.py \
  /workspace/analysis/p43-school-loopback-01-original/school-loopback-01 \
  /workspace/analysis/p43-school-loopback-01-verified/derived \
  /workspace/analysis/p51-offline-measurement-replay-new
```

新しい音響測定の手順・機能境界は[音響測定ガイド](../acoustic-measurement.md)を参照する。録音尾部・SNR等の追加診断、校正選択・音響測定補正、WAV形式②、GUIはこの試験の対象に含めない。
