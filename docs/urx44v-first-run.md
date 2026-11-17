# 学校のWindows 11＋YAMAHA URX44VでP4.3を始める

更新: 2026-11-17（Asia/Tokyo）。学校のPCとURX44Vを使い、電気的ループバックで録再を検証する。自宅Volt 4の検証とは別の構成として記録する。URX44Vを第一候補とし、設定の切り分けが必要なら初代AG03、LiveTrak L-8も代替候補にする。型番固有の電源・USB端子・ドライバ・DSP設定を別機種へ流用せず、Python準備と一覧取得のコマンドは共通に使える。

**初回は環境の準備とデバイス一覧の保存から始める。後半には音声の再生・録音を開始するコマンドがあるため、該当試験の説明を確認して実行する。** P4.3全体の順序・判断基準は[実機検証計画](research/p4-3-loopback-protocol.md)、判断はD036を参照。

2026-11-17、今回の構成で単発・5回反復・60秒連続・中断/部分保存/新規取得を確認し、P4.3を完了した。[最終結果](research/p4-3-school-loopback-cancel-reopen-01.md)を参照。以下は実施済みの手順を保持したもので、ユーザーへ再実行を依頼するものではない。その後の別依頼で[P4.4の校正API／CLI](loopback-calibration.md)を実装した。新コマンドの実機確認は別の試験として行い、以下の実施済み取得を新コマンドの成功とは扱わない。

## 1. URX44Vとドライバを準備する

