# PyRIR の作業を継続するエージェントへ

## 開始時に読むもの

1. `docs/status.md` で現在地と直近の未完了作業を確認する。
2. `docs/decisions.md` で確定事項と未回答事項を区別する。
3. `docs/roadmap.md` と `docs/project-brief.md` を読む。
4. 理論・測定を変更する際は `docs/validation-plan.md` と `docs/references.md`、関連する要求履歴を読む。

## 作業範囲と履歴

- ユーザーは段階的な開発と人間によるレビューを希望している。一度の依頼で未依頼の後続工程まで実装しない。
- 一つの論点・成果物を小さな変更にする。依頼された範囲は検証と記録まで完了させる。
- 新しい要求・回答を `docs/history/` に日付付きで保存する。ユーザー原文とエージェントの解釈を区別し、原文の誤りも黙って修正しない。機密情報は保存しない。
- 意思決定には ID、状態、根拠、影響工程を付ける。未回答の推奨案を承認済みにしない。変更時は以前の決定と変更理由を残す。
- D013–D018 は各工程で具体案・選択肢・推奨理由・影響を提示し、ユーザーが判断できる状態にする。技術的な根拠はエージェントが調べ、方式名だけの選択を任せない。
- D023: 設定の追加・変更・削除と同じ変更で`docs/parameter-guide.md`を更新する。意味・単位・既定値と根拠・範囲・決め方・測定への影響・大小の注意・関連設定・出典と検証状態を記載し、選択式は大小非該当と選択による違いを説明する。未定や機器依存を推測で埋めない。実装後はコードの既定値・検証条件とCLI/API/GUIヘルプの一致も確認する。
- パラメータ説明は将来のヘルプ画面の共通原稿として維持する。利用者設定・詳細設定・内部自動値・固定方針・将来候補を区別する。D023はGUI先行実装の依頼ではなく、具体配置・ライブラリはD017/P7で決める。
- 各作業の終わりに現在地、実施した検証、失敗・未実施・制約、次の一歩を更新する。
- GitHub への直接コミット・プッシュは 2026-11-10 にユーザーが許可済み。通常は小さなコミットで `main` を使用する。履歴の強制書き換えはしない。
- クラウドの既存チェックアウトを使う。明示依頼がない限り worktree を作らない。

## 実装と説明

- 最初は対数スイープ、1入力・1出力、Python API＋CLI。測定コアを GUI・機器固有設定から分離する。Windows 11 が対象。
- マイクやスピーカーの特定機種に依存させない。入力と出力のクロック、host API、欠損などのソフトウェア上の制約は明記する。
- D010: 初期は相対応答。機材・設定・SNR の確保は利用者が担う。録音のクリッピング候補は警告し、SNR をソフトが保証する要件にしない。
- D011: 同一インターフェース・同一ドライバ・共通サンプルクロックの録再のみを対象とする。非同期の別デバイス対応やクロック差補償は対象外。以前の拡張案を復活させない。
- D019: 利用者向けの電気的ループバック遅延測定を実装対象とする。システム往復遅延と音響測定の総遅延を分け、設定・反復ばらつき・補正の限界と原データを保持する。
- P1.4は`docs/latency-spec.md`を参照する。指定範囲のIR主ピーク近傍の分数補間、配列基準の往復値、API報告時刻を区別し、全長zを動かさず時間座標を補正する。D016-Aは事前5回のみ・暫定補正、D016-Bは主ピーク指標をユーザー選択済み。事後5回を初期の通常手順へ復活させない。反復範囲≤0.1標本は観測安定性の工学的目標であり、絶対精度・直接音到来・各音響試行の開始原点一致を保証しない。
- NumPy/SciPy を数値処理の第一候補にする。専門ライブラリを増やす前に必要性、保守状況、ライセンス、代替案を説明する。
- 読みやすさを優先し、意味のある名前、小さな関数、型、明示的な単位・配列形状を使う。
- 識別子は英語、説明・重要なコメントは日本語を基本案とする。コメントは式の出典、前提、正規化、符号、時間基準、採用理由、限界を中心に充実させる。
- 信号処理の式、離散化、検証期待値を説明できる状態にしてから実装する。同じ処理で作った期待値だけを根拠にしない。
- D020: 計算量より、定義したモデル・有限帯域・時間基準等に整合するディジタル計算を優先する。P1.2 で実励振から設計する正則化付き有限 FIR＋完全な線形畳み込みを初期基準に選定した。`docs/sweep-inverse-spec.md` の尺度・既知オフセット・実効カーネルの規約を使い、設計グリッドの一致だけを精度保証にしない。
- D021: 可能な限り複数文献と独立導出を照合し、合理的な根拠があれば誤記と判断して修正式で進めてよい。原記載・判断理由・採用式・検証を残し、正式な訂正文の存在を必須条件にしない。
- 生録音と励振信号を保持し、窓処理・整列・補正後のデータと区別する。失敗した測定を黙って成功扱いしない。
- 論文・規格の候補、本文確認、式の確認、実装への採用、検証済みを区別する。未読の資料を読了と記載しない。
- D022: R03 の本文残件は、ユーザー提供の著者稿を照合して解消し、P1.1 の文献確認範囲を完了した。`docs/research/p1-1-novak-notes.md` で版・確認箇所・限界を確認する。既存の P1.2 は通常の ESS と実励振から設計する有限逆 FIR を維持し、SSS の高調波測定機能を自動的に追加しない。
- R03の解析逆特性は停留位相近似であり、有限長・フェード済みの離散波形の厳密な逆数と同一視しない。式(A.17)のDC論点はD021/D015に記録。D015-Bは自動補正なし・診断表示をユーザーが承認済み。任意の補正は原録音と区別する派生解析として扱う。
- D015-A/Bは2026-11-10に両推奨案をユーザーが承認し、P1.3の仕様定義・限定確認を完了。48 kHz、20–20000 Hz、スイープ10秒＋前1秒＋後4秒、公称−20 dBFS、前後各10 msフェード、1回が変更可能な既定値。`docs/measurement-spec.md`、`docs/numerical-acceptance.md`と`docs/audio-support-matrix.md`を参照する。数値の標本評価・Windows実機・製品の合格を混同せず、未達時に精度を黙って緩めない。
- MathWorks公開資料のGUI例と公開APIの既定値を混ぜない。R2026bのsweeptoneはSSS条件で長さを調整するが、PyRIRの通常ESSへ自動転用しない。確認値・版・未確認値は`docs/research/p1-3-matlab-reference.md`を参照する。
- 数値試験、OS 上の起動、実機録再、音響測定、配布物試験を別々に報告する。クラウドでの成功を Windows 実機成功としない。
- 研究用途の信頼性を無条件に保証しない。適用条件と許容誤差を事前に定義する。

