# P5.4 — 通常一括校正04の原録音・再解析と四群の比較

確認日: 2026-11-19（Asia/Tokyo）。**約1標本差が再発し、今回は1回目が早い。原録音にも対応する差があり、全5遅延は再計算で保存値と一致した。校正は`unstable`のまま適用しない。予定した限定比較を終え、追加の実機録再はいったん停止する。原因の層は未特定で、P5.4は未完了。**

## 受領物と条件

- 原ZIP: `school-calibration-04-review.zip`、20,260,101 bytes、SHA-256 `bcfb885cc467d3f780cd04de2eba1d9f43452ee71a6ba31166a3d2f2677c9d44`。
- session、5試行のraw manifest＋NPY各2個、result manifestの17ファイル。展開後37,671,840 bytes。相対パス・重複・symlink・暗号化・容量・CRCを検査し、新規作業先へ展開。全17原ファイルは検査前後で不変。
- [索引原本](p5-4-school-calibration-04-session.json)は5,669 bytes、SHA-256 `82e477c1fcd0ae8c59f094181a030844e83950a58a8ac45ebc6c6de288accd27`。作成12:26:45.350634／最終更新12:28:36.494931 JST。
- block `c50af6a1-255a-4508-bdda-d98c6044cbd0`、result bundle `f5df469a-f752-4b2c-8ca6-0c37c1465164`／record `r_000001`、calibration `6336f5e8-1717-4b8a-b323-cf27ae55e1d6`／version 1。
- settings／setupは[校正03](p5-4-school-calibration-03.md)と全項目一致。学校Windows 11＋URX44V、ASIO host2／device28、入力1／出力1、48 kHz、要求blocksize0／latency high。driver v2.1.11／Standard512は従前の申告であり、JSONによる現在の自動照会ではない。
- 実xは音響レベル確認01/rawの`r_000002`とfloat32のbit・shape・provenanceが一致。−30 dBFS、10秒ESS＋前1秒＋後4秒、720000標本。payload SHA-256 `ec1020e79475f4c9ba50a4ffd9ad96c19d064517d339ea760dea58dd982b8726`。逆設計α1e−8／4 GiB、探索−0.1〜1秒、WAV onを維持。

WAVとresultの大きな配列は共有対象外である。raw loaderのWAV欠落警告は今回の抜粋と整合するが、元Windows保存物全体を検査した意味ではない。result manifestの整合照合と、完全なsession loaderによる復元も区別する。原Windowsの製品revision／lock hashはnullのため、先の同一プロセス補助が記録した7ソースのhash一致を今回の全実行環境の証明へ拡張しない。

## 全5回の主ピーク遅延

取得・解析・集約保存は`completed`。全5回valid／推定success、採用5、除外・未実施0。

| 試行 | 保存値＝再計算値［標本］ |
| --- | ---: |
| trial-001 | **1622.4883255189270** |
| trial-002 | 1623.4883267764078 |
| trial-003 | 1623.4883255532404 |
| trial-004 | 1623.4883221962934 |
| trial-005 | 1623.4883211045467 |

- 中央値: 1623.4883221962934標本＝33.822673379089445 ms。
- 全範囲: **1.0000012574807897標本**（trial002−trial001）、約20.83336 µs。
- MAD: 0.000003356946990607標本、標本標準偏差: 0.4472128749085614標本。
- 状態: `unstable`、`provisional=true`、理由`stability_range_exceeded`。全範囲≤0.1標本という観測安定性の工学的基準を超える。

表示の細かい桁は実機の絶対精度ではない。`completed`は安定性合格を意味しない。4回の近接や小さいMADを根拠に初回を捨てず、過去の安定群へ差し替えない。これは用途を問わず全IRが無効という判定でもない。

[再解析JSON](p5-4-school-calibration-04-reanalysis.json)は、既存の[p4_4_reanalyze_calibration.py](p4_4_reanalyze_calibration.py)を変更せずに、保存実xから逆FIRを設計して全5原録音に適用した結果。全5遅延と集計統計は保存値を再現した。Linux qのfloat64 payload SHA-256 `9638d9bb5a0edb2dd2bf6f29fe7384b3346c811bae84f50335a153d7b0050f23`は前の共通逆FIR解析と一致する。Windows保存q／IRのNPY hashとは一致せず、元配列は未受領なので要素ごとの誤差は未検査。スカラーの再現と配列bit一致を混同しない。

## 原録音と取得診断

[原波形JSON](p5-4-school-calibration-04-raw-comparison.json)は既存の[p4_4_compare_raw.py](p4_4_compare_raw.py)による結果のバイト同一コピー。[群間比較JSON](p5-4-school-calibration-04-cross-group.json)と[再現コード](p5_4_calibration04_raw_plot.py)を別に保存した。1.1–11.1秒を0.5秒×20窓に分け、探索±3標本で同じ範囲を比較している。

- 今回trial001を基準にすると、trials002–005は**全20窓で最良整数差＋1**。比較の定義は`other[n+k]`対`reference[n]`である。
- 前の同一プロセス群trial001を基準にすると、今回trial001は全20窓で**−1**、他4回は全20窓で**0**。初回の波形が約1標本早いという保存遅延値と整合する。
- 群内の最良位置での相対RMS差は約0.000180〜0.000516。原振幅を使い、gain最適化・DC除去・外れ値除去はしていない。厳密な波形bit一致や全時刻での完全な時間移動は主張しない。

![原位置での比較と、診断に限り1標本参照位置を変えた比較](p5-4-school-calibration-04-raw-comparison.png)

