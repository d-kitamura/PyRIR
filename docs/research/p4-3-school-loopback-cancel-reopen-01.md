# P4.3 — URX44Vの中断・部分保存・新規取得

実施日: 2026-11-17（Asia/Tokyo）。**中断を無効な部分録音として保存し、その後の新規15秒録再・全長IR解析が正常に成立した。単発・5回反復・60秒連続取得と合わせ、今回のWindows 11／URX44V／ASIO／48 kHz構成でP4.3を完了した。** P4.4の校正API／CLIとP5の音響測定は別工程で、今回は実装しない。

## 原本と検証範囲

- 添付`school-loopback-cancel-reopen-01.zip`: 15,390,533 byte。SHA-256: `883d2601f0dc12419a8d6337a6d2e730f1262a88cba41509ff7a939387eccb30`。
- ZIPの経路・重複・種別・容量を確認して別フォルダーへ展開。2 bundle・6ファイル、展開後20,457,036 byte。各bundleはmanifestと実励振・原録音のNPYを含む。共有用の`--no-wav`指示どおり、WAV artifactは空。
- `load_bundle`の警告なし。各原ファイルのSHAは解析前後で不変。[取得集計JSON](p4-3-school-loopback-cancel-reopen-01-summary.json)に識別・診断・比較を保持する。原ZIPはユーザー側でも保管する。workspaceの将来の永続性は保証しない。
- 両試行はASIO host2／device28／入力1出力1、48 kHz、float32、blocksize0／latency high／診断容量10,000／管理予算256 MiB。選択・取得設定・transport・報告fs/latencyが一致し、以前の対応試行とも一致する。
- driver v2.1.11／Standard／512 Samples、LINE L→入力1 XLR・HA−8・DSP経路は先行のユーザー申告と設定維持の手順に基づく。物理設定をソフトから同定したという意味ではない。

## 中断と再取得の結果

| 項目 | school-loopback-cancel-01 | school-loopback-reopen-01 |
| --- | --- | --- |
| bundle ID | 468b8b26-2b99-411b-adfc-3060c3121ae9 | 93b20714-80a2-4a8e-aa09-54fd46863e0e |
| 状態 | invalid／partial／cancelled | valid／complete／completed |
| 理由 | keyboard_interruptのみ | なし |
| 予定励振長 | 2,880,000標本、60秒 | 720,000標本、15秒 |
| 保存録音長 | 538,112標本、約11.210667秒 | 720,000標本、15秒 |
| callback | 1,051回、各512標本 | 1,407回、各512 frame、最後は128標本を採用 |
| stream_started | true | true |
| playback_completed | false | true |
| finished_callback_received | true | true |
| errors／欠損flag | 空 | 空 |
| クリップ候補／非有限値 | 各0 | 各0 |
| 録音peak | −22.760371862 dBFS | −22.716060021 dBFS |
| 開始要求（JST） | 14:18:38.178894 | 14:19:29.583945 |
| 終了（JST） | 14:18:49.445116 | 14:19:44.665067 |

全callback行の連番、総frame、取得・提出offsetと標本数を照合し、両方で連続性と合計の整合を確認した。再取得の最後の384 frameは録音に追加せず、実データは予定720,000標本だけを保存している。

中断では60秒の予定励振を全長で保持し、取得済みの約11.21秒だけを原録音として保存した。残りをゼロで埋めず、成功に書き換えていない。末端にもスイープ信号が残る部分列で、後無音がないことは意図した中断と整合する。`finished_callback_received=true`は中断処理後の通知であり、全長再生完了を意味しない。提出標本数を、停止時にDACから全て出力済みの標本数へ読み替えない。

停止・解放のエラーは診断に記録されていない。中断の終了から約40.138829秒後に、別bundle・別stream IDの再取得が開始して正常完了した。手順は新しいPythonコマンドでの取得だが、PIDは保存されていないためプロセスIDの直接照合とは区別する。終了値3/0や画面表示をZIPから復元したとはせず、保存済みの状態・理由・波形・診断を判定根拠にした。

中断時の実励振は先の60秒試行とビット一致、再取得時の実励振は先の15秒試行02とビット一致。各測定設定、一覧fingerprint、選択ASIO記述も対応する試行と一致する。

## 再取得のIR・遅延

