# P5.4 — 初回音響レベル確認01（NUX）の索引確認

確認日: 2026-11-18（Asia/Tokyo）。**session索引だけを受領した段階**。原録音・実励振のNPY、raw／resultのmanifestはまだ未受領で、完全sessionの読込みや波形からの診断再計算は未実施。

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

標本数と秒数、FSからdBへの変換、前後RMS比と注意値sqrt(2)との比較、重複するレベル要約の一致を確認した。独立担当も重複キー・非有限値を拒否したJSON読込みと現行`_structure`による索引構造を検査した。これは参照bundleの存在・ハッシュ・波形を確認した意味ではない。

録音側にデジタルクリップ候補がなくても、アンプの入力段・非線形処理・スピーカー等が無歪みとは言えない。末尾警告は固定窓の相対比較であり、残響、エフェクト、背景音や操作音等の原因を分類しない。今回の聴感上の歪みと同じ原因と断定せず、SNRや尾部収録十分の合否へ読み替えない。

## アンプの仕様と現象の扱い

NUXの[MKII公式製品ページ](https://nuxaudio.com/product/mightylitebtmkii/)と[英語マニュアル](https://nux.cherubtechnology.com/download/Manual/Amps/Electric_Guitar_Amplifiers/MightyLiteBTMKII/NUX_MightyLiteBTMKII_UserManual_English.pdf)を独立担当が取得して確認した。初代Mighty Lite BTとは区別する。

- マニュアル印刷pp3–4: amp modelling、cabinet IR、GATE／EFX／AMP／IR／MOD／DLY／RVBの7処理ブロック。MightyAmp／MightyEditorで編集する仕様。
- 印刷p11: GAINはAMP MODELのgain、VOLUMEはAMP MODELのmaster、RVB／DLYノブは各mix level。GAINノブを下げたことだけで、入力ADCより前の過大入力を防げたとは断定しない。プリセット名や一部ノブ位置から全ブロックOFFとも判断しない。
- 印刷p18: メーカー公称48 kHz／32-bit、System Latency 1.42 ms。全内部段の実レート、oversampling、alias抑制、実使用時の遅延を今回実証した数値ではない。

非線形処理で生じた高調波が、その処理段の有効な帯域・サンプルレートに応じて折り返す可能性はある。しかし耳での印象と索引統計だけでは、aliasing、その他の歪み、変調やエフェクト、取得側の問題を区別できない。原x/yの時間周波数分布を確認する。DSPの存在だけをエラーとも扱わず、DSPの遅延・フィルタも測定経路に含まれる。非線形／時変の成分を、逆畳込みだけで線形時不変IRとして認定しない。

## 次の操作

設定を変えて再録再する前に、このNUXの結果を保持し、既存ファイルだけを次の1行でZIPにまとめる。原ファイルは変更せず、同名ZIPを上書きする`-Force`は付けない。

```powershell
Compress-Archive -Path .\school-acoustic-level-01\session.json,.\school-acoustic-level-01\raw -DestinationPath .\school-acoustic-level-01-raw.zip
```

ZIPを共有し、rawの実励振・原録音・取得診断を検査する。rawのx/y NPY payloadは計5.76 MB、WAV込みでも概算11.52 MB＋metadataで、今回の共有範囲として扱いやすい。resultを省いた抜粋であり、完全session loaderを通した検証とは区別する。ユーザーPCではresultを含む元フォルダー一式を保持する。

ユーザーは別の候補としてORANGE CRUSH MINIを提案した。機器を替える場合はNUXの01を上書きせず、別条件の02として低出力の単発レベル確認から始める。8Ω表記の端子は外部スピーカー用の出力であり、URXのLINE OUTを挿す入力ではない。接続候補は通常のINPUT。変更後の励振条件・機器設定を固めてから新しい事前校正へ進み、NUXの聴感報告をORANGEの実測結果へ転用しない。現時点では交換実施・ORANGEの結果は未確認。

Orangeの公式サイトは今回Cloudflare challengeのHTTP403、国内サイトはHTTP503で本文を取得できなかった。これは環境の通信許可を変更する問題とは扱わない。代わりに[Thomannの商品説明](https://www.thomann.de/intl/orange_crush_mini.htm)の「External speaker output」と[背面写真](https://thumbs.static-thomann.de/thumb/padthumb600x600/pics/bdb/_42/423168/12882427_800.jpg)の「SPEAKER 8Ω」を照合した。写真にOUTPUTと印字されていると誤記せず、説明と組み合わせて出力端子と確認した。アナログ回路のみ／DSPなし／AUXの完全bypassは今回未確認で、交換により歪みが解消するとは保証しない。