図左は原位置、右は今回の向きに合わせて`y2[n+1]`を参照した診断表示のみ。原録音・校正値は変更していない。旧比較スクリプトの図は以前の差に合わせた`y2[n−1]`固定なので今回使用せず、上記の小さな再現コードで正しい向きの図を作った。

[取得検査JSON](p5-4-school-calibration-04-acquisition-review.json)では、既存の[p4_4_review_acquisition.py](p4_4_review_acquisition.py)による検査と、設定・出自・一覧等の追加照合を分けて記録した。

- 5個の独立stream、全回720000標本、1407 callback×512 frames、最終callbackの保持128標本。連番・counter矛盾、取得flags／errors／reasons、クリップ候補・範囲超過は0。現在一覧05とは収集時刻以外一致。
- 冒頭1024ゼロは全回共通で保持。それ以降の最長ゼロ列は2標本。peakは約−32.71 dBFS、12–15秒の末尾RMSは約−112.96〜−113.01 dBFS。
- ADC／DACのAPI時刻不連続は各1406件、開始直後の最大stepは42／43／42／42／42 ms。2回目の8 ms stepも記録したが、短い遅延の1回目に特有の異常ではない。API時刻から物理標本欠損を確定しない。
- DAC−ADCは約1552標本、reported latencyは入力14.6667／出力17.6667 ms。今回の実測遅延の代わりに差し引かない。
- 開始間隔21.007095〜21.105623秒、前finish→次start5.927066〜6.024882秒。時刻は壁時計であり音声clockではない。
- 保存ブロックとmetadataを現callbackへオフライン再投入した結果は、全5回で原録音・実x・記録と一致。native driverから配列が渡る過程を再現した意味ではない。初回だけを説明する取得診断の差は見つからなかった。

## 四群で絞れたことと残る限界

| 群 | Pythonプロセス | 試行間IR解析 | 全遅延範囲［標本］ | 原録音の整数位置差 |
| --- | --- | --- | ---: | --- |
| 校正03 | 同一 | あり | 1.0000066013 | 2回目が1標本早い |
| 別プロセス01〜05 | 毎回別 | なし | 0.0000107030 | 今回比較した窓ではなし |
| 同一プロセス01 | 同一 | なし | 0.0000082713 | 今回比較した窓ではなし |
| 校正04 | 同一 | あり | 1.0000012575 | **1回目が1標本早い** |

1. サブサンプルのピーク推定だけが雑音で揺れた説明より、録再のディジタルな標本対応が約1つ変わった説明を第一仮説として維持する。信号途中の1標本欠損を確認したという意味ではない。
2. 差は2回目に固定されていない。04では最初の録音から差があるため、**直前の試行のIR解析は必要条件ではない**。同一Pythonプロセスだけで必ず差が出る説明も支持されない。
3. 通常校正には初回録音前の逆設計があり、単発取得とは数値計算・保持メモリ・初期化の順序も異なる。試行間IR解析の有無だけを単独操作した実験ではない。過去の校正02はIR解析ありでも安定しており、解析の存在だけを原因にしない。
4. 開始間隔、時間経過、native状態等も異なる。前日の03と別プロセス群の間のRDP接続と録再前停止は[前の結果](p5-4-school-loopback-process-results.md)へ保持する。小数差を群間の物理精度や確率推定へ読み替えない。

## オフラインのソース確認

製品Pythonの独立コピー・Stream終了・共有stop/cancel Eventの再確認では、次の励振／入力配列を1標本動かす経路は見つからない。[前の検査](p5-4-school-loopback-same-process-results.md)を維持する。

新規CLIプロセスでsounddeviceが事前importされていない通常経路では、`audio calibrate`は初回逆設計→取得→機器検査→sounddevice初回import／PortAudio初期化→Stream open/startの順になる。単発取得には初回逆設計がない。[sounddevice 0.5.6公開ソース](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/src/sounddevice.py)の`_initialize()`と末尾のmodule-level呼出しを確認した（[取得済み出典](p4-1-audio-sources.md)、SHA-256 `d77bf40ba945491538dd6a93b5fb8f45d051c10689f0e10c0b928ef89f172891`）。この順序差が原因だと確定したわけではない。

PortAudio v19.7.0の公開[ASIO実装](https://github.com/PortAudio/portaudio/blob/v19.7.0/src/hostapi/asio/pa_asio.cpp)のStartStream／callbackと[buffer processor](https://github.com/PortAudio/portaudio/blob/v19.7.0/src/common/pa_process.c)の初期化も限定的に確認した。出力bufferのゼロ初期化、processor／flagsのreset、ASIOStart等はあるが、今回の1標本差を説明できる分岐は特定できなかった。これは上流全体の無欠陥の証明ではない。記録された版は`PortAudio V19.7.0-devel, revision unknown`で、公開tagとユーザーPCが実際にロードしたDLLの対応は未確定。driver／機器内部を含め、発生層の帰属は残件とする。

## 作業の区切り

予定した04の固定5回比較と受領データのレビューを完了した。**追加録再・校正05・安定するまでの取り直しは案内しない。現時点で利用者の追加操作は不要。** 全群・失敗・警告を保持し、04をI/O遅延補正へ適用せず、旧安定群への差替え・基準緩和・初回除外・機種固有の1標本修正もしない。未補正音響測定へも自動移行しない。

今後の論点は、実ロードnative実装との対応と開始原点の決まり方を根拠付きで切り分けられるかである。現データと限定ソース確認だけでは原因や修正を確定できない。製品コード・依存・数値基準は不変。原データによる再解析・取得検査・図の確認、新研究スクリプトのRuff check／formatを実施し、無変更の製品全試験は再実行していない。大きな原／派生配列は作業領域に保持し、Gitへは報告・診断JSON・図・再現コードのみを追加する。
