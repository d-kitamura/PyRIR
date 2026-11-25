# P5.4 — 音響測定の反復・保存・再解析を実機で確認する

更新: 2026-11-19（Asia/Tokyo）。[D041](decisions.md)に基づく手順。学校のWindows 11、URX44V、ORANGE CRUSH MINI、SM58の構成でP5.4を完了した。3回の取得・保存・読み戻し、01の全長IRと補正後の時間軸の再解析、同じ3回の正本から描いた時間・周波数の図と数値の照合を実施した。以下は今回の操作を再現するための手順である。[再解析と3回の比較](research/p5-4-school-acoustic-ir-repeats.md)

D044-3で[上限付き校正の取得](bounded-calibration.md)を追加し、選択時だけ初回5回＋必要時の追加5回を同じ取得計画で扱う。学校の校正03と04は別々の5試行で、いずれも全体判定は不安定。新たな10試行として合算しない。新機能のソフトウェア確認とWindows 11実機確認を分け、現在の一覧・接続条件を確認してから録再手順を一段階ずつ案内する。

今回確認する接続は、利用者が申告した **Windows 11＋URX44V、LINE L → 小型ギターアンプ → マイク → URX44V入力1**。これは実機試験の条件であり、製品が要求する機種ではない。host API・device ID・driver版・buffer・マイク入力の実設定は今回の情報で確認する。以前のdevice 28や512標本という値をコマンドへ固定しない。

P5.4の最小範囲は、現在の条件確認、低出力のレベル確認1回、新しいブロックの事前ループバック（通常5回、上限付き選択時だけ条件に応じ5回追加）、音響測定1回のレビュー後に同条件で2回追加、保存値からの未補正／補正後の再解析と診断図である。音響3回は機能フローと反復差を観測する初期の技術設定で、統計的な精度保証に必要十分な回数ではない。測定レベルや雑音条件を系統的に変える評価、配置の再設置、MATLAB比較、別機種への一般化はP6等の別工程へ残す。

## 1. まず最新版と現在の一覧を確認する — 音は出さない

GitHubからZIPを取得して使う場合は、`d-kitamura/PyRIR`の`main`で **Code → Download ZIP** を選び、新しいフォルダーへ展開する。以前のプログラム・`.venv`・測定データを上書きせず、旧フォルダーをそのまま保持する。展開した`pyproject.toml`のあるフォルダーでPowerShellを開き、下記の仮想環境作成へ進む。ZIPには通常`.git`がないため、次のGitコマンドは実行しない。ダウンロード日時と取得したmainのコミットIDも記録する。

Gitでcloneした既存フォルダーを使う場合だけ、最初に作業状態を見る。

```powershell
git status --short
```

```powershell
git branch --show-current
```

ローカル変更が表示された場合は、その内容を保持して更新方法を確認する。`reset`やファイル削除で消さない。変更がなく、通常の`main`を使う場合は更新する。

```powershell
git switch main
```

```powershell
git pull --ff-only
```

```powershell
git rev-parse --short HEAD
```

新しいフォルダーへ取得する場合だけ、代わりに次を使う。既存の測定フォルダーへcloneしたり、以前の保存物を移動・上書きしたりしない。非公開リポジトリの認証は通常のGit認証を使う。

```powershell
git clone https://github.com/d-kitamura/PyRIR.git
```

```powershell
Set-Location PyRIR
```

```powershell
git rev-parse --short HEAD
```

`.venv`がない新しいcheckoutでは、Python 3.12の環境を作る。

```powershell
py -3.12 -m venv .venv
```

新しい環境、または更新後の依存・導入を揃える必要がある場合は、リポジトリのlockを使う。開発lockには数値・音声・描画の依存を含む。既存の動作中venvを削除する必要はない。

```powershell
.\.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
```

```powershell
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
```

```powershell
.\.venv\Scripts\python.exe -m pip check
```

途中にエラーが出たら後続の取得へ進まず、その出力を確認する。仮想環境のactivateやPowerShellの実行ポリシー変更は不要。詳しい条件は[依存管理](dependencies.md)を参照する。

続いてヘルプと現在の機器一覧を取得する。**次の2コマンドは音声を再生・録音しない。** `audio devices`は列挙であり、streamを開始しない。今後の録再に使うWindowsセッションで操作する。一覧取得後にRDP接続等でセッションや機器構成が変わった場合は、その一覧をそのまま録再へ使わない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio calibrate --help
```

```powershell
.\.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output school-audio-devices-d044-3-01.json
```

ヘルプに`--bounded`があることを確認する。一覧保存先が既に存在する場合は、以前の結果を消さず別の新しい名前を使う。

### D044-3用の機器一覧と形式照会（2026-11-19）

学校PCの新しい一覧 `school-audio-devices-d044-3-01.json` を受領した。ASIO host 2、device 28（Yamaha Steinberg USB ASIO、12入力・12出力）を確認した。列挙上の既定値は44.1 kHz。利用者は学校PCの校正ヘルプに `--bounded` が表示されたことを確認した。[受領記録](history/2026-11-19.md)

同じ学校PCのPyRIRフォルダーで、電気ループバックに使う入出力各ch 1の48 kHz／float32形式を照会する。この段階では配線の切替は不要。次の1行をPowerShellで実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory school-audio-devices-d044-3-01.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --output school-audio-check-d044-3-01.json
```

受領した `school-audio-check-d044-3-01.json` では、48 kHz・float32で入力ch 1、出力ch 1の個別照会がともに `passed`。同時録再の試験は要求しておらず、streamは開始していない。

### D044-3の電気ループバック校正を1ブロック取得する

利用者はドライバ（v2.1.11、48 kHz、Standard、512 Samples）、LINE OUT LからINPUT 1 XLRへの直結、48V・CH1の全SEND TO・PC入力モニターOFFを含む設定が前回の校正と同じと確認した。今回の設定ファイルにはこの申告を反映し、新しいブロック用の接続識別子を付けた。

