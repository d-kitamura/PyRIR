# 現在地

更新: 2026-11-24（Asia/Tokyo）。計画版 0.37。

## 今回の到達点

**P6.1で予定した合成4実験と学校実機での比較を完了した。** 学校でマイクを一度置き直した前後を同じ−30 dBFSで比較した。前後9組の周波数別絶対振幅差は中央値0.625〜0.650 dB、95パーセンタイル4.286〜4.398 dBで、いずれも同じ配置での反復6組を上回った。授業を挟み室温も変化しており、各要因の寄与は未評価。[再配置前後の結果と図](p6-1-level-comparison.md#マイク再配置前後の実測結果)

**P6.1の学校実機で固定配置の2水準比較が完了した。** 6回の全長IRを照合し全15組を比較した。反復時の絶対振幅差の95パーセンタイルは−36 dBFSで5.53〜5.64 dB、−30 dBFSで3.77〜3.82 dB。水準間の絶対差の中央値は0.30〜0.51 dBで、同水準の反復差と範囲が重なる。[結果と比較図](p6-1-level-comparison.md#学校での固定配置の実測結果2026-11-24)

**P6.1で、同じ励振レベルの反復差と水準間の差を集計する手順を実装し、保存済みの模擬測定で予行した。** 各3回・2水準を取得順に読み、全15組を未補正の全長IR・共通周波数格子で比較できる。学校と同じ48 kHz・15秒の模擬録音では、既知のゲイン差に対する分位点の最大誤差は0.00000081 dBだった。[手順と予行結果](p6-1-level-comparison.md)

**P6.1でスイープ中のゲイン変化と遅延経路の変化を検証し、予定した4つの合成実験を終えた。** 10秒スイープの中央でゲインを半分にすると、振幅は100・200 Hzで開始状態とほぼ一致し、4・12 kHzでは約6.02 dB下がった。1標本長い経路に切り替えた場合、主ピークは終了状態と同じ49標本だったが、位相差は低域で約0°、12 kHzで約−90°だった。[実験・実機比較案](p6-1-validation.md)／[比較図](research/p6-1-time-variation.png)

**P6.1で既知の非線形系に対するレベル依存性を検証した。** 3水準で線形対照、2次項、3次項、両項を比較した。出力を6 dB下げると対照からの全長IRの差は2次項で約6 dB、3次項で約12 dB減った。2倍音・3倍音の成分は約1.215秒・1.926秒先行し、3次項は主ピークの位置にも寄与した。その寄与は−30 dBFSで線形対照の+1.250%だった。[条件・結果・再現方法](p6-1-validation.md)／[比較図](research/p6-1-nonlinearity.png)

**P6.1の有限収録長の小工程を完了した。** 無雑音の2つの既知モデルで、同じ10秒スイープの後無音を0〜4秒の5段階に変えた。0.75秒遅れの反射では後無音0.25秒で全長IRの相対L2誤差が22.1%、0.75秒で丸め誤差の範囲だった。1.5秒まで続く減衰反射列では後無音0.75秒で5.04%の誤差が残り、1.5秒で丸め誤差の範囲になった。[実験と解釈](p6-1-validation.md)／[比較図](research/p6-1-finite-record.png)

**P6.1の最初の小工程として、励振レベルと録音側の雑音を変えるオフライン検証を実装した。** 48 kHzの既知の線形系で励振を−30から−36 dBFSへ下げると、無雑音IRのL2ノルム差は0.000 dBだった。録音側の雑音を固定すると全長IRの相対誤差は約1.4%から約2.8%になり、雑音も6 dB下げると約1.4%のままだった。3種類の雑音系列すべてで予測と一致。[評価手順と結果](p6-1-validation.md)

**P5.4を今回の学校PCの構成で完了した。** Windows 11・URX44V・ORANGE CRUSH MINI・SM58で音響測定3回を保存して読み戻した。01では全長IRと暫定I/O補正後の時間軸を再解析し、両配列の全2,817,151点が初回とビット一致した。3回の主ピーク遅延の最大差は0.013393サンプル（0.2790 µs）。25 Hz〜18 kHzで全3組を比較した振幅差の絶対値は、組ごとの中央値が0.280〜0.371 dB、95パーセンタイルが3.981〜4.010 dBだった。全回クリップ候補0件で、末尾レベル上昇の警告は01に記録された。[比較記録](research/p5-4-school-acoustic-ir-repeats.md)

**D044-3の上限付き追加録再を実装した。** `audio calibrate --bounded` または `run_loopback(..., bounded=True)` で選択する。初回5回がすべて適格で遅延範囲だけが不安定なら、判定と全5回を保存してから同じブロックで5回を一度だけ追加する。最終判定には全試行を使い、全体の不安定性と補正に使える代表候補を区別する。既定の校正は従来どおり固定5回。[仕様と操作例](bounded-calibration.md)／[検証記録](research/d044-3-checks.md)。

配布wheelと[GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/44472312438)で検証し、Linux／Windowsとも2,104件成功・各OS専用1件対象外。48 kHz・15秒の同期模擬録再でも全10回を保存・再読込し、全体の範囲1標本・9/10回の代表値1,000標本を確認した。WAV込みの保存容量はこの例で約1.10 GB。学校のURX44VではD044-3校正02が初回5回で終了し、保存物の読込検査も成功した。[実機検査結果](research/p5-4-school-calibration-d044-3-02-info.json)

### D044-2の完了記録

**D044-2を実装した。** 保存済みの全試行から代表遅延を判定して別フォルダーへ保存し、候補のIDを明示して測定・再解析の時間軸と位相に適用できる。全試行をまとめた判定 `unstable`、全体統計、群外を含む原録音を保持する。手順と結果は[代表遅延の仕様](bounded-calibration.md)、[検証記録](research/d044-2-checks.md)を参照。この時点では追加録再と新しい実機確認を後続工程とした。

導入wheelで全1,999件成功・Windows専用1件対象外。[GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/44469565636)もLinux／Windowsともに1,999件成功・各OS専用1件対象外（実装 `7abb045`、試験のUTF-8明示 `869d64b`）。旧版の校正・音響sessionの再読込と、新版で書いた通常校正・再解析結果の旧readerによる読込みを確認した。

### D044-1の完了記録

- [D044-1検証記録](research/d044-1-policy-checks.md): 新規74試験、独立した全部分集合との照合、Ruff、sdist→wheelを確認。導入wheelで全1,868成功・Windows専用1件対象外（88.80秒）。依存・lockは不変。[GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/44465579081)（実装`150f33a`）も両OS成功。Ubuntu 24.04/Python 3.12.14は1,868成功・OS専用1件対象外（105.48秒）、Windows Server 2025/Python 3.12.10も1,868成功・OS専用1件対象外（139.84秒）。Windows 11実機録再の検証とは別。

### 学校での実機検証の経緯

**通常一括校正04を検査し、今回は1回目が約1標本早い差を確認。全5遅延は原録音からの再計算と一致した。固定2回目の問題や直前試行のIR解析だけでは説明できない。校正はunstableで適用しない。予定した限定比較を終え、追加録再は停止。この校正04を検査した時点では原因の層は未特定で、音響本測定は保留した。**

- [校正04の結果・四群比較](research/p5-4-school-calibration-04.md): 全5回valid／推定success、全範囲1.0000012574807897標本。原録音20窓でも初回だけ1標本早い。全17原ファイル不変、settings／setup／実xは03と一致。取得診断に初回特有の異常は見つからず、WAV・result配列の共有省略と完全保存物検査を区別した。
- 同じLinux逆FIRで全5保存遅延・集計を再現。初回録音前の逆設計／backend初期化順序等は単発取得と異なるが、原因とは未認定。公開PortAudioソースの限定確認でも原因は特定できず、実ロードDLLとの対応は未確定。追加の実機操作・方針回答は今は不要。原本・基準・製品コードは維持する。

- [同一プロセス群の結果](research/p5-4-school-loopback-same-process-results.md): PID50792の全5回completed／exit0。group／argv／stdout／原bundleの整合、実xのbit・設定一致、取得通知・counter異常・clipなしを確認。記録された製品7ファイルと補助scriptのhashが現ソースと厳密一致。開始間隔は約19.15秒で別プロセス群より短い条件差がある。原28ファイル不変、WAVは共有省略。
- 原波形の20窓は群内・前回別プロセス01基準で全て最良整数差0。前回とbit一致するLinux逆FIRを使った主ピーク推定は範囲0.00000827134954307標本、中央値1623.488323147079標本。物理精度や新校正の認定ではない。Pythonの配列所有・Stream寿命も再確認し、解析側が次の取得標本を動かす経路は見つからなかった。native層の原因は未確定。

- [今回の結果](research/p5-4-school-loopback-process-results.md): 全5原bundle・実xのbit一致・03との要求設定一致・現在の一覧05との整合を確認。全回valid／720000標本、クリップ・取得通知・counter矛盾なし。原波形20窓は新01基準でも旧03trial001基準でも最良整数差0。共通Linux逆FIRで旧03の全5遅延を保存値どおり再現し、新群の範囲0.0000107030411982標本を得た。表示桁数を実機精度としない。原データ不変、WAVは共有省略。
- ユーザーは再起動・電源入れ直し・USB再接続・driver設定変更なしと回答。ただし夜間にRDPで取得を試し、画像の`audio catalog changed`で録再開始前に停止。今朝の実機側の5回は一覧整合を確認済み。RDP接続と約20時間の経過を介在条件に残し、安定化を別プロセス化だけの効果と断定しない。
- [同一プロセス診断](research/p5-4-school-loopback-same-process-diagnostic.md)の準備時には補助の専用14試験、Ruff、共有ZIP処理を確認した。その後に受領した実機結果は冒頭へ分けて記録。取得コア・数値基準・依存は不変。

- 前日の準備では[別プロセスの固定5回診断](research/p5-4-school-loopback-process-diagnostic.md)のCLI parser・取得要求・励振hashと、準備／共有ZIPのPython処理を確認した。その後に受領した実機データの結果は上記へ分けて記録した。

- [校正03の確認記録](research/p5-4-school-calibration-03.md)へ原波形比較・取得診断・再解析結果を追加した。全5原bundleの整合と保存実xの同一性、callback連番・counter・異常通知なしを確認。1.1–11.1秒を分けた20区間すべてで2回目は1回目より1標本早く、他3回は0標本差。有限sincのサブサンプル推定では1回目−2回目は1.0000038855223465標本で、厳密な整数ではない。原因・実機の絶対精度を確定せず、同じ開始対応の再現性を調べる。全範囲1.0000066013標本で現在の校正状態は`unstable`だが、これは用途を問わず全IRが無効という意味ではない。元result配列とWAVは共有対象外で完全保存物検査とは区別する。過去01と同じ原因と断定せず、旧02へ差替えない。
- 利用者は「ディジタルの世界のどこかで1サンプルずれた」と予想。整数に極めて近い差と原録音の一貫した対応から、入出力のディジタルな標本対応が1つ変わったことを第一仮説にする。途中の1標本欠損を確認した意味ではなく、開始原点の差・driver／backend／機器内の対応などの発生箇所を切り分ける。

- [setup-02](research/school-loopback-setup-02.json)の作成・読込成功の表示を利用者が確認。未確認だったDSPの状態を追加回答に基づいて[setup-03](research/school-loopback-setup-03.json)へ具体化し、元02を保持した。機器の状態変更とは申告されていないためconnectionは`school-urx44v-p54-20261118-01`を維持する。後に受領した校正03索引のsetupは控えと一致。機器設定の自動照会やDSP制御ではなく、申告の記録である。

- **D042確定／D043採用:** ユーザーはIFのゲイン変更がI/O遅延推定に影響しないとの運用仮定を選択。完成版ではgain変更の必須質問・表示を省き、遅延校正は除去を希望する場合の任意・推奨機能とする。時間遅延のみを校正することをヘルプへ明示する。精密参照構成・I/O周波数特性補正は記録のみで現在の実装予定なし。レベルモニター・I/O遅延を除いた位相表示は将来採用する。[P7の小工程](roadmap.md)へ、現行のgain必須申告からの移行、継続レベル表示、既存位相補正APIのGUI接続を分割した。CLI・保存原本は未変更。その後の配線完了申告と現在の次の操作は冒頭へ記録した。

- [02の原波形・比較記録](research/p5-4-school-acoustic-level-02.md): 入力peak−26.56 dBFS・全録音RMS−41.53 dBFS、前窓RMS−81.81／末尾−78.27 dBFS、末尾差＋3.535 dBの警告を原波形から厳密再現。raw／WAVのbit・取得counterも確認し、実xは01と同一。両resultは共有範囲外なので完全session検査とは区別する。
- [同尺度の終盤図](research/p5-4-school-acoustic-level-02/late-sweep-comparison.png)ではORANGEにNUXのような多数の目立つ下降／折返し帯は見当たらないが、高調波は残る。無歪みやalias成分不存在の保証ではない。無音窓の2–24 kHzパワーはNUXより冒頭約7.40／末尾約7.63 dB高く、ヒスの聴感と整合し得る。全帯域RMS・SNR・機器単独ノイズ性能を混同しない。
- [前後PSD](research/p5-4-school-acoustic-level-02/noise-psd-comparison.png)では02の末尾警告は主に低域の変化と整合する。前窓の最大binは18 Hz、末尾は120 Hzで、発生源・後無音不足を断定しない。ORANGEはGAIN 9時／VOLUME 4時／SHAPE左端0、URXはHA＋35／LINE OUT0のまま、SM58からスピーカー前面まで約27 cmと回答済み。NUX時より約5 cm遠く、比較には配置差も含む。原索引のsetupを後付け変更せず、実験記録に対応付けた。

- [初回結果・図・再現コード](research/p5-4-school-acoustic-level-01.md)と[索引原本](research/p5-4-school-acoustic-level-01-session.json)を保存。raw loader・索引との関係、原波形からの診断再計算、2本のWAVとNPYのbit一致を確認した。720,000標本、録音peak−34.06 dBFS・RMS−47.71 dBFS・クリップ候補0。resultは未受領なので完全session検査とは区別する。
- [終盤図](research/p5-4-school-acoustic-level-01/late-sweep-and-tail.png)で高調波・多数の下降／折返し状成分を確認し、aliasingと整合するパターンを観察した。生成実xには同様の成分は表示尺度内で見られない。原因の機器・内部レートを特定せず、約41 ms／44.1 kHzの記述モデルは物理校正へ使わない。
- 末尾RMS差＋4.987 dBは主に約120 Hz成分の増加と整合する。固定窓の80–160 Hz帯パワー差は約4.90 dBで、発生源や後無音不足は断定しない。callback連番・counterに矛盾／異常flagsはなく、API時刻の不連続と冒頭1024ゼロは保持して補正しない。
- ORANGEの02は上記の原波形まで検査済み。8Ωspeaker出力へURXを接続しない手順を維持する。NUXの01を保持し、02の結果で差替えない。

- 今回も学校Windows 11＋URX44V、LINE L→小型ギターアンプ→マイク→入力1を使うとユーザーが確認した。[一覧05原本](research/p5-4-school-audio-devices-05.json)を製品loaderで検査し、ASIO host 2／device 28／12入力・12出力を確認。driver v2.1.11／48 kHz／Standard／512 Samplesは今回のユーザー確認による。列挙上の既定44.1 kHzと実設定を混同しない。マイク入力・gain・モニター送り等は録再前に別途確認する。
- [実機手順](acoustic-validation.md)とD041に、単発レベル確認→今回の事前5回校正→音響1回の確認後に2回追加→保存データの再解析・診断図という初期手順を記録した。実励振条件を固めてから校正し、保存実x/qを使う。過去の校正02を自動適用しない。
- [形式照会03原本](research/p5-4-school-audio-check-03.json)は入出力ともpassed、一覧05とfingerprint・機器記述が一致。48 kHz／float32／各1アプリch／ASIO selector 0を確認した。この照会では`duplex_probe=not_requested`、`streaming_verified=false`、`physical_clock_verified=false`で、録再の実績とは別。続く録再索引の受領結果は上記へ記録した。製品コード・数値基準・依存版は変更しない。[要求と確認記録](history/2026-11-18.md)を保持する。
- SM58／CH1／48V OFF／HA表示＋35／LINE OUTフェーダー表示0は今回の申告として記録。最初の「Line auto」は追加回答で対象を確認した。CH1全SEND TOは今回未回答であり、利用者が実行前にOFFを確認する手順を提示する。入力画面・PC側モニター・自動gain／DSP・その他の出力設定を過去値で埋めない。[初回設定JSON](research/school-acoustic-level-config-01.json)は−30 dBFS／48 kHz／計15秒の全11項目を保存し、ユーザーは`設定ファイルOK`表示を確認済み。製品既定−20 dBFSは維持する。
- TS–TS接続は公式仕様のLINE OUT=インピーダンスバランスに基づく通常の不平衡接続として説明した。アンプの許容入力は未確認。[実機手順§2](acoustic-validation.md)へ低い入力gain・音量、CH1全SEND TO／PCモニターOFF、設定固定を実行前の条件として示し、`school-acoustic-level-01`へ1回取得する具体的コマンドを案内。静的な引数・設定検査と新規録再成功を区別する。

## P5.3完了時の到達点（P5.4開始前の記録）

**P5.3の実装・ソフトウェア検証を完了。配布wheelとLinux／Windows CIでそれぞれ全1,794件成功・OS固有1件対象外。新しい音響実機測定は未実施。**

- [校正適用ガイド](calibration-application.md)と[D040](decisions.md)に、明示した校正bundle／record／継続block、現在の8項目申告、保存qの再利用、取得前後の構成照合を定義した。追加のユーザー判断待ちはない。
- 総主ピーク・ループバック中央値・差分と、原波形を動かさない派生時間軸を別保存する。回数不足・経路差・再開始未検証を保持し、差分を純粋な伝搬時間と認定しない。
- 原保存・未補正IRと品質診断を維持し、補正の不成立を通常の測定成功へ隠さない。校正未選択の操作は従来どおりで、GUI・WAV②・P5.4の実機評価は今回追加しない。
- 現在の接続条件を確認できない過去の校正は、安定だったという理由だけで継続利用しない。LINE L→小型ギターアンプ→マイクは実機予定の例であり、機種固定の実装にはしない。

## P5.2完了時の到達点（P5.3実装前の記録）

**P5.2の品質診断を実装した。配布wheelとLinux／Windows CIの各環境で全1,666件成功・各OS固有1件対象外。P5.1の単発測定と原保存へ、前後窓の統計・注意情報を接続した。新しい音響実機測定は未実施。**

- [品質診断ガイド](measurement-quality.md): 原録音の先頭／末尾各0.5秒について、取得・標本数・実励振のゼロ区間を確認し、平均・RMS・peakを保存する。区間不足や中断・非有限の場合は窓を縮めず、利用不可の理由を残す。
- DC／低域偏り候補、末尾高レベル候補、クリップ候補の詳細、±1超過、冒頭連続ゼロ数を記録する。いずれも原データ・取得状態を書き換えず、SNR値や「尾部十分」の合否を出さない。固定の工学的条件を[D039](decisions.md)へ記録した。追加のユーザー判断待ちはない。
- `run_measurement`／`audio level-check`／`audio measure`の結果に`quality_diagnostics`を追加する。session schema1.1.0へ保存し、`audio measurement-info`で原録音から照合する。旧1.0.0の読込みも維持し、過去の診断を捏造しない。原録音のqualityと数値bundleのschemaは変えない。
- [設定ガイド](parameter-guide.md)とCLI helpへ区間・閾値・可用性・解釈を反映する。操作用の設定や依存ライブラリは追加しない。今回のLINE L→ギターアンプ→マイクの予定と汎用インターフェース方針は維持する。P5.3の校正適用は次工程。

## P5.1完了時の到達点（P5.2実装前の記録）

**P5.1のレベル確認・単発音響測定API／CLIを実装した。配布wheelとLinux／Windows CIの各環境で全1,588試験が通過（各OS固有1件対象外）。音響経路のWindows 11実機確認は未実施である。**

- [音響測定ガイド](acoustic-measurement.md): `run_measurement`／`audio level-check`は1回の録再と全区間のデジタルpeak/RMS、`audio measure`は音出し前の逆設計・録再・原保存・全長IR推定をつなぐ。`audio measurement-info`は保存物の整合性を検査する。
- 原録音を`raw`へ先に保存し、最終結果を`result`へ保存する。中断・欠損・非有限値・後始末失敗は正常なIRにせず、原データと理由を残す。取得が有効ならクリップ候補は警告としてIRを保存し、全ゼロも警告する。自動再試行・自動増幅・ピーク整列・DC除去は行わない。
- 実励振・取得float32・解析float64の原録音との結合・逆FIR・全長IRを既存のJSON＋NPY正本へ保持する。交換用float32 WAVは既定on。IRのWAVは`full`または`lag_zero`の1種類を選び、全長NPYは変えない。ループバック校正の適用、WAV②は後続工程。
- [D038](decisions.md)とP51/P52を追加し、全設定の説明を[設定ガイド](parameter-guide.md)へ対応付けた。setupは任意の文字列対応表で、未確認値や校正contextを補完しない。測定既定値・数値基準・依存版は不変。追加のユーザー判断待ちはない。
- ユーザーの予定を**LINE L→小型ギターアンプ→マイク→同一インターフェース入力**へ更新した。汎用の機器選択・録再APIを使い、URX44V名・固定device ID・512標本buffer・冒頭1024標本ゼロ・既知の1標本差に依存する処理は追加していない。アンプ／マイクや入力ゲインの実設定は未確認で、以前の電気校正を自動適用しない。
- [P5.1オフライン確認](research/p5-1-measurement-replay.md)では、P4.3の原録音を再使用したlevel_check／measureのfull・lag_zeroを確認した。各取得1回、原保存がIRより先、実x/yと診断保持、全長IRとqの既存派生値へのビット一致を確認。これは新しい録再・音響測定の成功ではない。

## P4.4完了時の到達点（P5.1実装前の記録）

**今回のWindows 11＋URX44V／ASIO／48 kHz／driver v2.1.11・Standard512標本／申告したLINE→INPUT 1経路で、P4.4の取得→解析→校正→保存→読込みの機能フローを実機確認した。02のユーザーPCでの読込み結果はcompleted／stable_provisional、calibration_verified=true、bundle_warnings=[]で、先の索引と全フィールドが一致した。01の2回目の約1標本差とその原因未解決は保持し、独立streamの開始原点・校正再利用・絶対精度を保証したとはしない。今回の追加ローカル操作は不要。次の開発工程は依頼に応じてP5.1。**

- [校正API／CLIと手順](loopback-calibration.md): `run_loopback`／`audio calibrate`で取得・解析・保存を接続し、`audio calibration-info`で保存結果を検査する。録音中に数値解析や保存は行わない。
- 新規セッションの`session.json`に予定・実施・推定・採用・未実施回数と失敗段階を保存する。各`trial-NNN`に原録音と取得診断、最終`result`に成立した解析結果・校正または失敗を既存JSON＋NPY形式で保存する。セッションの索引と数値正本のbundleを区別する。
- 中断・無効取得・クリップ候補・解析や保存の失敗後は次の取得を始めず、部分原録音・失敗理由を保持する。推定を作れなかった回を架空の推定値で埋めず、全予定回の推定が揃わなければ校正を生成しない。有効な外れ値は自動で捨てない。
- ドライバ名／版・バッファ・入力モード／ゲイン・出力ゲイン・DSP・接続状態IDの8項目を明示申告する。自動照会した情報と申告を分け、比較用contextへ保持する。同じ文字列でも同じ物理構成の証明とはせず、再開始の保証は`restart_verified=False`のままにする。
- [D037](decisions.md)へ統合の境界と失敗時の保存を記録し、[設定ガイド](parameter-guide.md)にP49/P50と既存設定との対応を追加した。数値式・受入基準・測定既定値・依存lockは変更しない。追加のユーザー判断待ちはない。P5音響測定、GUI、WAVのI/O遅延除去②は未実装。
- [P4.4確認記録](research/p4-4-loopback-checks.md): 合成・故障注入試験、配布wheel、保存済み5回のオフライン再生を確認した。全5個の遅延値と集計が既存解析と完全一致し、原本のビット・取得診断・来歴を保持した。新しい実録再や物理的な校正の有効性を確認した意味ではない。
- P4.4実機確認の準備: ユーザーは新しいローカルフォルダーでvenv・固定依存・editable導入・`pip check`を実行し、新コマンドのhelp表示と一覧04の取得に成功と申告。一覧04でASIO host 2／device 28／12入出力を確認した。続く`school-audio-check-02.json`で48 kHz・入力1／出力1の個別形式照会と未開始open／closeの成功、一覧04とのfingerprint一致を確認。ユーザーは前回の配線・設定から変更なし、USB DAW 1に対応するCH3のD.Gain表示0、STEREOフェーダー表示0.00と回答。[今回のsetup](research/school-loopback-setup-01.json)へ反映し、クラウドでは必須8項目の読込みを確認した。ユーザーはローカルで「設定ファイルOK」の表示を確認済み。その後、一覧04とこのsetupを使った一括校正の`session.json`を受領した。48 kHz・既定15秒×5回すべて取得valid・推定successの記録だが、校正はunstable（範囲0.9999963077標本、基準≤0.1標本）。[今回の確認記録](research/p4-4-school-calibration-01.md)へ索引原本と算術確認を保存した。共有ZIPを受領し、原録音20区間すべてで2回目だけ約1標本早いこと、再解析した5遅延が保存値と厳密一致することを確認した。callback連番・counterに不整合や欠損通知はなく、原因の層は未特定。全5回を保持し、同条件の別sessionへの追加5回を案内した。単位や未確認のDSP、差の原因は推測しない。詳細は[履歴](history/2026-11-17.md)を参照。

- [追加5回（02）の索引確認](research/p4-4-school-calibration-02.md): 全5回の取得valid・推定success、全体completedの記録を受領。設定と申告は01と一致し、新しいblock／streamで取得。中央値33.82267340789667 ms、全範囲0.000009648302694標本でstable_provisional。今回は約1標本差が出ず、毎回2回目に固定する所見はない。01の不安定群を保持し、原因解消や将来の開始原点一致とは扱わない。その後、ユーザーWindowsで完全保存物を読んだ[検査出力](research/p4-4-school-calibration-02-info.json)を受領し、calibration_verified=true・警告なしと元索引の完全一致を確認した。02の全NPYをクラウドで直接再検証した意味ではなく、今回構成の機能フロー確認として記録する。

## P4.3完了時の到達点（新校正コマンド実装前の記録）

**P4.3を、学校のWindows 11＋URX44V／ASIO／48 kHz／driver 512標本／今回のLINE→INPUT 1経路で完了した。15秒×5回の反復、60秒の単一stream取得に続き、Ctrl+Cによる中断・部分保存と、新規Pythonプロセスでの15秒再取得を確認した。中断した測定はinvalidのまま保持し、中断処理の試験として評価する。別構成や任意の長時間、55秒スイープのIR・遅延は未評価。この時点ではP4.4の利用者向け校正統合とP4全体は未完了だった。**

- [5回反復の結果・図](research/p4-3-school-loopback-repeats.md): 主ピーク中央値1,623.4883294290205標本、全範囲1.1786635923272115e−5標本、標本標準偏差4.777418606913628e−6標本。全回の実励振ビット列・測定設定・選択ASIO記述が一致し、stream IDは別。原NPYとWAVの一致、原本不変を確認した。[初回結果](research/p4-3-school-loopback-01.md)も保持する。
- 初回後の`audio catalog changed`は、Windows既定出力のURX→LG/NVIDIA変更とMME/DirectSoundの並び替えを一覧03で確認した。ASIO host 2／device 28の全項目は不変。初回は一覧02、02〜05は同じ一覧03を参照して成功しており、この履歴を消して全環境が不変だったとは扱わない。
- 15秒反復の全回で前無音内の冒頭1,024標本ゼロとAPI時刻の不連続が同様に観測された。開始時の原因は未確定。音声欠損・クロックドリフトの証拠や時刻補正値へ読み替えない。HA−8や物理配線・DSP経路はユーザー申告と手順に基づき、画像による全設定の確認とは区別する。
- [60秒連続取得の結果](research/p4-3-school-loopback-long-01.md): 前1秒＋スイープ55秒＋後4秒、48 kHz／公称−20 dBFS、blocksize 0／latency high、診断容量10,000・管理予算256 MiBで取得を完了。全5,625 callbackが512標本で、連番・取得／提出カウンタは連続、正常終了。録音peak−22.719192 dBFS、末尾57–60秒RMS−113.054 dBFS。冒頭1,024標本ゼロ・API時刻の留意点を保持する。今回の`--no-wav`は指示どおりで、製品のWAV既定onは変更しない。55秒励振の逆設計・IR・遅延は未評価。
- [中断・再取得の結果](research/p4-3-school-loopback-cancel-reopen-01.md): 中断は538,112標本（11.2106667秒）のinvalid/partial、outcomeはcancelled、理由はkeyboard_interruptのみ、取得・後始末エラーなし。別streamでの再取得は720,000標本のvalid/completeで正常終了・保存した。再取得のIR・遅延比較は同レポートを参照し、既存5回の反復群へ追加しない。両方のWAV offは共有用の指定で、製品既定onは維持する。
- [P4.3実機検証計画](research/p4-3-loopback-protocol.md): 単発15秒・同条件5回・60秒連続・中断／再取得の予定項目を今回構成で完了。API時刻の原因未確定、物理切断・USB再接続・別設定・別機器の実機未検証を区別して残す。
- [D036](decisions.md)と[今回の要求履歴](history/2026-11-12.md)へ機器変更と進め方を記録。今回は製品コード・依存・設定既定値を変更していない。

## P4.2完了時の到達点（実機取得前の記録）

**P4.2の有限長録再API／CLIを実装。準備済みfloat32励振の1回録再、停止・キャンセル・タイムアウト、欠損・切断に伴う異常、callback時刻・標本カウンタ、部分結果の保存を扱う。ローカルwheelを検証し、実装コミット`5a5ae97`のLinux／Windows CIも各1,230成功・OS固有1件対象外で完了。この段階ではWindows 11実機の録再・物理同期・実測遅延は未検証だった。後続の実機結果は上のP4.3へ区別して記録する。追加の設計判断の回答待ちはない。**

- [取得API／CLI](acquisition.md): `acquire`と`audio acquire`で保存済み励振を録再し、失敗も原データと診断を保持する。IR推定・校正・反復は後続。
- [D035](decisions.md)と[設定P43–P48](parameter-guide.md): blocksize・希望latency・待機期限・診断容量・管理予算、入力record指定を記録。大きすぎる診断が保存できなくなる設定も開始前に拒否する。
- [P4.2確認記録](research/p4-2-acquisition-checks.md): 故障注入・保存往復・配布物を検証。通常完了と後始末成功、API時刻と実測遅延を区別する。依存版・lockは変更していない。
- P4.1の初代Volt 4／Windows 11／ASIO／入力1・出力1／48 kHz／float32では、一覧・個別形式・未開始open／closeまで[実機確認済み](research/p4-1-volt4-checks.md)。この実績をP4.2の録再成功へ引き継がない。

以下は前工程P3.3までの到達点。

- [再解析ガイド](reanalysis.md): record IDを選び、窓・FFT・主ピーク探索・校正参照等を変更する。`python -m pyrir inspect/reanalyze`と`pyrir`コマンドを追加。励振・録音を再取得せず、取得状態を成功へ書き換えない。
- [D033](decisions.md): 原データ・旧結果・来歴を保持し、新しい結果と必須操作履歴を`AnalysisRun`（schema 1.1.0）へ保存する。旧schema 1.0.0も読める。校正再集計は版を増やし、補正対象が選んだ校正と合わなければ理由付き失敗にする。

以下はP3.2で実装した保存境界。

- [保存APIと使用例](storage.md): `save_bundle/load_bundle`、取得情報を明示する`Recording`、失敗記録、出自と元bundle参照、WAVの選択・警告を説明する。取得情報のない配列を実機取得成功と推測しない。
- [保存仕様](storage-spec.md)と[全項目対応](storage-field-map.md): schema 1.0.0を実装。float32/64・complex128・bool、符号付き零、許された非有限値のビットを保持する。保存時に数値を再生成せず、読込み時も逆設計・FFT・主ピーク推定を再実行しない。
- 参照する原IR・逆設計・全校正試行・失敗試行を同梱し、同じsource/viewを参照する関係を復元する。`recording_sources`でIRと取得情報を明示的に結び付け、値が同じ別録音を統合しない。
- P33の`full`と`lag_zero`を実装。①は厳密に`z[D:]`、全長NPYを保持し、I/O遅延や伝搬遅延を除かない。`ir_wav_formats`はユーザー指定ヘルプと②の選択不可理由を返す。②の波形変換・GUIは未実装で、別形式へ無断で切り替えない。
- SHA-256・型・長さ・版・参照・値の整合を検査し、不正な正本を部分成功として返さない。WAVだけの欠落・破損は警告として正本を復元する。読込前の全ヘッダー検査、容量見積り、既存宛先の上書き防止を実装した。
- [D032](decisions.md)へAPI境界・読込丸め基準・資源・OS別の完成公開手順を記録。[設定ガイド](parameter-guide.md)のP29–P33、[要求履歴](history/2026-11-11.md)を更新した。数値コアの式・測定既定値・依存lockは変更しない。

以下は前工程P2.5で完了した実装と検証。ローカルとLinux/Windows CIの各環境で、ビルドしたwheelに対して全581テストが通過した。

- [遅延API・使用例](delay-estimation.md): 全長IRの指定範囲の主ピーク近傍を、全係数の有限sincで分数標本へ補間する。候補・要求範囲・実交差・失敗理由を保持する。未確定はNone。
- 事前校正は全有効試行から中央値・範囲・MAD・標本標準偏差を集計する。無効回の理由を残し、有効な外れ値を捨てない。事前5回以上・範囲≤0.1標本でも暫定とする。構成・取得状態は呼出し側の宣言で、Windows実機の認証ではない。
- 明示選択した校正版・ブロック・実x/q等を照合し、原波形を動かさず時間座標と周波数位相へ補正を適用する。負の残差と未補正結果を保持し、図も暫定状態を示す。
- [製品の確認記録](research/p2-5-delay-notes.md): 独立な分数遅延・雑音・強い反射・不成立を確認。既定48 kHz・15秒の約282万標本IRでも全係数の推定を実行した。観測した計算時間や小さな数値誤差を、実機の遅延精度とはしない。
- [D027](decisions.md)、[設定ガイド](parameter-guide.md)のP16/P17/P19–P22、使用例・要求履歴を更新した。依存版・測定既定値・CI定義は維持する。

以下のP2.4までの機能も維持する。

- [解析APIと使用例](response-analysis.md): 整数ラグで切り出し、対称Tukey窓を適用し、原点を保った複素応答・基準1のdB・wrapped位相を計算する。既定は全長・窓なし。元のIRと原録音は保持する。
- [窓・有限長・雑音の確認](research/p2-4-analysis-notes.md): 窓が雑音と測定応答の両方を変えることを合成例で確認する。変更差L1/L2とその上界を記録し、元の逆設計の合格を窓処理後へ自動適用しない。
- 任意のMatplotlib 3.10.8で時間図・振幅位相図を作る。数値コアの必須依存はNumPy/SciPyを維持し、描画lockを追加した。静的Figureを返すAPIで、GUIの実装ではない。
- [設定ガイド](parameter-guide.md)のP23–P28とP16、[D026/D013](decisions.md)、要求履歴・読む順序を更新した。測定既定値、既存の逆設計基準、CI定義は維持する。

以下のP2.3までの実装・制約も維持する。

- [逆設計・IR推定API](inverse-estimation.md): 実float32励振からM/2M・両評価格子・直接DTFTの全数値基準を満たすqを採用する。原録音yと全長z、実効カーネルκ、既知D、尺度・資源・候補履歴を保持する。
- P2.3で8点DFTの有限和、直接畳み込み、ゲイン・整数遅延・FIR/IIRの解析式、雑音/DC、未達・資源不足の145テストを追加した。型付きの正則化偏り判定で、格子細分化差の未達と早期停止を区別する。
- [条件別の製品確認](research/p2-3-inverse-notes.md): 既定条件・44.1 kHz・6秒・−40/−6 dBFSは全設計基準を満たした。96 kHzと30秒は4 GiB予算超過で**設計未完了**を明示した。全条件が設計成功したという意味ではない。

音声取得、再解析API／CLI・GUIは後続工程。P2.1の基盤とP2.2の励振生成は維持する。

- `src/pyrir`と`pyproject.toml`によるCPython 3.12向けパッケージ。実行依存はNumPy 2.3.5、SciPy 1.17.0。開発・ビルド依存とWindows専用の推移依存もハッシュ付きlockで固定した。
- [設定基盤](software-foundation.md): 不変dataclassで承認済みの既定値を保持し、有限性・帯域・標本数・フェード等を検査する。要求秒数を保持し、半標本切上げ後の長さでも再検査する。
- [配列規約](software-foundation.md): 1次元の有限float32/64を明示的にfloat64へコピーし、元配列の値・長さ・順序を変更しない。実励振参照は実際のfloat32出力から作る。録音の範囲超過は切り詰めない。
- ソフトウェアテスト、Ruff、sdist/wheelビルド、wheel導入をLinux/Windowsで行うGitHub Actionsを追加した。Windows CIはServer 2025で、Windows 11実機録再とは別である。
- [設定ガイド](parameter-guide.md)へPython属性を対応付けた。校正オブジェクトの明示選択・補正表示はP2.5で実装した。校正のファイル保存・読込みはP3.2で実装し、機器選択と取得は後続工程。

## 今回具体化した判断

- **D040:** 校正bundle／recordと継続blockを明示し、現在の8項目申告・実取得・保存実x/qを照合する。補正した時間軸は数値専用の子bundleへ保存し、原録音・通常IR・校正全履歴を保持する。新session1.2と旧1.0／1.1の互換を検査する。追加の回答待ちはない。
- **D029:** WAVだけの失敗と正本保存の成否を分ける方針をユーザー承認済み。対象別の成否・理由を保持し、正本が正常ならWAV未作成を警告して保存完了とする。
- **D030:** 全長NPYを保持し、IRごとのWAVはP33で選んだ1種類（全長既定／①計算遅延Dのみ除去／②Dと事前ループバック遅延を除去）だけ保存する。全長WAV＋処理WAVの自動併存を撤回し、旧P34はP33の②へ統合した。
- **D031:** ②は未計測なら選択不可とし「このオプション選択はI/O遅延の事前測定が必要です」と表示する。未選択・不適合・未実装も理由を示し、APIで検査して無断代替をしない。指定ヘルプへ改訂済み。②の数値方式・保存拡張は別小工程、P3.2は全長と①の範囲。
- **D032:** 保存API・明示した取得情報・厳密な復元と検査・資源・完成公開を実装に具体化した。追加の回答待ちはない。
- **D028:** JSON＋NPY正本・全現行項目・厳密な保存往復と版・上書き禁止・任意WAVの仕様を技術選定した。実装はP3.2、再解析はP3.3。追加の回答待ちはない。
- **D027:** 全長有限sincの推定API、全同率候補の境界判定、宣言した取得スナップショット、全試行を保持する暫定校正、明示的な座標・位相補正を技術選定した。追加の回答待ちはない。
- **D026:** 切出しの整数ラグと半開区間、対称Tukey窓、原点を保つ周波数応答、零振幅・未定義位相、表示だけのdB下限、派生解析の資源予算を技術選定した。追加の回答待ちはない。
- **D025:** 合格した逆設計だけを返すAPI、予定Nyの明示、原データと全長・評価記録の保持、実数性・設計と適用の資源条件を技術選定した。P16の予算は適用時の実録音長でも検査する。追加の回答待ちはない。
- **D024:** 小さな励振生成API、実出力の明示的な参照化、有限精度・配列表現限界の失敗条件を技術選定した。新しい利用者設定や追加の回答待ちはない。
- **D013:** 数値基盤・採用版・venv/pip・uvによるlock生成、Python 3.12/x64、設定と配列の境界に加え、P2.4で任意のMatplotlib描画を技術選定。既存要件に基づく具体化で、ユーザーが各版を名指しで承認したとは扱わない。
- **D014:** 英語識別子・日本語docstring/重要コメント、単位付き属性、小さい責務、不変設定を採用。人間がレビューする例と読む順序を[基盤実装ガイド](software-foundation.md)へ記載した。
- D015-A/B、D016-A/Bの回答と既定値は維持する。D016は事前5回・暫定補正・主ピーク指標であり、事後取得を初期の必須手順にしない。

現在、ユーザーの回答待ちはない。D031の波形出力、D013の音声I/O等とD017/D018は対応工程で具体化する。依頼原文と選定経緯は[当初の要求履歴](history/2026-11-10.md)と[追加履歴](history/2026-11-11.md)、理由・代替案は[Decisions](decisions.md)へ保存する。

## 前工程までの到達点

- **P1.1:** 中核文献の確認範囲を完了。R03 の著者稿の本文残件も解消し、版・確認箇所・限界を [本文確認記録](research/p1-1-novak-notes.md)に保持する。
- **P1.2:** [スイープ・逆処理仕様](sweep-inverse-spec.md)で実励振に基づく正則化付き有限逆 FIR と完全な線形畳み込み、帯域・尺度・既知オフセットを定義した。[独立導出](research/p1-2-derivations.md)と[数式確認](research/p1-2-numerical-checks.md)を保存している。
- **P1.4:** [遅延仕様](latency-spec.md)に配列基準の主ピーク、事前校正の暫定参照、原データを保持する座標補正を定義。[限定した数値確認](research/p1-4-delay-notes.md)は製品・実機試験と区別する。
- **P1.3:** [測定仕様](measurement-spec.md)、[数値評価基準](numerical-acceptance.md)、[音声 I/O 対応表](audio-support-matrix.md)、[MathWorks 比較](research/p1-3-matlab-reference.md)、[数値確認記録](research/p1-3-numerical-notes.md)を作成。仕様の定義と製品・実機の合格を区別する。
- **D015-A/B は承認済み:** 48 kHz、スイープ10秒＋前1秒＋後4秒、20 Hz–20 kHz、平坦帯域25 Hz–18 kHz、ピーク上限−20 dBFS、両端フェード各10 ms、1回。DC は自動補正せず診断し、必要時は履歴を残した任意の派生解析を用いる。
- **D023 は確定済み:** [設定パラメータガイド](parameter-guide.md)に意味・選び方・影響・大小の注意を記録し、設定変更時も更新する。GUI の具体的なヘルプ構成は D017/P7。

ユーザーの回答原文と作業の経緯は [要求履歴](history/2026-11-10.md)に保存する。

## 継続する確定要件

- 初期は室内の総合的な相対応答、通常の対数スイープ、1入力1出力、API＋CLI、Windows 11。機器単体測定・GUI・exe 等は後の工程。
- 外部機材・設定・SNR の確保は利用者が担い、録音のクリッピング候補は警告する。各測定のピークを勝手に正規化しない。
- 同一インターフェース・同一ドライバ・共通クロックのみ。別デバイス同期・ドリフト補償は対象外（D011）。
- 電気的ループバック往復遅延を測定し、音響測定の総遅延と区別する。原データ、反復ばらつき、再利用条件を保持する（D019）。P1.4 の技術定義を、実機上の成立確認と混同しない。
- D013–D018 は各工程で具体案・理由・影響を示し、必要なユーザー判断を確認する。技術根拠をエージェントが調べず方式名だけを選ばせない。
- 当面は個人・研究室内利用。GitHub の main への小さなコミット・push は許可済み。環境設定の再適用・Publish はしていない。

## 文献の状態と残件

- R01 Farina、R02 Müller & Massarani、R04 Stan らの本文指定範囲、R16 Novak の著者解説、R17 金田豊の講習資料、SciPy / PortAudio の指定範囲を確認済み。
- 書誌、版、取得情報、ページ・式、適用限界は [文献台帳](references.md)と各読書記録に保持。今回の [遅延に関する公開資料の記録](research/p1-4-latency-sources.md)では、取得済み原本の再読と PortAudio Wiki の追加取得を区別した。PDF・本文・図の複製はリポジトリに入れていない。
- **R03 Novak らの著者稿の本文照合は完了。** 出版社確定版とは異なるユーザー提供稿の版・ハッシュ・照合範囲は [R03 の本文確認記録](research/p1-1-novak-notes.md)を参照する。SSS の測定機能の採用仕様・製品検証は後続の拡張工程。
- R05、規格、残響解析等の後続資料は候補のまま。P1.1 の文献確認や P1.2 の定義完了は、規格準拠や研究用途全般への保証ではない。

## 実施した確認と未実施

- **P5.4開始準備（2026-11-18）:** ユーザーの構成確認を記録し、初期手順・観測する指標・保持する証拠を具体化した。現在のCLI helpで一覧取得・ASIO・明示校正引数を確認した。今回の変更は文書のみで、製品の全体試験を再実行していない。Windowsの操作結果・新しい実測値は未受領。

- **P5.3の[GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/44090781615):** 最終実装`a6a31ef1be9224a44b1e9028a26225697d4b1327`の両ジョブで全ステップ成功。Ubuntu 24.04／Python 3.12.14は1,794成功・Windows junction固有1件対象外（68.33秒）、Windows Server 2025／Python 3.12.10は1,794成功・POSIX named pipe固有1件対象外（165.01秒）を実行ログで確認した。固定依存・lint・format・sdist/wheel・依存整合・音声backend照会とWindows ASIO照会・導入wheelの全体試験を含む。Windows 11実機の音響測定や校正の物理精度とは区別する。

- **P5.3:** 新規128件を含む全1,794件が導入wheelで成功、LinuxではWindows junction固有1件対象外（86.42秒）。Ruff check・format（82ファイル）、sdist経由wheelビルド・導入・`pip check`・isolated importと全42製品モジュールのソース一致を確認し、editableへ戻した。校正未選択、保存q再使用、設定不一致、未確定ピーク、経路差、正負残差、中断・保存失敗、選択／参照／要約の不整合、旧形式とWAV単独警告を検証した。独立レビューでcontext構築中の中断の読込拒否等を修正し、回帰確認した。[合成信号による独立確認](research/p5-3-calibration-checks.md)では既知の27−12=15標本、7−12=−5標本と、原IRを変えない座標計算を照合した。新しい実機測定や過去の校正02の適用成功とはしない。

- **P5.2の[GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/44083640289):** 実装コミット`5163886d8027f8166bdf7b9a0c1e30c8ca790c6f`の両ジョブで全ステップ成功。Ubuntu 24.04／Python 3.12.14は1,666成功・Windows junction固有1件対象外（82.30秒）、Windows Server 2025／Python 3.12.10は1,666成功・POSIX named pipe固有1件対象外（116.28秒）を実行ログで確認した。固定依存・lint・format・sdist/wheel・依存整合・音声backend照会とWindows ASIO照会・導入wheelの試験を含む。Windows 11実機の音響測定・物理精度とは別の検証である。

- **P5.2:** 新規78件（品質52、測定統合17、CLI9）を含む全1,666件が配布wheelで成功、LinuxではWindows junction固有1件対象外（70.15秒）。Ruff check・format（80ファイル）、sdist経由wheelビルド・強制導入・`pip check`・isolated importとソース一致を確認し、完了後はeditableへ戻した。独立レビューと、通常・零・極小／極大・非有限・窓不足・実x非ゼロ・中断・診断失敗・旧1.0・WAV単独欠落・報告改変の試験を実施した。数値閾値と原録音を変えず、末尾十分の認定は加えていない。[保存済み録音と合成例の確認](research/p5-2-quality-checks.md)は新しい実機測定と区別する。

- **P5.1の[GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/44065425728):** 実装コミット`062790ac6c633a5a0557d02026ed6a08a4292a62`で全ステップ成功。Ubuntu 24.04／Python 3.12.14は1,588成功・Windows junction固有1件対象外（50.50秒）、Windows Server 2025／Python 3.12.10は1,588成功・POSIX named pipe固有1件対象外（91.80秒）を実行ログで確認した。固定依存・lint・format・sdist/wheel・依存整合・音声backend照会とWindows ASIO照会・導入wheelの試験を含む。Windows 11実機の音響測定とは区別する。

- **P5.1:** 新規149件（レベル13、測定コア／保存索引71、CLI65）を含む全1,588件が配布wheelで通過、Windows junction固有1件はLinuxで対象外（70.93秒）。Ruff check・format（78ファイル）、sdist経由のwheelビルド・強制導入・`pip check`・isolated importを確認し、完了後はeditableへ戻した。通常／中断／無効取得／clip／全ゼロ／保存失敗、汎用ASIOとWASAPI exclusiveの合成backend、保存実励振と逆FIR／IRの照合、CLIの入力・終了値を検証した。独立レビューの2件（原保存失敗時のclip警告保持、別実x由来design混入拒否）は修正・回帰確認済み。保存済みP4.3録音の3経路再使用は[確認記録](research/p5-1-measurement-replay.md)へ分ける。新しいWindows 11録再・音響経路は未検証。

- **P4.4（ローカル）:** 新規208件（context 99、統合core 44、CLI 65）を追加した。Ruff検査・全71ファイルの整形検査、sdist経由のwheelビルド・強制導入、`pip check`、isolated importによるsite-packagesの確認に成功。そのwheelで全1,439ケース中1,438成功・Windows junction専用1件はLinux対象外（57.53秒）。確認後は開発用editable導入へ戻し、`pyrir.loopback`がリポジトリの`src/pyrir/loopback.py`を読むことを確認した。新校正コマンドのWindows 11実機確認は未実施で、このローカル確認時点ではGitHub CIは未実行だった。後続CIの結果は次項に記録する。
- **P4.4（CI）:** [再検証CI](https://github.com/d-kitamura/PyRIR/actions/runs/44028633818)はcommit `74fd92e934fae3c0adf69f26060afcc276070365`で全ステップ成功。Ubuntu 24.04 / Python 3.12.14は1,439成功・1件対象外（68.80秒）、Windows Server 2025 / Python 3.12.10も1,439成功・1件対象外（77.66秒）。対象外はそれぞれWindows junction／POSIX named pipe。P4.4の208件に加え、初回Windows CIで判明した既存保存テストのOS依存を修正し、metadata不変でも内容hashが書換えを拒否する1ケースを追加した。製品の保存・数値基準は変更していない。初回失敗と原因は[履歴](history/2026-11-17.md)へ保持する。
- **P4.4（保存済みデータの統合確認）:** [確認記録](research/p4-4-loopback-checks.md)の5回を、取得関数だけ保存済み結果へ差し替えて処理した。遅延5値・中央値・範囲・MAD・標本標準偏差は既存解析と完全一致し、全入力ファイルの処理前後ハッシュは不変。配布wheelの`pyrir audio calibration-info`でも`offline-replay-04`を読込み、`completed`、予定／解析／採用各5回、`stable_provisional`、`calibration_verified=true`を確認した。最後の値は保存正本と索引の整合検査の結果で、物理的な校正有効性の認定ではない。8項目のsetupはオフライン確認専用の合成ラベルであり、この出力を音響測定の補正へ使わない。

- **P4.1（CI）:** [CI 42999228672](https://github.com/d-kitamura/PyRIR/actions/runs/42999228672)は`93d4dde34ec50fa3406168d9d22a097507453188`で両OS全ステップ成功。Ubuntu 24.04 / Python 3.12.14は1,088成功・Windows junction専用1件対象外（35.58秒）、Windows Server 2025 / Python 3.12.10は1,088成功・POSIX named pipe専用1件対象外（59.38秒）。導入した製品CLIでLinux PortAudio 19.6.0-devel、Windows 19.7.0-develを列挙でき、WindowsではASIO要求時にASIO host APIが加わることを確認した。各環境の音声デバイスは0件で、streamは開かず、Windows 11候補機器の試験は未実施。

- **P4.1（ローカル）:** 新規116件を追加し、wheelに対する全1,089ケース中1,088成功・Windows junction専用1件対象外（45.43秒）。Ruff、sdist経由wheel・導入、依存整合、isolated importと音声backendの遅延読込みを確認。[確認記録](research/p4-1-audio-checks.md)に故障注入・初期化時点と制約を残す。クラウドはPortAudio共有ライブラリ未導入として明確なエラーを返し、実backend列挙成功とは扱わない。CIでLinux共有ライブラリとWindows通常／ASIO要求のCLI列挙は下記の通り成功した。

- **P3.3（CI）:** [CI 42995952275](https://github.com/d-kitamura/PyRIR/actions/runs/42995952275)は`0922276c1056870fcf6f254019ad0c621e81fe96`で全ステップ成功。固定依存・Ruff・sdist/wheel・wheel導入・依存整合・全973ケースを実行し、Ubuntu 24.04 / Python 3.12.14は972成功・Windows junction専用1件対象外（45.45秒）、Windows Server 2025 / Python 3.12.10は972成功・POSIX named pipe専用1件対象外（58.84秒）。初回Windowsのテスト側パス表記の不一致は修正済み。Windows 11実機・録再・P33②の波形変換は含まない。

- **P3.3（ローカル）:** 新規91件を含む全973ケース中972成功・Windows junction専用1件対象外。Ruff、sdist経由wheel・強制導入、依存整合、isolated importとCLI起動、そのwheelでの全試験（45.56秒）を確認した。[確認記録](research/p3-3-reanalysis-notes.md)にS09・独立期待値・比較・故障と制約を残す。その後のLinux／Windows CIでも下記の通り成功した。

- **P3.2（修正後のCI）:** [CI 42943317544](https://github.com/d-kitamura/PyRIR/actions/runs/42943317544)は実装修正コミット`94db39dc95fd2897d64c643fd63ef9ef6739b852`で全ステップ成功。固定依存・Ruff・sdist/wheel・wheel導入・依存整合・全882ケースを実行し、Ubuntu 24.04 / Python 3.12.14は881件成功・Windows junction専用1件対象外（47.73秒）、Windows Server 2025 / Python 3.12.10は881件成功・POSIX named pipe専用1件対象外（34.20秒）。保存関連は301ケース。修正後のローカル関連試験も189件成功・Windows専用1件対象外。Windows 11実機録再・再解析API・②の波形変換は含まない。
- **P3.2（ローカル）:** 保存関連297ケースを追加し、全878ケースのうち877件成功・Windows junction専用1件はLinux対象外。Ruff検査・整形、sdist経由のwheelビルド、wheel強制導入、`pip check`・isolated importでsite-packagesを確認し、そのwheelで全試験が通過した（39.12秒）。確認後はeditable導入へ戻した。[確認記録](research/p3-2-storage-notes.md)にS01–S08との対応、故障注入、共有配列・型／資源検査・書込後照合と制約を記録する。初回CIはLinux成功、Windowsでctimeの取得方法差による誤検知とfixtureの文字コード指定漏れが判明した。原因と修正を確認記録に残し、上記の修正後CIで解消を確認した。
- **P3.1:** 保存仕様と現行APIの項目照合、独立レビュー、標準形式のメモリ内往復、合成raw-only例のJSON・NPYヘッダー・型・長さ・hash・既知8標本のビット一致を確認した。文書・例のみの変更で、既存の大規模数値プローブは再実行していない。これはP3.1当時の確認。製品保存の試験はP3.2へ、再解析APIはP3.3へ分けた。
- **2026-11-11のWAV仕様改訂:** [限定確認§5](research/p3-1-format-notes.md)で9標本の独立bit期待値、float64→float32の丸め、負零、±2、subnormal／零丸め、overflowと、変換後float32のWAV往復を確認した。NPY正本・数値コア・依存は変更していない。P3.2の製品変換・既定on/off・診断の試験を先取りしたという意味ではない。
- **D030/D031の時間基準:** [照合記録](research/p3-1-lag-zero-notes.md)に金田資料の確認箇所と、既知D・電気ループバック校正・音響伝搬の区別を記録した。小さい整数遅延の例で、Dのみの切出しが物理遅延3＋5標本と正ラグの先行成分を残し、全長正本を変更しないことを確認した。製品WAV書出し・分数標本の移動・実機試験は未実施。
- [P3.1のGitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/42915711339)は仕様コミット`11127bb58977301fe93f645812518b82e2e05933`で全ステップ成功。既存のwheel試験はUbuntu 24.04 / Python 3.12.14で581件・43.82秒、Windows Server 2025 / Python 3.12.10で581件・60.96秒とログで確認した。数値コアの回帰確認であり、未実装の保存APIやWindows 11実機の検証ではない。
- **P2.5:** 遅延推定85件、校正63件、補正21件の独立試験を追加した。元の数値基準を維持し、全係数の影響、分数遅延、倍率・並進、経路フィルタ、曖昧性、統計・適合性、補正の符号・原波形保持を確認した。Ruff検査・整形、sdistを経由したwheelビルド、強制再導入・`pip check`・isolated importを確認し、site-packages内のwheelに対して全581テストが通過した（約36.3秒）。確認後はeditable導入へ戻した。
- [P2.5のGitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/42911538008)は実装コミット`848f7bef83bf8194c8197f9a5ba8fd0685395e94`で全ステップが成功。Ubuntu 24.04 / Python 3.12.14は581件・約49.4秒、Windows Server 2025 / Python 3.12.10は581件・約32.2秒とログで確認した。固定依存・lint・format・sdist/wheel・wheel導入・依存整合・全ソフトウェア試験を含む。Windows 11実機の録再や校正を検証したという意味ではない。
- [製品診断](research/p2-5-delay-notes.md)の14条件が通過。既定条件のIR長2817164、M=2097152、D=1048576に対して既知13標本遅延を推定した。推定約1.19秒、推定作業見積もり272137376 byte、逆設計を含むLinuxプロセスの最大RSSは約1.740 GiB。高速化のために全係数を切り捨てていない。雑音で別ピークを選ぶ例・強い反射を選ぶ例も保存し、数値成功を正しい物理到来の認定としない。
- 以下のP2.4以前は各工程時点の検証記録で、P2.5の検証を遡って含めない。
- **P2.4:** 追加156テスト（設定44、窓44、周波数50、描画18）がローカルで通過。独立有限和・既知のインパルス・変更差の上界・ゼロ・資源不足・PNG/SVG・任意依存を確認した。Ruff検査・整形、sdistを経由したwheelビルド、再導入・`pip check`・isolated importを確認し、site-packages内のwheelに対して全412テストが通過した（約39.3秒）。確認後はeditable導入へ戻した。文書照合でノルム試験の絶対許容差を0と明示し、宣言済みの相対基準だけで当該試験も再確認した。
- [P2.4のGitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/42836168761)は実装コミット`ecd864080659e128d7ee7753a59c738e4acd7726`で全ステップが成功。Ubuntu 24.04 / Python 3.12.14は412件・約37.5秒、Windows Server 2025 / Python 3.12.10は412件・約83.6秒とログで確認した。ハッシュ固定依存、lint・format、sdist/wheel、wheel導入、`pip check`、数値・描画テストを含む。Windows 11実機の録再・音響測定の成功ではない。
- 小さい[合成例](research/p2-4-analysis-notes.md)の10確認が通過。切出し＋窓は本例の雑音成分を減らしたが、遅い反射の除去による偏りで全長の無雑音IRとの差は増えた。録音尾部の欠落も別に確認した。図・JSON・再現スクリプトを保存し、一般的なSNR改善や実機の精度とはしない。
- **P2.3:** ローカルのRuff検査・整形、全256テストが通過（約35.8秒）。小さい独立基準解と、大きな一軸プロファイルの設計検証を実施した。既定の総誤差は約2.70e−6、上限1e−4以内。合格5条件は各約6.5–7秒、逐次実行プロセス全体の最大RSSは約1.804 GiB。条件・結果JSON・再現方法・制約は[製品確認記録](research/p2-3-inverse-notes.md)。
- P2.3のsdistを経由したwheelビルド・再導入・`pip check`・isolated importを確認し、site-packages内のwheelに対して全256テストも通過した（約34.1秒）。確認後は開発用editable導入へ戻した。
- [P2.3のGitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/42829902362)は実装コミット`1f42bd55bc795ef708b327226e92dd33fa13a539`で全ステップが成功。Ubuntu 24.04 / Python 3.12.14、Windows Server 2025 / Python 3.12.10の各ログで、wheel導入後の全256テスト通過を確認した。96 kHz・30秒の試験は資源超過を明示的に拒否する試験で、設計成功を意味しない。
- 以下のP2.1/P2.2は過去の検証記録で、今回追加した逆設計・IR推定のテストを含むとは扱わない。
- **P2.2:** ローカルでRuff検査・整形、励振生成39件を含む全111テストが通過。sdistを経由したwheelビルド、wheelの再導入、`pip check`、isolated importでsite-packages内の製品を読むことを確認し、wheelに対して全111テストも通過した。独立期待値との許容差を試験失敗後に緩和する変更は行っていない。確認後は開発用のeditable導入へ戻した。
- [P2.2のGitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/42824934541)は実装コミット`dff4ccedcd176d89833288911d52469d442a4d43`に対し、Ubuntu 24.04 / Python 3.12.14とWindows Server 2025 / Python 3.12.10が成功。固定依存・lint・format・sdist/wheel・wheel導入・依存整合・テストの全ステップと、両OSのログで各111テスト通過を確認した。
- 以下のP2.1の基盤確認は過去の結果として保持する。励振生成39件をこの過去のCIで検証したという意味ではない。
- プロジェクト用venvへハッシュを検査して依存を導入し、`pip check`で矛盾がないことを確認した。
- LinuxでRuff検査・整形、sdistを経由するwheelビルド、wheel導入後の72テストを確認した。開発用editable導入後も72テストを確認した。
- 実行依存だけの別venvでもwheelを導入し、isolatedモードでパッケージ・NumPy/SciPyのimport、既定標本数、`pip check`を確認した。ソースディレクトリへのパス追加で導入を代用しない。
- 独立レビューでWindowsのlintとformatを別CIステップに分けた。PowerShellで先行コマンドの失敗が後続成功に隠れないようにした。
- [GitHub CI #2](https://github.com/d-kitamura/PyRIR/actions/runs/42821713685)は実装コミット`d07d5c39d5dee47f6bb29e9742cccf8ab4ce7f86`に対し、Ubuntu 24.04 / Python 3.12.14とWindows Server 2025 / Python 3.12.10の両ジョブが成功。依存導入・静的検査・sdist/wheelビルド・wheel導入・依存整合の各ステップと、両OSのログで各72テスト通過を確認した。
- 初回CI #1はコマンドのコロンを含むYAML文字列の引用不足でジョブ開始前に失敗。引用符を修正し、YAML解析と上記の再実行で解消した。詳細は要求履歴へ保存する。
- 保存スキーマはP3.1、録再取得はP4.2で実装済み。上記のソフトウェア試験を実施した時点では実録再は未検証だった。後続のP4.3で確認したURX44Vの5回取得・保存・全長IR解析は冒頭と[反復結果](research/p4-3-school-loopback-repeats.md)を参照する。GUI/exeは未実装・未検証。P3.3の再解析、オフラインの遅延推定・補正、実機の校正をそれぞれ区別する。任意条件や連続全周波数・実測精度の保証ではなく、指定した有限配列の試験範囲を保持する。静的描画のRSS・実行時間は大規模データ全般へ保証しない。
- P1の既存数学プローブと結果は保存したまま維持し、今回変更していない計算を再実行して新しい成果とはしない。

## 環境

- プロジェクトの`.venv`: Linux x64、CPython 3.12.14。依存版・導入・更新方法は[依存管理](dependencies.md)とlockを参照。
- `/workspace/.venvs/pyrir`は初期ツール環境の履歴。P2以降の通常開発ではリポジトリ内`.venv`を使う。
- CIはUbuntu 24.04 / Python 3.12.14とWindows Server 2025 / Python 3.12.10。将来の別Python・CPU構成は追加検証して対応範囲を広げる。
- クラウドはunrestricted / enforcedを確認。書込み不可のuv既定キャッシュを`/workspace/.cache/uv`へ変更してlockを生成した。環境設定の変更・再適用・Publishは行っていない。

## 次の一歩

次はP6.2で、同じ測定環境でMATLABのImpulse Response Measurerと比較する。まず学校PCのMATLABのリリースとAudio Toolboxの導入状況を確認する。測定前に励振レベル、時間原点、解析窓、評価帯域、反復差の扱いをそろえる。[ロードマップ](roadmap.md)／[P6.1の取得記録](history/2026-11-24.md)

### 引き継ぐ実機条件と未解決事項

[旧校正04のレビュー](research/p5-4-school-calibration-04.md)で当時の原因切り分け用の実機録再を終了した。04は初回が約1標本早くunstableのため補正へ適用しない。全原データを保持し、初回除外・旧安定群への差替え・≤0.1標本基準の緩和はしない。現データと限定ソース確認では発生層を確定できず、実ロードnative実装との対応とstream開始原点が残る調査論点。

driver v2.1.11／48 kHz／Standard／512 Samples、SM58→CH1・48V OFF・HA表示＋35・LINE OUTフェーダー表示0、TS–TS接続は申告済み。送り／DSP等の未申告設定を成功した索引から推測しない。測定で使用した構成・校正は各sessionの索引で追跡できる。一覧の`0.1.0.dev0`だけでソースコミットを特定せず、旧ループバックのHA−8等を現在のマイク設定へ流用しない。

P4.4の01・02の保存フォルダーを保持する。01の2回目の約1標本差は原録音と再解析でも確認したが、発生箇所は未特定であり、02の安定結果で置換・除外したり基準を緩和したりしない。独立streamの原点対応、校正再利用・絶対精度・別機器／別設定などのP4／V3の物理評価は残る。02の完全保存物の検査はユーザーPCのCLI出力を根拠とし、全NPYをクラウドへ受領した意味ではない。今回のP5.3実装はこれらの物理的な残件を解消した意味ではない。GUI、WAVのI/O遅延除去②は別工程のまま。

P4.1の一覧不一致は新しい一覧で再選択してopen／closeに成功した。変化の原因や削除された初回openの成否は未確定として[記録](research/p4-1-volt4-checks.md)を保持する。録再前にも現在の一覧を照合し、古いIDを自動再使用しない。

D031/P33の②は採用済み機能として、分数標本・端点・負時刻・誤差を別小工程で具体化してから実装する。事前5回・暫定補正・主ピーク指標を維持する。音響測定への座標補正は今回のP5.3で接続するが、WAV標本列への補正とGUIは後続工程。

実機試験とMATLAB比較についての2026-11-11のユーザー希望を記録した。P4でWindows 11の電気ループバック、P5で音響測定を実機確認した。P6.2の独立比較は未実施である。[ロードマップP4–P6](roadmap.md)／[履歴](history/2026-11-11.md)

ユーザーの実機候補はURX44V、AG03（初代として資料確認）、LiveTrak L-8。全機種での試験は未確定。[対応表§7](audio-support-matrix.md)にメーカー資料・ドライバ・経路の注意を記録した。URX44Vは今回の48 kHz・ASIO構成で15秒×5回、60秒連続、中断・新規取得まで確認済み。AG03・L-8の実録再は未検証で、初代Volt 4はP4.1の照会・未開始openまでの確認。

## 次の担当者へ

`AGENTS.md` → 本書 → `decisions.md` → `bounded-calibration.md` → `roadmap.md` → `acoustic-measurement.md` → `calibration-application.md` → `measurement-quality.md` → `loopback-calibration.md` → `storage.md` → `storage-spec.md` → `storage-field-map.md` → `software-foundation.md` → `excitation-generation.md` → `inverse-estimation.md` → `response-analysis.md` → `delay-estimation.md` → `dependencies.md` → `sweep-inverse-spec.md` → `numerical-acceptance.md` → `measurement-spec.md` → `latency-spec.md` と関連する確認記録・対応表・履歴の順で読む。
P1.2/P1.3/P1.4 のスクリプトは数式・設計候補の確認用で、アプリ API の原型や依存確定ではない。本文確認・式の採用・数値確認・製品試験・実機試験を区別する。D015-A/B、D016-A/B は回答反映済み。旧来の前後校正案を初期の必須手順として復活させない。
Git の保存済み履歴は `git log` とリモートで確認する。文書の記載だけで push や Publish の成功を推測しない。
