# 学校のURX44V — P4.3実機確認記録

更新: 2026-11-17（Asia/Tokyo）。一覧JSON、ユーザーのドライバ画面と申告を確認した。クラウドから学校PCや機器を操作した結果ではない。**個別形式照会・未開始open・実録再はまだ未確認。**

## 一覧01の受領

`school-audio-devices-01.json`（32,270 bytes）のSHA-256は`448518d6823e1d7e1803bb828eeafcb9e40c98088db117c2f921a41dba738170`。取得日時は`2026-11-16T23:12:53.448031Z`（日本時間2026-11-17 08:12:53）。現行CLIの厳密loaderでschemaと指紋を検査し、正常に読み込めた。

| 項目 | 一覧01の値 |
| --- | --- |
| Python／OS | CPython 3.12.10、AMD64、Windows-11-10.0.26300-SP0 |
| PyRIR／sounddevice | 0.1.0.dev0／0.5.6 |
| PortAudio | V19.7.0-devel、revision unknown |
| 一覧件数 | host API 5、device 55 |
| ASIO | 要求あり、初期化時要求あり、列挙あり |
| ASIO host API | `2` |
| ASIO device | `28`、`Yamaha Steinberg USB ASIO` |
| API報告の最大ch数 | 入力12／出力12。物理端子の数とは区別する |
| 報告既定レート | 44,100 Hz。対応レート一覧や48 kHz可否ではない |
| API報告のlow／high latency | 入力・出力とも`0.011609977324263039`秒。実測往復遅延ではない |
| 一覧指紋 | `380be17444e0a631ea3fc094f6e4ddbefc1969fdb9e3c6c58afdde19eae79399` |

メーカーdriver版、物理ch名・clockはnull。これをエラーとはせず、APIで取得できない条件を別の証拠で記録する。番号はこの時点の一覧だけに有効。自宅Volt 4のdevice `24`を流用しない。

## ドライバ画面とユーザー申告

ユーザーがYamaha Steinberg USB Driver **v2.1.11**と回答。添付画像のASIOタブでDevice=`Yamaha URX44V`、Mode=`Standard`、Buffer Size=`512 Samples`、Input Latency=`15.601 msec`、Output Latency=`18.594 msec`を確認した。版はユーザーの申告であり、ASIOタブ画像に表示されていたとは扱わない。

画像にはサンプルレートが写っていない。追加回答で、当初driver側44.1 kHz、本体Follow USBで44.1 kHzと確認した。画面のlatencyとPortAudioの報告値は取得元・時点が異なり、どちらもケーブルによる実測値とはしない。512 Samplesの表示を根拠とし、latencyからbufferを逆算しない。

続いてユーザーがdriver側を**48 kHzへ手動変更済み**と回答。変更後の新一覧はまだ未受領。一覧01の44.1 kHzを書き換えず保持し、次は`school-audio-devices-02.json`を新規取得する。IDを再確認してから48 kHz／float32の形式照会・未開始openへ進む。

driver更新は現時点で求めない。512 Samplesはdriver設定であり、P4.2のblocksize=0時の全callbackが512 frameになると実測確認した意味ではない。

## 手順の確認と未確認範囲