## 独立実装と配布

- MATLAB 等の非公開コード、デコンパイル結果、固有画像・アイコン・文言を利用しない。公開機能は要件の参考、数式は公開文献を根拠とする。
- 公開論文・OSS もライセンスや引用条件を確認する。依存ライブラリや比較対象の出典を記録する。
- 権利侵害の有無を一律に断定しない。法域・契約・特許等の評価と、プロジェクトが採る独立実装方針を分ける。
- D012: 当面は個人・研究室内利用。リポジトリの公開設定を変更しない。独立実装・出典・依存の利用条件は確認するが、網羅的な法務調査を初期開発の前提にしない。
- GUI ライブラリ、署名・インストーラは未決定。公開配布用の LICENSE は勝手に選ばず、公開・外部配布への方針変更時に検討する。

## 現在のツール

P2.1以降はリポジトリの`.venv`を使用する。導入・lock更新は`docs/dependencies.md`、設定と配列の規約は`docs/software-foundation.md`を参照する。`pyproject.toml`を変更したらuv 0.13.5で必要なlockを再生成し、版とハッシュをレビューする。
クラウドではキャッシュを`PIP_CACHE_DIR=/workspace/.cache/pip`、`UV_CACHE_DIR=/workspace/.cache/uv`等の書込み可能な場所へ向ける。既存の`/workspace/.venvs/pyrir`は初期ツール用の履歴で、現在のアプリ環境とは区別する。環境設定の変更・Publishは不要。
通常は`.venv/bin/python -m pytest`、`-m ruff check src tests`、`-m ruff format --check src tests`で確認する。CIはwheelをビルド・導入して同じテストを実行する。CIのWindows Server成功をWindows 11実機の録再・遅延成功としない。
`docs/research/p1_2_*_checks.py`、`p1_3_*.py`、`p1_4_delay_checks.py`はP1の数式確認用で、製品実装とは別。無関係な変更で大規模プローブを再実行せず、変更に対応する試験を選ぶ。P1当時の実行環境・結果は各確認記録に保持する。
P2.3の有限逆FIR設計・全長IR推定まで実装し、D025と`docs/inverse-estimation.md`へAPI・尺度・基準・資源制約を記録した。数値基準は固定し、M/2M・8M/16M・直接DTFTをすべて確認する。絶対正則化偏りの超過と格子細分化差の超過を混同しない。予定Nyを明示し、適用時の実Nyでも予算を確認する。96 kHzと30秒の既定変更例は4 GiBで設計未完了と記録しており、勝手な精度緩和・予算増額で成功扱いしない。
P2.4は`docs/response-analysis.md`とD026を参照する。整数ラグの切出し・対称Tukey窓は既定で全長・矩形。派生列は原IRを保持し、元の時間原点で周波数応答を評価する。窓で変わった応答へ元の逆設計の合格を引き継がない。dBは基準1、零は−∞、位相未定義はNaN。表示だけのdB下限を解析値へ適用しない。Matplotlibは任意のplot依存で、数値コアからimportしない。描画時のクラウドキャッシュは`MPLCONFIGDIR=/workspace/.cache/matplotlib`、`XDG_CACHE_HOME=/workspace/.cache`等を使う。
P2.5はD027と`docs/delay-estimation.md`を参照する。遅延は全長IRの指定範囲の離散絶対主ピーク近傍、全係数の有限sinc補間。推定未確定はNoneと理由を保持する。校正の全有効値を集計し外れ値を除かず、事前5回・範囲≤0.1標本でも暫定。構成・取得状態は呼出し側の宣言で、実機検証ではない。取得無効/不明・クリップ候補・未確定回の除外理由を残す。音響側だけの探索範囲変更は許し、ブロック・構成・実x/q等を照合する。補正は時間と位相へ明示適用し、原IRを動かさず負の残差も保持する。
P3.1はD028と`docs/storage-spec.md`、`docs/storage-field-map.md`を参照する。JSON＋NPYを正本とし、型・符号付き零・正当な非有限表示値・全失敗試行・共有参照を保持する。WAVは任意書出しであり、非整数fs・複素数・maskを黙って変換しない。取得時dtype・日時・処理時版が不明なら推測で埋めない。新しい保存先だけを許し、同名競合でも既存物を変えない。保存往復のビット保持と再解析の数値許容差を分ける。P29–P33はP3.2の`pyrir.storage`へ対応し、P33の②だけ未実装。旧P34はP33の②へ統合済みでIDを再利用しない。②の数値方式・保存拡張は別小工程で具体化する。形式例と標準ライブラリの限定確認を、製品の保存・復元成功と混同しない。
2026-11-11（Asia/Tokyo）のユーザー提案を採用し、交換用WAVは既定onのfloat32（offも可）へ変更した。元dtype保持・既定offの旧案を復活させない。WAVだけを最近接・偶数丸めし、元配列参照・型・最大絶対差・変更／零丸め／subnormal件数を記録する。正本NPYは不変。float32の振幅表現範囲と有効精度／SNRを混同せず、変換後非有限は拒否する。D029承認済み。WAVだけが失敗しても、正本・診断manifest・完成公開を安全に完了できれば正本保存成功＋警告とする。artifactの成功／失敗／未実施を記録し、正本自体の失敗は成功扱いしない。ユーザー原文は`docs/history/2026-11-11.md`。
D030/D031はユーザー訂正済み。全長NPY正本を保持し、IRごとのWAVはP33の選んだ1種類のみ（全長既定／①既知Dだけ除去z[D:]／②D＋事前ループバック校正遅延を除去）。全長WAVと処理WAVの自動併存を復活させない。P30は全体WAV on/off、旧P34はP33の②へ統合済み。励振・録音・他IRのWAVは別record。②は未計測なら選択不可で「このオプション選択はI/O遅延の事前測定が必要です」と表示し、未選択・不適合・未実装も理由を示す。APIでも条件を検査し無断fallbackをしない。主ピーク整列・伝搬遅延の意図的除去・前無音の二重控除はしない。P3.2は全長と①、②は採用済み機能として分数時刻移動・端点・負時刻・誤差を別小工程で定義・検証する。現行の座標／位相補正を波形移動と混同しない。ヘルプはユーザー指定文を使用し「利用用」を用いず、原文の「遅延遅延」だけ重複修正として履歴に記録した。
基盤はD013/D014、励振はD024、D015-A/B・D016-A/Bは回答反映済み。結果は`docs/status.md`と関連する確認記録を参照する。P3.2の保存・復元は実装済み。P3.3・P4.1・P4.2はその後の別依頼で実装した。P4.3は末尾に記載する限定構成の実機検証を完了した。P4.4の校正API／CLIはその後の別依頼で実装した。新コマンドは今回構成の機能フロー確認を完了し（末尾参照）、P4全体の物理精度・再利用条件等の評価は残る。後続工程を先行実装しない。