既存の[p4_3_review_capture.py](p4_3_review_capture.py)を変更せず、再取得の保存実float32励振・原録音から既定条件で解析した。逆FIRはM=2,097,152、既知オフセットD=1,048,576で全数値基準に合格。全長IRは2,817,151標本。元の15秒試行と逆FIR係数のビット列・設計設定・D・主ピーク推定方式・探索範囲が一致する。

| 比較項目 | 結果 |
| --- | ---: |
| 再取得の主ピークラグ | 1623.4883251936667標本 |
| 再取得の遅延 | 33.822673441534725 ms |
| 元5回の中央値 | 1623.4883294290205標本 |
| 再取得−元5回の中央値 | −0.000004235353799231234標本 |

再取得は元5回の最小値より約0.000000935標本小さい。従前とごく近い観測値だが、多桁表示を物理的な絶対精度の保証には使わない。比較のために新しい合格閾値を追加せず、**元5回の反復集計は変更していない**。中断回はIR・校正の集計へ入れない。再取得も将来の校正値の有効性を自動認定するデータにはしない。

生float32、解析float64、逆FIR、全長IR、主ピーク推定・取得診断を新規の派生bundleへ保存し、再読込みで原録音とIRのビット保持を確認。[再取得の解析JSON](p4-3-school-loopback-reopen-01-summary.json)に結果・原本識別・コードのSHAを保存した。波形の移動・ピーク整列・DC除去・ループバック補正はしていない。

![中断後の15秒新規取得・IR・相対応答](p4-3-school-loopback-reopen-01.png)

## 引き続き区別する留意点

両試行とも前無音中の冒頭1,024標本が完全ゼロ。その後の長いゼロ埋めはなく、再取得の後無音12–15秒RMSは−113.060046279 dBFSだった。中断の終端と通常完了の後無音を同じ条件で評価しない。

API時刻は従前と同様、ADC/DAC各1,050件（中断）・1,406件（再取得）の不連続診断がある。原因未確定として保持し、波形補正や物理クロックドリフト認定に使わない。欠損通知なしは物理的な全標本の欠損ゼロを証明するものではない。

今回の完了範囲は事前に定めた機器・設定の取得検証である。別機器・PHONES経路・別設定、USB切断／再接続、電源断、native driverの停止不能、任意長時間の安定性は実機未検証。55秒励振では取得だけを確認し、逆FIR・IR・遅延は未評価のまま保持する。これらを今回の成功へ含めず、P4全体の完了とも表記しない。

## 再現と工程の完了

[中断・再取得の研究用点検スクリプト](p4_3_review_cancel_reopen.py)と既存の15秒解析スクリプトを使う。原bundle・参照bundleは書き換えず、新しい出力先を指定する。詳細な実行引数は各スクリプトの`--help`で確認できる。

```bash
.venv/bin/python docs/research/p4_3_review_cancel_reopen.py /workspace/analysis/p43-school-loopback-cancel-reopen-01-original --long-reference /workspace/analysis/p43-school-loopback-long-01-original/school-loopback-long-01 --short-reference /workspace/analysis/p43-school-loopback-02-05-original/school-loopback-02 --output-json /workspace/analysis/cancel-reopen-review-new.json
```

```bash
MPLCONFIGDIR=/workspace/.cache/matplotlib XDG_CACHE_HOME=/workspace/.cache .venv/bin/python docs/research/p4_3_review_capture.py /workspace/analysis/p43-school-loopback-cancel-reopen-01-original/school-loopback-reopen-01 /workspace/analysis/reopen-review-new
```

独立レビューでも状態・全callback・原本不変・実励振と設定の一致を確認した。製品コード、依存、既定値、数値受入基準は変更していない。

| P4.3の予定項目 | 証拠 |
| --- | --- |
| 単発15秒・振幅・末尾・全長IR | [初回結果](p4-3-school-loopback-01.md) |
| 独立5回・主ピーク遅延の観測安定性 | [反復結果](p4-3-school-loopback-repeats.md)、範囲≤0.1標本を達成 |
| 単一streamの60秒連続取得・原保存 | [60秒結果](p4-3-school-loopback-long-01.md) |
| Ctrl+C中断・部分保存・新規取得 | 本記録 |

ユーザーへの追加の実機操作依頼は現時点でない。次工程は別依頼のP4.4、利用者向けループバック校正API／CLIである。現行の取得結果に欠ける校正contextを推測で埋めたり、測定に自動適用したりしない。