公式[URXユーザーガイドPDF](https://jp.yamaha.com/download/files/2926941)の印刷189ページに、Windowsのスタートメニューから「Yamaha Steinberg USB Control Panel」を開く手順がある。ユーザーは既に該当画面を開けている。

一覧01を使ったASIO host 2／device 28／論理入力1・出力1／48 kHzの引数とtransportの構築をオフライン検査した。各1アプリch、ASIO selectorは各0となる。この検査はレート対応・open成功・物理端子への接続を証明しない。次コマンドには手動変更後の新一覧を使う。

次は[準備手順§6](../urx44v-first-run.md#6-48-khzへの手動変更後に一覧を更新する)で一覧を更新。個別形式照会、未開始open／close、物理端子・DSP経路、単発録再、反復、長時間・中断後の再取得は未実施。P4.3は未完了。

## 48 kHz変更後の一覧02を受領

2026-11-17に`school-audio-devices-02.json`（32,180 bytes）を受領。SHA-256は`26bb6f625ff42a71fd27a3eb986316b129cf0557525a4d69128a98cb03f1d15c`、取得日時は`2026-11-16T23:22:18.602226Z`（日本時間08:22:18）。厳密loaderでschema・指紋を検査し、正常に読み込めた。指紋は`eea44eee85fb6f26e2c73272f3d1b00b6b4983185f158392acb5ca6458f6ccdc`。

ASIO host API 2／device 28／Yamaha Steinberg USB ASIO／最大12入力12出力は変わらない。ASIO entryの報告既定レート44,100 Hzとlow／high latencyも以前と同じ。これをユーザーの手動変更失敗や48 kHz非対応の証拠とはせず、要求48 kHzで開いたstreamの報告値を次に確認する。

名前・host API・入出力ch数を対応させると、WASAPIのURX A/B/C各入力・出力6件の報告既定レートは44.1→48 kHzへ変化。MME／DirectSound／WASAPIの一覧順にも変更がある。WDM-KSの対応位置6件も48 kHzへ変わり、名前の括弧内のURX表記が消失した。名前変更の原因は推定しない。WASAPI既定出力はB→A、WDM-KS既定出力もB系→A系へ変化しており、番号だけの変化とは区別する。今回使うASIOは明示選択する。

新一覧に対するhost 2／入出力device 28／論理ch1/1／48 kHzの引数・transportをオフラインで検査した。各1アプリch・ASIO selector各0で成立。論理ch選択は物理端子の確認ではない。次は[準備手順§7](../urx44v-first-run.md#7-48-khzで録再を始めず入出力を同時に開く)の個別形式照会＋未開始全二重open／close。結果`school-audio-check-01.json`はまだ未受領で、実機の形式・open・録再を合格にしない。製品コード・依存の変更なし。

## 48 kHzでの未開始全二重open／closeに成功

2026-11-17に`school-audio-check-01.json`（35,838 bytes）を受領。SHA-256は`d959c3c87df2bcc06060fc29634f7dd204abe8c4553c6977f81832b6ebbaa77e`。埋込一覧の取得日時は`2026-11-16T23:25:43.449656Z`（日本時間08:25:43）で、open完了時刻ではない。

JSONの重複キー・非有限定数を拒否して読み、埋込一覧をAudioInventory.from_dict、選択をAudioSelectionで検査。計算したtransportとJSONの一致、一覧02との指紋一致も確認した。

| 項目 | 結果 |
| --- | --- |
| 選択 | ASIO host API 2、同一入出力device 28、論理入力1／出力1、float32 |
| 個別入力・個別出力・全体 | すべてpassed、エラーなし |
| 全二重open／close | passed、error／close_errorはnull |
| stream報告レート | 48,000.0 Hz、要求と一致 |
| active／stream_started | ともにfalse |
| API報告入力latency | 0.014666666666666666秒（約14.667 ms） |
| API報告出力latency | 0.017666666666666667秒（約17.667 ms） |
| clock_status | declared、1台のURX44VのASIO入出力を使用という利用者申告 |
| physical_clock_verified／streaming_verified | ともにfalse。未開始の今回として正常 |

今回の学校Windows 11／URX44V／driver v2.1.11／ASIO論理1/1／48 kHz／float32で、個別形式照会と未開始open／closeを確認した。一覧のASIO報告既定値44.1 kHzが残っていても、今回の要求48 kHzでopenは成功した。API報告latencyはまだ実測往復遅延ではない。

次は[手順§8](../urx44v-first-run.md#8-未開始open成功後に本体の音声経路を確認する)でOUTPUT LINE L→入力1 XLRの配線前にCH1 INPUT・CH SETTING・Output Patch ANALOGの現状を確認する。実録再、物理端子とDSP経路、ケーブルによる遅延、反復・長時間安定性は未検証。P4.3は未完了。

ユーザーが再生先をPHONES 1、接続案をTS→XLR→入力1と指定した。PHONES側のTS直接挿入による右出力のGND接続を避け、ステレオTRSからLだけを分岐する方法を提案。分岐の入手可否と実配線は未確認。PHONES音量はMONITORの音量と独立、HEADSET接続による端子切替も確認対象にする。

その後ユーザーは分岐を持たず、TRS→XLRオスを使えると回答してLINE接続を提案した。今回の電気的ループバックにスピーカー・ヘッドホンは不要と説明し、OUTPUT LINE L→入力1 XLRを採用する方針へ整理。PHONESでの将来の確認は別経路として保持する。実配線・DSP設定・録再はまだ未確認。

## メーター振り切れの申告・帰還経路の確認待ち

ユーザーはLINE OUTをSTEREOにする設定について質問し、CH1のHAを約−3.2まで下げないと「ハウリング」「メーターが振り切れる」と報告した。数値の単位・実配線・DSP画面・波形は未確認。入力から出力への電気的な循環を候補として、HAを最小にし、ケーブルを外してから送りを切る手順を案内した。

CH1のSEND TOとSTEREOのSEND FROMで、直接・間接の戻りを切る。HAだけで発振を抑えても、循環が残れば本来の一方向経路と異なる応答になる。−3.2を合格ゲインや非飽和の保証にしない。PyRIR再生が原因とも断定しない。

次は[手順§9](../urx44v-first-run.md#9-メーターが振り切れる場合は送りを切って確認する)に従ったSEND FROM画面を確認する。解消・再接続・実録再は未確認。48 kHz未開始open成功の記録は維持する。

## CH1の全送りoffの申告と単発取得の案内

ユーザーはCH1とSTEREOをONのまま、CH1の全SEND TOをOFFにし、STEREO側のCH1 SEND FROMも連動してOFFになったと回答した。同じ送りの表示であるため整合する。申告の範囲で直接の送りは切れているが、全再生経路と実波形は未確認。

[手順§10](../urx44v-first-run.md#10-送りを切った後既定15秒を1回録再する)へ、CH1の録音設定、USB DAW 1/2を別CH3/4へ割り当てCH3のみをSTEREOへ送る設定、15秒の励振準備・取得・ZIP共有を記載した。無信号時の振り切れが残る場合は取得を始めず再確認する。

準備用Python処理の保存・再読込み（float32、720,000標本、warningsなし）、取得CLI引数と一覧02に対する選択・transportの整合をクラウドで検査した。PowerShellと実機での実行は未確認。school-loopback-01の原録音・取得診断と実行時HA値を次に受領し、取得の成否・レベル・末尾等を確認する。反復や長時間の試験はまだ開始していない。

## CH3/4の入力ソース設定で停止中

ユーザーは本体の入力パッチ画面が見つからず、USB DAW 1/2をCH3/4に設定できないと報告。公式ガイドp99・104・111・152の本文・画面図から、チャンネルビューの左のインプットエリアを選択してさらにタッチ→INPUTの現在のInput Source名をタッチ→USB DAW 1/2という入口を手順§10へ補足した。p175のDAW Integration時の選択制限と解除方法も条件付きで説明したが、実機がその状態かは未確認。録再は設定完了後に行い、現時点で入力元の変更成功・初回録音成功とは扱わない。今回の検証は公式資料との手順照合であり、実機操作・製品コードの変更はしていない。

## 初回15秒の結果を受領・確認

その後、ユーザーが設定完了を申告して`school-loopback-01.zip`を共有した。HA表示−8、STEREOとCH1メーターは中央程度との報告。原録音・取得診断・既存APIの全長IR解析を[別の結果記録](p4-3-school-loopback-01.md)へまとめた。720,000標本のvalid/complete取得、クリップ候補0、主ピーク遅延33.822673 ms。前無音内の冒頭ゼロ1,024標本とAPI時刻不連続を保持する。単発取得を確認した段階で、次は同条件の残り4回。P4.3全体は未完了。

追加4回の実行で`audio catalog changed`の画像が届いた。当該呼出しは事前の一覧不一致で、Stream生成／start前に停止することをコードで確認。どの一覧項目が変わったか、02〜05の先行成功回があるかは画像だけでは未確定。一覧03を取得して比較し、明示IDを再確認してから再開する。初回01の結果は保持し、照合規則・測定基準は変更しない。

## 一覧03の照合と反復再開の選択

受領ファイル: `school-audio-devices-03.json`、32,180 byte。SHA-256:
`cfdb046850611a179e370d085272a49275e2544ab3d27a9f5f7041eee8e0f12e`。
取得日時2026-11-17 12:45:39.424782 JST。新fingerprint:
`0dcde41f79b83110135db4309a2141f7e17eda3d71208d5238e21848c6c3637f`。

厳密JSON loaderとAudioInventory検査に成功し、5 host API・55 devices。一覧02と初回成功時のinventoryはcollected_at以外一致。一覧03とのcatalog差分は次のとおり。

| 対象 | 一覧02／初回取得時 | 一覧03 |
| --- | --- | --- |
| WASAPI既定出力 | 29 A (Yamaha URX44V) | 31 LG Ultra HD (NVIDIA High Definition Audio) |
| WDM-KS既定出力 | 54 A 2 () | 43 Output (NVIDIA High Definition Audio) |
| MME device 7/8/9の名前順 | URX A／内蔵スピーカー／LG | LG／URX A／内蔵スピーカー |
| DirectSound device 21/22/23の名前順 | URX A／内蔵スピーカー／LG | LG／URX A／内蔵スピーカー |
| ASIO host2の全記述 | device28、既定入出力28 | 全項目一致 |
| ASIO device28の全記述 | Yamaha Steinberg USB ASIO、12入力12出力 | 全項目一致 |

MMEの既定出力index7、DirectSoundの既定出力index21は同じでも、その番号の機器名が変わっている。ASIOの報告既定44.1 kHzとlatencyも以前のままで、今回の不一致原因ではない。初回は要求48 kHzで録再成功しており、報告既定値と混同しない。

ユーザーはWindowsタスクバーで再生先を変更し、Audacityを起動したと申告。出力先の変更は差分と整合するが、Audacity起動の因果的寄与や取得時点以外の設定変化はこの一覧だけでは判断しない。

新一覧03に対してASIO host2／入出力device28／論理1/1／要求48 kHzを再選択し、各1アプリch・ASIO selector0・float32のtransportとCLI引数をオフライン検査した。機器はクラウドから開いていない。Audacityを終了し、Windowsの現在の再生先・本体・ゲイン・配線・driver設定を維持して反復を再開する。既存02〜05は削除せず、同名保存先エラーなら停止して確認する。再開結果は未受領で、照合規則や製品コードを変更していない。

## 反復02〜05の結果受領

一覧03による4回の完了ZIPを受領し、[5回の反復確認](p4-3-school-loopback-repeats.md)へ結果・全数値・署名・図を記録した。全回valid/complete、欠損通知/クリップ候補なし、原WAVとNPY一致。主ピーク遅延の範囲約0.000012標本で事前目標≤0.1標本を満たした。開始時のゼロ・API時刻診断は各回で再現し原因未確定として保持。次は手順§14の60秒連続取得で、長時間・中断後再開は未実施。P4.3全体の完了や物理同期・絶対精度の保証へ広げない。