P3.2はD032・`docs/storage.md`を参照する。`save_bundle/load_bundle`は明示rootの全親・失敗・共有参照と正本配列を復元する。取得情報は`Recording`と`recording_sources`の明示関係で渡し、値だけで異なる録音を統合しない。取得時dtype・日時・処理時版を推測しない。loaderは軽量整合式だけ検査し、逆設計・FFT・主ピーク推定を再実行しない。保存ビット一致と検査式の丸め許容差を区別する。16 MiB manifest・深さ32、NPYヘッダー4096 byte、2×固有配列payloadの読込予算を使う。完成公開はLinuxのRENAME_NOREPLACEとWindowsのos.renameで競合を拒否し、存在確認後の置換へfallbackしない。専用一時保存の残骸を完成品として読まない。実機・ネットワーク共有・電源断耐久性はソフトウェア試験と別。WAVの全長／①を実装し、②は理由付き選択不可、APIで要求されてもWAV失敗診断として記録して別形式へ代替しない。

P3.3はD033・`docs/reanalysis.md`を参照する。`reanalyze`はrecord IDとq再利用／再設計を明示し、設定の未指定値は保存値を継承する。再設計は保存実float32 x・元測定条件・予定Nyを使う。`AnalysisRun`のschema1.1で操作・比較・失敗を残し、1.0も読める。派生保存は全旧record・取得情報・共有参照を保持する。校正自体の再解析は全試行を再集計し版を増やすが、補正結果の再解析は選択した既存校正の適合性を検査する。未確定の選択ピークは失敗、校正集計の完了と取得成功は別。比較には一般的な一律合否を付けず、保存bit一致と数値再計算誤差を分ける。CLIはinspect/reanalyze、終了値0/1/2/3の意味はガイドを参照。P4.1はその後の別依頼で具体化した。

P4.1はD034・`docs/audio-devices.md`を参照する。sounddevice0.5.6を任意audio依存に分離し、通常importでPortAudioを初期化しない。devices/checkで保存一覧と明示ID/chを照合する。IDは0始まり、選択chは1始まり。ASIOは同じentry・各1アプリchとselector、非ASIOは選択chまでのstream ch数を区別する。WASAPIの共有／排他は明示、auto_convertはFalse。共通クロックは利用者申告とし、APIから認定しない。probeは明示時だけconstructor→finally closeで行い、with Streamやstart/read/writeを使わない。個別対応・open・実録再は別。ASIOの現在環境変数・既知import時要求・列挙可用性を分け、既存backendをreloadしない。診断JSONを正本測定bundleや実機成功へ読み替えない。追加設定P37–P42、依存lock・実機候補の状態を維持し、ユーザーの初代Volt 4／Windows 11／ASIO／入力1出力1／48 kHz／float32で一覧・個別形式・未開始open／closeまで確認済み。記録は`docs/research/p4-1-volt4-checks.md`。実録再・物理同期・実測遅延は未検証で、取得層はその後P4.2で実装した。


P4.2はD035・`docs/acquisition.md`を参照。`acquire`は準備済みStoredExcitationを1回だけ録再し、`audio acquire`は既存bundleの励振IDを明示して原録音を保存する。所定長・CallbackStop後のfinished／非active・stop／close成功でvalid、キャンセル・欠損・未完了・cleanup失敗は部分列と理由を返す。callbackでFFT・保存・ログを行わず、計画出力と提出数・DAC再生完了を区別。prime/never_drop_inputはFalse固定、ignore_errors=False。時刻不明だけでは音声を無効にしない。詳細診断はRecording.acquisition.flagsの`pyrir_acquisition_v1` JSON文字列へ保持し、loaderは文字列snapshotとして復元する。P43–P48の設定、16N+4096Cの管理領域見積りとmanifest16MiB予算を維持。native呼出しの強制タイムアウトを保証しない。P4.2完了時は実録再未検証だった。後続の実機結果は以下のP4.3へ区別して記録する。取得・IR・校正の接続は、その後のP4.4で別に実装した。

### P4.3の経過（最新状態は末尾）

P4.3は2026-11-12に着手し、D036・`docs/urx44v-first-run.md`・`docs/research/p4-3-loopback-protocol.md`を参照。学校のWindows 11＋YAMAHA URX44Vで新しい一覧取得から進めた。Volt 4の番号・実績を流用しない。単発15秒を確認後に同条件5回、長時間連続取得はcallback容量・manifest・メモリの条件を事前定義し、独立反復で代替しない。着手時は実機結果待ちだった。この着手時点では利用者向け校正P4.4は未実装。着手時の要求と回答は`docs/history/2026-11-12.md`、学校での実施経過は`docs/history/2026-11-17.md`へ記録する。

2026-11-17に学校のURX44Vの一覧01とASIO画面を受領。driver v2.1.11／Standard／512 Samples、一覧時点のhost API 2／device 28／12入出力／44.1 kHzを確認。ユーザーが48 kHzへ手動変更し、一覧02でもASIO 2／28を再確認した。ASIO報告既定値は44.1 kHzのままだが、48 kHz形式照会・未開始open／closeに成功した。ユーザーは当初PHONES 1を希望したが、分岐なし・TRS→XLRありと回答してLINEを提案。今回の電気的検証はOUTPUT LINE L→入力1 XLRに整理した。スピーカー・ヘッドホンは不要。この段階では配線前にCH1 INPUT・CH SETTING・Output Patch ANALOGの現状確認を案内した。将来PHONESを使う場合は別経路として検証する。詳細は`docs/research/p4-3-urx44v-checks.md`、原文は`docs/history/2026-11-17.md`。この準備段階では実録再は未検証だった。

ユーザーがCH1のHAを約−3.2まで下げないとメーターが振り切れると報告。実経路・波形は未確認。`docs/urx44v-first-run.md`§9でケーブルを外し、CH1 SEND TOとSTEREO SEND FROMを切って確認する手順を案内した。この時点ではSEND FROM画面・解消結果待ちだった。ゲインを下げただけで測定可とせず、未確認のUSB再生CHや戻り経路を有効にして再接続しない。

その後ユーザーはCH1／STEREOをONのままCH1の全SEND TOをOFFにし、STEREO側のCH1 SEND FROMも連動してOFFと回答。直接の送りoffの申告として保持し、実波形・全経路の検証とはしない。写真の再提出を必須にせず`docs/urx44v-first-run.md`§10のCH3/4=USB DAW1/2・CH3だけSTEREO送り、低い固定HA、15秒1回の準備／取得／ZIP共有を案内した。この案内後にschool-loopback-01.zipとHA値の確認へ進んだ。製品・依存変更なし。