1. [今回の設定ファイル](research/school-loopback-setup-d044-3-01.json)をGitHubの「Download raw file」で保存し、学校PCで形式照会をしたPyRIRフォルダー（`.venv` と同じ階層）に同名で置く。
2. 電気ループバックのまま、同フォルダーのPowerShellで次の1行を一度実行する。レベル確認01の保存済み励振（48 kHz、−30 dBFS、前1秒＋スイープ10秒＋後4秒）を使用する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio calibrate --bounded --inventory school-audio-devices-d044-3-01.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --setup-json school-loopback-setup-d044-3-01.json --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --output school-calibration-d044-3-01
```

初回5回がすべて適格で、遅延のばらつきだけが基準を超えると、同じコマンド内で一度だけ5回追加する。録再時間は5回で75秒、10回で150秒。解析・保存が別途あり、10回完了したソフトウェア試験の保存量は約1.10 GBだった。終了後は `school-calibration-d044-3-01/session.json` を共有する。エラーの場合は表示と作成済みのファイルを残して共有し、同じ測定を繰り返さない。[検証時の容量と時間](research/d044-3-checks.md)

#### 新しいクローンで保存励振が見つからない場合

学校PCでは旧作業フォルダーを削除したため、最初の実行は `school-acoustic-level-01/raw` の読込時に `StorageError`（WinError 2）で停止した。これは録再とsession作成より前の入力検査である。会話で共有済みの `school-acoustic-level-01-raw.zip` を新しいクローン直下（`.venv` と同じ階層）へダウンロードする。ZIP内には `raw/manifest.json`、実励振と原録音のNPY、WAV、および `session.json` がある。[受領原本の記録](research/p5-4-school-acoustic-level-01.md)

同名の展開先がまだない状態で、次の2行を上から1行ずつ実行する。展開または検査でエラーが出たら、その表示を確認する。

```powershell
Expand-Archive -LiteralPath .\school-acoustic-level-01-raw.zip -DestinationPath .\school-acoustic-level-01 -ErrorAction Stop
.\.venv\Scripts\python.exe -m pyrir inspect .\school-acoustic-level-01\raw
```

検査結果の `bundle_id` が `000f2791-08c4-455e-b9b0-5e8f84a41022`、`r_000002` の種類が `excitation`、`warnings` が空なら、今回必要な励振を読み込めた。ZIPは元のレベル確認sessionのうち索引とrawを保存したものである。

#### 校正01の索引が見つからなかった後の新規取得

学校PCの利用者から今回の校正01の索引が見つからないとの報告と、新しい録再の許可を受けた。01の録再回数・終了状態は不明。電気ループバック配線と設定が前回の確認時のままなら、上の `inspect` で確認した励振を使い、次の1行を一度だけ実行する。保存先を新しい `school-calibration-d044-3-02` とし、01とは独立した最大10回のブロックとして扱う。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio calibrate --bounded --inventory school-audio-devices-d044-3-01.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --setup-json school-loopback-setup-d044-3-01.json --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --output school-calibration-d044-3-02
```

終了後は `school-calibration-d044-3-02/session.json` を共有する。途中でエラーが出た場合はその表示を共有する。

#### 校正02の実機結果と保存物の確認

[受領した索引](research/p5-4-school-calibration-d044-3-02-session.json)は `completed`。初回5回すべてで720,000標本を取得し、遅延推定に成功した。採用5回・除外0回。中央値は1,623.488315標本（48 kHzで33.822673 ms）、最大と最小の差は約0.00000564標本だった。初回の範囲が基準の0.1標本以内なので、上限付き判定も `stable_provisional` で終了し、追加回数は0。今回の学校PCでは5回で終了する分岐を観測した。

次は、同じPyRIRフォルダーのPowerShellで以下の1行を実行し、学校PC上の全5試行の原録音と最終結果を索引と照合する。読み込みに成功すると `school-calibration-d044-3-02-info.json` が作られるので、このファイルを共有する。読み込みエラーの場合は表示を共有する。

```powershell
$report = .\.venv\Scripts\python.exe -m pyrir audio calibration-info .\school-calibration-d044-3-02; if ($LASTEXITCODE -eq 0) { $report | Out-File -FilePath .\school-calibration-d044-3-02-info.json -Encoding ascii -NoClobber -ErrorAction Stop }
```

[学校PCの読込検査結果](research/p5-4-school-calibration-d044-3-02-info.json)は、先に受領した索引の全項目と一致した。`calibration_verified=true`、`bounded_assessment_verified=true`、`bundle_warnings=[]`。初回5回で終了し、追加回の前に作る中間保存は発生しなかったため、`initial_assessment_verified=false` は想定どおり。中央値33.822673 msは、この構成の事前ループバックで求めた暫定のI/O遅延である。音響測定での参照には `school-calibration-d044-3-02/result` の通常校正 `r_000001` を明示する。

## 2. 選択を確定し、低出力で1回だけレベル確認する

### 実施済み：形式照会（2026-11-18）

[一覧05原本](research/p5-4-school-audio-devices-05.json)でASIO host 2、device 28（Yamaha Steinberg USB ASIO、12入力・12出力）を確認した。ユーザーはdriver v2.1.11、48 kHz、Standard、512 Samplesを継続していると回答済み。一覧の`default_sample_rate_hz=44100`は列挙上の既定値で、現在のdriver設定値ではない。

