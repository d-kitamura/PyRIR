# P5.4 — ORANGEの単発レベル確認02（索引・原波形確認）

確認日: 2026-11-18（Asia/Tokyo）。**02も原x/y・取得診断・WAVまで検査済み**。原波形からの診断再計算は保存値と厳密一致し、実励振も[NUXの01](p5-4-school-acoustic-level-01.md)とbit一致する。01／02ともresultは共有範囲外なので、完全sessionの保存整合検査とは区別する。以下は索引受領時と、その後の原波形検査を分けて記録する。

## 原本とユーザー申告

- [索引原本](p5-4-school-acoustic-level-02-session.json): 6,661 bytes、SHA-256 `6a447811014ca5167267f0dee4294ce1c39b788469fd0deb19a827275930a9b1`。添付`file_00000000f758820982d1a2d7b677bde5`をバイト列のまま保存した。
- session ID `1122dce6-b558-4f81-b9e0-7ee450542b55`、schema 1.2.0、作成`2026-11-17T23:42:18.485786Z`（日本時間08:42:18.485786）。案内した保存名は`school-acoustic-level-02`。
- ユーザーはORANGEで「エイリアシング歪のようなものは聞こえませんでした」、無音時に小さく「サー」と聞こえると申告した。聴感として記録し、折返し成分の不存在や雑音源を数値解析で確定した意味にはしない。
- 接続はURX44V LINE L→TS–TS→CRUSH MINIの通常INPUT→SM58→CH1として案内した。8Ω端子はspeaker出力で、URXをつながないよう案内済み。原波形検査後、利用者が以下の設定・距離を回答した。`setup=null`の原索引は変更せず、この実験記録に対応付ける。

| 音響経路へ戻す設定・配置 | 利用者の回答（2026-11-18） |
| --- | --- |
| ORANGE GAIN | 9時 |
| ORANGE VOLUME | 4時 |
| ORANGE SHAPE | 左回転いっぱい（0） |
| URX CH1 HA | 表示＋35のまま |
| URX LINE OUTフェーダー | 表示0のまま |
| SM58からスピーカー前面まで | 約27 cm、NUX時より約5 cm遠い |

ノブ位置を電気的gainへ換算せず、距離は概略値として保持する。NUXとの比較には配置の変化も含まれ、同一配置でのアンプ単独比較ではない。約27 cmを音響中心間の正確な距離やIR主ピークの期待遅延へ置き換えない。CH3／STEREOの現在値やDSP状態は今回の回答から補完しない。

## 索引の検査

重複キー・非有限値を拒否して読み込み、現行`_structure`、FSからdBへの算術、前後RMS比・注意判定、重複するlevel／warningの一致を独立担当と確認した。

記録上はcompleted／level_check、outcome completed、取得valid／complete、720,000標本＝15秒。クリップ候補・±1超過はともに0、DC候補false、先頭1024標本ゼロ。IR・校正選択・遅延解析はなく、failure null、reasons空。

measurement／acquisition／selection、出力レベル要約は01と完全一致。励振の参照先は01のraw bundle `000f2791-08c4-455e-b9b0-5e8f84a41022`、record `r_000002`と一致する。`origin=computed`と元の`processed_at`は保存来歴の継承で、02で再生成したという意味ではない。索引受領時には参照関係までを確認し、後に原NPYで実xのビット一致も確認した。

## 保存値の比較

いずれもデジタルFSを基準とするdB。ピーク・全録音RMS・前後固定窓RMSを区別する。

| 指標 | NUX 01 | ORANGE 02 | 02−01 |
| --- | ---: | ---: | ---: |
| 出力peak [dBFS] | −30.00000047 | −30.00000047 | 0 |
| 録音peak [dBFS] | −34.05864493 | −26.56255577 | ＋7.49608916 |
| 全録音15秒RMS [dBFS] | −47.71084798 | −41.52626482 | ＋6.18458316 |
| 冒頭0–0.5秒RMS [dBFS] | −79.81686508 | −81.80652389 | −1.98965881 |
| 末尾14.5–15秒RMS [dBFS] | −74.82969745 | −78.27104586 | −3.44134841 |
| 各回の末尾−冒頭RMS [dB] | ＋4.98716762 | ＋3.53547803 | — |