初回取得: school-loopback-01.zipを受領し、初回15秒のWindows 11/URX44V/48k/ASIO1/1録再・保存と全長IR解析を確認。`docs/research/p4-3-school-loopback-01.md`へハッシュ・再現コード・図・数値を記録。valid/complete720000標本、peak−22.722dBFS、主ピーク1623.488326標本=33.822673ms。HA表示−8はMIC入力の最小−8dBと整合。API時刻の全1406遷移に不連続、開始seq1→2に42ms間隔、冒頭1024標本ゼロを保持する。原因未確定で、音声欠損・クロックドリフトや補正値へ読み替えない。この時点では残り4回を案内した。PowerShellは各ブロック1行で案内し、行末にバックスラッシュを付けない。原ZIPと派生bundleはworkspace保持、再利用環境の永続性を保証しない。

### 60秒取得時点: 2026-11-17、計画版0.23

`school-loopback-01`〜`05`の15秒×5回を受領し、原データの保存・全長IR解析を完了。全回valid/complete、720000標本、callbackの連番・標本カウンタは連続、欠損通知・クリップ候補なし。全10本の励振／録音WAVは対応NPYとビット一致。実x・測定設定・選択ASIO記述は全回一致し、stream IDは各回異なる。主ピーク遅延の中央値1623.4883294290205標本=33.82267352977126ms、全範囲1.1786635923272115e−5標本、標本標準偏差4.777418606913628e−6標本。観測安定性目標の全範囲≤0.1標本を満たすが、絶対精度や将来の音響測定・校正値の有効性を保証しない。数値・図・原本識別は`docs/research/p4-3-school-loopback-repeats.md`を参照。

01は一覧02を参照。初回後にWindows既定出力等が変わり一覧照合で停止した履歴を保持する。一覧03と初回のASIO host2／device28は全項目一致し、02〜05は同じ一覧03で成功した。全環境が不変だったとは書かない。全回の前無音内に冒頭1024標本ゼロ、API時刻に同様の不連続がある。開始時の原因は未確定で、波形移動・時刻補正をしない。機器設定HA−8・物理配線・DSP経路の申告と、ソフトウェア診断で確認できた範囲を区別する。

続く`school-loopback-long-01`で60秒単一stream取得・原データの保存を確認した。前1秒＋スイープ55秒＋後4秒、48kHz、公称−20dBFS、blocksize0／latency high、診断容量10000・管理予算256MiB。2,880,000標本、全5625 callback×512標本、valid/complete、連番・標本カウンタ連続、欠損通知・クリップ候補なし。録音peak−22.719192dBFS。15秒反復時から測定設定の変更はsweep_duration10→55秒のみで、選択ASIO・取得設定・一覧fingerprintは反復02〜05と一致。今回だけの`--no-wav`を維持し、製品のWAV既定onは変えない。冒頭1024標本ゼロ・API時刻の不連続は原因未確定として保持する。詳細は`docs/research/p4-3-school-loopback-long-01.md`。55秒励振の逆設計・IR・遅延は未評価で、15秒×5回の遅延を流用しない。

保存正本のハッシュ・ビット保持と、別環境で同条件の励振を再生成した値の比較は別の検査として扱う。再生成の差は上記60秒結果へ記録し、保存された実xを置換しない。

60秒取得時点では、次の試験を`docs/urx44v-first-run.md`§15の中断・部分保存と新規Pythonプロセスでの15秒取得とした。その時点では中断・再開は未実施でP4.3全体は未完了だった。その後の実機結果は以下へ分けて保持し、60秒の成功だけで中断・再開を確認したとは扱わない。

### P4.3完了時: 2026-11-17、計画版0.24

`school-loopback-cancel-reopen-01.zip`を受領し、Ctrl+Cによる中断・部分保存と、その後の新規15秒取得を確認した。中断は538112標本（11.2106667秒）、invalid/partial、outcome cancelled、理由keyboard_interruptのみ、取得・後始末エラーなし。別streamの再取得は720000標本、valid/complete、正常終了・保存。原録音・全長励振・診断を保持し、中断回を有効測定や校正値にしない。両試行のWAV offは共有用の指定で、製品既定onは変更していない。

再取得のIR・遅延比較、原本識別と検査結果は`docs/research/p4-3-school-loopback-cancel-reopen-01.md`を参照する。既存5回の反復群へ再取得を追加しない。15秒×5回、60秒連続、中断・部分保存・新規取得という予定項目がそろい、学校Windows 11＋URX44V／ASIO／入力1出力1／48 kHz／driver 512標本／今回のLINE→INPUT 1経路でP4.3を完了した。

冒頭1024標本ゼロとAPI時刻の原因は未確定。時刻補正や波形移動をせず、欠損通知なしを物理的欠損不存在の証明にしない。55秒励振の逆設計・IR・遅延、同じopen内のstop/start、物理切断・USB再接続・再起動、別設定・別機器の実機成功は未評価。物理配線・ゲイン・DSP経路のユーザー申告と、保存診断で確認した範囲を区別する。

このP4.3完了時点では、次の依頼対象をP4.4の利用者向けループバック校正API／CLIとした。追加の実機操作を求めず、事前5回・暫定校正・主ピーク指標を維持して再利用条件を別途検証する方針だった。その後のP4.4実装は以下へ分けて記録する。

### P4.4実装時: 2026-11-17、計画版0.25

P4.4はD037・`docs/loopback-calibration.md`を参照する。`pyrir.loopback.run_loopback`と`audio calibrate`で、既定の事前5回を独立openで取得し、各回の原録音を保存した後に全長IR・主ピーク遅延・暫定校正を計算する。数値基準・既定の測定信号・依存版は変更しない。実装時点では新コマンドのWindows 11実機確認は未実施だった。P4.3の実績や保存済み録音のオフライン再使用を、新しい録再成功へ転用しない。後続の実機索引確認は末尾を参照。

`LoopbackSetup`はdriver／driver_version／driver_buffer／input_mode／input_gain／output_gain／dsp／connection_idの8項目を必須の非空文字列として受け取る。自動照会できない値を推測しない。利用者が明示した「不明」は記録できるが、設定一致・校正の再利用性の証明にはならない。比較用contextは選択した構成・実設定と申告を分けて構成し、stream ID・時刻・callback回数を設定同一性へ混ぜない。`restart_verified=False`を維持し、別接続・再起動・再接続・設定変更後は新しい校正を作る。P49/P50と関連設定の説明を維持する。

