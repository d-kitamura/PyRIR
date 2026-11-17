# P5.4 — 初回音響レベル確認01（NUX）の索引・原波形確認

確認日: 2026-11-18（Asia/Tokyo）。**索引に続き、rawの原x/y・取得診断・WAVまで検査した。保存レベル・品質診断は原波形から再計算して一致。** resultは共有範囲外なので、完全sessionの読込み検査とは区別する。以下は索引受領時の記録と、原波形受領後の結果を分けて保持する。

## 原本と条件

- 添付`session.json`の[原本](p5-4-school-acoustic-level-01-session.json): 6,622 bytes、SHA-256 `01bf8d2b99dd2153eb02fd9592e5f3afa1078e99143c6d8e62960c930157c7df`。添付識別子`file_00000000ffa08209b843b9eec969361b`。バイト列を変更せず保存。
- `pyrir-measurement-session` schema 1.2.0、session ID `9355bfad-161f-453c-86e1-2399117a548d`。作成日時`2026-11-17T23:19:35.862617Z`（日本時間08:19:35.862617）。
- 保存先として案内した名前は`school-acoustic-level-01`。48 kHz、20–20000 Hz、通常ESS10秒＋前1秒＋後4秒、−30 dBFS、前後各10 msフェード。設定JSONと全11項目が一致する。
- ASIO host 2／device 28／入力1・出力1。driver 2.1.11／Standard／512 Samples、URX44V LINE L→TS–TS→NUX Mighty Lite BT MKII→Shure SM58→CH1、48V OFF、HA表示＋35、LINE OUTフェーダー表示0はユーザー申告。今回は`setup=null`であり、[要求履歴](../history/2026-11-18.md)を同名sessionの機器メモとして保持する。
- ユーザーは音量を「いい感じ」と評価し、終盤に「エイリアシング歪み」が聞こえたと報告。聴感上の現象・利用者の原因仮説として記録し、解析による原因確定とは区別する。

## 索引に記録された結果

| 項目 | 保存値／確認範囲 |
| --- | --- |
| 進行・取得 | completed／level_check、outcome completed、valid／complete、720,000標本＝15秒 |
| 予定出力peak | −30.00000047 dBFS |
| 録音peak | −34.05864493 dBFS（0.01981836 FS） |
| 録音RMS | −47.71084798 dBFS。前後無音を含む全15秒 |
| クリップ候補・±1超過 | どちらも0標本 |
| 冒頭0–0.5秒のRMS | −79.81686508 dBFS |
| 末尾14.5–15秒のRMS | −74.82969745 dBFS |
| 末尾／冒頭のRMS比 | 1.77565415、差＋4.98716762 dB。`recording_tail_level_elevated` |
| DC候補 | false |
| 冒頭連続ゼロ | 1,024標本＝21.3333 ms。原因・補正量とは認定しない |
| 失敗・IR・校正 | failure null、reasons空、IRなし、校正選択／遅延解析なし |

索引受領時に標本数と秒数、FSからdBへの変換、前後RMS比と注意値sqrt(2)との比較、重複するレベル要約の一致を確認した。独立担当も重複キー・非有限値を拒否したJSON読込みと現行`_structure`による索引構造を検査した。この初回確認では参照bundleの存在・ハッシュ・波形までは確認していなかった。続く原波形検査は後段へ記録する。

録音側にデジタルクリップ候補がなくても、アンプの入力段・非線形処理・スピーカー等が無歪みとは言えない。末尾警告は固定窓の相対比較であり、残響、エフェクト、背景音や操作音等の原因を分類しない。今回の聴感上の歪みと同じ原因と断定せず、SNRや尾部収録十分の合否へ読み替えない。

## アンプの仕様と現象の扱い