02の末尾／冒頭RMS比は1.5023596169で、固定注意値sqrt(2)を超え、`recording_tail_level_elevated`となる。末尾が01より低いことと、02の中で冒頭より高いことは両立する。

「02のRMSが低い」は前後の無音予定窓に限った比較である。全録音RMSはむしろ高い。全録音には無音・測定音・雑音・歪み等が混在し、前後窓も帯域別の情報を持たない。この差を厳密なSNRやアンプのノイズ性能の順位へ転用しない。設定・マイク配置・測定対象の周波数特性や音圧の違いもあり得る。

RMSは帯域の合計値で、聴感上のヒスの目立ち方とは同じ量ではない。索引受領時は「サー」という表現だけから高周波帯の増加や発生源を断定せず、後段の原波形比較で帯域差を調べた。

## 実施済みの共有操作

既存02のsessionとrawを1行でZIP化する。元データは変更せず、同名ZIPを上書きする`-Force`は付けない。

```powershell
Compress-Archive -Path .\school-acoustic-level-02\session.json,.\school-acoustic-level-02\raw -DestinationPath .\school-acoustic-level-02-raw.zip
```

ZIPを共有し、raw loader・実xのビット一致・品質診断の再計算・取得診断・時間周波数・前後PSDを確認する。resultを省いた抜粋なので完全session検査とは区別し、手元の全フォルダーは保持する。設定や波形を変えて再取得する前に今回の記録を調べ、レベル・雑音の適否を判断する。自動ゲイン、雑音除去、帯域縮小、末尾警告の閾値緩和は加えない。最終条件と新規校正5回はまだ未確定／未実施。

## 原波形ZIPの検査

受領ZIPは8,060,705 bytes、SHA-256 `f2ed6d2add404ace5f76c1a7f5dfa369a923d43dba0a98fbdbbeafa85fc640d7`、6ファイル、展開時12,108,529 bytes。パス逸脱・重複・symlink・容量を確認して展開した。ZIPのsessionは先の原本とバイト一致した。

- `load_bundle`は警告なく成功。bundle／record ID、索引構造、rawと励振・設定・取得snapshotの関係を照合した。
- 原x/yからの入力・出力レベルと全品質診断は、索引へ保存した値と厳密一致。WAV2本も48 kHz／float32で対応NPYのbitと一致した。
- 01／02の実xはfloat32・720,000標本で全bit一致。02録音NPYファイルのSHA-256は`d7e99195c19b6a3d85dc8fd9e5afd78eeffd19711e56d0a0256c635716442fab`、励振NPYは01と同じ`6989e0699f39a9f44d77658217bf421ff17cd66c6c1c609c7d50ae6cdb2f0287`。raw manifestは`f1b05e31a718fe5ef34c375ceb560d3774eee92716d283d708a92404aaf799a0`。
- callbackは1,407回×512フレーム、最終回は128標本を取得・提出。sequence／sample／captured／submitted counterは連続し、flags／errors／reasonsは空。全720,000標本を保持している。
- ADC／DACのAPI時刻不連続は各1,406遷移。開始sequence 1→2の差は42 ms、ほかは9–13 ms。冒頭1,024連続ゼロを保持し、これらを欠損・clock driftの認定や機種固有補正値にしない。result未受領なので完全sessionの検証とは区別する。

## 雑音と終盤の比較

[全体比較図](p5-4-school-acoustic-level-02/overview-comparison.png)、[終盤比較図](p5-4-school-acoustic-level-02/late-sweep-comparison.png)、[前後PSD比較図](p5-4-school-acoustic-level-02/noise-psd-comparison.png)、[数値・原本識別](p5-4-school-acoustic-level-02/comparison-metrics.json)を保存した。STFTは両試行とも2048点periodic Hann・hop256点・境界paddingなし・detrendなし、同じ色尺度−110〜−30 dBFSで表示する。23.4375 HzのFFT格子と窓の分解能を同一視せず、音圧の正規化や時間整列は行わない。

同じ原時間座標・原振幅・STFT窓・色尺度で比較すると、ORANGEではNUXに見えた多数の目立つ下降・折返し帯は、今回の表示範囲では見当たらない。ユーザーの聴感と整合するが、全てのalias成分の不存在や完全な線形性を保証するものではない。上昇する高調波は残っている。アンプの設定・スピーカー・マイク位置等も含む観測で、機器単独のTHDやノイズ性能の順位は付けない。