今回の一覧を保存したPyRIRフォルダーのPowerShellで実行したコマンドを以下に残す。照会03は受領・確認済みで、再実行は不要。この番号は今回の一覧に対応し、他の環境へ固定使用しない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory school-audio-devices-05.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --output school-audio-check-03.json
```

受領した[形式照会03](research/p5-4-school-audio-check-03.json)は、入出力とも48 kHz／float32／各1アプリchでpassed。一覧05とのfingerprint・機器記述も一致する。`--probe-duplex`を指定していないため、`duplex_probe=not_requested`、stream未開始、reported latency等はnull。個別の形式照会のみでstreamを開かず録再していない。実際の端子対応や共通クロック、物理的遅延をこの照会だけで検証したとは扱わない。

### 形式照会後に確認する条件

driver版・48 kHz・driver bufferは上記の回答を採用する。形式照会の結果は確認済み。続くユーザー回答で、**Shure SM58をCH1へ接続、48V OFF、CH1 HA表示＋35、LINE OUTフェーダー表示0**を確認した。最初の「Line auto」は追加回答でLINE OUTと確認し、原文は[履歴](history/2026-11-18.md)に保持する。HAとフェーダーは今回の表示値として記録し、旧電気ループバックのHA−8を流用しない。LINE OUTの0をCH3 D.Gain／STEREOの値へ転記しない。

CH1の全SEND TOは今回の回答ではまだ未確認。入力画面のMIC／LINE・PC側モニター・自動gain／DSP・その他の出力設定も、過去値で補完しない。マイクの特定機種を要求する意味ではなく、今回の機材と実設定を実験記録へ残すための確認である。

音を出す前に、LINE L→小型ギターアンプの入力、マイク→URX44V入力1の接続を確認する。アンプ音量を低くし、CH1の全SEND TOをOFF、PC側の入力モニターも無効として、マイク入力をアンプへ返さない。必要なマイク電源は使用機器の仕様に従う。USB DAW1からLINE Lへの送り、CH3／STEREOの表示値、アンプの設定、DSP・自動ゲイン等の実状態は順に記録し、不明な値をoff・以前と同じと推測しない。必要な未開始open確認と実録再は別の確認として扱う。driver bufferとアプリの`blocksize 0`／`latency high`は別の設定である。

### 実施済み：初回確認用の設定ファイルを準備する

今回の初回確認では出力−30 dBFS、48 kHz、20–20000 Hz、スイープ10秒＋前1秒＋後4秒、前後10 msフェードを使う。製品既定−20 dBFSを変更せず、[既存ガイド](acoustic-measurement.md)の低出力例を今回のファイルへ明示保存する。設定内容の控えは[JSON](research/school-acoustic-level-config-01.json)を参照する。

PyRIRフォルダーのPowerShellで実行した1行を以下に残す。ユーザーは`設定ファイルOK`の表示を確認済みで、再実行不要。音は出ず、音声機器の設定も変更しない。

```powershell
.\.venv\Scripts\python.exe -c "import json; from dataclasses import asdict; from pyrir.config import MeasurementConfig; c=MeasurementConfig(output_level_dbfs=-30); f=open('school-acoustic-level-config-01.json','x',encoding='utf-8'); json.dump(asdict(c),f,ensure_ascii=False,indent=2,allow_nan=False); f.close(); print('設定ファイルOK')"
```

ユーザーはLINE OUT→ギターアンプをTS–TSで接続していると回答した。[公式ガイド](https://jp.yamaha.com/download/files/2926941)の印刷p20・p197ではLINE OUTはTRSのインピーダンスバランス出力であり、通常のTSによる不平衡接続として整合する。TS可という直接の記載ではなく、この仕様に基づく技術的な説明である。アンプ入力の許容レベルは未確認で、低めの入力gain・音量と明示した−30 dBFSから確認する。詳細は[履歴](history/2026-11-18.md)を参照する。

### 実施済み：条件を確認して、1回だけ15秒のレベル確認を行う

以下は01で案内した手順の記録。索引と、続いて案内した原データ共有は受領済み。同じ保存先へ再実行しない。

CH1全SEND TOがOFFという今回の明示回答はまだない。以下は確認済み状態の記述ではなく、**実行前に利用者が確認・操作する手順**である。

1. CH1自体はONのまま、CH1の全SEND TOをOFFにする。PC側の入力モニターもOFFにして、マイク音をアンプへ戻さない。
2. アンプの入力GAINと音量を低めにする。初回はクリーン設定・歪みエフェクトなしから確認し、URXのClip Safe／自動ゲイン変更は使わず固定する。マイク側は申告の48V OFF／HA＋35から始め、適切なレベルかは取得結果で判断する。
3. 録再中は設定を固定する。異常に大きい音やハウリングが出た場合はアンプの音量を下げ、Ctrl+Cを1回押して部分保存と終了を待つ。その回を消さず結果を共有する。

上記を確認できたら、次の1行を実行する。**実際にアンプからスイープ音が出る。** 前1秒は無音、10秒のスイープ、後4秒の無音で計15秒、その後に保存・診断する。既存の同名保存先は上書きしない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-audio-devices-05.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --measurement-config school-acoustic-level-config-01.json --output school-acoustic-level-01
```

終了後は`school-acoustic-level-01/session.json`を共有する。元フォルダーのraw・result等は一式を保持する。エラー時は表示内容と残った結果を共有し、自動的に再試行・削除しない。今回の機器申告は[履歴](history/2026-11-18.md)をこのsessionの実験メモとして保持し、初回簡易確認の`--setup-json`は省略する。校正や本測定の8項目申告を今回の省略から補完しない。

マイクを測定出力へ戻すモニター送りを無効にし、アンプ・出力側の音量を下げた状態から、既存の`audio level-check`で1回取得する。[音響測定ガイド](acoustic-measurement.md)の**−30 dBFSは低めの確認用の明示設定例**であり、製品既定の−20 dBFSを変更せず、音圧・機器への適切なレベルを保証する値でもない。必要な電源・許容入力・配線は使用機器の条件に従う。

既定プロファイルは前1秒＋スイープ10秒＋後4秒で、レベル確認も録再後に表示する。取得状態、全区間peak／RMS、クリップ候補、全ゼロ、前後窓・DC／末尾の注意、保存状態をレビューする。自動増幅や成功するまでの自動反復はしない。設定を変更して確認し直す場合も、最初の記録と変更理由を残して新しい保存先へ取得する。

ここでアンプ・マイクの位置と向き、距離の測り方、アンプ音量、マイクgain、DSP等を決めて記録する。距離は実験配置の説明に使い、主ピーク差から計算した距離の正確さを認定する基準にはしない。必要なSNRと外部機材の線形性は利用者が判断し、デジタル上の非クリップだけで成立したとしない。

**最終的な励振のレベル・帯域・時間・余白・フェードは、次の校正前に固定する。** 実xには出力振幅も含まれる。−30 dBFSで校正してから音響測定だけ−20 dBFSに変更する操作は、同じ校正を使う条件を満たさない。

### 初回NUXの結果と共有記録

[01の確認記録](research/p5-4-school-acoustic-level-01.md)では、15秒valid/complete、入力peak−34.06 dBFS、クリップ候補0、末尾RMS上昇＋4.987 dBを確認した。アンプはNUX Mighty Lite BT MKIIと判明し、ユーザーは終盤にエイリアシング様の歪みを聴取したと報告した。後に原x/y・取得診断まで検査し、レベル・品質診断の厳密一致と折返し状成分の存在を確認した。原因の機器・内部レートは特定していない。

以下は共有済みZIPを作成したコマンドの記録。受領済みで、再実行は不要。

```powershell
Compress-Archive -Path .\school-acoustic-level-01\session.json,.\school-acoustic-level-01\raw -DestinationPath .\school-acoustic-level-01-raw.zip
```

ZIPのrawは完全bundleとして検査済み。resultを省いた抜粋なので、完全sessionの検査とは区別する。元のresultを含む全フォルダーは手元で保持する。

ユーザーはORANGE CRUSH MINIへの変更も提案した。接続する場合はURX44V LINE L→TS–TS→通常のINPUTとする。8Ω端子は外部スピーカー用出力であり、URXの入出力へつながない。NUXの01を残し、変更した条件は別名02の低出力レベル確認から始める。交換済み／良好と推測せず、アンプを替えただけで線形性や無歪みを認定しない。設定を固める前に以下の新規校正へ進まない。

### 実施済み：ORANGEで同じ保存実xを1回取得する

以下は02で案内した手順の記録。索引と、続いて案内した原波形共有は受領済み。同名で再実行しない。

