# Windows 11でソース版を使って最初のIRを測る

1台のオーディオインターフェースからスイープを再生し、同じ機器に接続したマイクで録音する手順。最初の1回は校正なしで、スピーカー・空間・マイク・入出力機器を含む相対インパルス応答（IR）を保存する。下の例のうち、実際に音が出るのは手順4と5である。各欄を上から**同じPowerShellで1行ずつ**実行し、エラーが出た行で止めて内容を確認する。[この版の検証報告](source-validation-report.md)

## 1. ソースとPythonを準備する

Windows 11 x64、64-bit版のPython 3.12、Git、使用するオーディオ機器のWindowsドライバを用意する。Python 3.13のみが入っているPCでは3.12を追加し、`py -3.12` で選択する。非公開リポジトリの複製にはGitHubのアクセス権が必要。空き容量はソースとは別に確保する。48 kHz・15秒の模擬測定では、WAV込みの測定1回で約114 MiBを使用した。条件・保存内容で変わる。[Python for Windows](https://www.python.org/downloads/windows/)／[Git for Windows](https://gitforwindows.org/)／[依存関係](dependencies.md)

**新しく複製する場合**は、作業場所でPowerShellを開き、次を実行する。同名のフォルダーが既にある場合は、別の空き場所を選ぶ。最後の行はこのガイドで検証したソース版を選ぶ操作で、新しい複製にだけ適用する。手順書と検証報告はそのコミットの後で追加したため、切り替え後もGitHubのmainでこのガイドを開いたまま読み進める。[mainの手順書](https://github.com/d-kitamura/PyRIR/blob/main/docs/source-measurement-guide.md)

```powershell
git clone https://github.com/d-kitamura/PyRIR.git PyRIR-source
Set-Location .\PyRIR-source
git switch --detach 7609a5e0527e0e53a11f5adc0e81dd3263388ff1
```

**既に複製したフォルダーを使う場合**は、その直下（`pyproject.toml` がある場所）でPowerShellを開き、次から始める。現在のソースが上記コミットと異なる場合は、その版での測定として記録する。

```powershell
git rev-parse HEAD
git status --short
py -3.12 -c "import struct,sys; print(sys.version, struct.calcsize('P')*8)"
```

表示で3.12系と64ビットを確認する。`git status --short` にローカル編集があれば、その変更も測定記録に残す。次の仮想環境作成は、新しい複製で最初の1回だけ行う。フォルダーごとに作成し、仮想環境を有効化する操作は不要。

```powershell
py -3.12 -m venv .venv
$Py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $Py -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
& $Py -m pip install --no-deps --no-build-isolation -e .
& $Py -m pip check
& $Py -m pyrir audio --help
```

`pip check` で `No broken requirements found.`、ヘルプに `devices`・`check`・`level-check`・`measure`・`measurement-info` が表示されたら準備完了。既にこの複製の環境を作成済みなら、同じPowerShellで `$Py` の行から使える。

## 2. 配線し、現在の機器一覧を保存する

マイクをインターフェースの入力へ、測定出力をアンプの対応入力またはアクティブスピーカーへ接続する。**マイク入力を同じ測定出力に送り返すモニター経路を切り、アンプやスピーカーの音量を下げておく。** マイクの電源・入力モード、端子とチャンネルの対応は使用機器に合わせる。入出力が同じドライバ・同じサンプルクロックで動くことを確認する。この例は48 kHzなので、機器の設定画面も48 kHzに合わせる。

保存先は毎回、ホームフォルダーの下に新しく作る。続いて、機器のメーカー製ASIOドライバを使う場合は `ASIO`、WindowsのWASAPI共有は `shared`、排他は `exclusive` と入力する。WASAPIの排他は対象機器で動作を確認する必要がある。まず共有モードから確認できる。[機器・モード別の確認範囲](audio-support-matrix.md)

```powershell
$RunDir = (New-Item -ItemType Directory -Path (Join-Path $env:USERPROFILE ('PyRIR-run-' + (Get-Date -Format yyyyMMdd-HHmmss))) -ErrorAction Stop).FullName
git rev-parse HEAD | Set-Content -LiteralPath (Join-Path $RunDir 'source-commit.txt') -Encoding ascii
$Mode = Read-Host '使用する方式を ASIO / shared / exclusive のいずれかで入力'
if ($Mode -notin @('ASIO','shared','exclusive')) { throw '方式を選び直してください。' }
$DriverArgs = @()
if ($Mode -eq 'ASIO') { $DriverArgs = @('--enable-asio') }
$Inventory = Join-Path $RunDir 'devices.json'
& $Py -m pyrir audio devices @DriverArgs --output $Inventory
if ($LASTEXITCODE -ne 0) { throw 'デバイス列挙のエラーを確認してください。' }
$List = Get-Content -LiteralPath $Inventory -Raw -Encoding UTF8 | ConvertFrom-Json
$List.hostapis | Format-Table index,name
$List.devices | Format-Table index,host_api,name,max_input_channels,max_output_channels,default_sample_rate_hz -AutoSize -Wrap
```

ASIOは `ASIO`、WASAPIは `Windows WASAPI` のhost APIを選ぶ。そのAPIに属する行で、入力・出力に使う**同一の機器**を確認する。WASAPIでは入力と出力が別々のデバイスIDで列挙されることがある。ASIOの一覧を取得するときに使ったDLLの選択（`--enable-asio`）は、照会・録再でも揃える。USB再接続、API変更、RDP接続、Windowsの既定デバイス変更後などに `audio catalog changed` が出たら、手順2を新しい保存先でやり直し、新しい一覧から各IDを選び直す。

## 3. 入出力を選び、音を出さずに開けるか確かめる

一覧のhost API・deviceの **indexは0始まり**、そのデバイス内で選ぶ **チャンネルは1始まり**。物理端子が何番のチャンネルに届くかは、ドライバやミキサーのルーティングも確認する。WASAPIの「開くch数」は選んだchを含むストリーム全体のチャンネル数で、ドライバで使える数を入出力別に指定する。例えば2chのエンドポイントの左だけを使うなら、開く数が2、選択chが1になる。ASIOでは選択chをドライバに直接指定する。[チャンネルの扱い](audio-devices.md)

```powershell
$ApiIndex = Read-Host '選んだhost APIのindex'
$InputIndex = Read-Host '選んだ入力デバイスのindex'
$OutputIndex = Read-Host '選んだ出力デバイスのindex'
$MicChannel = Read-Host 'マイク入力のチャンネル（1始まり）'
$SpeakerChannel = Read-Host '測定出力のチャンネル（1始まり）'
$Clock = Read-Host '同一機器・共通クロックと確認した根拠（機種名と接続など）'
$IoArgs = @('--inventory',$Inventory,'--host-api',$ApiIndex,'--input-device',$InputIndex,'--output-device',$OutputIndex,'--input-channel',$MicChannel,'--output-channel',$SpeakerChannel,'--sample-rate','48000','--clock-evidence',$Clock) + $DriverArgs
if ($Mode -ne 'ASIO') { $IoArgs += @('--wasapi-mode',$Mode.ToLowerInvariant(),'--input-stream-channels',(Read-Host 'WASAPI入力で開くch数'),'--output-stream-channels',(Read-Host 'WASAPI出力で開くch数')) }
& $Py -m pyrir audio check @IoArgs --output (Join-Path $RunDir 'format-check.json')
if ($LASTEXITCODE -ne 0) { throw '入出力の形式照会が失敗しました。ID・レート・chと診断を確認してください。' }
& $Py -m pyrir audio check @IoArgs --probe-duplex --output (Join-Path $RunDir 'duplex-check.json')
if ($LASTEXITCODE -ne 0) { throw '全二重で開けませんでした。他アプリの占有と診断を確認してください。' }
```

1回目は各方向の形式を照会し、2回目は全二重ストリームを開いて、開始せず閉じる。両方の `status` が `passed`、2回目の `duplex_probe.status` が `passed` で次へ進む。ここまでで確認できたのはドライバが条件を受け付けたことまで。実際の端子に音が通るかは次で確認する。

## 4. 低いレベルで1回だけ録再する

リポジトリにある測定条件の例を今回の保存先にコピーする。内容は48 kHz、20 Hz〜20 kHz、前無音1秒＋スイープ10秒＋後無音4秒、公称出力−36 dBFS。ファイル名に `school` が入っているが、機器名・端子番号・ゲイン設定を含まない。デジタル出力レベルからスピーカーの音圧は決まらないので、実機の音量と配線を確認してから録再を開始する。[測定条件の原本](research/school-p61-minus36.json)／[各設定を変えたときの影響](parameter-guide.md)

```powershell
$ConfigFile = Join-Path $RunDir 'measurement-config.json'
Copy-Item -LiteralPath '.\docs\research\school-p61-minus36.json' -Destination $ConfigFile
Get-Content -LiteralPath $ConfigFile -Encoding UTF8
$LevelDir = Join-Path $RunDir ('level-' + (Get-Date -Format HHmmssfff))
& $Py -m pyrir audio level-check @IoArgs --measurement-config $ConfigFile --output $LevelDir
```

音を出した後、画面と保存された `session.json` の両方を確認する。レベル確認は録音終了後に値が出る。次の表示は機器を使わない。

```powershell
$Level = Get-Content -LiteralPath (Join-Path $LevelDir 'session.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$Level | Select-Object status,acquisition_status,captured_samples
$Level.levels.input | Select-Object state,peak_dbfs,rms_dbfs
$Level.quality_diagnostics.clipping | Select-Object state,count,longest_run
$Level.warnings | Format-Table code,message -Wrap
```

- `status=completed`、`acquisition_status=valid`、この例なら `captured_samples=720000`。入力が全ゼロ、スイープが聞こえない、または実際の音量が過大なら、端子・ルーティング・音量を見直す。
- `clipping.count` が正なら、入力や途中の機器のゲインを下げて再試行する。弱い入力では、末尾や前無音のRMSと見比べ、背景雑音に埋もれていないか原録音を確認する。途中のアンプやスピーカーで生じた歪みは、クリッピング候補が0件でも起こり得る。
- ゲイン・配線・設定を変えたら `$LevelDir = ...` の行から新しい保存先で繰り返す。途中で停止・失敗した場合も、生成済みのセッションとエラー文を残す。実機の機種、ドライバ版、ゲイン、配置・距離・DSPの状態を記録しておく。[品質診断の説明](measurement-quality.md)

## 5. 同じ条件のままIRを測定し、読み戻す

レベル確認に合格した物理設定で、次を1回実行する。再び15秒間の録再を行い、原録音を先に保存してからIRを計算する。

```powershell
$MeasureDir = Join-Path $RunDir ('measurement-' + (Get-Date -Format HHmmssfff))
& $Py -m pyrir audio measure @IoArgs --measurement-config $ConfigFile --output $MeasureDir
```

次のコマンドは再生・録音を行わず、保存された索引と参照先の正本を照合する。読み戻し成功の終了コード0に加え、測定自体の状態も確認する。

```powershell
$JsonLines = & $Py -m pyrir audio measurement-info $MeasureDir
if ($LASTEXITCODE -ne 0) { throw '保存物を読み込めません。セッションフォルダー全体とエラー文を確認してください。' }
$Info = ($JsonLines -join [Environment]::NewLine) | ConvertFrom-Json
$Info | Select-Object status,acquisition_status,response_computed,result_verified
$Info.levels.input | Select-Object peak_dbfs,rms_dbfs
$Info.quality_diagnostics.windows.pre.levels | Select-Object state,rms_dbfs
$Info.quality_diagnostics.windows.tail.levels | Select-Object state,rms_dbfs
$Info.warnings | Format-Table code,message -Wrap
$Info.bundle_warnings
```

この未補正測定で `completed`、`valid`、`response_computed=True`、`result_verified=True` なら、原録音から計算したIRが保存されて読み戻せている。警告があるときは、その回の原録音・設定と一緒に解釈する。前後窓の `state=zero` や `rms_dbfs` が空の場合もある。原因を確認する際は `$Info.quality_diagnostics` の各窓の `state` と `reasons` を読む。警告のない結果にも、系が測定中に静止していたことや十分なSNRの保証は含まれない。

**保管する単位は `$MeasureDir` のフォルダー全体**。上位には `session.json`、`raw` には実際に再生した励振と取得した原録音、`result` には全長IRなどのNPY正本と数値を識別する `manifest.json` がある。既定の交換用WAVはfloat32。次で今回の録音（`recording`）と全長IR（`full_ir`）の実際のファイル名を読める。各 `path` はそれぞれの `raw`・`result` を基準にした相対パスである。

```powershell
$RawIndex = Get-Content -LiteralPath (Join-Path $MeasureDir 'raw/manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$RawIndex.artifacts | Where-Object quantity -eq 'recording' | Format-Table status,path
$ResultIndex = Get-Content -LiteralPath (Join-Path $MeasureDir 'result/manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$ResultIndex.artifacts | Where-Object quantity -eq 'full_ir' | Format-Table status,path
```

`status=written` のWAVは他のアプリで開ける。WAV出力警告があるときも、NPYの検査結果は別に確認する。IRの時間軸には逆フィルタの既知オフセットがあるため、WAVの先頭からピークまでをそのまま物理的な遅延として扱わない。保存後の解析手順も用意している。[保存とWAV](storage.md)／[既存の正本を再解析する](reanalysis.md)

## I/O遅延も差し引きたい場合

測定前に同じ機器の出力を適切なライン入力にケーブルで戻し、電気ループバックを測る。スピーカー・マイクの伝搬時間を含まない往復遅延を得るための任意手順である。校正の保存先・record ID・同じ測定ブロックを明示し、音響配線に戻して同条件の励振で本測定を行う。本書冒頭で固定したP6.4候補では、校正時・音響測定時それぞれのゲインを含む8項目を記入する。[候補版の校正設定ひな型](https://github.com/d-kitamura/PyRIR/blob/7609a5e0527e0e53a11f5adc0e81dd3263388ff1/docs/loopback-calibration.md)／[候補版の音響測定への適用](https://github.com/d-kitamura/PyRIR/blob/7609a5e0527e0e53a11f5adc0e81dd3263388ff1/docs/calibration-application.md)

P7.1a以降のmainを使う場合は、入力・出力ゲインをそれぞれ省略できる。まず校正の保存先・IDを確認し、本測定時の6項目を記入して適用する。[現行版の校正設定](loopback-calibration.md)／[代表候補の判定](bounded-calibration.md)／[音響測定への適用](calibration-application.md)

読み戻した `delay_analysis.status` が `applied` のときに参照値と補正後の主ピーク遅延を使える。`unavailable` なら理由と原録音・全長IRの保存結果を確認する。この補正は時間軸の参照で、機器の周波数特性の補正や音響伝搬遅延の除去は行わない。測定済みの校正を別のドライバ、レート、バッファ、励振条件へ一律に流用できるわけではない。[実機で調べた校正再利用の範囲](research/p6-3-calibration-reuse.md)