冒頭0–0.5秒／末尾14.5–15秒の同じ窓を、16000点periodic Hann、50%重複、detrendなし、片側Welch PSDで調べた。各窓を2区間で平均し、周波数binは3 Hz。以下はPSDを帯域積分したパワーレベル（基準1 FS²）で、全0.5秒の直接RMSと同じ推定量ではない。

| 帯域・窓 | NUX 01 [dB] | ORANGE 02 [dB] | 02−01 [dB] |
| --- | ---: | ---: | ---: |
| 80–160 Hz・冒頭 | −79.959 | −89.172 | −9.213 |
| 80–160 Hz・末尾 | −75.062 | −81.312 | −6.251 |
| 2–24 kHz・冒頭 | −97.611 | −90.208 | ＋7.403 |
| 2–24 kHz・末尾 | −97.603 | −89.969 | ＋7.634 |

総RMSが低くても、ORANGEでは高域の帯域パワーが約7–8 dB高い。これは「サー」という聴感と整合し得る帯域差であり、発生源をアンプ単独へ特定した意味ではない。

ORANGEの前窓PSDで最大のbinは18 Hz、末尾は120 Hzで、両方とも120 Hzが支配的とは扱わない。02内の前後比較では80–160 Hz帯が約7.860 dB、0–80 Hz帯も約2.265 dB増加する。一方2–24 kHz帯は約0.238 dBの変化に留まる。したがって、全窓RMSが末尾で＋3.535 dBとなる警告と、高域のヒスが01より強いという比較を混同しない。末尾警告は低域変化と整合し、後無音が足りないとは断定できない。低域・高域とも発生源は未特定。

帯域値は別担当のWelch計算と、rootによるNumPy FFTで窓・片側係数・PSD正規化を独立に組んだ計算で再現した。原波形の平均除去・整列・ピーク正規化・雑音除去は行わない。

### 再現

[比較スクリプト](p5_4_acoustic_comparison.py)は両rawの検査、実x/config一致、図と数値出力、処理前後の入力ファイルハッシュ不変を確認する。NUX固有の折返しモデルをORANGEへ当てはめる処理は含まない。帯域は下端を含み上端を含まない規約で、最終帯域だけNyquistを含む。01単独解析との極小の値の差はこの終端規約によるもので、丸めた表の値は一致する。

```bash
MPLCONFIGDIR=/workspace/.cache/matplotlib .venv/bin/python docs/research/p5_4_acoustic_comparison.py /workspace/analysis/p5-4-school-acoustic-level-01 /workspace/analysis/p5-4-school-acoustic-level-02 docs/research/p5-4-school-acoustic-level-02
```

既存のNumPy／SciPy／Matplotlibで実データ実行、Ruff／format、図の目視を確認した。原ZIPと展開先はworkspaceに保持し、Gitには報告・再現コード・派生図・数値を記録する。workspaceの永続性は保証せず、利用者の原本と上記ハッシュから再現する。製品コードの変更がないため全製品テストは再実行していない。

## 現在の次の一歩

今回のレベル確認と原データ検査を踏まえ、ORANGE構成でP5.4の新しい事前校正の準備へ進む案とする。これはSNR・線形性・研究精度の合格判定ではなく、今回の機能フローを確かめる次の段階である。雑音対策や追加レベル試行を無制限に前提化せず、既存の警告を保持する。

音響条件へ戻す設定は上表に記録した。次は[実機手順§3](../acoustic-validation.md)の音を出さない配線準備。アンプの音量を下げて電源を切り、配置を保ったままLINE Lと入力1からアンプ／マイクのケーブルを外す。48V OFF・CH1の送りOFFを確認し、HA表示−8に下げてから、前回使用したTRS–XLRケーブルでURX LINE L→入力1を接続する。音響用HA＋35とは別設定として扱う。

配線完了の申告後に電気経路の8項目setupを準備する。現時点では新たな配線・設定の実施、新規校正5回・音響本測定は未確認。校正後は上表の音響設定へ戻し、入力gain等の経路差を隠さず記録する。既存の事前5回・暫定校正方針は維持する。