新規セッションの`session.json`は索引で、`trial-NNN`と最終`result`が既存JSON＋NPYの正本bundle。セッションrootを通常の`load_bundle`へ渡さず、`load_loopback_session`／`audio calibration-info`で子bundle参照を検査する。各回の原録音・取得診断を先に保存し、後段で失敗しても保存済みデータを消さない。中断・無効取得・クリップ候補・解析／保存失敗後は次の取得を始めず、未実施回数と失敗段階を残す。推定なしの回へ架空の`PeakDelayEstimate`を作らず、全予定回の推定が揃わなければ校正を生成しない。成立した全有効値は外れ値として削除しない。全予定回の集計完了と安定条件の達成、原保存とWAV単独警告を区別する。

次の開発工程は依頼に応じてP5.1の最小音響測定API／CLI。実装時点では新校正コマンドの実機確認を別に残していたが、その後の確認は末尾へ記録する。校正の音響測定への適用、P5、GUI、D031/P33のWAV②は今回先行実装していない。実施したソフトウェア試験・配布物・CIの結果は`docs/status.md`へ記録する。

2026-11-17、学校の一括校正`school-calibration-01`の索引を受領。全5回の取得valid・推定successとcompletedの記録だが、2回目だけ約1標本短く、範囲0.9999963077標本で校正unstable。原本は`docs/research/p4-4-school-calibration-01-session.json`、確認内容は`docs/research/p4-4-school-calibration-01.md`。現時点は索引構造・算術の確認だけで、原録音・取得診断・保存解析は未照合。次は全5回の原bundleとresult manifestを共有して調査し、試行除外・整列・基準緩和や原因の断定をしない。共有ZIPはWAVとresult配列を省く抜粋で、元データを変更しない。抜粋を完全なsessionとしてloaderへ渡さない。

同日、共有ZIPの原録音5組を受領して検査。trial-002は原録音の1.1–11.1秒を分けた20区間すべてでref trial-001より1標本早く、他3回は0標本差。全5IR/遅延の再計算でも保存遅延と厳密一致、unstableを再現。取得counter・連番に矛盾や欠損通知なし。q/IRの再計算hashはWindows保存値と異なり、元result配列未受領のため要素差・完全なsession検査は未実施。原因は録再開始・driver・機器内部のどこか未特定。次は同条件の別session school-calibration-02へ5回を1セット取得して再発を見る。旧不安定群を置換・除外せず、成功するまで繰返す手順にしない。詳細と再現scriptは上記確認記録に集約。製品・数値基準は不変。

同日、school-calibration-02の索引を受領。settings/setupは01と完全一致、別block・新規5stream、全5valid/success、stable_provisionalで範囲0.000009648302694標本。約1標本差は今回再発せず、毎回2回目に固定する所見ではないが、01の原因解消・将来の安定性とは扱わない。次は追加録再をせずユーザーPCの完全な02へaudio calibration-infoを実行し、school-calibration-02-info.jsonを共有する。calibration_verifiedは保存整合の検査で物理精度の認定ではない。02の原本/確認はdocs/research/p4-4-school-calibration-02-session.jsonと同名md。旧群の除外・差替えや基準緩和はしない。

同日、02の完全保存物をユーザーWindowsでaudio calibration-infoに通した出力を受領。元02sessionの全fields一致、追加はcalibration_verified=trueとbundle_warnings=[]のみ。今回構成でP4.4の取得→解析→校正→保存→読込みの機能フローの実機確認を完了とする。クラウドで02の全NPYを直接検査したとはせず、01の1標本差の原因・独立stream開始原点・校正再利用・絶対精度・他構成のP4/V3評価残件を保持する。追加操作不要、次は依頼に応じP5.1。詳細はdocs/research/p4-4-school-calibration-02.md、検査出力原本はp4-4-school-calibration-02-info.json。製品・数値基準変更なし。


### P5.1実装：2026-11-17、計画版0.26

ユーザーの依頼でP5.1を実装した。D038とdocs/acoustic-measurement.mdを参照。run_measurement(mode=measure/level_check)を単発取得のAPIとし、CLI audio level-check/measure/measurement-infoへ対応。rawを先に保存し、measureだけ音出し前の逆設計・録再後の全長IRを計算する。clipは警告で有限valid録音のIRを保持、全ゼロは警告、無効取得・中断から正常IRを作らない。全区間のデジタルpeak/RMSはlevels.pyで要約し、無音/DCを含む。未取得・空・非有限・全ゼロを区別。setupは任意の文字列mappingでsnapshot保存しcontext=None、校正適用はP5.3へ分ける。P51/P52・D023のヘルプ更新を維持する。

ユーザーは実機予定をPHONES/ヘッドホンからLINE L→小型ギターアンプ→マイクへ変更し、汎用アプリであることを再確認した。URXの機種名・固定ID・チャンネル数・512buffer・先頭1024ゼロや1標本差への機種固有補正を埋め込まない。LINE Lが同じでも入力/ゲイン/音響系が変わるため前回校正を自動流用しない。実機音響測定の成功はまだ未確認。P5.2/P5.3/GUI/WAV②をこの依頼で先行実装しない。

P5.1の追加149件を含む配布wheelの全1,588件成功、LinuxでWindows junctionの1件対象外。独立レビューでclip＋原保存失敗の警告保持と、別実x由来のq/IR混入拒否を修正・回帰確認した。Ruff・ビルド・wheel import・pip check成功。ソフトウェア検証とCI結果はdocs/status.md、保存済み録音の再使用はdocs/research/p5-1-measurement-replay.md。次の開発は依頼に応じP5.2、音響実機確認はLINE L→ギターアンプ→マイクで別途段階的に進める。

実装062790aのGitHub CI（run 44065425728）はLinux/Windowsとも全1,588成功・各OS固有1件対象外。docs/status.mdへログ確認値を記録した。P5.1は実装・ソフトウェア検証完了、音響実機未確認、P5.2は次の依頼待ちである。

### P5.2実装：2026-11-17、計画版0.27

ユーザーの依頼でP5.2の品質診断を追加した。D039とdocs/measurement-quality.mdを参照。前後各0.5秒は固定の予定区間で、valid/complete・全長有限・実xのゼロ・前後無音の長さを確認する。短縮/移動や先頭1024標本の除去はしない。平均偏り1e−3 FS、末尾RMS比sqrt(2)等は工学的な注意値であり、SNR・尾部十分・アナログ非飽和を認定しない。クリップ詳細・±1超過・先頭ゼロ数を記録し、原データと取得qualityを維持する。