学校のWindows 11 x64で、URX44V用の[Yamaha Steinberg USB Driver公式配布ページ](https://jp.yamaha.com/support/updates/yamaha-steinberg-usb-driver-for-win.html)を確認する。確認時のWindows 11/10 64-bit向け配布はV2.1.12。既に対象機器に対応する公式ドライバが入っていれば、まずその版を記録する。今回のために正常な既存環境を一律に再インストールする必要はない。

未導入ならメーカーのインストール手順に従い、再起動を求められたら実行する。配布ページの版と学校PCに実際に入っている版は別に記録する。

単独ドライバと[TOOLS for MGX/URX](https://jp.yamaha.com/support/updates/tools-for-mgx-urx-win.html)は別の配布物。確認時のTOOLS V1.5.0はWindows 11 25H2以降と本体ファームウェア更新を要求するため、今回の一覧取得のために一律にTOOLS／本体を更新しない。既存環境で列挙できない場合はOS・driver・本体の版を照合して対応する。

[URX44V/URX44/URX22公式ユーザーガイド](https://manual.yamaha.com/audio/music_audio_production/urx44_urx22/ug/ja-JP/)に従って電源を接続し、学校PCをURX44Vの**USB MAIN**へUSBデータケーブルで接続する。URX44VはUSBバスパワー非対応なので、本体の電源アダプターも必要。USB SUBやHDMIとの経路を混ぜない。UR44／UR44Cの説明をURX44Vへ読み替えない。

Volt 4で使った`host-api 2`、`device 24`を入力しない。URX44VはDSPミキサーや複数のUSBチャンネルを持つため、入力1／出力1が適切な物理端子を指すと事前に決め付けない。

この段階ではループバックケーブル、マイク、スピーカーの配線は不要。DAW・通話アプリ等、機器を使う他の音声アプリは終了しておく。既存のDSPシーンを初期化せず、後の経路確認で現在の設定を記録する。

## 2. 学校PCにPython 3.12の64-bit版を用意する

PowerShellで次を確認する。

```powershell
py -3.12 --version
py -3.12 -c "import struct; print(struct.calcsize('P') * 8)"
```

Python 3.12と`64`が表示されれば、その環境から専用venvを作る。3.12がなければ[Python 3.12.10公式ページ](https://www.python.org/downloads/release/python-31210/)の「Windows installer (64-bit)」を使い、Python Launcherも導入する。これはWindows CIで使用している版であり、最新セキュリティ版という意味ではない。導入後はPowerShellを開き直して上の2行を確認する。

既存のPython 3.13等は削除しない。現在のPyRIRの対応範囲は`>=3.12,<3.13`なので、別の版へ置き換えて先へ進めない。学校PCに導入できない場合は、表示された内容を共有して切り分ける。

## 3. 最新版PyRIRを取得し、専用環境を作る

1. 学校PCのブラウザでGitHubへログインし、[PyRIR](https://github.com/d-kitamura/PyRIR)の`main`を開く。
2. 「Code」→「Download ZIP」で取得し、新しい作業フォルダーへ「すべて展開」する。
3. `pyproject.toml`、`requirements-dev.lock`、`src`が直接入っているフォルダーでPowerShellを開く。ZIPの中から直接実行しない。
4. 以下を1行ずつ実行する。エラーが出た行で止まり、その表示を確認する。最後の`.`もコマンドの一部。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.\.venv\Scripts\python.exe -m pip check
```

最後は`No broken requirements found.`が目安。activateやPowerShell実行ポリシーの変更は不要。自宅PCの`.venv`をコピーせず、このPC・展開先で作る。Gitで管理する既存の学校用チェックアウトがある場合は、自分の変更や測定ファイルを保持して最新版へ更新し、その場所のvenvを使う。

## 4. URX44Vの新しい一覧を保存する

同じPowerShell・フォルダーで次を実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output school-audio-devices-01.json
```

これはASIOを有効にした一覧取得で、streamのopenや録再は行わない。同名ファイルが既にあれば`school-audio-devices-02.json`等の新しい名前にする。失敗した診断も削除せず残す。

**ここまでできたら、`school-audio-devices-01.json`をチャットへ添付する。** JSONが作成されなければ、実行したコマンドとエラー表示を共有する。ASIOやURX44Vが見つからなくても、作成されたJSONは切り分けに使える。

合わせて、分かる範囲で次を伝える。不明な値は推測せず「不明」でよい。

- 実際に導入されているYamaha Steinberg USB Driverの版。分かればWindowsの詳細版（`winver`）と本体ファームウェア版。
- ドライバ設定画面のサンプルレートとASIO buffer size。ここでは無理に変更しない。
- USB MAINで接続したこと、使えるライン出力・ライン入力とループバックケーブルの種類。

一覧JSONだけではドライバ実版、配線、DSP内部の経路・ゲインを確定できない。メーカー制御ソフトの表示や実機の状態と区別して記録する。

## 5. 一覧確認後に行うこと

エージェントがURX44VのASIO IDとチャンネル、公式マニュアルの経路を照合し、選択する入出力を明示した形式照会・未開始openのコマンドを提示する。続いて物理配線とDSP経路を確認し、既定48 kHz・15秒・−20 dBFSのスイープを1回録再する手順を提示する。ユーザーがPythonソースを書いたり、IDを推測したりする必要はない。

電気的ループバックでは適切なライン出力を同じURX44Vのライン入力へつなぐ。端子の許容レベル・入力モード・ファンタム電源を機種に合わせ、入力を出力へ戻すモニター経路や、PC再生を録音へ直接混ぜる配信用ループバックを使わない。DSPのEQ・COMP・リバーブ等も経路ごとに確認する。これらは現在の設定と端子の確認後に具体化し、既存シーンの一律リセットで済ませない。

初回録再の後は、出力bundleフォルダー全体をZIPにして共有する。JSONだけでは原波形・振幅・末尾を確認できない。結果を見てから同条件5回の反復へ進む。長時間連続取得は別に条件を定義する。今回の準備だけでP4.3を完了、URX44Vを対応検証済みとはしない。

## 公式資料の確認範囲

公式ガイドの[Windows接続](https://manual.yamaha.com/audio/music_audio_production/urx44_urx22/ug/ja-JP/11869685259.html)、[リアパネル](https://manual.yamaha.com/audio/music_audio_production/urx44_urx22/ug/ja-JP/11869617035.html)、[USB MAIN信号名](https://manual.yamaha.com/audio/music_audio_production/urx44_urx22/ug/ja-JP/11467795723.html)、[INPUT画面](https://manual.yamaha.com/audio/music_audio_production/urx44_urx22/ug/ja-JP/11864947467.html)、[Output Patch](https://manual.yamaha.com/audio/music_audio_production/urx44_urx22/ug/ja-JP/11864133131.html)を確認した。

公式対照表の信号名「URX44V 1〜12」はCH 1–12 Rec Out／USB DAW 1–12に対応し、物理MIC/LINE端子との対応はInput Source・Rec Point・Output Patchによる。URX44VのHI-Zは入力3/4、HEADSETマイクは入力1への優先切替がある。Clip Safeは自動ゲイン変更を伴うため、定常測定ではoffとし、Auto Gainも測定中には使わずゲインを固定する。これらは後続の配線・設定確認に使う資料上の事実であり、学校の実機状態を確認済みという意味ではない。

## 6. 48 kHzへの手動変更後に一覧を更新する

2026-11-17に一覧01とドライバ画面を受領した。driver v2.1.11、ASIOのDevice Yamaha URX44V／Standard／512 Samplesを記録した。一覧01ではASIO host API 2／device 28、最大12入力12出力を確認。メーカーdriverの版は本体ファームウェアの版とは別である。[確認記録](research/p4-3-urx44v-checks.md)を参照。

ユーザーはdriverを44.1 kHzから48 kHzへ手動変更済み。本体はFollow USBとの申告。古い一覧01は44.1 kHz時点の情報なので、そのファイルは保持して新しく列挙する。ASIOのModeとBuffer Sizeは変更せず、音声アプリを閉じた状態で次を実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output school-audio-devices-02.json
```

作成した`school-audio-devices-02.json`を共有する。これは列挙だけで録再を始めない。今回の新一覧でIDと報告レートを確認してから、48 kHzの形式照会・未開始openのコマンドを案内する。JSONの値を手作業で編集したり、古い一覧の照合を無効にしたりしない。

ドライバ設定を再度見る場合は、Windowsスタートメニューの「Yamaha Steinberg USB Control Panel」を開く（[公式ガイドPDF](https://jp.yamaha.com/download/files/2926941)、印刷189ページ）。ASIOタブのDevice／Mode／Buffer Size、Aboutタブの版を確認する。今回ユーザーは既に画面を開いて値を回答しており、再回答やdriver更新は不要。

## 7. 48 kHzで録再を始めず入出力を同時に開く

2026-11-17に一覧02を受領し、ASIO host API `2`／device `28`が引き続きYamaha Steinberg USB ASIOを指すと確認した。ASIO entryの報告既定レートは44.1 kHzのままだが、対応レート一覧や現在の物理レートを証明する項目ではない。今回48 kHzを明示して形式照会と未開始openを行い、開いたstreamの報告値を確認する。

同じ1台のURX44Vを接続し、Mode Standard／Buffer Size 512 Samplesのまま、DAW・通話アプリ等を終了する。ループバックケーブルの配線はまだ不要。同じPowerShell・プロジェクトフォルダーで次を実行する。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio check --inventory school-audio-devices-02.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --probe-duplex --output school-audio-check-01.json
```

これは入出力の個別形式照会に成功した後、同時に開いて閉じる操作。再生・録音を開始しない。論理ch1/1はこの照会用で、最終的な物理端子・DSP経路を確定した意味ではない。clock-evidenceも接続構成の申告であり、物理同期の実測ではない。

全体と個別入力／出力、`duplex_probe.status`が`passed`、`reported_sample_rate_hz`が`48000.0`、`active`／`stream_started`がfalse、open／closeエラーなしを期待する。API報告latencyはまだ実測往復遅延ではない。

生成された`school-audio-check-01.json`を成功・失敗にかかわらず共有する。JSONができなければ表示されたエラーを共有する。出力名が既存なら新しい名前を使い、失敗した診断も削除しない。再び`audio catalog changed`なら一覧を新しい名前で取得してIDを確認し、照合を無効化しない。

## 8. 未開始open成功後に本体の音声経路を確認する

2026-11-17に`school-audio-check-01.json`を受領。個別入力・出力、全二重open／closeはすべて成功し、streamは48 kHzを報告した。再生・録音は未開始。[実機記録](research/p4-3-urx44v-checks.md)に確認範囲を保存した。

### 今回はケーブルだけで確認する

P4.3の電気的ループバックは、オーディオ出力をケーブルで同じ機器の入力へ戻し、録再と遅延を確認する段階。スピーカー・ヘッドホンやマイクは不要である。

ユーザーは当初、スピーカーをLINEへ接続できないためPHONES 1を想定し、TS→XLRを提案した。その後、ステレオの片側分岐はないが**TRS→XLRオスのケーブルはある**と回答し、LINEの使用を提案した。今回の電気的検証はそのケーブルで**OUTPUT LINE L→入力1のXLR**を使う案へ整理した。後でPHONESを使う場合は別の経路として検証し、このLINE経路の遅延を無条件に流用しない。

### 本体で先に確認する3画面

まだケーブルを接続せず、本体の次の画面の写真で現在の経路を確認する。表示が異なる場合は現在の画面を共有する。本体画面でありASIO設定画面とは別。

1. **CH1 → INPUT**：Input Source、A.Gain、+48V、Clip Safe、HPF。
2. **CH1のチャンネル設定（CH SETTING）**：Rec Point、Signal Type。
3. **SETUP → Output Patch → ANALOG**：MAIN OUT、LINE OUTの送り先。

入力1の+48Vはoffにする。写真確認後に再生CHとSTEREOへの送りを具体化し、入力を出力へ戻す経路を切ってからケーブルを接続する。既存シーンは保持し、一括Defaultや工場初期化は使わない。DAW Integration中は通常のUSB DAW入力・STEREOバスが使えないため、DAWを終了して本体のモードも確認する。本体のStandardモードはASIO Mode Standardとは別である。

### 写真確認後に具体化する候補経路

```text
PyRIR ASIO出力1 → USB DAW 1 → 再生用CH3 → STEREO L
→ 背面OUTPUT LINE L → TRS–XLRオス → 背面MIC/LINE INPUT 1のXLR
→ 録音用CH1 → CH1 Rec Out → PyRIR ASIO入力1
```

物理端子名はOUTPUT LINE **L**であり、OUTPUT MAIN Lとは別。標準的なTRS–XLRの結線で片側のライン出力をXLR入力へ送る。XLRはMIC入力で、中央フォーンのLINE入力とは許容レベル・ゲインが異なる。A.Gainは小さい値から固定し、原録音のクリッピング候補を確認する。HEADSETマイクを接続すると物理INPUT 1が置き換わるため使用しない。

公式Output Patch ANALOGにはUSB DAW直結の選択肢がない。CH1/2のInput SourceをMIC/LINE 1/2、別のCH3/4をUSB DAW 1/2とし、再生用CH3だけをSTEREOへ送り、LINE OUTのソースをSTEREOとする構成を候補にする。CH3はMONOで左へPAN、CH4や他チャンネル・FX戻りからSTEREOへの送りはoff。録音用CH1はONを維持し、各バスへのSENDをoffにする。チャンネル自体のミュートでRec Outも消える可能性に頼らず、戻りの送出を切る。

CH1のRec Pointは公式画面で確認できたPRE FADERを候補とし、HPF・GATE・COMP/EQ・FXなどを外して経路を記録する。+48V・Clip Safe・Auto Gainをoff、A.Gainを固定し、再生CHのD.Gainとレベル、STEREOの処理とレベルも記録する。未確認のPRE HPF等の選択肢は仮定しない。

スピーカーは電源off、ヘッドホンは外して電気経路だけを試す。設定が決まってから既定−20 dBFS・15秒の1回取得を案内する。この段階で録再コマンドは実行しない。

### PHONES 1を使う場合に引き継ぐ注意

PHONES 1はTRSステレオ出力で、LINE Lのバランス接続とは異なる。PHONESへTSを直接挿すと右側出力がsleeve/GNDへ接続されるため、片側を取り出すステレオTRS→L/R分岐を提案した。メーカーがTS直接挿入を許可したと確認したわけではなく、故障が必ず起きるとも断定しない。ストレートTRSをバランス入力へ入れると一般にL−Rの差を受けるため、通常のL単独接続とも区別する。

将来PHONESを使う場合は、MONITOR 1のSource、CUE Interrupt、MONO、独立したPhones→1の音量、ヘッドホンアンプを含めて経路を記録する。HEADSETのヘッドホンを挿すとPHONES 1がミュートされる。今回LINEで確認した遅延・振幅をPHONESへそのまま適用しない。

根拠：[公式URXガイドPDF](https://jp.yamaha.com/download/files/2926941)の印刷19–21（端子）、63（Output Patch画像）、73–75・166（MONITOR／PHONES）、101（PRE FADER画像例）、111–113（入力・ゲイン）、132（SEND）、175（DAW Integration）、196–197（アナログ仕様）、205（USB／ASIO信号対応）。TS挿入と差動接続の説明は一般的な端子結線に基づく。

## 9. メーターが振り切れる場合は送りを切って確認する

ユーザーがHAを約−3.2まで下げないとメーターが振り切れると報告した。LINE OUT=STEREOという出力先だけでは、録音入力を出力へ戻す経路は切れない。`CH1→STEREO→LINE→ケーブル→CH1`の循環や、FX・別チャンネル等を経由する戻りがないかを確認する。

1. HAを最小にし、ループバックケーブルを外す。+48Vをoffにし、音声アプリの再生を止め、スピーカー・ヘッドホンは使用しない。
2. HOME／OverviewでCH1を選び、チャンネルインジケーター部分をタッチしてチャンネルビューを開く。**SEND → SEND TO**でSTEREO・MIX・FX等への送りのONをすべてoffにする。横へスクロールして残りの送りも確認する。録音するCH1自体のONは維持する。
3. **STEREOチャンネル → SEND → SEND FROM**で、送出元を一旦すべてoffにする。CH1の複製入力、FX等の戻りを残さない。まだUSBソースを確認していない再生用CH3も、ここでは一旦offにする。
4. このSEND FROM画面でCH1とCH3が見える部分の写真を共有する。必要な送りが切れたことと、再生CHのInput Source=USB DAW 1/2を確認してから、CH3だけをSTEREOへ送る構成にする。
5. その後にOUTPUT LINE L→入力1 XLRを再接続し、低い固定ゲインから確認する。PHONESへつながったままならLINEのOutput Patch変更はPHONES経路を変えないため、再接続先を確かめる。

HAを下げて発振が止まっても、送りが残れば測定対象は一方向の経路と異なる。ゲインだけを調整して測定へ進めず、経路を切ってから適切なレベルを設定する。この案内時点では解消結果待ちであり、ソフトウェア取得の成功・失敗や機器故障をこの症状だけで判定しない。その後の送りoffの回答と単発録再手順は§10に記録する。

根拠：[公式URXガイド](https://jp.yamaha.com/download/files/2926941)の印刷132ページ（SEND TO／SEND FROMと送出先のON）、158ページ（HOMEからSENDへの操作）。現物の画面はまだ受領していない。

## 10. 送りを切った後、既定15秒を1回録再する

2026-11-17、ユーザーから「CH1とSTEREOはONのまま、CH1の全SEND TOをOFFにし、STEREO側のCH1 SEND FROMも自動でOFFになった」と回答があった。同じ送りを両側から表示しているため、この連動は正常。写真の再提出を実行の必須条件にせず、次の設定を明示して単発録再へ進む。実機の全経路・発振解消・録音成功を画像や波形で確認したという意味ではない。

### 本体の設定

STEREOへの送りを一旦すべてoffにしてから、下表の入力ソース等を設定し、最後に再生用CH3の送りだけをonにする。CH1のSEND TOはoffのまま維持する。LINE OUT=STEREOを使い、接続は背面OUTPUT LINE L→TRS–XLRオス→入力1 XLR。

| 対象 | 初回に揃える値 |
| --- | --- |
| CH1/2 INPUT | Input Source=MIC/LINE 1/2。CH1を録音に使う。HEADSETマイクは接続しない |
| CH1 CH SETTING | Signal Type=MONO×2、Rec Point=PRE FADER |
| CH1 INPUT・処理 | +48V、Clip Safe、Auto Gain、HPF、位相反転、GATE、COMP/EQ、INS FXをoff。CH1自体はon、HA/A.Gainは最小の固定値から始め、表示値を控える |
| CH3/4 INPUT | Input Source=USB DAW 1/2。一括All USB DAWではなく、このペアだけを変更 |
| CH3 CH SETTING・レベル | Signal Type=MONO×2、PAN=L端、D.Gain=0 dB、LEVEL=0 dB、CH3自体はon。該当するHPF・GATE・COMP/EQ・INS FXをoff |
| CH3の送り | STEREOだけon、ほかのバス・FXへの送りはoff |
| STEREO | 自体はon、LEVEL=0 dB、EQ/GEQ等の処理はoff。SEND FROMはCH3だけon、他の入力・FX等はoff |
| Output Patch → ANALOG | LINE OUT=STEREO |
| driver | 48 kHz、Standard、512 Samplesを維持。PyRIRのblocksizeは既定0で、実callback長は取得後に確認 |

HA約−3.2でメーターが落ち着いたという以前の値を固定の正解にしない。再生していないのに振り切れる状態が残る場合は取得を始めず、ケーブルを外して送りを再確認する。スピーカーは電源off、ヘッドホンも外す。電気的テストなので音を聴いて確認する必要はない。

### CH3/4の入力ソースを選ぶ画面への入り方

入力元は各チャンネルのINPUT画面で選ぶ。ユーザーから入口が見つからないとの申告があったため、[公式ユーザーガイド](https://jp.yamaha.com/download/files/2926941)のp99・104・111・152で画面遷移と図を照合した。

以下は本体のStandardモードの操作。画面構成が異なる場合は、SETUPの左上Operation ModeからStandardを選ぶ（p45–46）。SimpleからStandardへの変更は設定値を引き継ぐ。ASIOドライバ画面のModeとは別なので、ドライバの設定値を本体モードの確認に使わない。

1. 本体のHOME（Overview）でCH3を選択し、そのチャンネルインジケーター部分をタッチしてチャンネルビューを開く。
2. 左端のA.Gainノブ・入力メーターがあるインプットエリアをタッチする。1回目が選択だけなら、同じエリアをもう一度タッチするとINPUT詳細画面が開く。チャンネル名を押して開くCH SETTINGとは別の入口。
3. INPUT画面の上部、Input Sourceの右にある現在のソース名のボタン（例: MIC/LINE 3/4）をタッチする。
4. 開いた一覧でUSB DAW 1/2を選択する。見切れている場合は一覧をスクロールする。MONO INの入力元は隣り合うペアに適用されるので、CH3での選択がCH3/4に適用される。
5. 表示がUSB DAW 1/2になったことを確認する。All USB DAWは全チャンネルの入力元を変更するため使わず、録音用CH1/2はMIC/LINE 1/2のまま維持する。CH1の全SEND TOもoffを維持する。

一覧を開けてもUSB DAWが選択不可の場合は、DAW Integration動作の有無を確認する。公式p175では、この動作中は各チャンネルのUSB DAW選択が無効となり、対応ソフト（Cubase/Nuendo/MixKey）を終了すると本体はStandardへ戻る。本体のモードとASIOドライバ画面のMode=Standardは別の設定。実機がこの状態にあるとは未確認であり、入口が見つからないことだけから原因と断定しない。設定できるまでは録再を開始しない。

### 励振を準備する（この操作は再生しない）

現在インストール済みのPyRIRで実行でき、ソフトの更新・新しいスクリプトの取得は不要。同じPowerShell・プロジェクトフォルダーで次を実行する。各ブロックでエラーが出たらその段階で止める。

```powershell
$PyrirExcitationId = .\.venv\Scripts\python.exe -c "from pyrir.config import MeasurementConfig; from pyrir.excitation import generate_excitation; from pyrir.storage import StoredExcitation,save_bundle,load_bundle; c=MeasurementConfig(); r=save_bundle('school-excitation-01',[StoredExcitation(generate_excitation(c),c)]); print(load_bundle(r.path).manifest['roots'][0])"
if ($LASTEXITCODE -ne 0) { throw "励振の準備に失敗しました。表示されたエラーを確認してください。" }
$PyrirExcitationId
```

既定48 kHz・20 Hz～20 kHz・前1秒＋スイープ10秒＋後4秒・ピーク上限−20 dBFSのfloat32励振を`school-excitation-01`へ保存する。作成した唯一のrootのIDを、同じPowerShellの`$PyrirExcitationId`へ受け取る。record IDを固定文字列や別bundleからコピーしない。

保存先が既に存在する場合は上書きせず停止する。失敗記録や以前のデータを削除せず、新しい名前を使うか作成済み励振を検査して再使用する。別PowerShellへ移った場合は変数が引き継がれないため、そのまま取得へ進まない。

### 15秒の録再を実行する

**次のコマンドは実際にLINEへ信号を出して録音する。** 上の経路を設定し、+48V offと低いHA、接続先を確認してから実行する。途中で設定・ゲインを動かさない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio acquire --excitation-bundle school-excitation-01 --excitation-record $PyrirExcitationId --inventory school-audio-devices-02.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --output school-loopback-01
```

既定のblocksize=0、latency=high、callback容量10,000、取得管理予算256 MiBを使う。予定長は720,000標本、既定待機期限は25秒。driverの512 Samplesと実callback長は別であり、512 frameなら約1,407 callbackで容量内という見積りを実測結果とはしない。

通常完了後は原励振・原録音・取得診断のJSON＋NPY正本とfloat32 WAVを`school-loopback-01`へ保存する。今回の取得コマンドはIRや校正を自動作成しない。メーターが振り切れる等の異常があればCtrl+Cで中断し、状況と部分結果を残す。停止操作でも信号が止まらない場合はケーブルを外す。

終了値0は有効な取得と保存、3は中断等で無効な取得を保存したことを示す。どちらも保存フォルダーがあれば次で共有する。JSON表示のstatus/outcome/quality/warningsも確認する。エラーで保存物がない場合は表示を共有し、同じ試行を削除して再実行しない。`audio catalog changed`の場合は録再前に止まるので、新一覧を取得してIDを再確認する。

### フォルダー全体を共有する

```powershell
Compress-Archive -LiteralPath .\school-loopback-01 -DestinationPath .\school-loopback-01.zip
```

`school-loopback-01.zip`を添付し、実行時のCH1 HA/A.Gainの値も伝える。波形確認にNPYが必要なので、manifest.jsonだけを送る形にしない。ZIPは別ファイルとして作り、元の保存フォルダーを保持する。取得成功でもクリップ候補・レベル・尾部・欠損・時刻・正本の整合を受領後に確認し、それから同条件の反復へ進む。

### 手順のオフライン確認

クラウドで上記Python準備処理を一時フォルダーに対して実行し、唯一のroot ID、float32・720,000標本、保存・再読込み、warningsなしを確認した。取得コマンドはCLI引数と一覧02に対する選択・transportを検査した。学校の実機録再とPowerShellでの実行は未確認で、クラウドでPortAudioを開いて代行したものではない。製品コード・依存・既定値は変更していない。

## 11. 初回成功後、同条件の残り4回を取得する

**現在の再開には§13の一覧03を指定したコマンドを使う。** この節の一覧02を使う案内は、その後のWindows再生先変更前の手順として残している。

2026-11-17に[school-loopback-01の結果](research/p4-3-school-loopback-01.md)を確認した。15秒の録再・保存はvalid/complete、録音peak−22.722 dBFS、全長IRからの主ピーク遅延33.822673 ms。HA表示−8は、公式ガイドp196のMIC入力の最小ゲイン−8 dBと整合する。

初回から配線、CH1のHA−8、CH3/STEREOのゲインと送り、音声処理、driver設定・48 kHz・512 Samplesを変えていなければ、初回を5回中の1回に含める。変更・再接続・機器再起動があった場合はその内容を共有し、同条件群に混ぜない。変化がなければソフトの更新や励振の再生成は不要。

PowerShellの複数行貼付け確認を避けるため、以下は各ブロックが1行。行末にバックスラッシュを付けない。同じプロジェクトフォルダー・PowerShellで順番に実行し、エラーが出たら次へ進まない。

まず作成済み励振のIDを読み出す（音は出ない。前のPowerShell変数が消えていても復元できる）。

```powershell
$PyrirExcitationId = .\.venv\Scripts\python.exe -c "from pyrir.storage import load_bundle; print(load_bundle('school-excitation-01').manifest['roots'][0])"
```

次は実際に音声信号を出して録音する。15秒を4回、それぞれ新しいstreamで実行し、保存先を02〜05に変える。各回の非ゼロ終了値で停止する。先頭の変数チェックはIDが読み出せなかった場合の実行を防ぐ。

```powershell
2..5 | ForEach-Object { if (-not $PyrirExcitationId) { throw "励振IDがありません。前の読み出し結果を確認してください。" }; .\.venv\Scripts\python.exe -m pyrir audio acquire --excitation-bundle school-excitation-01 --excitation-record $PyrirExcitationId --inventory school-audio-devices-02.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --output ("school-loopback-{0:D2}" -f $_); if ($LASTEXITCODE -ne 0) { throw "録再を停止しました。表示と保存結果を残してください。" } }
```

正常に4回終わったら次でZIPを作り、`school-loopback-02-05.zip`を共有する。途中で停止した場合はこのZIPコマンドへ進まず、エラー表示と作成済みフォルダーを残して共有する。既存結果を削除・上書きして繰り返さない。

```powershell
Compress-Archive -LiteralPath .\school-loopback-02,.\school-loopback-03,.\school-loopback-04,.\school-loopback-05 -DestinationPath .\school-loopback-02-05.zip
```

初回で見つかった開始時のゼロ区間・API時刻の特徴も比較する。前無音やAPI時刻で原録音を補正せず、全長IRの主ピーク指標で反復範囲を評価する。5回の独立取得は長時間連続試験の代わりにはしない。この追加4回の実行結果とPowerShellでのループ実行は、案内時点では未受領・未確認。

## 12. 反復時のaudio catalog changedへの対応

追加4回を実行したユーザーから、`AudioConfigurationError`／`audio catalog changed; enumerate again and explicitly reselect devices`の画像を受領した。この例外は当該取得のStream生成・start前の一覧比較で発生する。赤いPowerShell表示は終了値2を受けて反復を止めたもの。画像だけで何回目か、先行成功回や02〜05の既存保存物の有無を断定しない。

機器照合は全host API・全device記述を比較するため、URX以外の機器やWindowsの既定入出力、報告される既定rate/latency等の変化でも停止する。原因は新旧一覧を比較するまで未確定。URXの番号28だけを固定したまま照合を迂回しない。

本体・ゲイン・配線を維持し、次の1行で新しい一覧を取得する。この操作は録再しない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio devices --enable-asio --output school-audio-devices-03.json
```

`school-audio-devices-03.json`を添付する。一覧02・初回01内の一覧と比較し、使用機器・チャンネル・rateの選択を改めて確定してから再開する。旧一覧・原録音・励振は削除しない。03が既にある場合は別の未使用名を使い、その名前を共有する。02〜05の保存物がある場合も残し、実施済み回と再開先を確認してから録再する。

クラウドでは既存コードの例外発生位置と一覧取得CLIの引数を確認した。今回のWindowsでの新一覧取得・再開成功は未確認で、製品コードや照合規則は変更しない。

## 13. 一覧03を確認した後の反復再開

一覧03ではWindowsの既定出力がURXからLG/NVIDIAへ変わり、MME/DirectSoundの機器順も変わっていた。ASIO host2／device28の全記述は以前と一致する。[比較記録](research/p4-3-urx44v-checks.md)を参照。番号はそのまま、新一覧03を使って再開する。

Audacityを終了し、Windowsの再生先は現在のまま維持する。URX本体48 kHz・ASIO buffer512 Samples・HA−8・配線・送り・音声処理を初回条件から変えない。これらを変更・機器再起動していた場合は共有し、同条件の反復として無条件に混ぜない。

各ブロックは1行。まず既存励振のIDを読み出し、エラーがなければ次へ進む。励振を再生成しない。

```powershell
$PyrirExcitationId = .\.venv\Scripts\python.exe -c "from pyrir.storage import load_bundle; print(load_bundle('school-excitation-01').manifest['roots'][0])"
```

次は15秒を4回実際に録再する。一覧03に照合し、各回は新しいstream・別保存先。非ゼロ終了値で停止する。

```powershell
2..5 | ForEach-Object { if (-not $PyrirExcitationId) { throw "励振IDがありません。前の読み出し結果を確認してください。" }; .\.venv\Scripts\python.exe -m pyrir audio acquire --excitation-bundle school-excitation-01 --excitation-record $PyrirExcitationId --inventory school-audio-devices-03.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --output ("school-loopback-{0:D2}" -f $_); if ($LASTEXITCODE -ne 0) { throw "録再を停止しました。表示と保存結果を残してください。" } }
```

02〜05がすでに存在する場合は削除・上書きしない。既存の成功／失敗と再開先を確認するため表示とフォルダー名を共有する。再び一覧不一致なら、その時点の状態を記録し、照合を回避せず確認する。

4回とも正常終了したらZIPを作り、`school-loopback-02-05.zip`を添付する。途中で止まった場合はZIP作成へ進まず、表示と保存物を残す。

```powershell
Compress-Archive -LiteralPath .\school-loopback-02,.\school-loopback-03,.\school-loopback-04,.\school-loopback-05 -DestinationPath .\school-loopback-02-05.zip
```

新一覧に対する選択・transport・各回のCLI引数はオフラインで確認済み。再開録再とPowerShellでのループの成功は未確認。製品ソース・測定条件・照合規則は変更しない。

## 14. 反復確認後、60秒の連続録再を1回行う

実施後の追記: [60秒の取得結果](research/p4-3-school-loopback-long-01.md)を受領し、予定の2,880,000標本・5,625 callbackの取得、正常終了、原データの保存を確認した。この節は実施手順として残す。次は§15の中断・部分保存・新規取得を確認する。

[5回の結果](research/p4-3-school-loopback-repeats.md)は全回正常取得・クリップ候補なし、主ピーク遅延約33.823 ms、反復範囲約0.000012標本で既定の0.1標本目標を満たした。開始部分のゼロとAPI時刻の特徴は引き続き保持する。次は1回のstreamを60秒継続し、長時間側の取得・終了・原波形を確認する。

Audacity等は終了したまま、Windows再生先・URX本体48 kHz・driver512 Samples・HA−8・配線・送り・音声処理を維持する。この60秒は前無音1秒＋スイープ55秒＋後無音4秒。信号レベルと帯域は以前と同じ。長時間のIR設計対応を確認する試験ではない。

既定blocksize0/high、callback容量10,000、取得予算256 MiBで、2,880,000標本の管理領域は87,040,000 byte。既に観測した512 frameが続く場合のcallback数は5,625。可変blockなので保証ではなく、実際の長さと診断を結果で確認する。待機期限は既定70秒。今回は添付サイズを抑えるため、励振準備・録音保存でWAVだけを省き、NPY正本・JSON・取得診断を保持する。製品のWAV保存の既定onは変更しない。

各ブロックは1行。①でエラーが出たら②へ進まず、保存済みの同名フォルダーを削除しない。

① 新しい60秒の信号を準備する。この操作では音は出ない。

```powershell
$PyrirLongExcitationId = .\.venv\Scripts\python.exe -c "from pyrir.config import MeasurementConfig; from pyrir.excitation import generate_excitation; from pyrir.storage import StoredExcitation,save_bundle,load_bundle; c=MeasurementConfig(sweep_duration_s=55); r=save_bundle('school-excitation-long-01',[StoredExcitation(generate_excitation(c),c)],wav=False); print(load_bundle(r.path).manifest['roots'][0])"
```

② 同じPowerShellで、60秒の録再を1回実行する。実際にLINEへ信号を出す。途中で設定・ゲインを変えない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio acquire --excitation-bundle school-excitation-long-01 --excitation-record $PyrirLongExcitationId --inventory school-audio-devices-03.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --no-wav --output school-loopback-long-01
```

③ 保存フォルダーができたらZIPを作り、`school-loopback-long-01.zip`を添付する。無効取得でも結果を削除せず保持し、表示内容を共有する。入力エラー等でフォルダーがない場合はZIP作成へ進まない。

```powershell
Compress-Archive -LiteralPath .\school-loopback-long-01 -DestinationPath .\school-loopback-long-01.zip
```

通常の見積りでは正本2本が計約23 MB、診断を含め約25 MBとなり、ZIPで共有する。実ファイルのサイズと保存結果を確認する。長時間結果を確認後、別の試行で中断・部分保存・再開のテストへ進む。今は中断テストを同時には行わない。

当初の案内時点では、準備用Python本文の生成・保存往復、実励振の型・長さ、一覧03に対する取得要求の資源検査・CLI引数だけをオフラインで確認し、60秒のWindows実録再とPowerShellでの実行は未確認だった。その後の実機結果は本節冒頭のリンクに記録した。原15秒データの解析結果やCI成功をこの長時間取得の成功として引き継がない。

## 15. 中断時の部分保存と、その後の新しい取得を確認する

実施後の追記: [中断・再取得の結果](research/p4-3-school-loopback-cancel-reopen-01.md)を受領。約11.21秒の原録音をinvalid/partial/cancelledとして保存し、その後の新しい15秒取得と全長IR解析を確認した。今回構成のP4.3を完了し、以下の手順は履歴・再現用として残す。

60秒取得を確認したので、次は長い励振を途中で止め、取得済み部分を保存した後、元の15秒を新しく録再する。途中から再生を継続する機能の試験ではなく、中断したstreamを終了・解放して次の取得を開始できるかを確認する。各コマンドは1行ずつ貼り付け、表示を確認してから次へ進む。既存の励振を読み直すので、信号の作り直しやソフトウェアの更新は不要。

Audacity等は終了したまま、Windows再生先、48 kHz、driverの512 Samples、HA−8、LINE→INPUT 1の配線、USB再生・送り・音声処理を維持する。これらを変えると、機器一覧の照合や遅延・振幅の比較条件も変わるため、中断から次の取得まで触らない。今回の2試行だけ共有サイズを抑えるため`--no-wav`を指定する。NPY正本・JSON・取得診断は残り、製品のWAV保存の既定onは変えない。

① 保存済みの60秒励振のIDを読み直す。この操作では音は出ない。エラーが出た場合は②へ進まず表示を共有する。

```powershell
$PyrirLongExcitationId = .\.venv\Scripts\python.exe -c "from pyrir.storage import load_bundle; print(load_bundle('school-excitation-long-01').manifest['roots'][0])"
```

② 長い録再を始める。**メーターが動いて信号が出始めてから約10秒後に、PowerShell上でCtrl+Cを1回だけ押す。** 正確に10秒である必要はない。コマンド読込中や開始前には押さず、60秒の途中で止める。PowerShellにフォーカスを置き、文字の選択を解除してから押す。端末によっては選択中のCtrl+Cがコピー操作になる。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio acquire --excitation-bundle school-excitation-long-01 --excitation-record $PyrirLongExcitationId --inventory school-audio-devices-03.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --no-wav --output school-loopback-cancel-01
```

音が止まっても、部分録音の保存が続く。**JSONが表示され、`PS ...>`の入力待ちへ戻るまで待つ。** Ctrl+Cをもう一度押したりウィンドウを閉じたりすると、保存を途中で止めるおそれがある。停止操作でも信号が止まらない場合は配線を外して状況を共有する。nativeドライバ内の停止不能な待ちを、Pythonの待機期限で強制終了できる保証はない。

③ 表示を確認する。次の組合せが、今回意図した中断の結果である。

- `status`: `"invalid"`、`outcome`: `"cancelled"`
- `reasons`に`"keyboard_interrupt"`があり、他のエラー理由がない。
- `playback_completed`: `false`
- `captured_samples`: 0より大きく、2,880,000より小さい。
- `path`: `school-loopback-cancel-01`を指す保存先。

この試験では`invalid`は予定どおりの表示であり、完全な測定として利用できない部分データを区別している。コマンド直後に`$LASTEXITCODE`と入力すると、終了値は`3`になる想定。ただし、3はタイムアウト等の無効取得でも返るため、上のJSONと併せて確認する。`quality`や`warnings`に通知がある場合も残す。

`completed`になった場合は通常取得が終わっており、今回の中断試験は成立していない。入力・保存エラー、別の`outcome`、他のエラー理由、保存先なし、入力待ちへ戻らない等の場合も、④へ進まず表示と残存データを共有する。同名フォルダーを削除してやり直さない。一覧不一致は照合を回避せず、新一覧と選択を確認する。

④ ③が予定どおりなら、元の15秒励振のIDを読み直す。読込エラーが出た場合は⑤へ進まない。

```powershell
$PyrirExcitationId = .\.venv\Scripts\python.exe -c "from pyrir.storage import load_bundle; print(load_bundle('school-excitation-01').manifest['roots'][0])"
```

⑤ 新しいPythonプロセスで15秒の録再を行い、今度は途中で止めず終了を待つ。PowerShellやPC、URX本体を再起動する必要はない。出力先を分けるため、中断した原データは置き換わらない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio acquire --excitation-bundle school-excitation-01 --excitation-record $PyrirExcitationId --inventory school-audio-devices-03.json --host-api 2 --input-device 28 --output-device 28 --input-channel 1 --output-channel 1 --sample-rate 48000 --enable-asio --clock-evidence "1台のURX44VのASIO入力と出力を使用" --no-wav --output school-loopback-reopen-01
```

期待する結果は`status: "valid"`、`outcome: "completed"`、`captured_samples: 720000`、`submitted_samples: 720000`、`playback_completed: true`、終了値0。JSONとPowerShellの入力待ちが戻るまで待つ。異なる結果や通知が出た場合も、結果を削除せず表示とともに共有する。

⑥ 両方の保存フォルダーができたら、まとめてZIPにする。中断結果もフォルダー全体を含める。フォルダーがない場合はZIPへ進まず表示を共有する。

```powershell
Compress-Archive -LiteralPath .\school-loopback-cancel-01,.\school-loopback-reopen-01 -DestinationPath .\school-loopback-cancel-reopen-01.zip
```

`school-loopback-cancel-reopen-01.zip`を添付する。既存のZIPがある場合は削除・上書きせず確認する。約10秒で中断できた場合、両試行のNPY正本合計は約19〜20 MBで、診断を加えても32 MiB未満に収まる見込み。ZIPの実サイズを確認し、超えた場合は結果を切り詰めず相談する。

こちらでは、中断bundleの`completion: "partial"`、原録音・全長励振の保持、終了・解放時のエラーの有無を確認し、再開bundleの新しいstream ID、全callback、全長録音と遅延を確認する。中断した試行を校正値へ加えない。再開後の遅延は先の5回との比較として記録し、既存の5回試験の集計を黙って変更しない。利用者向けの校正作成・適用はP4.4の別工程。

案内時点では、励振IDの読出し式・取得CLI引数をオフラインで確認し、既存のKeyboardInterrupt、無効取得のCLI保存、部分録音の保存復元のソフトウェア試験11件が成功した。WindowsのCtrl+C、実callbackが動作している間の停止・解放、その後の新規取得は今回の結果待ちであり、未検証。製品コードや設定既定値の変更は行っていない。