1. アンプの音量を下げてから、LINE LのTS–TSケーブルをCRUSH MINIの通常INPUTへつなぐ。8ΩのSPEAKER端子は使わない。マイクの距離・向きはなるべく同じにし、機種交換に伴う配置差は後で記録する。
2. CRUSH MINIのGAIN・VOLUMEを低めにし、CH1全SEND TOとPC側入力モニターをOFFにする。URXは申告した48V OFF／HA表示＋35／LINE OUTフェーダー0から始める。変更が必要なら値を記録する。取得中の自動ゲイン・設定変更はしない。
3. 前回の実xを保存した元フォルダーを残したまま、以下の1行を実行する。初回と同じ48 kHz／−30 dBFS／15秒で実際に音が出る。大きすぎる音やハウリング時はアンプ音量を下げ、Ctrl+Cを1回押して部分保存を待つ。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio level-check --inventory school-audio-devices-05.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --output school-acoustic-level-02
```

この励振IDは受領した01のraw manifestで確認済み。`--measurement-config`で生成し直さず、保存された実float32列を使う。後に受領した02索引でも参照先が一致し、記録上は15秒valid/completeだった。02原xのbit一致と診断再計算はraw受領後に検査する。

終了後は`school-acoustic-level-02/session.json`を共有し、終盤の音が前回とどう違ったか、アンプのGAIN／VOLUME／SHAPE位置や変更した設定も分かる範囲で記録する。数値が低いだけでゲインを自動的に上げず、取得・レベル・警告を確認する。エラー時は表示と保存された結果を共有し、01／02を削除したり同名で取り直したりしない。今回も初回簡易確認としてsetup-jsonは省略し、この履歴とsession名を対応させる。正式な校正・本測定の8項目申告は別途準備する。

### 実施済み：ORANGEの原波形を共有する

[02の索引確認](research/p5-4-school-acoustic-level-02.md)では、録音peak−26.56 dBFS・クリップ候補0、末尾RMS上昇＋3.535 dBを記録している。ユーザーは終盤のエイリアシング様の音は聞こえず、無音時に小さく「サー」と聞こえると報告した。索引受領時は前後の無音窓RMSがNUXより低いことまで確認し、帯域分布や設定差は未確認だった。

以下は共有済みZIPの作成コマンドの記録。02の原波形を受領済みで、再実行は不要。

```powershell
Compress-Archive -Path .\school-acoustic-level-02\session.json,.\school-acoustic-level-02\raw -DestinationPath .\school-acoustic-level-02-raw.zip
```

ZIPから両実xのbit一致、原波形による全診断の再計算一致、raw／WAVの保存整合を確認した。元の01／02全フォルダーは保持し、result省略の検査範囲を区別する。ORANGEにNUXのような多数の目立つ折返し帯は同じ図の尺度では見当たらず、高調波は残る。無音窓の2–24 kHz帯パワーはNUXより約7–8 dB高く、ヒスの聴感と整合し得る。末尾警告は主に低域の変化と整合する。詳しい数値・図・限界は[02の確認記録](research/p5-4-school-acoustic-level-02.md)を参照する。

### 実施済み：配線切替前の音響設定を記録する

今回の機能フロー確認はORANGE構成で校正準備へ進む案とし、雑音を理由に追加のレベル試行を無制限に要求しない。SNR・線形性・絶対精度の合格を意味するものではなく、警告と原データを保持する。

ループバック配線から音響配線へ戻した際の設定として、以下の利用者回答を記録した。

1. ORANGEはGAIN 9時、VOLUME 4時、SHAPE左回転いっぱい（0）。
2. URXはCH1 HA表示＋35、LINE OUTフェーダー表示0のまま。
3. SM58からスピーカー前面まで約27 cm。NUX時より約5 cm距離を伸ばした。

NUXとの比較は配置の変化も含み、同じ距離でのアンプ単独比較ではない。原文と設定表は[履歴](history/2026-11-18.md)・[02の記録](research/p5-4-school-acoustic-level-02.md)に残した。概略距離から主ピークの正解値を決めず、未申告のDSP等を推測しない。以下で電気ループバック用の設定を別に準備する。

## 3. 固定した実励振で、新しい事前ループバック5回を取得する

### 実施申告済み：音を出さずにループバック配線へ切り替える

前回この配線を案内した後、ユーザーは[D042](research/p5-4-loopback-gain-policy.md)でゲイン変更がI/O遅延推定に影響しないとの運用仮定、完成版でgain変更を質問・表示しない方針を選んだ。その後「配線完了です．CH3のD.Gainは0，Stereoフェーダーも0です．」と回答した。以下の準備手順への完了申告として保持し、機器設定の自動検出や新しい録再の成功とは区別する。

以下は案内した配線準備の記録。まだ新しい録再コマンドは実行していない。

1. PCの音声再生を止め、ORANGEのVOLUMEを下げてアンプの電源を切る。復帰値は4時として上に記録済み。アンプ・マイクの位置と向きをできるだけ動かさない。
2. URXのLINE Lからアンプへ行くTSケーブルと、入力1からSM58のXLRケーブルを外す。URXのUSB接続と電源、48 kHz／Standard／512 Samplesは維持する。
3. 入力1の48V OFF、CH1の全SEND TO OFF、PC側の入力モニターOFFを確認し、**CH1 HAを＋35から表示−8へ下げる**。−8は前回の電気ループバックで使用した設定で、今回の音響用設定ではない。その他の入力modeやDSPを合わせたと推測しない。
4. 前回のTRS–XLRケーブルで、**URX LINE L → URX入力1のXLR**を直接接続する。ORANGEとSM58はこの電気測定の経路に含めない。
5. LINE OUTフェーダー0とUSB DAW1→CH3→STEREO→LINE Lの再生経路を維持する。再生していないのに入力メーターが振り切れる場合はケーブルを外して送りを再確認し、録再を始めない。

CH3 D.Gain／STEREOフェーダーの共有は必須から外した後、利用者が任意に両表示0を回答したため今回の実験値として保持する。DSP等の遅延を変え得る条件はgainの仮定と区別し、未申告のEQ・コンプレッサー等をOFFと推測しない。

### 実施申告済み：校正用設定ファイルを作る（音は出ない）

この実験時のCLIに必要だった8項目を、今回の電気接続用に`school-loopback-setup-02.json`へ新規作成する。[内容の控え](research/school-loopback-setup-02.json)を保存した。driver版・bufferは今回の既存回答、入力端子・HA−8・48V OFF・送りOFFは上の手順への完了申告、出力値は現在と先の明示回答を用いる。EQ・コンプレッサー等は**この実験記録で状態を確認していない**と記し、利用者が不明と回答したことや処理がOFFであることを捏造しない。この記載を含むファイルを作成することを明示する。

PyRIRフォルダーのPowerShellで、以下を1行で実行する。保存前に`LoopbackSetup`で検査し、保存後にも読込みを確認する。`open(..., 'x')`なので既存ファイルは上書きしない。機器設定を操作せず、校正の録再も開始しない。

```powershell
.\.venv\Scripts\python.exe -c "import json; from pathlib import Path; from pyrir.loopback import LoopbackSetup; s=LoopbackSetup(driver='Yamaha Steinberg USB Driver',driver_version='2.1.11',driver_buffer='ASIO Standard / 512 Samples',input_mode='INPUT 1 XLR; OUTPUT LINE LからTRS-XLRケーブルで接続; 48V OFF',input_gain='CH1 HA表示 -8',output_gain='CH3 D.Gain表示 0; STEREOフェーダー表示 0; LINE OUTフェーダー表示 0',dsp='CH1の全SEND TO OFF; USB DAW 1 -> CH3 -> STEREO -> OUTPUT LINE L; EQ・コンプレッサー等の状態はこの記録では未確認',connection_id='school-urx44v-p54-20261118-01'); p=Path('school-loopback-setup-02.json'); f=p.open('x',encoding='utf-8'); json.dump(s.to_dict(),f,ensure_ascii=False,indent=2,allow_nan=False); f.close(); LoopbackSetup.from_dict(json.loads(p.read_text(encoding='utf-8'))); print('校正用設定ファイルOK')"
```

利用者は`校正用設定ファイルOK`の表示を確認した。上の作成を再実行する必要はない。併せて、CH1／CH3／STEREO／LINEのEQ・ゲート・コンプレッサー・Clip Safe・Auto Gainは全てOFFと回答した。設定変更が行われたとの申告ではなく、これまで未確認だった状態の具体化として扱う。

### 実施済み：DSPの申告を反映し、事前5回校正を実行する

まずsetup-02のDSP記載だけを更新した[setup-03](research/school-loopback-setup-03.json)を新規保存する。古いファイルは保持し、今回の接続を表すconnection_idは変えない。機器のDSPをソフトでOFFにするコマンドではない。

```powershell
.\.venv\Scripts\python.exe -c "import json; from pathlib import Path; from pyrir.loopback import LoopbackSetup; d=LoopbackSetup.from_dict(json.loads(Path('school-loopback-setup-02.json').read_text(encoding='utf-8'))).to_dict(); d['dsp']='CH1の全SEND TO OFF; USB DAW 1 -> CH3 -> STEREO -> OUTPUT LINE L; CH1・CH3・STEREO・LINEのEQ・ゲート・コンプレッサー・Clip Safe・Auto Gainは全てOFF'; s=LoopbackSetup.from_dict(d); p=Path('school-loopback-setup-03.json'); f=p.open('x',encoding='utf-8'); json.dump(s.to_dict(),f,ensure_ascii=False,indent=2,allow_nan=False); f.close(); LoopbackSetup.from_dict(json.loads(p.read_text(encoding='utf-8'))); print('校正用設定更新OK')"
```

`校正用設定更新OK`と出た場合だけ、続いて次の1行を実行する。更新が失敗したら録再へ進まず、エラーを共有する。**このコマンドはURX LINE Lへ実信号を出して入力1を録音する。** 電気ループバック配線、HA−8、48V OFF、CH1送りOFFと確認済みの各処理OFFを維持し、途中でgain・Windowsの再生先・driver設定を変えず、Audacity等の別の音声アプリを開かない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio calibrate --inventory school-audio-devices-05.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --setup-json school-loopback-setup-03.json --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --repetitions 5 --output school-calibration-03
```