新session1.1.0のquality_diagnosticsに派生診断を保存し、旧1.0.0も読む。数値bundleのschemaと録音は不変、診断記録を保つためsession全体を保持する。正本からのスカラー照合と保存値からの警告判定を分け、丸め許容をIR精度へ流用しない。取消時も保存できた部分原録音の軽量診断を可能な限り残し、通常IRにはしない。追加設定・依存はなく既存P06/P07と固定診断方針のヘルプを更新する。次はP5.3を依頼に応じて進める。

P5.2の配布wheelは全1,666成功・LinuxでWindows junction固有1件対象外。新規78件、Ruff/format、build/導入/import/pip checkを確認しeditableへ戻した。独立レビューでsubnormal RMSの等振幅誤判定を修正・回帰確認し、追加の実質的指摘なし。CI結果はdocs/status.mdへ記録する。

実装5163886のGitHub CI（run 44083640289）はLinux/Windowsの両ジョブで全1,666成功・各OS固有1件対象外。ログ確認値と保存済み録音・合成例の結果をdocs/status.mdへ記録した。P5.2は実装・ソフトウェア検証完了、次のP5.3は依頼待ち。新しい音響実機測定は未実施。

### P5.3実装：2026-11-17、計画版0.28

ユーザーの依頼でP5.3を実装した。D040とdocs/calibration-application.mdを参照。`load_measurement_calibration`でbundle・record・同じblockの継続を明示選択し、`run_measurement`／`audio measure`へ渡す。現在の8項目setup、要求構成、実x・測定設定・αを取得前に照合し、保存qを再使用する。原録音のcontextは今回の取得診断から作り、restart_verified=Falseを維持する。動的reported timing・独立stream・主ピークも照合し、不適合／未確定を適用成功へ隠さない。

原rawと未補正resultを先に保存し、総主ピーク・校正中央値・正負差分・補正時間軸を数値専用のdelay-analysis子bundleへ保持する。選択校正の全graph・来歴と現在のIR／録音bindingを保持し、元校正フォルダーがなくても保存結果を検査できる。原IRは動かさず、波形のWAV②・周波数応答の自動計算は追加しない。path差／回数不足は既存D027の注意付き暫定参照を維持する。取得・通常IR成功と後段補正失敗／取消を区別し、後段失敗はdelay_analysisとreasonsも確認する。

新session1.2.0は選択・遅延情報を持ち、旧1.0／1.1を後付け補完せず読む。原取得context・保存署名・全長view・参照ID・要約型を検査する。P21/P22/P49/P50/P52と新P53のヘルプを維持する。元データ保持、既知整数FIRと有理数座標の確認、独立レビュー、導入wheel全1,794成功・OS固有1件対象外を確認した。CIはdocs/status.mdの最終記録を参照する。新しい音響実機測定は未実施。次は依頼に応じP5.4へ進め、過去校正02の安定性から現在の適合を推測しない。

P5.3の予算変更は保存された逆設計履歴も維持する。qを再設計しない場合でも、現保存形式が逆設計と後段処理で同じ予算を保持するため、保存全試行・実効カーネル畳み込みの見積もり未満を取得前に拒否する。読込／保存検査の緩和、予算の自動増額、設計履歴の削除で通さない。

最終実装a6a31efのGitHub CI（run 44090781615）はLinux／Windowsとも全1,794成功・OS固有1件対象外。P5.3の実装・ソフトウェア検証を完了した。ログの時間・環境はdocs/status.mdへ記録済み。次は依頼に応じP5.4の音響実機確認へ進む。

### P5.4開始：2026-11-18、計画版0.29

ユーザーがP5.4を依頼し、学校Windows 11＋URX44VのLINE L→小型ギターアンプ→マイク→入力1を今回も使うと回答した。D041・docs/acoustic-validation.md・docs/history/2026-11-18.mdを参照する。まず最新版の準備とASIO一覧school-audio-devices-05.jsonの共有まで案内し、現在の番号・driver設定・入力経路は受領結果から確認する。未確認の旧device 28・校正02を自動流用しない。音響レベルを1回ずつ確認し、実xの条件を固めてから今回の事前5回校正、その保存実x/qによる音響1回＋確認後2回の初期群へ進む。3回は製品の既定値や精度合否ではない。全原データと失敗・警告を保持し、同じ中央値の減算が反復ばらつきを改善すると扱わない。配線切替では現在の入力gain・mode・電源条件を確認し、必要な差を隠さない。P5.4の新実測値はまだ未受領で、再解析・診断図を含む完了は未確認。今回は文書と初回案内のみ。

同日、一覧05を受領・製品loaderで検査し、今回もASIO host 2／device 28／12入力・12出力を確認した。原本はdocs/research/p5-4-school-audio-devices-05.json。ユーザーはdriver v2.1.11／48 kHz／Standard／512 Samplesのままと回答済みで、再質問しない。列挙上の既定44.1 kHzと現在の設定値を混同しない。次はdocs/acoustic-validation.md§2の形式照会のみ（probeなし）でschool-audio-check-03.jsonを共有する段階。今回のopen・録再はまだ未確認。入力設定・物理経路・ソース版の確認は録再前に残る。

続いて形式照会03を受領。原本はdocs/research/p5-4-school-audio-check-03.json。一覧05とfingerprint・機器記述が一致し、ASIO host 2／device 28／48 kHz／入力1・出力1／float32の個別形式照会は両方passed。probeはnot_requestedで今回のopen・録再は未確認。次はマイク機種（分かる範囲）、入力1のMIC／LINE・HA表示値・48Vを確認する。旧電気ループバックのHA−8をマイクに指定せず、マイクをアンプへ返す送りとPC側モニターを無効にして、低いアンプ音量から準備する。現在の入力・出力gainやDSP等は未確認として残す。

ユーザーはShure SM58→CH1、48V OFF、HA表示＋35と回答。追加回答で「Line auto」はLINE OUTフェーダー表示0と確認した。単位やCH3／STEREOの値を推測しない。CH1全SEND TOについては今回未回答のまま。docs/acoustic-validation.md§2に、音なしでschool-acoustic-level-config-01.jsonを新規作成する1行を追加した。−30 dBFS・48 kHz・15秒で、製品既定−20 dBFSを変更しない。控えはdocs/research/school-acoustic-level-config-01.json。設定作成成功と送りOFFを確認し、残る配線・モニター等の条件を確認後に単発録再を案内する段階。新しい録再結果はまだない。

続いてユーザーは設定ファイルOKの表示とLINE OUT→ギターアンプのTS–TS接続を回答。公式PDF p20/p197のLINE OUT=インピーダンスバランスに基づき通常のTS不平衡接続として説明し、アンプの許容入力は未確認として低出力・低い入力gain/音量から確認する。docs/acoustic-validation.md§2に初回15秒のaudio level-checkを案内。CH1全SEND TOは回答済みとせず、利用者が実行前にOFFを確認する条件付き手順とした。PCモニターと自動gainも無効、取得中は設定固定。次はschool-acoustic-level-01/session.jsonを受領してレビューする。録再結果はまだない。簡易確認のsetup-jsonは省略し、申告はdocs/history/2026-11-18.mdへ保持、本測定用の8項目setupと混同しない。

