# P4.4 — ループバック校正統合の確認

実施日: 2026-11-17（Asia/Tokyo）。対象は`run_loopback`と`audio calibrate`／`audio calibration-info`の統合。事前5回の暫定校正、原録音の先行保存、停止時の記録、設定・接続の識別を扱う。数値方式・数値基準・測定既定値は変更していない。

**以下に記す実装時の検証はソフトウェア試験と保存済みデータのオフライン再生であり、その時点では新CLIによるWindows 11の実録再は未実施だった。** 同日の後続確認で、[学校URX44Vの01](p4-4-school-calibration-01.md)の不安定判定・原データ保持と、[02](p4-4-school-calibration-02.md)の安定条件を満たす暫定校正・ユーザーPCでの保存物読込みを確認した。今回構成の機能フロー確認完了と、01の約1標本差の原因未解決・物理精度／再利用評価の残件を区別する。 [P4.3の限定構成での実機実績](p4-3-loopback-protocol.md)を、新しい統合コマンドや他機器の実機成功へ読み替えない。

## 自動試験と配布物

P4.4の追加試験はcontext 99件・統合core 44件・CLI 65件。sdistからビルドしたwheelをクラウドへ導入し、`pip check`・isolated import・全1,438件成功（OS固有1件対象外）を確認した。wheelの`audio calibration-info`でも以下の保存済みsessionを読込み、予定／解析／採用5回と保存正本の照合成功を確認した。

初回Windows CIでは既存保存試験の例外型の期待がOSの検出経路に依存していた。破損内容は二重SHA検査で拒否されており、期待を修正してmetadata不変時の拒否試験を1件追加した。製品ロジック・数値基準は変更していない。[再検証CI](https://github.com/d-kitamura/PyRIR/actions/runs/44028633818)ではLinux／Windowsとも1,439成功・OS固有1件対象外で、全ステップが成功した。詳細と初回失敗の履歴は[現在地](../status.md)・[履歴](../history/2026-11-17.md)へ記録する。

## 既存5回を使った統合確認

[再現スクリプト](p4_4_replay_loopback.py)は、P4.3の`school-loopback-01`〜`05`を読込み、保存済みの実float32励振・録音・全callback診断から`AcquisitionResult`を復元する。復元後の診断と元のJSONの一致を検査し、**`acquire`だけを保存済み結果へ差し替える**。製品の逆設計・全長IR・主ピーク推定・5回集計・JSON＋NPY／WAV保存・読込みは実行する。リアルタイムの録再、現在の機器一覧照合、ドライバの再開始は試験していない。

`LoopbackSetup`の8項目すべては`offline-replay-only; not a physical calibration`という合成ラベルにしている。過去に未記録だったゲインやDSP設定を推測で埋めず、この出力を実測の補正値として再利用しない。取得診断に残っている過去の時刻・OS・stream IDは原記録として保持する。

[機械可読の確認結果](p4-4-loopback-replay-summary.json)に入力bundle ID、全入力ファイルのSHA-256、スクリプトと製品ファイルのSHA-256、実行環境、比較値を保存した。元5回の[反復集計](p4-3-school-loopback-repeats-summary.json)と照合した。

| 確認項目 | 結果 |
| --- | --- |
| 構成 | 48 kHz、前1秒＋スイープ10秒＋後4秒、5回。各720,000標本 |
| 製品処理 | `completed`、`stable_provisional`、全5回採用、未実施0回 |
| 原録音／励振 | 各checkpointと最終resultの取得配列に元float32のビットを保持 |
| 全取得診断 | 全5回の各1,407 callback、原時刻・カウンタ・API時刻の留意点をそのまま保持 |
| 遅延 | 全5個の推定値と中央値・範囲・MAD・標本標準偏差が既存解析と完全一致 |
| 中央値 | 1,623.4883294290205標本＝33.82267352977126 ms |
| 反復範囲 | 1.1786635923272115e−5標本。既存値の再現であり、新たな実機の安定性測定ではない |
| 原励振の来歴 | `provided`励振の原来歴を保持。逆設計から復元する別励振の来歴を推測で補完しない |
| 交換用WAV | 既定onで32本。対応する全長正本をfloat32へ丸めた値とビット一致。波形遅延補正なし |
| 正本読込み | 5個のcheckpointと最終result、session索引の読込みが成功。警告なし |
| 元データ | 入力5フォルダーの全ファイルを処理前後にハッシュ照合し変更なし |

32本の内訳は、5個のcheckpointに励振・原録音各1本（計10本）、最終resultに励振7本・録音10本・全長IR5本（計22本）。最終resultでは各取得・解析の親レコードを保持し、値が同じ別の励振レコードを統合していない。録音10本は5回それぞれの原float32録音と解析用float64録音に対応する。ここでのIR WAVは各IRの全長形式のみで、同じIRを複数の時間原点で書き出した意味ではない。JSON＋NPYが正本であり、WAVは交換用である。

各raw manifestは約0.59 MB、最終result manifestは約5.91 MBで、既存の16 MiB上限以内だった。全sessionは約407 MB。保存済みの実データ規模での観測であり、任意の反復数・録音長・callback数の保存を保証しない。全callbackを削って容量を回避する処理は行っていない。

クラウドLinuxでの実行時間・最大RSSは確認JSONへ記録した。時間は実録再の待ち時間を含まない。RSSはPython・NumPy/SciPy・読込み済みの元結果も含むプロセスの観測値であり、製品の資源見積りと同一ではない。低スペックPCやWindowsでの所要時間を保証しない。

## 再実行

リポジトリのルートから次を実行する。出力先は既存物を上書きせず、新しい名前を使う。原本フォルダーがクラウド環境に残っていない場合は、ユーザー保管のP4.3原ZIPから同じ内容を準備する。

```bash
.venv/bin/python docs/research/p4_4_replay_loopback.py \
  /workspace/analysis/p44-offline-replay-new \
  /workspace/analysis/p43-school-loopback-01-original/school-loopback-01 \
  /workspace/analysis/p43-school-loopback-02-05-original/school-loopback-02 \
  /workspace/analysis/p43-school-loopback-02-05-original/school-loopback-03 \
  /workspace/analysis/p43-school-loopback-02-05-original/school-loopback-04 \
  /workspace/analysis/p43-school-loopback-02-05-original/school-loopback-05
```

この研究用スクリプトはLinuxのRSS取得を使用する。利用者向けのWindows手順は[校正ガイド](../loopback-calibration.md)を参照する。

## 検証の境界

自動テストは合成データ・故障注入を使い、全回の正常完了だけでなく、中断・部分録音・クリッピング候補・解析／保存失敗・回数不足・設定不一致を検査する。個々の失敗を黙って除外したり、未実施回を成功試行として作ったりしない。テスト結果と配布wheelの確認結果は、最終版の[現在地](../status.md)にも記録する。

`restart_verified=False`と暫定校正の通知を維持する。文字列設定の一致は同一物理接続・共通クロック・音響測定開始原点の一致の証明ではない。ループバック往復値からの音響測定補正、GUI、I/O遅延を波形から除くWAV形式②はこの工程の実装・検証に含めない。