01/rawの保存実x `r_000002`（48 kHz、−30 dBFS、スイープ10秒＋前1秒＋後4秒）を再使用し、別生成や旧校正値の適用はしない。新規5回の録再は計75秒で、初回の逆設計・各回のIR解析・保存に追加時間がかかる。進行表示`design_inverse`／`analyze`等の間にも処理が続くので、録再75秒だけで終了すると見込まない。予定5回は自動で進むが、中断・無効取得・クリップ候補・処理失敗で次回の取得を止める。

終了後は`school-calibration-03/session.json`を共有し、元フォルダー一式（各trialとresultを含む）は保持する。`completed`だけで安定校正と判断せず、校正状態と全試行をレビューする。必要な中断はCtrl+Cを1回押し、部分保存と終了を待つ。エラーや不安定結果でも削除・取り直しをせず、表示と残ったsessionを共有する。`audio catalog changed`なら一覧を再取得して確認する段階へ戻り、番号の推測や照合の迂回はしない。

その後受領した[校正03の索引](research/p5-4-school-calibration-03-session.json)でsetup-03の内容一致と全5回valid／推定successを確認した。ただし2回目だけ約1標本早く、校正はunstableだった。索引の構造・統計の確認と原配列検査を分け、次の共有操作へ進む。上の校正コマンドを再実行しない。

### 実施済み：校正03の原録音共有（録再なし）

[確認記録](research/p5-4-school-calibration-03.md)に全5値と制約を整理した。全範囲1.0000066013標本は既定の≤0.1標本を超え、この校正を音響側へ通常適用できない。過去の校正01と似た2回目の差だが、今回の原録音で原因を切り分ける。旧校正02へ差し替えたり、安定するまで取得し直したりしない。

