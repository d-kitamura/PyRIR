# P5.4 — 同一プロセス・試行間IR解析なしの5回取得

確認日: 2026-11-19（Asia/Tokyo）。[予定手順](p5-4-school-loopback-same-process-diagnostic.md)の28ファイルを受領・検査した。**全5回が同じPIDで実行され、今回も1標本差は再発しなかった。分数主ピーク推定の全範囲は約0.000008271標本だった。** 同じPythonプロセスを使うだけで毎回2回目がずれるという説明は支持されないが、原因の特定・解消を意味しない。

## 原本と取得の整合

- 添付`school-loopback-same-process-01.zip`、`sediment://file_00000000efcc821187ff0e394a887cc8`、19,825,792 bytes。
- ZIP SHA-256 `5acaa80401d3ec537f04285748292bc4dc49cb873fdb77a630f82ce1edc542d4`。28ファイル、展開後31,769,103 bytes。パス・重複・symlink・暗号化・容量・CRCを検査し、新規作業先へ展開した。
- `group.json`はcompleted、planned5／attempts5／not_run0、全attempt completed／exit0、**PID 50792**。各argv・stdout JSON・group.report・raw bundleの参照と取得値が整合。stderrは全回空、元stdoutのquality／reasons／warnings／source_warningsは空。共有から省いたWAVのloader警告と区別する。
- groupに記録された製品7ファイルと診断補助スクリプトのSHA-256は、クラウド現ソースのバイトhashと厳密一致。改行変換で一致させたものではない。依存DLLやOS全体、未記録の製品ファイルまで同一と認証した意味ではない。
- 実xは音響01/rawの`r_000002`とfloat32のbit・shape・設定・元bundle/record provenanceが一致。48 kHz、−30 dBFS、720000標本。取得要求・選択・外部setupは校正03と一致。各取得時の一覧は05と収集時刻以外一致。単発取得のcontextはNoneのまま保存されている。
- 取得は全回valid／complete、720000標本、独立stream ID5個。1407 callback、各512 frames、最後に所定長として128標本を保持。counter／連番矛盾、取得flags／errors／reasons、クリップ候補・範囲超過は0。
- 冒頭1024標本のゼロは全回共通で保持。API ADC/DAC時刻不連続は各1406件、最大stepは開始直後に42/42/42/43/42 ms。DAC−ADCは約1552標本。reported latencyは入力14.6667／出力17.6667 msで従来どおり。物理遅延や標本欠損へ読み替えない。
- 群記録はJST12:14:28.063417〜12:16:05.098328。音声stream開始は12:14:33〜12:15:49で、開始間隔19.142623〜19.156806秒、前finish→次start4.063128〜4.077391秒。別プロセス群の約21.29秒／6.21秒より短く、プロセス保持以外の条件差として記録する。時刻は壁時計であり音声clockではない。

詳細は[取得検査JSON](p5-4-school-loopback-same-process-acquisition-review.json)と[再現コード](p5_4_review_same_process_acquisition.py)。保存ブロックとmetadataの現callbackへの再投入は全5回で原録音・実x・記録と一致した。全28原ファイルは検査前後で不変。ネイティブdriverから配列が渡る過程そのものの再現ではない。

## 原波形と主ピークの比較

[原波形JSON](p5-4-school-loopback-same-process-raw-comparison.json)／[図](p5-4-school-loopback-same-process-raw-comparison.png)／[再現コード](p5_4_compare_same_process_raw.py)を保存した。1.1–11.1秒の0.5秒窓×20について、今回trial001に対する他4回も、前回別プロセス01に対する今回5回も、±3標本の最良整数差はすべて0。波形移動・gain最適化・除外・探索拡大はしていない。整数窓比較で微小ドリフトや短い変動の不存在を保証しない。

[IR再解析JSON](p5-4-school-loopback-same-process-reanalysis.json)は[前回の共通逆FIR解析](p5-4-school-loopback-process-reanalysis.json)へhashで結び付けた。[再現コード](p5_4_reanalyze_same_process_raw.py)で実xから逆FIRを再設計し、float64係数payloadが前回と厳密一致することを確認して今回の5原録音へ適用した。係数SHA-256は`9638d9bb5a0edb2dd2bf6f29fe7384b3346c811bae84f50335a153d7b0050f23`。同じ有限sinc方式・探索範囲で全5回success。

| 試行 | 推定主ピーク遅延［標本］ |
| --- | ---: |
| trial-001 | 1623.4883277048291 |
| trial-002 | 1623.4883212475111 |
| trial-003 | 1623.4883231470790 |
| trial-004 | 1623.4883246817542 |
| trial-005 | 1623.4883194334795 |

