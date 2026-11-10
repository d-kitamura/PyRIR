# 現在地

更新: 2026-11-10。計画版 0.7。

## 今回の到達点

**P2.2の通常ESS励振生成を実装し、ローカルとLinux/Windows CIのソフトウェア検証を完了。各環境で全111テストが通過した。**

- [励振生成API](excitation-generation.md): `generate_excitation(MeasurementConfig())`で前後無音・sin²フェードを含むfloat32配列を生成する。既定条件は720000標本（15秒）。
- 位相は整数化後の長さと終端を含めない時刻でfloat64評価し、最後に一度float32へ変換する。実出力からfloat64参照を作り、自動正規化・DC補正を行わない。
- 独立した周波数積分による位相・波形照合、フェード境界、振幅、丸め、極端な数値条件・資源制約等の39テストを追加した。
- [設定ガイド](parameter-guide.md)の実装済み範囲、[D024](decisions.md)、要求履歴、読む順序・使用例を更新した。設定項目・既定値・依存版は維持する。

逆フィルタ・IR推定・音声取得・CLI・GUIは後続工程。P2.1の基盤は以下を維持する。

- `src/pyrir`と`pyproject.toml`によるCPython 3.12向けパッケージ。実行依存はNumPy 2.3.5、SciPy 1.17.0。開発・ビルド依存とWindows専用の推移依存もハッシュ付きlockで固定した。
- [設定基盤](software-foundation.md): 不変dataclassで承認済みの既定値を保持し、有限性・帯域・標本数・フェード等を検査する。要求秒数を保持し、半標本切上げ後の長さでも再検査する。
- [配列規約](software-foundation.md): 1次元の有限float32/64を明示的にfloat64へコピーし、元配列の値・長さ・順序を変更しない。実励振参照は実際のfloat32出力から作る。録音の範囲超過は切り詰めない。
- ソフトウェアテスト、Ruff、sdist/wheelビルド、wheel導入をLinux/Windowsで行うGitHub Actionsを追加した。Windows CIはServer 2025で、Windows 11実機録再とは別である。
- [設定ガイド](parameter-guide.md)へPython属性を対応付けた。機器選択、校正結果の保存・選択、補正表示は後続工程の未実装項目として保持する。

## 今回具体化した判断

- **D024:** 小さな励振生成API、実出力の明示的な参照化、有限精度・配列表現限界の失敗条件を技術選定した。新しい利用者設定や追加の回答待ちはない。
- **D013:** 数値基盤・採用版・venv/pip・uvによるlock生成、Python 3.12/x64、設定と配列の境界を技術選定。既存要件に基づく具体化で、ユーザーが各版を名指しで承認したとは扱わない。
- **D014:** 英語識別子・日本語docstring/重要コメント、単位付き属性、小さい責務、不変設定を採用。人間がレビューする例と読む順序を[基盤実装ガイド](software-foundation.md)へ記載した。
- D015-A/B、D016-A/Bの回答と既定値は維持する。D016は事前5回・暫定補正・主ピーク指標であり、事後取得を初期の必須手順にしない。

現在、回答待ちのDecisionはない。D013の音声I/O等とD017/D018は対応工程で具体化する。依頼原文と選定経緯は[要求履歴](history/2026-11-10.md)、理由・代替案は[Decisions](decisions.md)へ保存する。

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

- **P2.2:** ローカルでRuff検査・整形、励振生成39件を含む全111テストが通過。sdistを経由したwheelビルド、wheelの再導入、`pip check`、isolated importでsite-packages内の製品を読むことを確認し、wheelに対して全111テストも通過した。独立期待値との許容差を試験失敗後に緩和する変更は行っていない。確認後は開発用のeditable導入へ戻した。
- [P2.2のGitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/42824934541)は実装コミット`dff4ccedcd176d89833288911d52469d442a4d43`に対し、Ubuntu 24.04 / Python 3.12.14とWindows Server 2025 / Python 3.12.10が成功。固定依存・lint・format・sdist/wheel・wheel導入・依存整合・テストの全ステップと、両OSのログで各111テスト通過を確認した。
- 以下のP2.1の基盤確認は過去の結果として保持する。励振生成39件をこの過去のCIで検証したという意味ではない。
- プロジェクト用venvへハッシュを検査して依存を導入し、`pip check`で矛盾がないことを確認した。
- LinuxでRuff検査・整形、sdistを経由するwheelビルド、wheel導入後の72テストを確認した。開発用editable導入後も72テストを確認した。
- 実行依存だけの別venvでもwheelを導入し、isolatedモードでパッケージ・NumPy/SciPyのimport、既定標本数、`pip check`を確認した。ソースディレクトリへのパス追加で導入を代用しない。
- 独立レビューでWindowsのlintとformatを別CIステップに分けた。PowerShellで先行コマンドの失敗が後続成功に隠れないようにした。
- [GitHub CI #2](https://github.com/d-kitamura/PyRIR/actions/runs/42821713685)は実装コミット`d07d5c39d5dee47f6bb29e9742cccf8ab4ce7f86`に対し、Ubuntu 24.04 / Python 3.12.14とWindows Server 2025 / Python 3.12.10の両ジョブが成功。依存導入・静的検査・sdist/wheelビルド・wheel導入・依存整合の各ステップと、両OSのログで各72テスト通過を確認した。
- 初回CI #1はコマンドのコロンを含むYAML文字列の引用不足でジョブ開始前に失敗。引用符を修正し、YAML解析と上記の再実行で解消した。詳細は要求履歴へ保存する。
- 逆設計・IR推定、保存スキーマ、録再・遅延推定・補正、Windows 11実機、GUI/exeは未実装・未検証。P2.1の72テストは設定・配列・配布物の基盤、P2.2の39テストはデジタル励振生成に限る。
- P1の既存数学プローブと結果は保存したまま維持し、今回変更していない計算を再実行して新しい成果とはしない。

## 環境

- プロジェクトの`.venv`: Linux x64、CPython 3.12.14。依存版・導入・更新方法は[依存管理](dependencies.md)とlockを参照。
- `/workspace/.venvs/pyrir`は初期ツール環境の履歴。P2以降の通常開発ではリポジトリ内`.venv`を使う。
- CIはUbuntu 24.04 / Python 3.12.14とWindows Server 2025 / Python 3.12.10。将来の別Python・CPU構成は追加検証して対応範囲を広げる。
- クラウドはunrestricted / enforcedを確認。書込み不可のuv既定キャッシュを`/workspace/.cache/uv`へ変更してlockを生成した。環境設定の変更・再適用・Publishは行っていない。

## 次の一歩

P2.2は実装・ソフトウェア検証を完了。次の別依頼で**P2.3（逆フィルタ・IR推定）**へ進む。
P1.2/P1.3の有限逆FIR・線形畳み込み、尺度・実効カーネル・独立評価・資源条件を実装する。録再・GUIは後続工程で扱う。

## 次の担当者へ

`AGENTS.md` → 本書 → `decisions.md` → `roadmap.md` → `software-foundation.md` → `excitation-generation.md` → `dependencies.md` → `sweep-inverse-spec.md` → `measurement-spec.md` → `latency-spec.md` と関連する確認記録・対応表・履歴の順で読む。
P1.2/P1.3/P1.4 のスクリプトは数式・設計候補の確認用で、アプリ API の原型や依存確定ではない。本文確認・式の採用・数値確認・製品試験・実機試験を区別する。D015-A/B、D016-A/B は回答反映済み。旧来の前後校正案を初期の必須手順として復活させない。
Git の保存済み履歴は `git log` とリモートで確認する。文書の記載だけで push や Publish の成功を推測しない。