以下は受領済みの共有用ZIPを作成した記録で、再実行は不要。session、5試行のmanifestと各2本のNPY、result manifestの17ファイルを、相対フォルダー構造を保って収める。WAVとresultの配列だけを共有対象から省く。元ファイルは削除・移動・上書きせず、同名ZIPも上書きしない。

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; from zipfile import ZipFile, ZIP_DEFLATED; root=Path('school-calibration-03'); trials=sorted(root.glob('trial-*')); assert len(trials)==5, 'Expected 5 trial folders'; files=[root/'session.json',root/'result'/'manifest.json']+[p for d in trials for p in [d/'manifest.json',*sorted((d/'arrays').glob('*.npy'))]]; assert len(files)==17 and all(p.is_file() for p in files), 'Required file missing or unexpected file count'; name='school-calibration-03-review.zip'; z=ZipFile(name,'x',compression=ZIP_DEFLATED); [z.write(p,p.relative_to(root.parent)) for p in files]; z.close(); print(name, round(Path(name).stat().st_size/2**20,2), 'MiB')"
```

`school-calibration-03-review.zip`を受領し、全5原bundleの整合・取得診断・再解析を確認した。結果と検査範囲は[校正03の記録](research/p5-4-school-calibration-03.md)を参照。元の全フォルダーと配線・設定は保持する。このZIPは診断用の抜粋であり、完全なsessionのloaderへ渡すものではない。

利用者は「遅延のばらつき調査を先に続ける」を選択し、その後に調査続行と具体的な操作案内を依頼した。[別プロセス診断の手順](research/p5-4-school-loopback-process-diagnostic.md)に、同じ保存実x・機器設定で既存`audio acquire`を別Pythonプロセスから計5回実行する1行を準備した。新しい診断群`school-loopback-process-01`〜`05`として全試行を保持し、校正03を置換しない。新規保存先の事前確認、警告・失敗時の後続停止、原NPYとmanifestを共有するZIPの手順を含む。プロセス寿命に加えて試行間のIR解析と取得間隔も変わるため、安定しても原因を一つに確定しない。この手順を準備した時点では実機実行・結果受領は未実施であり、次節の音響測定へ進めないこととした。

その後、2026-11-19に[別プロセス群の原データ](research/p5-4-school-loopback-process-results.md)を受領し、5回に1標本差がないことを原波形・共通逆FIR解析で確認した。再起動等なし、夜間RDPのcatalog不一致による録再開始前の停止は利用者回答・画像へ分けて記録。上記の別プロセス5回を再実行せず、[同一プロセス・試行間IR解析なしの診断](research/p5-4-school-loopback-same-process-diagnostic.md)へ進む。既存CLIを一つのPIDから5回呼ぶ補助ファイルだけを追加し、取得コアは変更しない。この準備時点では新群の実機結果は未受領だった。

続いて[同一プロセス群の28ファイル](research/p5-4-school-loopback-same-process-results.md)を受領。PID50792の5回完了、記録されたソースhash一致・原データ整合、原波形20窓の整数差0、主ピーク範囲約0.000008271標本を確認した。通常一括校正との残る差を現在の条件で比べるため、上記結果の末尾へ`school-calibration-04`の固定5回と17ファイル共有ZIPの各1行を用意した。04の成否にかかわらず追加録再を止める約束とした。その後[04の原17ファイル](research/p5-4-school-calibration-04.md)を受領・検査し、初回だけ約1標本早い差とunstableを確認。限定比較は終了し、追加録再は停止した。直前試行のIR解析は必要条件ではなく、初回逆設計・初期化順序等も含む発生層は未特定。旧群・原波形を差し替えず、04の補正適用や音響への自動移行はしない。この限定比較の終了時点では、利用者の追加操作は不要とした。

### 後続計画：現在の一覧・配線・申告の確認後に行うこと

今回の接続・起動状態を新しい`connection_id`で記録し、[校正手順](loopback-calibration.md)に従って新しいブロックを作る。以前の`school-calibration-02`を、安定していたという理由だけで現在の参照にしない。

電気ループバックはオーディオインターフェースの適切なライン出力から適切な入力への接続である。ギターアンプのスピーカー出力を入力へつなぐ手順ではない。配線切替前にアンプの音量を下げ、入力レベル・ファンタム電源等を機器仕様に合わせる。ライン出力を入力1のXLR経由へつなぐ場合は、入力1のファンタム電源をOFFにする手順を機器の取扱説明書で確認して行う。音響経路へ戻す際は、使用マイクに必要な電源設定を確認して復帰する。電気接続時のmode・gain・出力gain・DSPを専用の8項目setupへ記録する。

以下は現在の一覧・配線・申告を確認した後の計画で、今回すぐ録再する指示ではない。レベル確認で決めた保存実xを明示選択し、新しい保存先で`audio calibrate --bounded`の初回5回＋必要時の追加5回を取得する。保存励振のrecord IDは実際のmanifestから確認し、生成し直して同一とみなさない。校正で使ったqを後の音響測定で再利用する。励振やα・レート・buffer等を途中で変更した場合は、このブロックの続きを装わず新しい条件として記録する。

校正結果は`audio calibration-info`で検査し、全attempt、採用／除外、中央値・全範囲・MAD・標本標準偏差を確認する。5回での`stable_provisional`と、10回での`representative_candidate`を分け、後者の親校正は`unstable`のまま読む。候補の対象ID・代表値と全体統計、初回／最終保存の検査結果も確認する。途中停止を5回または10回の完了へ読み替えず、初回だけの保存から候補を選ばない。

不安定・無効・未確定の回を削除したり、0.1標本の基準を緩めたりしない。不成立の場合は全記録を残して原因・次の操作を検討する。「安定するまで取り直した最後の群だけ」を採用する手順にはしない。事後5回は今回の通常手順に追加しない。

## 4. 音響測定をまず1回取得し、結果をレビューする

以下は校正02から音響配線へ戻した際の手順。D044-3校正02を取得したURX44Vの電源・USB接続、48 kHz／ASIO Standard／512 Samplesを維持する。

1. PCの再生を止めてORANGEのVOLUMEを最小にし、LINE OUT LとINPUT 1を直結していたケーブルを外す。
2. URX44VのLINE OUT LからTS–TSケーブルでORANGEの通常の楽器入力（INPUT）へ接続する。SM58をXLRケーブルでURX44VのINPUT 1へつなぎ、スピーカー前面から約27 cmの元の位置・向きに戻す。
3. CH1は48V OFF、全SEND TO OFF、PC側の入力モニターOFF。接続後にCH1のHA表示を−8から＋35へ戻す。CH3 D.Gain／STEREO／LINE OUTは各0。ORANGEはGAIN 9時、SHAPE左端、接続が落ち着いた後にVOLUMEをゆっくり4時へ戻す。

利用者が音響配線への復帰を報告した。変更点の申告はなく、前回のレベル確認時の設定・配置を[今回の音響用設定](research/school-acoustic-setup-d044-3-01.json)に記録した。校正時と異なる入力経路・ゲイン等は `path_difference_reference_only` として記録される。

1. 学校PCのクローン（`.venv` と `school-calibration-d044-3-02` があるフォルダー）で次の1行を実行し、音響用設定を取得する。

```powershell
git pull --ff-only origin main
```

2. 更新が成功したら、次の1行を一度実行する。スピーカーからレベル確認時と同じ−30 dBFSの対数スイープが出る。録再は前無音1秒＋スイープ10秒＋後無音4秒、続いて解析・保存がある。励振はレベル確認01の保存値、逆フィルタは安定した通常校正02の保存値を使用する。全長IRを保存し、派生した遅延解析で総主ピークと暫定I/O参照値との差を得る。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio measure --inventory school-audio-devices-d044-3-01.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --setup-json docs/research/school-acoustic-setup-d044-3-01.json --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --calibration-bundle school-calibration-d044-3-02/result --calibration-record r_000001 --continue-block 9ddfabb1-2b09-4bae-b034-2c2da87b3bd6 --output school-acoustic-ir-01
```

終了後は `school-acoustic-ir-01/session.json` を共有する。エラーの場合は表示を共有し、作成済みの測定フォルダーを保持する。警告も含めてこの1回をレビューしてから次の反復に進む。

新しい測定sessionの`raw`、未補正`result`、数値専用`delay-analysis`を保持する。`audio measurement-info`で保存整合を確認し、全体statusだけでなく取得状態・品質情報・`delay_analysis.status`・適合性・理由を読む。総主ピーク遅延、選択した参照値、正負を含む差分を別々に確認する。候補の主群中央値と、校正全体の中央値・範囲を混同しない。

`restart_verified=False`、暫定、経路差は予定される注意情報であり、消して成功表示へ変えない。取得無効、補正の動的構成不一致、主ピーク未確定、保存失敗等があれば、その状態と残った原データを先にレビューする。クリップや末尾の警告も原データを見て判断し、警告ゼロを測定精度の合格条件にしない。

### 音響IR01の結果と保存物の確認

[初回測定の索引](research/p5-4-school-acoustic-ir-01-session.json)は取得 `valid`、測定 `completed`、全長IR計算済み、校正 `applied`。48 kHzで720,000標本（15秒）を取得した。入力ピーク−26.76 dBFS、録音全体のRMS −41.58 dBFS、クリップ候補・範囲超過は各0標本。利用者の聴感は「音量もいい感じでした．」。