- 中央値: 1623.488323147079標本、約33.822673 ms。
- 全範囲: **0.00000827134954307標本**。
- MAD: 0.00000189956790564標本、標本標準偏差: 0.00000318125586208標本。
- 今回中央値−別プロセス群中央値: ＋0.0000190899509107標本。

微小な桁は数値指標の差であり、その桁までの実機精度を保証しない。Windows保存qは未受領のため、共通Linux係数での比較と保存校正の適用を区別する。原波形不変・全試行を保持し、新校正は作成していない。派生IRのNPYは作業領域に残し、Gitへは報告・再現コード・図を保存する。

## 三群から分かる範囲

| 群 | Pythonプロセス | 試行間IR解析 | 全遅延範囲［標本］ |
| --- | --- | --- | ---: |
| 校正03 | 同一 | あり | 1.0000066013 |
| 別プロセス01〜05 | 毎回別 | なし | 0.0000107030 |
| 今回の同一プロセス01 | 同一 | なし | 0.0000082713 |

同一プロセスだけで必ず差が出るわけではない。過去校正02は解析ありでも安定していたので、IR解析の有無だけを原因と断定することもできない。初回逆設計、保持配列、保存処理、取得間隔、OS／driver状態、群間の時間経過等が残る。校正03と別プロセス群の間のRDP接続・録再前停止は前回の記録へ保持する。

Pythonソースを再確認し、取得結果が閉じたStreamを保持して再使用する経路や、逆設計・IR・ピークの作業配列が次の励振／入力バッファを移動する経路は見つからなかった。解析用x/yやピーク正規化workは独立コピー。校正は途中の解析・配列保持・索引保存を行い、その状態は単発取得と異なる。校正の共有AcquisitionControlはstop/cancel Eventのみを持ち、通常完了ではsetされず、setなら後続取得を止める。これらを原因と認定して変更する根拠はまだない。

## 実施済みの対照：通常の一括校正04を1群だけ

**以下は実施済みの操作記録であり、再実行しない。** [校正04の結果](p5-4-school-calibration-04.md)で初回だけ約1標本早い差を確認した。校正はunstable、追加録再は予定どおり停止。以下の「次」は結果受領前の案内を保持したもの。

現在の実機側・電気配線・48 kHz／Standard／512 Samples・gain／DSP・保存実xを維持し、通常の`audio calibrate`へ戻した固定5回を取得する。前日の03と今日の解析なし群の差を、現在の条件で確認するための対照である。**04の結果にかかわらず追加録再はいったん止め、全データをレビューする。** 安定するまでの取り直し、03の置換、外れ値除去、基準緩和は行わない。安定でも「今回再現せず」であり、原因解消や音響への自動移行にはしない。

プログラム更新・新スクリプトは不要。下の1行を同じPowerShellで実行する。新しい`school-calibration-04`へ保存するため、旧データは残る。15秒×5回に逆設計・解析・保存時間を加える。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio calibrate --inventory school-audio-devices-05.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --blocksize 0 --latency high --setup-json school-loopback-setup-03.json --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --repetitions 5 --output school-calibration-04
```

エラー／中断なら表示と残った保存物を共有し、再実行しない。全5回の処理が終了したら、校正のstable／unstableにかかわらず次の1行で17ファイルの抜粋ZIPを作る。WAV・巨大なresult配列だけをZIPから省き、元フォルダーはそのまま保持する。

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; from zipfile import ZipFile, ZIP_DEFLATED; root=Path('school-calibration-04'); trials=[root/('trial-%03d' % i) for i in range(1,6)]; assert all(len(list((d/'arrays').glob('*.npy')))==2 for d in trials), 'Expected 5 raw bundles with 2 NPY files each'; files=[root/'session.json',root/'result'/'manifest.json']+[p for d in trials for p in [d/'manifest.json',*sorted((d/'arrays').glob('*.npy'))]]; assert len(files)==17 and all(p.is_file() for p in files), 'Required file missing'; name='school-calibration-04-review.zip'; z=ZipFile(name,'x',compression=ZIP_DEFLATED); [z.write(p,p.as_posix()) for p in files]; z.close(); print(name, round(Path(name).stat().st_size/2**20,2), 'MiB')"
```

`school-calibration-04-review.zip`を共有する。以上の準備時点では04は未実施・未受領だった。録再を伴わないparser／設定照合とZIP処理の確認だけを行い、製品・診断補助・数値基準は変更していない。