初回level01のsession索引を受領。記録上720000標本／15秒valid/complete、入力peak−34.06dBFS、クリップ候補0、末尾0.5秒RMSが冒頭より＋4.987dBで警告。アンプはNUX Mighty Lite BT MKIIと判明し、ユーザーは終盤のaliasing様の歪みを報告。原NPYは未受領で索引構造・算術までの確認。メーカーDSP仕様と今回の原因確定を混同せず、次はsession＋rawをZIP共有し原x/y・診断を確認する。docs/research/p5-4-school-acoustic-level-01.mdと同名-session.jsonを参照。ORANGE CRUSH MINIを別候補として提案され、8Ωspeaker端子は出力なのでURXを接続せず通常INPUTを使うと説明。交換実施は未確認、試す場合は別名02から。01の削除・校正5回への即時進行・帯域の自動縮小はしない。

01のraw ZIPを受領し、原bundle・索引関係・診断再計算とWAV/NPYのbit一致を確認した。result未受領で完全session検査とは別。原録音の終盤に多数の折返し状成分を観察、原因機器・内部fsは未同定。約41ms/44.1kHzの記述モデルを実遅延・校正へ使わない。末尾警告は主に約120Hz成分増加と整合し後無音不足とは断定しない。API時刻不連続と冒頭1024ゼロを保持する。上記mdの図・metricsとp5_4_acoustic_level_checks.pyで再現。次はORANGE通常INPUTへ同じ保存実x（01/rawのr_000002）を再利用し02へ15秒単発level-check、session.json共有。01の保持、低いgain/volume、送りOFF・設定固定を条件とし、ORANGEの成功や新規校正は未実施。

ORANGE02の索引を受領。記録上15秒valid/complete、clip0、peak−26.56dBFS、前窓RMS−81.81／末尾−78.27dBFS、末尾差＋3.535dBで警告。無音窓は01より約1.99／3.44dB低い一方、全録音RMSは6.18dB高いので混同しない。ユーザーは終盤の歪みを聴取せず、無音時にサーと聞こえると報告。索引の構造・算術・01実x参照は整合するが02原NPY未受領。次はschool-acoustic-level-02のsession＋raw ZIP共有。01固有の120Hzやfold候補を02へ自動適用せず、同じPSD／時間周波数で確認する。GAIN/VOLUME/SHAPE位置とURX／マイク配置変更を質問中。記録はdocs/research/p5-4-school-acoustic-level-02.mdと同名-session.json。

02rawを受領、原診断・WAV/NPY・01実xのbit一致を確認した。result未共有で完全session検査とは別。同尺度STFTでNUXの目立つ折返し帯は02では見当たらず、上昇高調波は残る。02の2–24kHz無音帯域powerは01より約7.40/7.63dB高くヒスの聴感と整合し得る。末尾警告は主に低域変化で、前最大bin18Hz／末尾120Hz、発生源や後無音不足は断定しない。共通図・metricsとp5_4_acoustic_comparison.pyで再現。次はORANGE現ノブ位置、URX HA＋35/LINE OUT0からの変更、マイク距離/配置を記録して校正準備。未回答を推測で埋めず、追加取得を無制限に要求しない。電気ループバックへHA＋35を流用せず別setupを準備する。校正5回と音響本測定は未実施。

続く回答でORANGE GAIN9時／VOLUME4時／SHAPE左端0、URX HA＋35／LINE OUT0のまま、SM58からスピーカー前面まで約27cm（NUXより約5cm遠い）を記録済み。再質問しない。次はdocs/acoustic-validation.md§3の音なし配線準備：アンプ停止・配置維持、48VとCH1送り／PCモニターOFF、HA−8、LINE L→TRS-XLR→入力1。まだ変更実施・録再は未確認。配線完了とCH3 D.Gain／STEREO現在値を受けて電気用8項目setupを準備する。音響復帰時は回答済みのノブ・HA＋35・27cmへ戻し、経路差を保持する。

その後HA差と校正目的の質問にD042・docs/research/p5-4-loopback-gain-policy.mdで回答。現行は時間参照で、gain差はpath_difference_reference_onlyを保存して許容するが、影響ゼロや周波数特性の逆補償は主張しない。MathWorks公開文書も遅延表示補正を説明するが、外部HA変更の明示保証は未確認。完成版UX・減衰器・同時参照・周波数補正は提案として分離し、今回コードは変更しない。配線完了はまだ未申告。

### D042訂正確定・D043将来採用（2026-11-18）

ユーザーはIFのゲイン変更がI/O遅延推定に影響しないとの運用仮定を採用。完成版でgain値・変更有無を必須質問せず、「入力ゲイン変更あり」を通常表示しない。I/O遅延の測定／参照と補正ON/OFFを簡潔に分け、校正は遅延除去を希望する場合の任意・推奨とする。ゲイン以外のdriver/fs/buffer/DSP等の条件、クリップ・欠損診断は維持。周波数特性・増幅量は補正しない旨をヘルプへ明記する。同一HA減衰器・同時参照・I/O周波数特性補正は記録のみで実装予定なし。詳細なHA実測や必須メタデータを再提案して利用者負担へ戻さない。

D043は将来のレベルモニターとI/O遅延を除いた位相表示を採用。ロードマップP7.1aで旧8項目gain必須/path比較の移行、P7.2aで継続レベル表示、P7.2bで既存位相補正API・描画のGUI接続を分割。今回は文書のみで現CLIや保存物は未変更。既存研究記録は保持し、未取得gainを架空値で埋めない。配線完了は未申告、直近の追加CH3/STEREO gain共有は不要と更新済み。

続いて利用者は配線完了・CH3 D.Gain 0／STEREOフェーダー0を回答した。案内した電気用HA−8等の準備完了の申告として記録し、追加gain質問はしない。docs/research/school-loopback-setup-02.jsonとdocs/acoustic-validation.md§3に音なしの1行作成手順を用意。EQ／コンプレッサーは記録上未確認でOFF補完なし、新connectionはschool-urx44v-p54-20261118-01。クラウドでJSON作成・CLI loader・既存名拒否を検査済み、利用者の『校正用設定ファイルOK』待ち。新校正5回はまだ未実施で、後段は01/raw r_000002の−30dBFS実xを使い、旧校正02を流用しない。