| 遅延 | サンプル | ms |
|---|---:|---:|
| 音響IRの総主ピーク | 1,680.80835 | 35.01684 |
| 校正02のI/O往復遅延（中央値） | 1,623.48832 | 33.82267 |
| 差し引き後の主ピーク | 57.32004 | 1.19417 |

差分は電気ループバックを基準とした音響経路の主ピーク位置で、アンプ・スピーカー・マイクの応答や音響伝搬が寄与し得る。保存結果には経路差・事前校正・取得開始位置の不確かさが記録されている。

品質警告は `recording_tail_level_elevated` が1件。先頭と末尾の各0.5秒のRMSは−81.25、−77.17 dBFS。末尾が4.08 dB高く、判定基準の3.01 dBを超えた。要約値だけでは応答尾部や背景雑音の変化の寄与を分離できない。次の2行は追加録再をせずに保存済みデータを確認する。学校PCのPyRIRフォルダーで1行ずつ実行し、エラー時は表示を共有する。

```powershell
$report = .\.venv\Scripts\python.exe -m pyrir audio measurement-info .\school-acoustic-ir-01; if ($LASTEXITCODE -ne 0) { throw "保存物の読込検査でエラーが出ました。" }; $report | Out-File -FilePath .\school-acoustic-ir-01-info.json -Encoding ascii -NoClobber -ErrorAction Stop
```

```powershell
Compress-Archive -LiteralPath .\school-acoustic-ir-01-info.json,.\school-acoustic-ir-01\raw -DestinationPath .\school-acoustic-ir-01-review.zip -ErrorAction Stop
```

`school-acoustic-ir-01-review.zip` を共有する。学校PCでは測定フォルダー全体を保持する。このZIPで検査出力と原信号・原録音を照合し、先頭・末尾の時間変化を確認する。IRの再解析と同条件での反復比較は後続の段階で行う。

受領した[読込検査結果](research/p5-4-school-acoustic-ir-01-info.json)の索引部分は先の添付と全項目一致し、`result_verified=true`、`bundle_warnings=[]`。クラウドでは共有された `raw` から品質診断を再計算し、先頭・末尾のRMS差＋4.079 dB、入力クリップ候補0などが保存値と一致した。励振・録音ともWAVとNPYの全標本が一致した。学校PCで検査した全長IRと遅延解析の配列本体は、今回のZIPの対象外である。

スイープ終了予定時刻11秒から録音終了15秒までを0.5秒ごとに区切ると、8区間のRMSは−77.17〜−76.45 dBFSで、明瞭な単調減衰は見えない。先頭・末尾各0.5秒のWelchスペクトル（48 kHz、16,000点の周期Hann窓、50%重複、平均除去なし）では両窓に120 Hzの最大ピークがあり、80–160 Hz帯のパワーが末尾で4.47 dB増加した。2–24 kHz帯は＋0.07 dB。録音冒頭の1,024標本はゼロであり、その影響を含む固定窓で警告を再現した。増加の主な帯域は特定できたが、発生源や応答尾部が完全に収まった時刻は決められない。今回の警告を保持し、予定の反復では音量・無音長を維持する。[診断図](research/p5-4-school-acoustic-ir-01/tail-diagnostics.png)／[数値](research/p5-4-school-acoustic-ir-01/tail-metrics.json)／[再現コード](research/p5_4_acoustic_tail.py)

## 5. 同条件で2回追加し、3回を個別に比較する

学校PCのPyRIRフォルダーで、同じPowerShellへ次の1行を貼る。01のコマンドのうち保存先だけを引数にした。この行では録再は始まらない。

```powershell
function Measure-SchoolIR($Folder) { .\.venv\Scripts\python.exe -m pyrir audio measure --inventory school-audio-devices-d044-3-01.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --setup-json docs/research/school-acoustic-setup-d044-3-01.json --excitation-bundle school-acoustic-level-01/raw --excitation-record r_000002 --calibration-bundle school-calibration-d044-3-02/result --calibration-record r_000001 --continue-block 9ddfabb1-2b09-4bae-b034-2c2da87b3bd6 --output $Folder }
```

次の2行を1行ずつ実行する。各回15秒の録再後に解析と保存が続く。02が `completed`、遅延解析が `applied` で、目立つ外乱、エラー、新しい警告がなければ、室内が静かになってから03を実行する。01と同じ末尾レベル上昇の警告は比較対象として残す。途中で止まった場合は表示と既存の測定結果を共有する。

```powershell
Measure-SchoolIR school-acoustic-ir-02
```

```powershell
Measure-SchoolIR school-acoustic-ir-03
```

両方終わったら各フォルダーを読み戻し、2つの検査出力を共有する。次の1行では再生・録音は行わない。

```powershell
foreach ($run in 'school-acoustic-ir-02','school-acoustic-ir-03') { $report = .\.venv\Scripts\python.exe -m pyrir audio measurement-info $run; if ($LASTEXITCODE -ne 0) { throw "$run の読込検査でエラーが出ました。" }; $report | Out-File -FilePath "$run-info.json" -Encoding ascii -NoClobber -ErrorAction Stop }
```

最初の音響記録をレビューした後、配置・方向・機材設定・実x・q・選択校正を維持して、独立したstreamの音響測定を2回追加する。各回は別の新しいsessionへ保存する。校正ブロックを同じに保っても、実stream IDは3回それぞれ異なる。

3回の間はアンプ・マイクを動かさず、gain／音量／DSP・波形条件を変えない。前の音が次の刺激前区間へ残らないよう取得間に待機し、実際の間隔も記録する。一定秒数の待機や低い末尾RMSだけで、余韻の終了を保証したとはしない。扉、人の移動、突発音等の観測もメモする。設定変更や中断が必要なら、その履歴と群の区切りを明記する。失敗回も残し、別の取得を同じ試行の上書きとして扱わない。

各回のpeak／RMS、品質状態、総主ピーク・差分、振幅／位相や波形の違いを並べ、実際に観測した範囲・標準偏差等を報告する。**電気校正の範囲≤0.1標本を音響3回の合否へ転用しない。** 同じ校正中央値を3回から引いても、総主ピークのばらつきは基本的に変わらない。補正によって各streamの開始ずれを除去した、反復性が改善したとは説明しない。既知の約1標本差の原因も、この3回だけで解消したとは扱わない。

反復間のピーク整列・gain正規化・波形平均を先に行わず、元の時間軸と尺度で比較する。変動があった場合も有効な外れ値を取り除かない。

## 6. 保存値から未補正／補正後を再解析し、図を残す

### 音響IR01のオフライン再解析

01〜03の取得と読み戻しは完了した。ここからは録再不要。まず01の保存正本がある学校PCで、次の2行を1行ずつ実行する。いずれも新しい出力フォルダーに派生結果を保存し、比較結果のJSONをPyRIRフォルダー直下に書く。エラーが出たらそこで止め、表示と作成済みのフォルダーを残す。

