# P5.4 — 同一Pythonプロセス・試行間IR解析なしの診断

準備日: 2026-11-19（Asia/Tokyo）。同日、原データを受領し、[確認結果](p5-4-school-loopback-same-process-results.md)を記録した。**同じPIDの5回に1標本差は再発せず、推定範囲は約0.000008271標本。以下は実施済み手順で再実行しない。** [別プロセス5回](p5-4-school-loopback-process-results.md)に続き、同一Pythonプロセスから既存`audio acquire`を5回直接呼ぶ条件を比較した。製品の取得実装・数値基準・校正状態は変更していない。

## 比較する内容

| 群 | Python | 各録再のstream | 試行間IR解析 |
| --- | --- | --- | --- |
| 校正03 | 同一プロセス | 毎回独立open/start/stop/close | あり |
| 別プロセス01〜05 | 毎回別プロセス | 毎回独立open/start/stop/close | なし |
| 今回 | 同一プロセス | 毎回独立open/start/stop/close | なし |

この三群で初期化・保持状態と解析処理の関係を絞る。プロセス寿命以外にも初回逆設計・保持メモリ・取得間隔・経過時間が変わり、完全に一変数だけの比較ではない。今回は一つのstreamを連続して使う方式ではない。稀な差が5回出なかったことを一般的な保証とせず、安定するまでの追加反復はしない。

診断補助[p5_4_acquire_same_process.py](p5_4_acquire_same_process.py)は固定5回を一つのPIDで実行し、群記録`group.json`にPID・時刻・コマンド・実行ソースのhashを保存する。各回の標準出力／標準エラーも残す。終了コード非ゼロ、品質／保存警告、取消等で次の試行を止める。取得済み原bundleを変更せず、IR解析・再試行・校正contextの生成は行わない。

## 操作

今朝の実機側から行い、RDP接続へ切り替えない。電気ループバック配線、HA−8／48V OFF／送りとDSP OFF、48 kHz／Standard／512 Samples、現在の出力レベルを維持する。利用者は前回から再起動・再接続・driver設定変更なしと回答済み。RDP時のcatalog不一致は録再開始前の停止であり、成功試行へ数えない。

1. GitHubの[診断スクリプト](https://github.com/d-kitamura/PyRIR/blob/main/docs/research/p5_4_acquire_same_process.py)を開き、**Download raw file**で保存する。現在使っているPyRIRフォルダー直下（`.venv`と同じ階層）へ`p5_4_acquire_same_process.py`として置く。プログラム全体の更新やvenvの作り直しは不要。
2. そのフォルダーのPowerShellで下記を1行全体として実行する。計75秒＋保存時間で、試行開始ごとに同じPIDを表示する。保存先は新しい`school-loopback-same-process-01`だけを使い、旧群を残す。

```powershell
.\.venv\Scripts\python.exe .\p5_4_acquire_same_process.py --output-root school-loopback-same-process-01 -- --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --inventory school-audio-devices-05.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --blocksize 0 --latency high
```

エラーや警告で止まったら再実行せず、表示と作成済みフォルダーを保持して共有する。中断はCtrl+Cを1回押し、部分保存・終了を待つ。これは通常の校正sessionではなく、`group.json`と`trial-001`〜`005`という5原bundleの診断群である。WAV保存は既定onを維持する。

3. 全5回が正常終了した場合だけ、次の1行で共有ZIPを作成する。group、標準出力／エラーログ10個、原manifest/NPY 15個、一覧とsetupの計28ファイル。元WAVは保持し、ZIPからだけ省く。同名ZIPは上書きしない。

```powershell
.\.venv\Scripts\python.exe -c "import json; from pathlib import Path; from zipfile import ZipFile, ZIP_DEFLATED; root=Path('school-loopback-same-process-01'); g=json.loads((root/'group.json').read_text(encoding='utf-8')); assert g['status']=='completed' and len(g['attempts'])==5 and g['not_run_trials']==0, 'Group incomplete; keep all data and report'; trials=[root/('trial-%03d' % i) for i in range(1,6)]; assert all(len(list((d/'arrays').glob('*.npy')))==2 for d in trials), 'Expected 2 NPY files per trial'; files=[root/'group.json',*sorted(root.glob('trial-*.stdout.txt')),*sorted(root.glob('trial-*.stderr.txt'))]+[p for d in trials for p in [d/'manifest.json',*sorted((d/'arrays').glob('*.npy'))]]+[Path('school-audio-devices-05.json'),Path('school-loopback-setup-03.json')]; assert len(files)==28 and all(p.is_file() for p in files), 'Required file missing'; name='school-loopback-same-process-01.zip'; z=ZipFile(name,'x',compression=ZIP_DEFLATED); [z.write(p,p.as_posix()) for p in files]; z.close(); print(name, round(Path(name).stat().st_size/2**20,2), 'MiB')"
```

`school-loopback-same-process-01.zip`を共有し、音響配線へはまだ戻さない。受領後にPID／ソースhash／実x／各取得条件・診断・原波形・共通逆FIRの遅延推定を照合する。新群の安定／不安定にかかわらず全試行を保持し、既存校正の差替えや波形整列は行わない。

## 準備時の検証と限界

[診断補助の試験](test_p5_4_acquire_same_process.py)は疑似CLIで同一PID・5回と固定宛先・警告／非ゼロ終了／例外／割込み時の後続停止・既存root拒否・引数検査・import時の音声backend未読込みを確認する。取得コアは既存製品で、この試験をWindows実録再の成功と扱わない。PowerShellは未実行。ZIP処理は一時的な模擬構造で内容・対象数・不完全群拒否・非上書きを確認する。製品コードに変更がないため全製品試験は再実行しない。