利用者はsetup-02のOK表示とCH1/CH3/STEREO/LINEのEQ・ゲート・コンプレッサー・Clip Safe・Auto Gain全OFFを回答。docs/acoustic-validation.md§3に02のdspだけを具体化しsetup-03へ新規保存する1行と、その成功後にschool-calibration-03へ事前5回取得する1行を案内した。connectionは同じ、旧02保持、機器設定を変更した申告ではない。保存01/raw r_000002、inventory05、host2/device28、48k、−30dBFS、15秒×5＋解析保存時間。クラウドは設定作成/loader/非上書きとCLI/保存実x/transportの静的確認のみ。新規校正03/session.json受領待ちで、全原本保持・音響配線への復帰は結果確認後。未実行を成功へ読み替えない。

校正03のsessionを受領。docs/research/p5-4-school-calibration-03.mdと同名-session.jsonを参照。全5valid/successだがtrial002だけ約1標本早く、range1.0000066013標本でunstable。索引構造/設定/統計は確認済み、原NPY未受領。旧01と似るが旧02はstableで、原因や必ず2回目とは断定しない。次はdocs/acoustic-validation.md§3の17ファイル抜粋ZIP（raw5組+session+result manifest、WAV/result配列省略）受領。追加録再・試行除外・基準緩和・旧02への差替えは行わず、原データから切り分ける。今回中央値33.8226733083msを適用可と扱わない。

続いて校正03のZIPを受領し、全5原bundle・保存実x・取得counter・原波形比較を検査。20区間でtrial002だけ1標本早く、全5の再推定値は保存値と一致。原因は未特定、結果配列/WAV省略で完全session検査とは別。ユーザーは遅延調査の先行を選択したため未補正音響へ進めない。現在は1標本差の意味を説明中。有限sincのサブサンプル推定で1回目−2回目は1.0000038855223465標本、厳密な整数ではない。雑音によるピーク揺れだけより原波形の相対時刻差を支持するが、原因層や実機精度を確定しない。次の候補は同じ実x/機器設定で既存audio acquireを別プロセスから計5回、事前に固定した1群だけ比較（未実施・コマンド未案内）。プロセス/試行間解析/間隔の交絡を保持し、安定するまで繰返さない。≤0.1標本は校正の工学的判定で、一般のIRが無効になる境界ではない。製品・閾値は変更なし。

その後利用者は、推定差が整数に極めて近いためディジタル領域での1標本ずれが自然と指摘。原波形の対応と小数部の一致に整合する第一仮説として採用する。開始時の入出力標本対応と途中欠損を区別し、背景雑音だけを第一原因として追わない。具体的な層や1標本廃棄・重複は未確認のまま記録する。

続く調査依頼に対しdocs/research/p5-4-school-loopback-process-diagnostic.mdへ新規保存先確認・別Pythonプロセスで5回・17ファイル共有ZIPの各1行を準備。保存01/raw r_000002、inventory05、host2/device28、48k、blocksize0/latencyhigh、WAV on、電気設定03を維持。出力school-loopback-process-01..05は通常bundleでsession/raw子なし、setupは外部申告として同梱し校正contextを偽造しない。非ゼロ終了とJSON quality/reasons/warnings/source_warningsで後続停止。全5正常ならschool-loopback-process-01-05.zipを共有、WAVのみ共有から省く。各引数・AcquisitionConfig/Selectionの03一致・実x hash・音声backend未importを確認、準備/ZIP処理の内容・非上書きを検査。PowerShell・実機は未実行。既存プログラム更新不要、失敗後の削除/番号飛ばし/安定までの反復なし。結果待ち、音響測定は保留。

2026-11-19（JST）、別プロセス群ZIPを受領。docs/research/p5-4-school-loopback-process-results.md参照。全5原bundle/実x/設定/取得診断は整合、20窓の位置差0、共通Linux逆FIRの遅延範囲0.0000107030411982標本。旧03の全5遅延も保存値と一致。今回1標本差は再発せず、細かい桁を物理精度としない。元原本不変、共有WAV省略。利用者は再起動/電源入れ直し/再接続/driver設定変更なしと回答、ただし夜間RDPで実行しcatalog changedで停止した画像を共有。現コードでは録再開始前の停止、今朝の実機側は一覧05と収集時刻以外一致。RDP時の一覧そのものは未受領。安定化を別プロセス単独の効果にしない。

次はdocs/research/p5-4-school-loopback-same-process-diagnostic.md。p5_4_acquire_same_process.pyだけをPCのPyRIR直下へ追加し、既存venv/同じ実x/電気設定で同一PIDから5回audio acquireを呼ぶ。独立stream開始は維持し途中IR解析なし。新root school-loopback-same-process-01、group.json+trial001..005+stdout/stderr、正常なら28ファイルZIPを共有。失敗/警告/割込みで停止し自動再試行なし。専用14試験/独立レビュー/Ruff/ZIP内容・不完全群拒否・非上書きを確認、製品コードは不変。次群の実機結果は未受領、RDPへ切替せず実機側で実施、音響は保留。履歴はdocs/history/2026-11-19.md。

同日、same-process-01 ZIPの28ファイルを受領。docs/research/p5-4-school-loopback-same-process-results.md参照。PID50792の全5完了・stdout/raw/argv整合、記録された製品7ファイル+harnessのhash厳密一致、実x/設定/取得診断整合を確認。20窓は前別process01基準でも群内でも整数差0、前回とbit一致のLinux qで推定範囲8.271349543065298e−6標本。原本不変、WAV共有省略。初回逆設計・試行間IR・配列保持・間隔等の差は残り、同一PIDだけ/IR計算だけを原因にしない。ソースの独立copy/Stream終了/共有controlのstop/cancelを再確認、次の波形をずらす経路は見つからない。native層原因未確定。

同日、予定した通常一括校正04の原17ファイルを受領・検査。docs/research/p5-4-school-calibration-04.md参照。今回は初回が約1標本早く、全範囲1.0000012574807897標本でunstable。全5遅延/集計の再計算一致、20窓で初回だけ早い原波形対応、全原本不変を確認。settings/setup/実xは03と一致、取得診断に初回特有の異常なし。固定2回目問題/直前IR解析だけでは説明できず、初回逆設計/初期化順序等も残る。公開nativeソースの限定確認でも原因は未特定、実ロードDLLとの対応は未確定。**約束どおり追加録再を停止し、校正05や安定までの反復を案内しない。現時点で利用者の追加操作/方針回答待ちはない。** 04の補正適用/初回除外/旧安定群差替え/基準緩和/機種固有1標本修正なし、音響自動移行なし。P5.4は未完了。製品/依存は不変、研究用図の再現スクリプトと報告のみ追加。詳しい要求/検証履歴はdocs/history/2026-11-19.md。