NUXの[MKII公式製品ページ](https://nuxaudio.com/product/mightylitebtmkii/)と[英語マニュアル](https://nux.cherubtechnology.com/download/Manual/Amps/Electric_Guitar_Amplifiers/MightyLiteBTMKII/NUX_MightyLiteBTMKII_UserManual_English.pdf)を独立担当が取得して確認した。初代Mighty Lite BTとは区別する。

- マニュアル印刷pp3–4: amp modelling、cabinet IR、GATE／EFX／AMP／IR／MOD／DLY／RVBの7処理ブロック。MightyAmp／MightyEditorで編集する仕様。
- 印刷p11: GAINはAMP MODELのgain、VOLUMEはAMP MODELのmaster、RVB／DLYノブは各mix level。GAINノブを下げたことだけで、入力ADCより前の過大入力を防げたとは断定しない。プリセット名や一部ノブ位置から全ブロックOFFとも判断しない。
- 印刷p18: メーカー公称48 kHz／32-bit、System Latency 1.42 ms。全内部段の実レート、oversampling、alias抑制、実使用時の遅延を今回実証した数値ではない。

非線形処理で生じた高調波が、その処理段の有効な帯域・サンプルレートに応じて折り返す可能性はある。しかし耳での印象と索引統計だけでは、aliasing、その他の歪み、変調やエフェクト、取得側の問題を区別できない。原x/yの時間周波数分布を確認する。DSPの存在だけをエラーとも扱わず、DSPの遅延・フィルタも測定経路に含まれる。非線形／時変の成分を、逆畳込みだけで線形時不変IRとして認定しない。

## 実施済みの共有操作

設定を変えて再録再する前に、このNUXの結果を保持し、既存ファイルだけを次の1行でZIPにまとめる。原ファイルは変更せず、同名ZIPを上書きする`-Force`は付けない。

```powershell
Compress-Archive -Path .\school-acoustic-level-01\session.json,.\school-acoustic-level-01\raw -DestinationPath .\school-acoustic-level-01-raw.zip
```

ZIPを共有し、rawの実励振・原録音・取得診断を検査する。rawのx/y NPY payloadは計5.76 MB、WAV込みでも概算11.52 MB＋metadataで、今回の共有範囲として扱いやすい。resultを省いた抜粋であり、完全session loaderを通した検証とは区別する。ユーザーPCではresultを含む元フォルダー一式を保持する。

ユーザーは別の候補としてORANGE CRUSH MINIを提案した。機器を替える場合はNUXの01を上書きせず、別条件の02として低出力の単発レベル確認から始める。8Ω表記の端子は外部スピーカー用の出力であり、URXのLINE OUTを挿す入力ではない。接続候補は通常のINPUT。変更後の励振条件・機器設定を固めてから新しい事前校正へ進み、NUXの聴感報告をORANGEの実測結果へ転用しない。現時点では交換実施・ORANGEの結果は未確認。

Orangeの公式サイトは今回Cloudflare challengeのHTTP403、国内サイトはHTTP503で本文を取得できなかった。これは環境の通信許可を変更する問題とは扱わない。代わりに[Thomannの商品説明](https://www.thomann.de/intl/orange_crush_mini.htm)の「External speaker output」と[背面写真](https://thumbs.static-thomann.de/thumb/padthumb600x600/pics/bdb/_42/423168/12882427_800.jpg)の「SPEAKER 8Ω」を照合した。写真にOUTPUTと印字されていると誤記せず、説明と組み合わせて出力端子と確認した。アナログ回路のみ／DSPなし／AUXの完全bypassは今回未確認で、交換により歪みが解消するとは保証しない。

## 原波形ZIPの確認

受領した`school-acoustic-level-01-raw.zip`は8,090,409 bytes、SHA-256 `8edccaa288fd345292695b8b66f05a703a829428e1ec97a83348c824051a49cf`。6ファイル、展開時12,108,166 bytes。パス逸脱・重複・symlink・容量を確認して展開した。ZIPと生配列はworkspace内で解析し、大きな生データをGitへ複製せず、ファイルハッシュと診断成果物を記録する。利用者は元の全sessionを保持する。

- ZIP内sessionは先の索引とバイト一致。raw bundleは`load_bundle`で警告なく読込み、bundle ID／record ID、索引・実x・取得snapshot・レベル・品質警告との関係を検査した。
- x/yはそれぞれfloat32・720,000標本。原配列から計算した`signal_levels`と`assess_recording_quality`は索引の全フィールドと厳密一致した。2本のWAVも48 kHz／float32で対応NPYの配列ビットと一致する。
- NPYファイルSHA-256: x `6989e0699f39a9f44d77658217bf421ff17cd66c6c1c609c7d50ae6cdb2f0287`、y `eaf26a261dd0e74a80cb6bbeed4fabf064145c345f0d658242c2cb98dacf9e98`。その他のファイル識別は[数値記録](p5-4-school-acoustic-level-01/metrics.json)を参照。
- callbackは1,407回、各512フレーム（最終回は取得・提出128標本）。sequence／sample／captured／submittedの各counterは連続し、flags・errors・reasonsは空。未保存の最終余剰384を取得済み標本へ含めない。開始・finished通知・再生完了・正常終了を記録している。
- 全1,406遷移にADC／DACのAPI時刻不連続が記録され、開始sequence 1→2の時刻差は43 ms。他は9–13 ms。冒頭1,024連続ゼロも保持する。以前の電気試験と似た特徴だが、音声の欠落・clock driftの証明や、補正する標本数へ読み替えない。callback通知がないことだけで物理的欠損の不存在を保証しない。

## 時間–周波数の観察

[全体図](p5-4-school-acoustic-level-01/overview.png)は実x/yの同じ色尺度のSTFTと100 ms区間RMS、[終盤拡大・前後PSD](p5-4-school-acoustic-level-01/late-sweep-and-tail.png)は下降・折返し状成分と低周波の変化を示す。原時間座標・原振幅を使い、時間整列・平均除去・正規化・波形移動はしない。

- 生成済みの実xは上昇する単一スイープで、表示した範囲・尺度では録音と同様の折返し帯は見られない。実際のDAC後の波形を直接測った意味ではない。
- yには高調波の上昇帯と、約8–11秒に多数の下降・折返し状成分がある。聴感だけの仮説から、**aliasingと整合する時間–周波数パターンを原録音で確認できた段階**へ進んだ。ただし機器・処理ブロック・内部レートの原因同定とはしない。
- 一つの帯の代表例は下表のとおり。図で選んだ範囲の局所ピークを記録しており、全体を自動分類した結果ではない。

| 録音配列の時刻 | 局所ピークの概数 |
| --- | --- |
| 10.30秒 | 8,120 Hz |
| 10.38秒 | 6,090 Hz |
| 10.46秒 | 3,960 Hz |
| 10.58秒 | 410 Hz |
| 10.64秒 | 1,390 Hz |
| 10.72秒 | 3,990 Hz |

独立解析で主上昇線は約41 ms遅らせた元ESSの周波数推移と概ね整合し、上の帯は`abs(44100 - 3*f(t-0.041))`という記述モデルと概ね整合した。これは観察後に選んだ候補モデルで、メーカー公称48 kHzを否定したり、内部44.1 kHzを同定したりした値ではない。通常ESSでは時間差と周波数倍率の曖昧さもある。41 msはP2.5のIR主ピーク推定でも校正値でもなく、波形・時間軸補正に使わない。

STFTはperiodic Hann 2048点、hop256点、境界paddingなし、平均除去なし。窓42.667 ms・周波数bin23.4375 Hz。表示はHann総和で正規化した片側振幅の20log10で、chirpの窓内変化による広がりを含む。局所ピークは1024点（21.333 ms）窓を32768点へゼロ詰めしたもので、1.4648 Hzの表示格子がその精度を保証するわけではない。全体図の色上限−30 dBFS、拡大図−40 dBFSは異なるので、図をまたぐ色だけの比較をしない。

## 末尾警告の切り分け

固定の冒頭0–0.5秒と末尾14.5–15秒をそのまま使ったWelch推定では、両方とも約120 Hzに最も強い成分がある。80–160 Hzの帯域パワーは−79.959→−75.062 dB（基準1 FS²）、差＋4.898 dB。他の160–500 Hz、500–2000 Hz、2000–24000 Hz帯は概ね同等か低い。

独立解析でも11.2–12秒／12–13秒／14–15秒の全帯域RMSはそれぞれ−74.63／−74.61／−74.92 dBFSと、刺激後は高めの床が継続する所見だった。末尾警告は主にこの低周波成分の増加と整合し、残響が4秒で減衰し切らないと断定できない。120 Hz成分の発生源やDSP・環境との因果は未特定。

Welchは各0.5秒を16000点Hann窓×2区間、50%重複、detrendなしで推定し、bin間隔3 Hz、PSDは10log10のパワー密度で表示する。帯域積分はPSD×Δfの和で、窓重み付き推定量である。全0.5秒を直接使ったRMS差＋4.987 dBと＋4.898 dBが異なることは矛盾ではない。独立担当がNumPy FFTによる別計算で帯域パワーを再現した。

## 再現と次の一歩

[解析スクリプト](p5_4_acoustic_level_checks.py)でraw検査・原本識別・診断再計算・図・数値記録を生成する。依存は既存のNumPy／SciPy／Matplotlibだけで、製品コードや測定の既定値は変更しない。入力は展開した抜粋のrootで、完全session loaderへ渡さない。

```bash
MPLCONFIGDIR=/workspace/.cache/matplotlib .venv/bin/python docs/research/p5_4_acoustic_level_checks.py /workspace/analysis/p5-4-school-acoustic-level-01 docs/research/p5-4-school-acoustic-level-01
```

実行成功、独立した取得・波形・PSD検査、Ruff／format、図の目視を確認した。製品全テストは再実行していない。原ZIP・展開データのworkspace永続性は保証せず、利用者の原本と上記ハッシュから再現する。

次はORANGE CRUSH MINIの通常INPUTへ接続し、NUXと同じ保存実x（`school-acoustic-level-01/raw`の`r_000002`）で別名`school-acoustic-level-02`の単発レベル確認へ進む。[実機手順§2](../acoustic-validation.md)の入力gain・音量・送りの実行前条件を守り、NUXの01は保持する。機種交換だけで無歪みや十分なSNRを認定せず、02の結果を見て最終条件と新規校正を決める。
