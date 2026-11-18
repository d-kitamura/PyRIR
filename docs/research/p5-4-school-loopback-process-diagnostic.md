# P5.4 — 別Pythonプロセスによるループバック診断

準備日: 2026-11-18（Asia/Tokyo）。2026-11-19に5回の原データを受領・検査し、[結果](p5-4-school-loopback-process-results.md)を記録した。今回1標本差は再発しなかった。以下は実施済み操作の記録で、再実行しない。利用者が[校正03](p5-4-school-calibration-03.md)の調査続行を依頼したことを受けた、固定5回の比較手順である。製品・数値基準は変更していない。

## 目的と比較条件

第一仮説は入出力のディジタルな標本対応／開始原点の1標本変化。現行の`audio calibrate`は同じPythonプロセスでstreamを5回開き、試行間に保存・IR解析を行う。今回は既存`audio acquire`をそれぞれ別Pythonプロセスで起動し、保存後に終了する。録再コア、実x、機器・driver・録再要求は維持する。

変わるものはプロセス寿命だけでなく、ライブラリ初期化、保持メモリ、試行間のIR解析負荷と間隔も含む。差が消えても原因解消やプロセス寿命単独の効果とせず、差が出れば同一プロセス内の校正反復だけに限定された現象ではないと整理する。安定した群へ元03を置換せず、1群5回と事前に固定し、結果に応じた次の調査を別に設計する。

条件は学校Windows 11／URX44V、Yamaha Steinberg USB Driver v2.1.11、48 kHz／ASIO Standard／512 Samples。電気接続はLINE L→TRS-XLR→INPUT1、HA表示−8、48V OFF、CH1全SEND TO／PCモニターOFF。CH3 D.Gain・STEREO・LINE OUTは各0、既に申告されたEQ等OFFを維持する。ギターアンプ／マイク接続へ戻さない。

前回からPCや機器の再起動・USB再接続・配線や設定の変更があれば、その事実を先に共有して比較条件へ記録する。同一の接続継続を推測しない。音声アプリの起動やWindows出力先の変更を取得途中に行わない。

## 利用者の操作

既存の`.venv`・保存データがあるPyRIRフォルダーのPowerShellで、下記を各ブロック1行として実行する。プログラム更新・励振再生成は不要。

まず、全保存先が新規で入力ファイルがあることを音なしで確認する。既存の5出力名・ZIP名が一つでもあれば開始しない。

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; required=['school-audio-devices-05.json','school-loopback-setup-03.json','school-acoustic-level-01/raw/manifest.json']; names=['school-loopback-process-%02d' % i for i in range(1,6)]+['school-loopback-process-01-05.zip']; assert all(Path(p).is_file() for p in required), 'Required file missing'; assert not any(Path(p).exists() or Path(p).is_symlink() for p in names), 'Output already exists; keep it and report'; print('診断準備OK')"
```

「診断準備OK」の場合だけ次へ進む。次の1行が順番に5回取得する。1回15秒、計75秒＋起動・保存時間。各回でJSONを表示し、非ゼロ終了または品質／保存警告があれば後続を止める。正常完了でも遅延が安定したという意味ではなく、後で全波形を検査する。

```powershell
1..5 | ForEach-Object { .\.venv\Scripts\python.exe -m pyrir audio acquire --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --inventory school-audio-devices-05.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --blocksize 0 --latency high --output ("school-loopback-process-{0:D2}" -f $_) | Tee-Object -Variable PyrirProcessReport; if ($LASTEXITCODE -ne 0) { throw "取得を停止しました。表示と保存結果を残してください。" }; $PyrirProcessResult = ($PyrirProcessReport -join [Environment]::NewLine) | ConvertFrom-Json -ErrorAction Stop; if ($PyrirProcessResult.status -ne 'valid' -or @($PyrirProcessResult.quality).Count -gt 0 -or @($PyrirProcessResult.reasons).Count -gt 0 -or @($PyrirProcessResult.warnings).Count -gt 0 -or @($PyrirProcessResult.source_warnings).Count -gt 0) { throw "診断に警告があります。表示と保存結果を残してください。" } }
```

各出力先`school-loopback-process-01`〜`05`が通常の正本bundleである。`session.json`や`raw`子フォルダーは作らない。WAVは製品既定onのまま保存する。`audio acquire`はsetup入力に対応しないため、setup-03は今回も同じ物理設定という申告の控えとして使い、新群の校正context／blockを作ったことにはしない。

エラー・中断時はここで止め、表示と保存済みフォルダーを保持して共有する。同じ行を再実行したり、番号を飛ばしたり、残りだけを追加しない。中断が必要ならCtrl+Cを1回押し、保存と終了を待つ。一覧変更のエラーなら新しい一覧を取得して再選択する段階へ戻る。古いIDで照合を迂回しない。

5回正常終了した場合、次の1行で共有用ZIPを作成する。manifest＋原NPY各2本の5組と一覧・setupの計17ファイルを収める。WAVだけを共有から省き、元データは残す。同名ZIPは上書きしない。

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; from zipfile import ZipFile, ZIP_DEFLATED; roots=[Path('school-loopback-process-%02d' % i) for i in range(1,6)]; assert all((d/'manifest.json').is_file() and len(list((d/'arrays').glob('*.npy')))==2 for d in roots), 'Expected 5 bundles with 2 NPY files each'; files=[p for d in roots for p in [d/'manifest.json',*sorted((d/'arrays').glob('*.npy'))]]+[Path('school-audio-devices-05.json'),Path('school-loopback-setup-03.json')]; assert len(files)==17 and all(p.is_file() for p in files), 'Required file missing'; name='school-loopback-process-01-05.zip'; z=ZipFile(name,'x',compression=ZIP_DEFLATED); [z.write(p,p.as_posix()) for p in files]; z.close(); print(name, round(Path(name).stat().st_size/2**20,2), 'MiB')"
```

作成した`school-loopback-process-01-05.zip`を共有する。WAV未同梱による読込警告を、元のWAV保存失敗へ読み替えない。

## 受領後の検査と準備の確認範囲

全5原bundle・設定・保存実x・取得診断を照合し、各原録音の20区間比較を行う。校正03との比較にも同じ解析条件を用いる。同じクラウド上の逆FIRを両群へ適用する派生解析を行う場合、元Windowsの保存qを使った校正適用と区別する。ずれが全区間で一定か、途中で変化するか、APIの報告・callback連番・標本数と関連するかを調べる。原波形移動や外れ値除去は行わない。

準備時、現在のCLI parserで5出力名の引数を読込み、AcquisitionConfigとAudioSelectionの全項目が校正03索引と一致することを独立担当が確認した。単発取得・校正はいずれも同じ`acquire`／ASIO選択／Stream／start／stop処理を使う。保存実xの型・長さ・hashと取得要求も静的照合する。Pythonの準備／ZIP処理は一時フォルダーで対象構造・内容・非上書きを確認する。クラウドにPowerShellはなく、PowerShellの実行確認やWindows実機録再はしていない。製品コード変更がないため全製品試験の再実行は行わない。
