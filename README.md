# PyRIR

PC に接続した音声入出力機器を使う、インパルス応答測定ツールの開発プロジェクトです。
Pythonの数値処理・測定API、CLIと、Windows 11向けのPySide6 GUIを開発しています。

**Windows 11 x64のテスト版を受け取った方は**、ZIPを「すべて展開」して `PyRIR.exe` を開きます。Pythonのインストールは不要です。同じフォルダに測定のコツをまとめた9枚のPDFがあります。[テスト版の使い方と実機での確認項目](docs/windows-test.md)

**ソースからGUIを起動するには**、開発環境を更新して `.\.venv\Scripts\python.exe -m pyrir gui` を実行します。音声機器がなくても、「結果」から保存済みの音響測定やI/O遅延測定の記録を開けます。[WindowsでGUIを起動し、最初の測定を行う](docs/gui-quickstart.md)

**[残響時間を調べる](docs/gui-quickstart.md#reverberation)** には「結果」→「残響時間」を開きます。保存済みの測定から、周波数帯域ごとの減衰曲線とT20・T30・T60（参考）を確認できます。算出できない欄は「—」で示し、選ぶと理由が表示されます。

**保存した測定を「結果」で見比べられます。** 初めはインパルス応答の全長を使います。「振幅応答」→「グラフ」で「基本波応答を切り出してFFT」と「切り出さない場合と比較」にチェックを入れると、[同じ測定の振幅応答を2本重ねて](docs/gui-quickstart.md#compare-gate)見られます。振幅と位相の[周波数軸](docs/gui-quickstart.md#frequency-axis)は対数と線形を選べます。[スペクトログラム](docs/gui-quickstart.md#spectrogram)では信号ごとに色の範囲を自動調整します。同じ目盛で比べたいときは、上限と下限を固定できます。

**測定前にマイクの反応を確認できます。** 「測定」→「レベルモニター」→「無音で開始」で、測定音を鳴らさずに入力を確認できます。出力も確認したいときは一度停止し、機器の音量を下げてから「測定信号を反復（音が出ます）」を押します。[使い方と画面例](docs/gui-quickstart.md#monitor)／[測定値の定義](docs/level-monitor.md)

**研究室内で使う最初のソース版候補をまとめました。** Windows 11で相対インパルス応答を録音し、全長IRの保存・再解析まで進められます。検証報告には、どの条件でどの程度の反復差が観測されたか、MATLABとの比較、使用上の制約をまとめています。[Windowsで初めて測定する](docs/source-measurement-guide.md)／[ソース版の検証報告（P6.4）](docs/source-validation-report.md)／[機器・モード別の確認範囲](docs/audio-support-matrix.md)

P7.1a以降のmainでは、電気ループバック校正と音響測定の入力・出力ゲインを任意で記録できます。マイクとケーブルで適切なレベルが異なる場合も、ゲインだけの違いで遅延校正を取り直す必要はありません。[ゲインを省略した校正設定例](docs/loopback-calibration.md)／[校正を音響測定に使う手順](docs/calibration-application.md)

P5.4では、Windows 11で録再・校正適用・保存・再解析・3回の音響IR比較までを確認しました。[実測結果と比較図](docs/research/p5-4-school-acoustic-ir-repeats.md)

MATLABのImpulse Response Measurerと、同じ測定系での振幅応答および同一録音の解析結果を比較しました。3回の同一録音では、0〜4秒のIR同士の絶対差の95パーセンタイルは25 Hz〜18 kHzで振幅約0.091 dB、位相0.014〜0.028°でした。低域の深い谷での差も記録しています。[振幅の検証](docs/research/p6-2-same-record.md)／[時間原点と位相の検証](docs/research/p6-2-same-record-phase.md)

P6.1では測定条件が相対IRに与える影響を評価しました。既知の系を使い、励振レベルと雑音、後無音で取り逃す反射、主ピークの前と主ピークに重なる非線形歪み、スイープ中のゲインや伝達経路の変化が振幅・位相に現れる様子を、機器を接続せずに再現できます。[実験条件と再現手順](docs/p6-1-validation.md)

学校の実機では2種類の励振レベルで各3回測定し、さらにマイクを一度置き直した前後のIRを同じ励振レベルで比較しました。配置を保ったときの反復差と、置き直しを挟んだときの差を周波数ごとに確認できます。[実測結果と比較図](docs/p6-1-level-comparison.md#マイク再配置前後の実測結果)

この検証の途中で、電気ループバックの開始位置に約1標本のばらつきが観測されました。D044-2では、保存した全試行のばらつきを残しながら、条件を満たした主群の代表遅延を利用者が明示して時間軸と位相の補正に使えるようにしました。D044-3では、校正開始時に `audio calibrate --bounded` を選ぶと、有効な初回5回の遅延範囲だけが基準を超えたときに限り、追加の5回を一度だけ取得します。操作例と検証の進捗は[代表遅延の使い方](docs/bounded-calibration.md)と[現在地](docs/status.md)を参照してください。

P5.1では単発のレベル確認・音響測定を実装しました。[音響測定ガイド](docs/acoustic-measurement.md)の`audio level-check`は実励振を1回録再し、原録音と録再後のデジタルpeak/RMSを保存します。`audio measure`は録音を先に保存してから全長の相対IRを推定し、`audio measurement-info`で保存物を検査できます。前後無音・実float32励振・原録音・全長IRを保持し、失敗や警告を残します。これらのコマンドでは校正の自動適用・ピーク整列・自動ゲインは行いません。

同一インターフェース・共通クロックの範囲を対象とする汎用アプリであり、特定機種・固定device ID・機種固有の遅延へ依存しません。URX44Vは今回の検証機器の一例です。学校ではLINE L→小型ギターアンプ→マイクの構成でレベルを確認しました。前回の電気ループバックと同じ音響経路・入力設定とはみなさず、校正値を自動流用しません。

P4.3では学校のWindows 11＋URX44V／ASIO／48 kHz／driver 512標本で[15秒×5回](docs/research/p4-3-school-loopback-repeats.md)、[60秒取得](docs/research/p4-3-school-loopback-long-01.md)、[中断・新規取得](docs/research/p4-3-school-loopback-cancel-reopen-01.md)を確認しました。P4.4は[校正02](docs/research/p4-4-school-calibration-02.md)で取得から保存物読込みまでを確認。[校正01](docs/research/p4-4-school-calibration-01.md)の約1標本差の原因と、再起動をまたぐ物理遅延の安定性は未確定です。同じブロック内での校正再利用は[P6.3の検証](docs/research/p6-3-calibration-reuse.md)に記録しました。
[再解析の使用例](docs/reanalysis.md)から、保存した結果をIDで選び、逆フィルタの再利用・再設計、窓・周波数解析・遅延探索範囲の変更を実行できます。元データと以前の結果を保持し、新しい結果・比較・失敗理由を別フォルダへ保存します。
[保存API](docs/storage.md)はJSON＋NPY正本の値と共有参照を復元し、交換用float32 WAVも既定で保存します。IRごとに全長または計算上のオフセットを除いた1種類を選べ、WAVだけの失敗は正本保存と分けて警告します。
数値コアはP2.5まで実装済みで、実float32励振から全長IR・指定範囲の主ピーク遅延・暫定校正による時間／位相の補正を計算できます。原録音・IR・尺度を保持し、静的な図も作れます。CPython 3.12向けの依存を固定し、Linux/Windows CIを用意しています。検証状況は[現在地](docs/status.md)を参照してください。音響実機評価とGUIは段階を分けて進めます。
P1.1–P1.4の仕様定義・限定した数値確認は完了しています。D015の測定既定値とDC方針、D016の事前5回・暫定補正・主ピーク遅延を維持します。[D029–D031](docs/decisions.md)には、WAVだけの失敗を警告として正本保存を完了する方針、全長NPYを維持してIRごとのWAVを1種類選ぶ保存形式（全長既定／計算遅延除去／計算遅延＋事前ループバック遅延除去）と、ループバック遅延が未計測ならその除去形式を選択不可にして理由を表示するヘルプ方針を記録しています。I/O校正を波形へ反映する数値方式は別の小工程で具体化します。

コードを読む際は[基盤実装ガイド](docs/software-foundation.md)、環境を作る際は[依存管理・導入手順](docs/dependencies.md)から始めてください。

## GUIの設計

「結果」の[測定データ一覧](docs/gui-quickstart.md#history)（Ctrl+H）で、保存済みの測定にチェックを付けると波形が重なります。上の測定名を押すと一覧を開閉できます。「比較」を押すと、測定名から重ねるデータを追加できます。録音の状態や保存先は「測定の詳細」、測定ごとの設定の違いは「条件を比較」で確認できます。[スペクトログラム](docs/gui-quickstart.md#spectrogram)では「録音信号」と「インパルス応答」を切り替えられます。ホイールで横軸、Ctrlとホイールで両軸を拡大・縮小し、左ドラッグで表示範囲を移動できます。オーディオ機器への接続は不要です。

「結果」→「位相応答」で[補正前後のグラフと数値表](docs/gui-quickstart.md#phase)を切り替えられます。録音時に補正を選ばなかった場合も、[保存済みのRIRに別のI/O遅延測定を指定](docs/gui-quickstart.md#phase-delay)して位相を補正できます。表示用に選んだ遅延とRIRの測定条件が合うかは、ご自身で確認してください。元の波形や保存記録は変わりません。

Windows向けGUIでは「接続」「測定」「結果」を自由に切り替えられます。「ヒント」をオンにすると、選んだ項目の短い説明が出ます。「?」かF1で手順を開き、「残響」「音量」などの言葉で検索できます。説明の下にある「開く」ボタンから該当画面に移れます。「測定条件」の[スイープ回数](docs/gui-quickstart.md#repetitions)は1以上の整数で指定できます。画面の初期設定は5秒のスイープを5回で、前後の無音を含めて50秒録音します。

[I/O遅延の測定](docs/gui-quickstart.md#loopback)では、画面の図を見ながらライン出力とライン入力をつなぎ、保存先を確認したら測定を始められます。機器の設定の記録はすべて任意です。今測った結果が「安定」なら、手順4の「RIR測定への反映」に自動でチェックが入ります。室内インパルス応答（RIR）を補正なしで測るときはチェックを外します。

[実際の画面と操作手順](docs/gui-quickstart.md)／[画面案と操作見本](docs/gui-design.md)／[画面構成とライブラリの採用理由](docs/decisions.md#d017-gui)

## 開発文書

| 文書 | 内容 |
| --- | --- |
| [P5.3 校正の明示適用](docs/calibration-application.md) | 校正選択・現在の構成照合・主ピーク差分・原波形を保持する派生時間軸 |
| [P5.2 品質診断](docs/measurement-quality.md) | 前後窓・DC／末尾候補・クリップ詳細、利用不可の理由と判断の限界 |
| [P5.1 音響測定 API／CLI](docs/acoustic-measurement.md) | 単発のレベル確認、原録音を先に保存する音響IR測定、結果の読込み、汎用機器選択 |
| [P4.4 ループバック校正](docs/loopback-calibration.md) | 事前5回の取得・解析・保存、手動申告する設定、中断時の原録音保持、暫定校正と再利用条件 |
| [P4.3 学校PCの準備](docs/urx44v-first-run.md) | Windows 11＋URX44Vの導入、最初の一覧取得、共有する情報 |
| [P4.3 実機検証計画](docs/research/p4-3-loopback-protocol.md) | 単発・反復・長時間・中断、判断基準、今回構成での完了範囲と未検証項目 |
| [P4.3 URX44Vの5回反復結果](docs/research/p4-3-school-loopback-repeats.md) | 原録音・WAVの整合、全長IR、主ピーク遅延の観測安定性、図と未確認範囲 |
| [P4.3 URX44Vの60秒取得結果](docs/research/p4-3-school-loopback-long-01.md) | 単一streamの連続取得、標本カウンタ・開始終了・原データの保存、IR／遅延は未評価 |
| [P4.3 URX44Vの中断・新規取得結果](docs/research/p4-3-school-loopback-cancel-reopen-01.md) | Ctrl+C、部分原録音の保存、別streamでの15秒取得、既存5回と分けた遅延比較 |
| [P4.2 有限長録再](docs/acquisition.md) | 取得API／CLI、停止・中断・欠損、部分保存、実機確認との境界 |
| [P4.2 ソフトウェア確認](docs/research/p4-2-acquisition-checks.md) | callback故障注入、保存往復、wheel・CI、未確認範囲 |
| [P4.1 音声デバイス・設定照会](docs/audio-devices.md) | Windows 11の導入・CLI、IDとchの選択、形式照会・未開始open、診断の限界 |
| [P4.1 採用版の公開API確認](docs/research/p4-1-audio-sources.md) | sounddevice／PortAudioの版・ASIO・WASAPI・配布物・取得できる情報 |
| [ロードマップ](docs/roadmap.md) | 段階、小さな作業単位、成果物、完了条件 |
| [Decisions](docs/decisions.md) | 回答済みの仕様、提案、今後の質問 |
| [要求・設計方針](docs/project-brief.md) | 目的、実装の分離、ライブラリ候補、権利面の方針 |
| [P2.1 基盤実装](docs/software-foundation.md) | コードの読む順序、設定の単位・検証、配列コピー、使用例と未実装範囲 |
| [P2.2 励振生成](docs/excitation-generation.md) | 実行例、位相・フェード・量子化、独立した期待値による検証と限界 |
| [P2.3 逆設計・IR推定](docs/inverse-estimation.md) | 小さな合成系の使用例、受入基準、原録音・全長保持、資源と失敗条件 |
| [P2.3 製品の数値確認](docs/research/p2-3-inverse-notes.md) | 独立試験、測定条件の行列、誤差・資源不足・実機との区別 |
| [P2.4 時間・周波数解析](docs/response-analysis.md) | 整数ラグの切出し・対称窓、尺度と位相、任意のMatplotlib描画、使用例 |
| [P2.4 窓・有限長・雑音の確認](docs/research/p2-4-analysis-notes.md) | 再現可能な合成例、窓による偏りと雑音の区別、比較図と限界 |
| [P2.5 遅延推定・校正・補正](docs/delay-estimation.md) | 全長有限sinc、暫定校正の集計・適合性、波形を保つ座標と位相の補正 |
| [P2.5 製品の遅延確認](docs/research/p2-5-delay-notes.md) | 独立な基準、雑音・強い反射、既定48 kHzの全係数処理と資源 |
| [P3.2 製品の保存確認](docs/research/p3-2-storage-notes.md) | 厳密な往復、参照・破損・資源・WAV失敗・完成公開と検証の限界 |
| [P3.2 保存API](docs/storage.md) | 保存・読込み・明示した取得情報・WAV選択・失敗と警告・使用例 |
| [P3.3 オフライン再解析](docs/reanalysis.md) | 保存結果の選択、qの再利用・再設計、設定変更、校正版・比較・失敗の保存、CLI |
| [P3.1 保存データ仕様](docs/storage-spec.md) | JSON＋NPY正本、精度・単位・版・失敗と校正履歴、WAV書出し、次工程の受入条件 |
| [P3.1 保存項目対応](docs/storage-field-map.md) | 現行APIの全フィールド、共有参照、派生値と取得できない情報 |
| [P3.1 形式の確認・例](docs/research/p3-1-format-notes.md) | 標準形式の限定確認。小さい合成保存例と製品未実装の境界 |
| [Python・依存管理](docs/dependencies.md) | 採用版、Linux/Windowsの導入、lock更新、CIと実機の区別 |
| [検証計画](docs/validation-plan.md) | 理論、数値実験、Windows 実機での検証 |
| [測定理論](docs/measurement-theory.md) | 測定モデル、有限帯域、用語、非線形性、遅延の意味 |
| [P1.2 スイープ・逆処理仕様](docs/sweep-inverse-spec.md) | 標本化、実励振、有限逆 FIR、帯域、尺度、処理オフセット |
| [独立導出と文献疑義の判断](docs/research/p1-2-derivations.md) | D021 の判断理由・採用式・適用限界 |
| [P1.2 数式確認](docs/research/p1-2-numerical-checks.md) | 再現用スクリプト、結果、製品試験との区別 |
| [P1.3 測定仕様](docs/measurement-spec.md) | 承認済みの既定条件、相対尺度、録音余白、警告、DCの扱い |
| [設定パラメータガイド](docs/parameter-guide.md) | 決め方の目安、測定への影響、大小の注意、関連設定。GUIと共通のヘルプ原稿と継続更新ルール |
| [P1.3 数値評価基準](docs/numerical-acceptance.md) | 実効カーネルの誤差、収束、資源上限、未達時の扱い |
| [音声 I/O 対応表](docs/audio-support-matrix.md) | 共通クロックの条件、host API の候補、未検証の構成 |
| [P1.3 数値確認記録](docs/research/p1-3-numerical-notes.md) | 有限逆 FIR と DC の限定的な確認、結果と限界 |
| [MathWorks 公開資料との比較](docs/research/p1-3-matlab-reference.md) | GUI の公開例と API の既定値を区別した参照記録 |
| [P1.4 ループバック・遅延仕様](docs/latency-spec.md) | 時間原点、主ピーク指標、事前校正、再利用、時間軸補正と限界 |
| [P1.4 公開資料の確認](docs/research/p1-4-latency-sources.md) | 金田資料・PortAudio・SciPy・MathWorks の確認範囲と設計上の推論 |
| [P1.4 遅延推定の確認記録](docs/research/p1-4-delay-notes.md) | 独立した期待値、限定した数値確認、製品・実機検証との区別 |
| [公開 API の読書記録](docs/research/p1-1-source-notes.md) | 実際に読んだ公開仕様、不変URL、確認範囲と限界 |
| [中核論文の読書記録](docs/research/p1-1-literature-review.md) | 取得した本文のページ・式、比較、疑義と未確認事項 |
| [Novak らの本文確認記録](docs/research/p1-1-novak-notes.md) | 提供された著者稿の版、SSS の位相条件、解析近似、適用限界 |
| [金田先生の講習資料の読書記録](docs/research/p1-1-kaneda-notes.md) | 日本語の説明と測定理論・実務条件の対応 |
| [文献台帳](docs/references.md) | 調査候補、確認済み資料、未確認事項 |
| [現在地](docs/status.md) | 完了した作業、次の一歩、未実施の検証 |
| [要求履歴](docs/history/2026-11-10.md)・[WAV方針の追加回答](docs/history/2026-11-11.md) | ユーザーの依頼原文、回答、作業の記録 |
| [エージェント向け指示](AGENTS.md) | 次の担当者への継続ルール |

初期対象は、部屋・再生機器・収音機器を含むスピーカー→マイク間の応答です。
対数スイープ法、1出力・1入力、Python API＋CLI から始めます。
特定のマイク・スピーカー機種に実装を依存させません。
機器単体の特性測定と他の測定方式は後続工程です。
音声入出力は同一インターフェース・同一ドライバ・共通クロックに限定し、非同期の別デバイス構成は対象外です。
相対応答を測定し、機材の選択・設定や SNR の確保は利用者が担います。ソフト側は録音のクリッピング候補を警告します。
電気的ループバックによる往復遅延測定と、音響測定の総遅延からの条件付き補正を必要機能とします。

測定の信頼性は、対象帯域、測定条件、校正状態、誤差評価、再現可能な生データによって示します。
「研究用途」との表記だけで、任意の環境における正確さや規格準拠を保証するものではありません。

## 開発環境

CPython 3.12を使い、リポジトリ内に開発環境を作ります。Linuxでの例:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
.venv/bin/python -m pip install --no-deps --no-build-isolation -e .
.venv/bin/python -m pytest
```

開発lockは描画用のMatplotlibと音声照会用のsounddeviceも含みます。Linuxで音声照会する場合はPortAudio共有ライブラリ（Debian/Ubuntuでは`libportaudio2`）も必要です。数値コアだけを使う場合は`requirements.lock`、描画も使う場合は`requirements-plot.lock`、音声照会を使う場合は`requirements-audio.lock`で依存を固定できます。描画関数はFigureを返し、保存・表示は呼出し側で指定します。詳しい[解析例](docs/response-analysis.md)を用意しています。

Windows PowerShellの手順、ビルド方法・依存更新は[依存管理](docs/dependencies.md)へ記載します。現在のテストは設定・励振生成・逆設計・IR推定・派生解析・描画・遅延と校正・保存復元・再解析・機器照会・録再・校正・単発音響測定統合境界のソフトウェア確認です。新しい校正APIは取得診断と利用者申告を分けて保存します。申告する機器設定の一致だけで物理構成や再利用の有効性を保証せず、Windows 11実機・音響精度の検証とは区別します。

導入後は`python -m pyrir inspect 保存フォルダ`で結果IDを確認し、`python -m pyrir reanalyze 保存フォルダ 新しい保存先 --record 結果ID`で再解析できます。設定変更・出力状態・終了コードは[再解析ガイド](docs/reanalysis.md)を参照してください。

音声機器の一覧は`python -m pyrir audio devices --output audio-devices-01.json`で保存できます。WindowsのASIOを要求する場合は`--enable-asio`を付け、[照会ガイド](docs/audio-devices.md)に従って機器とチャンネルを明示します。

電気的ループバック校正は`python -m pyrir audio calibrate --help`から設定を確認できます。実際に音を出すコマンドなので、[校正ガイド](docs/loopback-calibration.md)の配線・設定確認から進めてください。保存したセッションの確認は`python -m pyrir audio calibration-info 校正フォルダ`で行います。

MathWorks 製品の公開機能を要件検討の参考にしますが、内部実装や独自素材を流用せず、公開理論に基づいて独立実装します。
当面は個人・研究室内利用です。リポジトリは非公開とのユーザー申告に基づき運用し、公開配布用ライセンスの選定は将来の方針変更時に検討します。