1. 保存した録音に音響測定時と同じ逆フィルタをもう一度適用し、元の全長IRと比較する。

```powershell
$r = .\.venv\Scripts\python.exe -m pyrir reanalyze .\school-acoustic-ir-01\result .\school-acoustic-ir-01-replay-ir --record r_000001 --inverse-mode reuse_inverse --no-wav; if ($LASTEXITCODE -ne 0) { $r; throw "全長IRの再解析でエラーが出ました。" }; $r | Out-File -FilePath .\school-acoustic-ir-01-replay-ir.json -Encoding ascii -NoClobber -ErrorAction Stop
```

2. 同じ音響記録と保存済み校正を指定し、主ピークと補正後の時間座標を再計算する。

```powershell
$r = .\.venv\Scripts\python.exe -m pyrir reanalyze .\school-acoustic-ir-01\delay-analysis .\school-acoustic-ir-01-replay-delay --record r_000042 --calibration-record r_000001 --inverse-mode reuse_inverse --no-wav; if ($LASTEXITCODE -ne 0) { $r; throw "遅延補正の再解析でエラーが出ました。" }; $r | Out-File -FilePath .\school-acoustic-ir-01-replay-delay.json -Encoding ascii -NoClobber -ErrorAction Stop
```

共有するのは `school-acoustic-ir-01-replay-ir.json` と `school-acoustic-ir-01-replay-delay.json` の2点。元の測定と新しい派生フォルダーはPCに保持する。`--no-wav` は再解析時の交換用WAVの書き出しを省く。比較結果の数値を確認した後、回間の波形・周波数特性の図と再解析の記録をまとめる。

- 未補正の`result`から`ImpulseResponse`を選び、保存実y・qを使う`reuse_inverse`で全長IRを再計算する。元結果との比較と処理履歴を新しい派生bundleへ保存する。
- `delay-analysis`から今回の`DelayCorrection`を選び、同じ保存q・校正・探索設定で再解析する。元の校正5回を黙って再設計・再集計しない。元graph、原録音、全長IR、適合性と暫定状態を維持する。
- 原録音yと計画xの時間図に、出力スイープ範囲と固定診断窓を示す。全長未補正IRと補正時間軸の図は負時間も残す。図だけを拡大する場合は表示範囲とし、保存配列の切捨てとは区別する。
- 既存の`prepare_impulse_response`、`frequency_response`、`correct_frequency_response`で全長・矩形を基準に時間／周波数結果を作る。`plot_time_response`は未補正viewと`DelayCorrection`、`plot_frequency_response`は未補正／補正後の周波数応答を受け取れる。MatplotlibのFigureをPNG等へ保存する。新しいGUIや音声操作は追加しない。

### 3回の時間波形と周波数特性の比較

学校PCのPyRIRフォルダーで以下を上から1行ずつ実行する。1行目で研究用の描画スクリプトを取得し、2行目で保存済みの `school-acoustic-ir-01`、`02`、`03` を読む。再録音や配線の変更は不要。

```powershell
git pull --ff-only
.\.venv\Scripts\python.exe .\docs\research\p5_4_plot_acoustic_repeats.py
```

完了後に共有するのは `school-acoustic-ir-01-03-figures.zip` 1点。3回の正本は学校PCに保持する。[描画スクリプト](research/p5_4_plot_acoustic_repeats.py)

ZIPには励振と3録音、全長IRと主ピーク近傍、振幅応答と補正前後の位相の3図、および `summary.json` が入る。時間図の拡大範囲は01の主ピークを基準に全回で固定する。長い時間波形と帯域内の振幅を縮小表示するときは、各表示区間の最大・最小を残す。位相図の色は、その区画に定義された位相のFFT標本が入っていることを示す。集計は表示前の数値を使い、全長IRの最大絶対差とRMS差、評価帯域で両回とも有限なFFT標本の振幅dB差の絶対値（中央値・95パーセンタイル）を全3組について記録する。等間隔のFFT標本を等しく重み付けする。

3回の比較では同じ尺度・表示条件・対象帯域・FFT条件を使い、正規化しない。周波数図の既定表示下限−120 dBは描画上の条件であり、測定できた雑音床や解析値の置換ではない。位相未定義点のmaskも維持する。時間座標補正では振幅応答は理論上変わらず、位相だけが`+2πfτ_loop`に対応して変わる。補正前後の同じ波形値を別時刻に描いたことを、別の波形を取得した結果としない。

再解析の数値差・ハッシュの一致と、実機反復の差は別に報告する。別OS／依存処理の再計算結果へビット一致を無条件に要求せず、既存の比較指標・数値基準を使う。WAV②、分数標本の波形移動、直接音の自動検出、SNR保証、RT60等の新しい指標はこの工程に含めない。

## 残す証拠と完了の条件

| 項目 | 保持する証拠 | 判定の意味 |
| --- | --- | --- |
| 今回の環境 | Git版・Python／依存版、機器一覧・形式照会、driver／buffer、8項目申告、配線・配置・距離・外乱メモ | 過去の成功や機器名から設定を推測しない |
| 最終測定条件 | 固定した設定、保存実xと参照ID、q／解析署名、選択校正ID・版・block、3個の実stream ID | 同一条件で比較した根拠。文字列だけで物理的同一性を認定しない |
| 事前校正 | 5回の全attemptと原録音・IR・主ピーク、集計とloader出力、失敗・除外理由 | 予定実施、取得／推定成立、観測安定性、暫定性を別々に記録 |
| 音響3回 | 各session全体、原録音、未補正IR、品質診断、派生補正または失敗、loader出力 | 1回レビュー後の2回追加を含む機能フローと観測反復差 |
| オフライン確認 | 再解析の新bundle・入力ID・設定・比較値、図と生成スクリプト | 原データを残して再現できること。新しい実録再の証拠ではない |
| 制約と未完了 | 未取得回、未確定推定、構成差、警告、原因不明の変動、未実施のP6項目 | 失敗や未確認を「完了」に含めて隠さない |

原本は測定PCに保持し、共有用に抜粋するときはコピーから作る。session索引だけではNPYの整合・実波形・再解析を確認できない。WAVや一部の配列を省いた抜粋はその旨を明記し、完全なsessionとしてloaderへ渡さない。どの原本・配列・検査出力を実際に受領したか、どこで検査したかを記録する。

予定した3回の保存・校正の適用、01の再解析、3回の比較図と集計が揃った。今回の構成におけるP5.4の測定手順と観測結果を検証範囲とした。絶対精度、各試行の物理的な開始原点、帯域別のSNR・非線形性などは今後の評価項目である。[P5.4の結果と制約](research/p5-4-school-acoustic-ir-repeats.md)

関連する定義は[音響測定](acoustic-measurement.md)、[品質診断](measurement-quality.md)、[校正適用](calibration-application.md)、[再解析](reanalysis.md)、[解析・描画](response-analysis.md)、[検証計画](validation-plan.md)を参照する。
