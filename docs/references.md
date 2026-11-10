# 文献・資料台帳

更新: 2026-11-10（日本時間）。調査範囲は継続的に広げる。資料の数だけでなく、採用した式・前提・検証への対応を残す。
**中核測定論文の本文調査はまだ完了していない。以下の候補の書誌情報・版・式は P1 で照合する。**

## 確認状態の定義

「候補」→「書誌確認」→「本文の指定範囲を確認」→「式・前提を仕様へ採用」→「実装と検証に対応付け」の順で管理する。
抄録を読んだこと、本文を読んだこと、規格準拠を立証したことは別。取得できなかった資料を読了扱いにしない。
転載権限のない全文はリポジトリに保存しない。リンク、最小限の引用、独自の要約、ページ・式番号を記録する。

## 中核論文・規格の調査候補

以下の書誌は既知の情報に基づく初期リストで、今回のオンライン本文照合は未実施。誤記や新版があれば履歴付きで訂正する。

| ID | 文献候補 | 調べる内容 | 優先工程・状態 |
| --- | --- | --- | --- |
| R01 | A. Farina (2000), *Simultaneous measurement of impulse response and distortion with a swept-sine technique*, AES 108th Convention, paper 5093. [著者公開 PDF 候補](https://www.angelofarina.it/Public/Papers/134-AES00.PDF) | ESS、逆フィルタ、高調波応答と線形応答の分離の前提 | P1、取得不可・本文未確認 |
| R02 | S. Müller & P. Massarani (2001), *Transfer-Function Measurement with Sweeps*, JAES 49(6), 443–471. [AES](https://aes2.org/) | スイープ測定の信号設計、S/N、ノイズ・非線形性、実務条件 | P1、候補・本文未確認 |
| R03 | A. Novak, P. Lotton & L. Simon (2015), *Synchronized Swept-Sine: Theory, Application, and Implementation*, JAES 63(10), 786–798. [DOI 候補](https://doi.org/10.17743/jaes.2015.0071) | 通常の ESS と SSS の相違、位相条件、高調波分離 | P1 用語確認、拡張時の精読。DOI・本文未照合 |
| R04 | G.-B. Stan, J.-J. Embrechts & D. Archambeau (2002), *Comparison of Different Impulse Response Measurement Techniques*, JAES 50(4), 249–262. [AES](https://aes2.org/) | ESS・MLS 等の選択、測定条件による誤差 | P1、候補・本文未確認 |
| R05 | D. D. Rife & J. Vanderkooy (1989), *Transfer-Function Measurement with Maximum-Length Sequences*, JAES 37(6), 419–444. [AES](https://aes2.org/) | MLS の周期、線形性、非線形歪み、ESS との比較 | 他方式拡張、候補・本文未確認 |
| R06 | ISO 18233:2006, *Acoustics — Application of new measurement methods in building and room acoustics*. [ISO](https://www.iso.org/) | 室内測定法の条件、妥当性、測定手順 | P1/P6、版・本文未確認 |
| R07 | ISO 3382-1:2009, *Acoustics — Measurement of room acoustic parameters — Part 1: Performance spaces*. [ISO](https://www.iso.org/) | 音響指標の測定条件、後の残響・室内指標への拡張 | 拡張段階、版・本文未確認 |
| R08 | ISO 3382-2:2008, *Acoustics — Measurement of room acoustic parameters — Part 2: Reverberation time in ordinary rooms*. [ISO](https://www.iso.org/) | 一般室の残響測定。IR 測定の成功だけで指標を保証しないための条件整理 | 拡張段階、版・本文未確認 |
| R09 | M. R. Schroeder (1965), *New Method of Measuring Reverberation Time*, JASA 37, 409–412 | エネルギー減衰曲線・残響解析の基礎 | 残響解析拡張、候補・本文未確認 |
| R10 | A. Lundeby, T. E. Vigran, H. Bietz & M. Vorländer (1995), *Uncertainties of Measurements in Room Acoustics*, Acustica 81, 344–355 | 背景雑音、積分打切り、残響解析の不確かさ | P6/残響拡張、候補・本文未確認 |
| R11 | J. S. Bendat & A. G. Piersol, *Random Data: Analysis and Measurement Procedures*, 4th ed. | 伝達関数、スペクトル推定、平均化、統計的誤差 | P1/P6、版・該当章未確認 |
| R12 | A. V. Oppenheim & R. W. Schafer, *Discrete-Time Signal Processing*, 3rd ed. | 畳み込み、DFT、窓、離散化、数値実装の規約 | P1/P2、版・該当章未確認 |

ESS/SSS/MLS の手法比較、共通クロックの録再条件、時間変動、相対尺度・遅延測定の不確かさを調べる。
電気的ループバックの往復遅延推定、バッファ・開始オフセットの変動、校正結果の再利用条件を追加調査する。
D011 の確定に伴い、個別デバイス間のクロック補償の文献探索は開発対象から除外した。過去の提案は要求履歴と Git 履歴に残す。
規格の版が現行か、本文を適法に参照できるかも調査する。規格本文の未取得は、規格準拠の未検証として扱う。

## 公開製品・実践資料

| ID | 資料 | 目的 | 今回の状態 |
| --- | --- | --- | --- |
| R13 | [MathWorks: Impulse Response Measurer 公開ヘルプ](https://www.mathworks.com/help/audio/ref/impulseresponsemeasurer-app.html) | 公開機能と設定項目の比較表。内部実装は参照しない | HTTPS プロキシが接続を拒否、本文未取得 |
| R14 | [Room EQ Wizard](https://www.roomeqwizard.com/) の公開ヘルプ | レベル、タイミング参照、測定手順等の実践的な注意点 | 未取得・調査候補 |
| R15 | [pyfar](https://github.com/pyfar/pyfar)、[pyrato](https://github.com/pyfar/pyrato) | 科学音響 Python の用語・資料・独立比較候補 | pyrato README の案内とインストール節のみ確認。算法・妥当性の検証は未実施 |

製品マニュアルは査読論文や測定原理の代替にしない。他ソフトとの結果一致だけで正しさを保証しない。

## 確認済みのライブラリ公開資料

いずれも 2026-11-10 に GitHub の開発ブランチ上の公開文書を取得。採用リリースの確定時に再確認する。

| ID | 取得元 | 実際に確認した範囲・計画への反映 |
| --- | --- | --- |
| S01 | [sounddevice installation.rst](https://github.com/spatialaudio/python-sounddevice/blob/master/doc/installation.rst) | Windows の pip 導入では PortAudio が同梱されること、Linux では別途必要な場合があること、ASIO は既定で無効で明示的な有効化条件があること。採用版の Windows 試験を工程化 |
| S02 | [SoundFile README](https://github.com/bastibe/python-soundfile/blob/master/README.rst) | NumPy / CFFI / libsndfile、WAV 等の入出力、ライブラリの配布・ライセンスの区別。保存精度と native dependency を確認事項へ |
| S03 | [PyInstaller README](https://github.com/pyinstaller/pyinstaller/blob/develop/README.rst) | クロスコンパイラではなく、Windows アプリは Windows で作成するという説明。Windows ビルド・クリーン環境試験を別工程へ |
| S04 | [pyrato README](https://github.com/pyfar/pyrato/blob/main/README.md) | ドキュメント、ワークショップ、関連例の所在。今後の調査先として登録 |
| S05 | [SciPy `chirp` 公開 docstring](https://github.com/scipy/scipy/blob/2bc4099d1e83526edfab71b8af1c88b72af623d1/scipy/signal/_waveforms.py) | logarithmic の瞬時周波数、位相との関係、cycles/radians、`phi` の度単位、既定の cosine / linear を確認。ESS 測定原理の論文の代替にはしない |
| S06 | [SciPy `fftconvolve` 公開 docstring](https://github.com/scipy/scipy/blob/2bc4099d1e83526edfab71b8af1c88b72af623d1/scipy/signal/_signaltools.py) | full の離散線形畳み込み、N+M−1 の長さ、same / valid の切り出しの意味を確認 |
| S07 | [SciPy `correlate` / `correlation_lags` 公開 docstring](https://github.com/scipy/scipy/blob/2bc4099d1e83526edfab71b8af1c88b72af623d1/scipy/signal/_signaltools.py) | 引数順・ラグ符号・複素共役・mode・配列添字とラグの区別を確認。遅延推定法の最終選定ではない |
| S08 | [PortAudio 公開 API 説明](https://github.com/PortAudio/portaudio/blob/1ca0eeedb678c3cca80f3306c474d69a7a4b5278/include/portaudio.h) | ADC/DAC 時刻、ストリーム時間、希望遅延と API 推定値、underflow / overflow、callback の制約を確認。実機の時刻精度は未検証 |

ライブラリの存在確認やドキュメント読解は、PyRIR で導入・検証済みという意味ではない。
S05–S08 は P1.1 で追加確認した範囲。[読書記録](research/p1-1-source-notes.md)に固定コミット、原本ハッシュ、読んだ節と解釈の限界を残した。
今回読んだ開発ブランチの資料と、今後採用するリリース版は区別する。採用版の API・ライセンスは各導入工程で改めて確認する。

## 権利面で参照すべき一次資料

- [著作権法（e-Gov）](https://laws.e-gov.go.jp/law/345AC0000000048): 著作物・プログラム・複製や翻案等の規定と適用関係。今回は本文未照合。
- [日本法令外国語訳データベースの著作権法候補](https://www.japaneselawtranslation.go.jp/en/laws/view/4207/en): 接続拒否で本文未取得。翻訳・法令の時点にも注意する。
- 商標、特許、不正競争、適用契約は別の確認対象。関連権利の網羅調査は未実施。

本計画の法的説明は一般的整理であり、最新法令と個別事実に基づく判定を済ませたという主張ではない。

## 調査時の制約と次の手順

P0 では `www.mathworks.com`、`www.angelofarina.it`、`www.japaneselawtranslation.go.jp` への接続がプロキシで 403 となった。
P1.1 開始時もパッケージ配布先等に限定された通信設定が適用中で、次の取得要求は 403 だった。

- `https://www.angelofarina.it/Public/Papers/134-AES00.PDF` — Farina 本文。
- `https://ant-novak.com/pages/sss/` — Novak 著者サイト候補。接続前に拒否されており、そのページの内容・リンクも未確認。
- `https://doi.org/10.17743/jaes.2015.0071` — R03 の DOI 候補の照合。
- `https://api.crossref.org/works/10.17743/jaes.2015.0071` — R03 の書誌照合。

これら4ホストの許可を環境設定ドラフトへ追加・保存済み。既存の package_managers プリセットは保持した。
保存後の runtime 確認ではカスタム許可ホストは空のままであり、実際の通信許可への反映は未確認。
利用者が環境設定で変更を保存した後、設定状態と新しい接続で確認する。論文サイトへのリダイレクトで追加ホストが必要になれば、その具体的な取得先を調べる。
P1.1 では取得可能な GitHub の API 文書を確認し、[理論初稿](measurement-theory.md)を作成したが、中核論文の本文照合は完了していない。
未確認のホストを一括で許可したり、ネットワーク制限を迂回したりしない。

## 今後の読書記録テンプレート

```text
資料 ID / 正式書誌 / URL または DOI / 版 / 確認日:
確認状態・実際に読んだページや節:
測定対象と仮定:
採用・比較する式（式番号、記号と単位）:
離散化・正規化・窓・時間原点に関する注意:
文献同士の一致点・相違点:
対応する仕様・コード・検証ケース:
未解決点・適用できない条件:
引用・ライセンス上の条件:
```
