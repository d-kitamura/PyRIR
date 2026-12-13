# 文献・資料台帳

更新: 2026-12-13（日本時間）。調査範囲は継続的に広げる。資料の数だけでなく、採用した式・前提・検証への対応を残す。
**R01/R02/R03/R04の本文指定範囲と補助資料を確認し、P1.1の文献照合を完了。R03はユーザー提供の著者稿を使用した。**

P1.2はR03の取得前に、当時取得済みの資料と独立導出で定義した（D022）。今回の[R03本文照合](research/p1-1-novak-notes.md)でも初期仕様との矛盾はなく、方式を維持する。
式の採用と疑義の判断は [P1.2 数値仕様](sweep-inverse-spec.md)と[独立導出記録](research/p1-2-derivations.md)、算術・例示条件の確認は[数値確認記録](research/p1-2-numerical-checks.md)を参照する。
具体的な取得 URL・ハッシュ・ページ・式・留保は[中核文献の読書記録](research/p1-1-literature-review.md)を参照。
P1.3ではMathWorksの公式公開資料R13/R18/R19を確認し、アプリの既定設定例とAPIの既定値を分けて[比較記録](research/p1-3-matlab-reference.md)に整理した。PyRIRの独立した既定値はD015-A/Bでユーザーが承認した。資料の確認だけを承認と扱ったものではない。
P2.4では採用済みSciPy 1.17.0の公開API説明S11/S12を確認し、窓・DFTの規約を[IRの時間・周波数解析](response-analysis.md)へ対応付けた。時間原点と処理前後の差の上界は離散有限和から独立に定義しており、未読の教科書・窓の論文を確認済みの根拠にはしない。

## 確認状態の定義

「候補」→「書誌確認」→「本文の指定範囲を確認」→「式・前提を仕様へ採用」→「実装と検証に対応付け」の順で管理する。
抄録を読んだこと、本文を読んだこと、規格準拠を立証したことは別。取得できなかった資料を読了扱いにしない。
転載権限のない全文はリポジトリに保存しない。リンク、最小限の引用、独自の要約、ページ・式番号を記録する。

## 中核論文・規格の調査候補

初期候補に対する照合状況を更新する。R01/R02/R03/R04の参照版を確認し、後続工程の未確認資料は候補のまま区別する。

| ID | 文献候補 | 調べる内容 | 優先工程・状態 |
| --- | --- | --- | --- |
| R01 | A. Farina (2000), *Simultaneous measurement of impulse response and distortion with a swept-sine technique*, AES 108th Convention, paper 5093. [著者公開 PDF](https://www.angelofarina.it/Public/Papers/134-AES00.PDF) | ESS、逆フィルタ、高調波応答と線形応答の分離の前提 | P1、表紙・§2/§4–7 の指定範囲確認。審査前の会議 preprint |
| R02 | S. Müller & P. Massarani (2001), *Transfer-Function Measurement with Sweeps*, JAES 49(6), 443–471. [AES](https://aes.org/publications/elibrary/elibrary-page/?id=10189) | スイープ測定の信号設計、S/N、ノイズ・非線形性、実務条件 | P1、§1/§2/§4/§5 の指定範囲確認。一部式の疑義は D021 |
| R03 | A. Novak, P. Lotton & L. Simon (2015), *Synchronized Swept-Sine: Theory, Application, and Implementation*, JAES 63(10), 786–798. [DOI](https://doi.org/10.17743/jaes.2015.0071) | 通常の ESS と SSS の相違、位相条件、高調波分離 | ユーザー提供のHAL著者稿で§1–8、付録A.1/A.2の説明・式を確認。[詳細](research/p1-1-novak-notes.md)。出版社確定版とは区別 |
| R04 | G.-B. Stan, J.-J. Embrechts & D. Archambeau (2002), *Comparison of Different Impulse Response Measurement Techniques*, JAES 50(4), 249–262. [ORBi](https://orbi.uliege.be/handle/2268/34825) | ESS・MLS 等の選択、測定条件による誤差 | P1、著者稿 pp.1–19 本文、指定図表を確認。条件付き比較として扱う |
| R05 | D. D. Rife & J. Vanderkooy (1989), *Transfer-Function Measurement with Maximum-Length Sequences*, JAES 37(6), 419–444. [AES](https://aes2.org/) | MLS の周期、線形性、非線形歪み、ESS との比較 | 他方式拡張、候補・本文未確認 |
| R06 | ISO 18233:2006, *Acoustics — Application of new measurement methods in building and room acoustics*. [ISO](https://www.iso.org/standard/40408.html) | 室内測定法の条件、妥当性、測定手順 | P7.4、Relatonの書誌・要旨を確認。規格本文・現行性未確認 |
| R07 | ISO 3382-1:2009, *Acoustics — Measurement of room acoustic parameters — Part 1: Performance spaces*. [ISO](https://www.iso.org/standard/40979.html) | 音響指標の測定条件、後の残響・室内指標への拡張 | P7.4、Relatonの書誌・要旨を確認。規格本文・現行性未確認 |
| R08 | ISO 3382-2:2008, *Acoustics — Measurement of room acoustic parameters — Part 2: Reverberation time in ordinary rooms*. [ISO](https://www.iso.org/standard/36201.html) | 一般室の残響測定。IR 測定の成功だけで指標を保証しないための条件整理 | P7.4、Relatonの書誌・要旨、Cor 1:2009の書誌を確認。規格本文・現行性未確認 |
| R09 | M. R. Schroeder (1965), *New Method of Measuring Reverberation Time*, JASA 37, 409–412 | エネルギー減衰曲線・残響解析の基礎 | P7.4、複数の文献表で書誌照合。等価性を独立導出。原著本文未確認 |
| R10 | A. Lundeby, T. E. Vigran, H. Bietz & M. Vorländer (1995), *Uncertainties of Measurements in Room Acoustics*, Acustica 81, 344–355 | 背景雑音、積分打切り、残響解析の不確かさ | P7.4、書誌と公開手法で交点推定を間接確認。原著本文未確認 |
| R11 | J. S. Bendat & A. G. Piersol, *Random Data: Analysis and Measurement Procedures*, 4th ed. | 伝達関数、スペクトル推定、平均化、統計的誤差 | P1/P6、版・該当章未確認 |
| R12 | A. V. Oppenheim & R. W. Schafer, *Discrete-Time Signal Processing*, 3rd ed. | 畳み込み、DFT、窓、離散化、数値実装の規約 | P1/P2、版・該当章未確認 |

ESS/SSS/MLS の手法比較、共通クロックの録再条件、時間変動、相対尺度・遅延測定の不確かさを調べる。
電気的ループバックの往復遅延推定、バッファ・開始オフセットの変動、校正結果の再利用条件を追加調査する。
D011 の確定に伴い、個別デバイス間のクロック補償の文献探索は開発対象から除外した。過去の提案は要求履歴と Git 履歴に残す。
規格の版が現行か、本文を適法に参照できるかも調査する。規格本文の未取得は、規格準拠の未検証として扱う。

## 公開解説・製品・実践資料

| ID | 資料 | 目的 | 今回の状態 |
| --- | --- | --- | --- |
| R13 | MathWorks: [Impulse Response Measurer 公開ヘルプ](https://www.mathworks.com/help/audio/ref/impulseresponsemeasurer-app.html)、[Measure and Manage Impulse Responses](https://www.mathworks.com/help/audio/ug/impulse-response-measurer-walkthrough.html) | 公開機能・設定項目とESSの既定設定例の比較。内部実装は参照しない | P1.3でR2026b表示の公式本文と例示画像を確認。確認節・ハッシュは[比較記録のMW-A/B](research/p1-3-matlab-reference.md)。アプリの実行試験は未実施 |
| R14 | [Room EQ Wizard](https://www.roomeqwizard.com/) の公開ヘルプ | レベル、タイミング参照、測定手順等の実践的な注意点 | 未取得・調査候補 |
| R15 | [pyfar](https://github.com/pyfar/pyfar)、[pyrato](https://github.com/pyfar/pyrato) | 科学音響 Python の用語・資料・独立比較候補 | pyrato README の案内とインストール節、pyfar の [平均の定義](research/p7-3-sweep-averaging.md)を確認。P7.4で[pyrato 1.1.0の教材と実装の一部](research/p7-4-rt-sources.md#methods)も照合。数値比較は未実施 |
| R16 | [Novak: Synchronized Swept-Sine 著者解説](https://ant-novak.com/pages/sss/) | SSS の高調波位相同期、HHFR とモデル核の区別 | 指定節の説明・数式を確認。R03 の原論文とは別資料。掲載コードの移植・実行は未実施 |
| R17 | 金田豊（2016）、[インパルス応答計測の基礎](https://www.kanedayyy.jp/asp/ASP/IRseminor2016.pdf)、日本音響学会第150回技術講習会 | ユーザー紹介の日本語資料。LTI、DFT、Log-SS、誤差・実務条件 | 取得済み・指定範囲を確認。[読書記録](research/p1-1-kaneda-notes.md)にスライド番号と適用条件を記載。全付録・全式の検証ではない |
| R18 | MathWorks: [sweeptone 公開ヘルプ](https://www.mathworks.com/help/audio/ref/sweeptone.html) | 公開APIの時間・周波数・レベル設定と版による相違を比較 | P1.3でR2026bのDescription、既定例、引数、Version Historyを確認。[比較記録のMW-C](research/p1-3-matlab-reference.md)。GUIの数値既定値とは区別 |
| R19 | MathWorks: [impzest 公開ヘルプ](https://www.mathworks.com/help/audio/ref/impzest.html) | 励振方式によるウォームアップ回数等のAPI上の区別を確認 | P1.3でR2026bのWarmupRuns、NumHarmonics、PaddingLength、SweepFrequencyRangeを確認。[比較記録のMW-D](research/p1-3-matlab-reference.md)。実装の移植・実行や出力比較は未実施 |

製品マニュアルは査読論文や測定原理の代替にしない。他ソフトとの結果一致だけで正しさを保証しない。
R13の公式ESS既定設定例では1 run・1 run当たり10秒・−6 dBFSを確認したが、開始／終了周波数・スイープ単体時間・終端無音の数値既定は今回のアプリ資料では未確認。44100 HzやASIOの表示は機器設定例として扱う。
R18の公開APIは目標スイープ6秒・終端無音4秒等を既定とする一方、R2026bでは同期条件に合わせた時間調整が追加され、実スイープは約6.157秒になる。R13の10秒の内訳をこのAPIから推定しない。画像を作成したアプリの版も未確認であり、取得HTMLのR2026b表示と同一視しない。

## 確認済みのライブラリ公開資料

S01–S08は2026-11-10にGitHubの開発ブランチ上の公開文書を取得。S09は同日のP1.3で0.5.3タグの公開説明を追加確認し、S10はP1.4でWikiの指定範囲を確認した。採用リリースの確定時に再確認する。
S11/S12は同日のP2.4で、リポジトリの`.venv`へ導入済みのSciPy 1.17.0の公開docstringと、下記の指定した公開ソース部分を確認した。リンクは対応版の参照先であり、今回Webページを新規取得したという意味ではない。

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
| S09 | [sounddevice 0.5.3 installation](https://github.com/spatialaudio/python-sounddevice/blob/0.5.3/doc/installation.rst)、[公開API説明](https://github.com/spatialaudio/python-sounddevice/blob/0.5.3/sounddevice.py) | ASIO導入、列挙・設定照会・AsioSettings・WasapiSettingsのdocstringを確認。[対応表](audio-support-matrix.md)に取得ハッシュ・範囲・限界を記録。採用版の確定や実装全体の監査ではない |
| S10 | [PortAudio公式Wiki: BufferingLatencyAndTimingImplementationGuidelines](https://github.com/PortAudio/portaudio/wiki/BufferingLatencyAndTimingImplementationGuidelines) | 文書状態、The User Model、User Model: Timingの指定範囲を確認。更新表示2020-09-30のDRAFTであり、現行ドライバの時刻精度を保証する資料ではない。[P1.4根拠記録L-E](research/p1-4-latency-sources.md)に取得日時・ハッシュ・解釈を保存 |
| S11 | SciPy 1.17.0 [`signal.windows.tukey`](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.signal.windows.tukey.html)、[公開ソース](https://github.com/scipy/scipy/blob/v1.17.0/scipy/signal/windows/_windows.py) | 導入版の同関数docstring全体と、`alpha`の分岐・半余弦区間・左右端を生成する式を確認。`alpha`はテーパー部分の割合、0は矩形、1はHann、`sym=True`は対称窓。PyRIRはIRへの対称窓として採用し、掲載例のピーク正規化・FFT振幅補正は採用しない。極小の正の`alpha`での演算上の問題と対処は[P2.4確認記録](research/p2-4-analysis-notes.md)に分けて記録 |
| S12 | SciPy 1.17.0 [`fft.fft`](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.fft.fft.html)、[`fft.rfft`](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.fft.rfft.html)、[`fft.rfftfreq`](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.fft.rfftfreq.html)、[`fft.next_fast_len`](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.fft.next_fast_len.html) | 導入版の`rfft`・`rfftfreq`・`next_fast_len`のdocstring全体、および`fft`の`norm`引数・NotesのDFT定義と説明を確認。負符号の複素指数、既定の順変換は無正規化、実入力の非負周波数成分、偶奇長とNyquist、標本間隔とHz、全長以上の実FFT向け長さ選択を確認。`next_fast_len`の返値は将来の実装で変わり得る。PyRIRの尺度・ラグ・ゼロ埋めの規約は[API仕様](response-analysis.md)へ対応付け |
| <a name="s13"></a>S13 | NumPy 2.3.5 [実数FFT](https://numpy.org/doc/2.3/reference/generated/numpy.fft.rfft.html)、SciPy 1.17.0 [hann](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.signal.windows.hann.html)・[hamming](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.signal.windows.hamming.html)・[blackman](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.signal.windows.blackman.html) | 2026-12-13に導入版の公開docstringで、実数FFTの共役関係とナイキスト、窓の周期型と対称型、係数を確認。N点の周期型をNumPyのN+1点の対称窓から末尾を除いて作り、SciPyの各窓の sym=False と照合。N = 8、32、2,048、4,096、8,192、32,768で絶対差の最大は3.34×10⁻¹⁶未満。片側振幅の規約は[D074](decisions.md#d074)で定義し、[直接有限和](../tests/test_gui_stft.py)で独立に確認した。 |

ライブラリの存在確認やドキュメント読解は、PyRIR で導入・検証済みという意味ではない。
P2.5では導入済みSciPy 1.17.0の`optimize.brentq`の説明・Parameters・Returns・Notes、およびbounded法の`maxiter`/`xatol`のdocstringをローカルで確認した。対応する公開説明は[`brentq`](https://docs.scipy.org/doc/scipy-1.17.0/reference/generated/scipy.optimize.brentq.html)と[`minimize_scalar(method='bounded')`](https://docs.scipy.org/doc/scipy-1.17.0/reference/optimize.minimize_scalar-bounded.html)。前者は連続関数の両端異符号、`xtol+rtol*abs(x)`と収束状態の確認を要求する。局所変数u・解析導関数・格子比較との組合せは[遅延実装](delay-estimation.md)へ対応付けた。Web本文の新規取得や引用されるBrent/Pressの書籍本文の読了は行っておらず、ライブラリの停止条件を物理遅延精度の保証とはしない。
S05–S08 は P1.1 で追加確認した範囲。[読書記録](research/p1-1-source-notes.md)に固定コミット、原本ハッシュ、読んだ節と解釈の限界を残した。
今回読んだ開発ブランチの資料と、今後採用するリリース版は区別する。採用版の API・ライセンスは各導入工程で改めて確認する。
S11に掲載されたHarris (1978), *On the use of Windows for Harmonic Analysis with the Discrete Fourier Transform*（DOI: `10.1109/PROC.1978.10837`）は参考文献欄で所在を確認しただけで、本文は未取得・未読。R11/R12の教科書も既存の未確認状態を維持する。ライブラリの窓やFFTの定義確認は、任意のIR切出し・窓設定が音響測定精度を満たすという立証ではない。

## 権利面で参照すべき一次資料

- [著作権法（e-Gov）](https://laws.e-gov.go.jp/law/345AC0000000048): 著作物・プログラム・複製や翻案等の規定と適用関係。今回は本文未照合。
- [日本法令外国語訳データベースの著作権法候補](https://www.japaneselawtranslation.go.jp/en/laws/view/4207/en): 接続拒否で本文未取得。翻訳・法令の時点にも注意する。
- 商標、特許、不正競争、適用契約は別の確認対象。関連権利の網羅調査は未実施。

本計画の法的説明は一般的整理であり、最新法令と個別事実に基づく判定を済ませたという主張ではない。

## 調査時の制約と次の手順

P0 / P1.1 開始時は通信先が制限され、Farina PDF、Novak 著者サイト、DOI、Crossref 等の取得が403だった。
必要な4ホストの許可を環境設定ドラフトに保存して反映を待っていた。この経緯は[要求履歴](history/2026-11-10.md)に保持する。

環境公開後の再開時は unrestricted / enforced を確認し、新しい接続で以下を取得できた。設定の変更・再適用・Publish は行っていない。

- R01: 著者公開 PDF。
- R02: 旧東京電機大学金田研究室の公開資料サイトの PDF。AES は書誌・購入案内、他の旧著者／機関リンクは503/404等で、これらから本文を読んだとはしない。
- R04: Liège 大学 ORBi の公開著者稿。誌面版のコピー請求は行わず、公開著者稿を参照。
- R03: 当初はCrossref・著者業績一覧による書誌のみ。その後、ユーザー添付で著者稿本文を入手・照合した。R16は別資料の著者公開解説。

以前はHALの `hal-02504321` と出版社の公開先が403を返し、R03の本文照合を残していた。今回、ユーザー提供の著者稿で用語・位相条件・逆処理の前提を確認し、この残件を解消した。
添付ファイルを使った確認であり、HAL／出版社への接続復旧は主張しない。環境設定の変更・Publishは行っていない。
P1時点で未読のR05・規格等はその状態を明記し、数値実装・実機精度・規格準拠の確認とは区別する。

P1.3では2026-11-10 UTCにR13の公式ヘルプと手順解説、R18/R19の公式APIヘルプをHTTP 200で取得した。P0時点のR13接続拒否は過去の経緯として残し、現在の確認状態は上記のとおり更新した。取得版・確認節・画像との照合・未確認値は[比較記録](research/p1-3-matlab-reference.md)に残す。原HTML・画像はリポジトリへ転載せず、環境設定の変更・Publishも行っていない。

P1.4ではR17の直結・開始ずれ・クロストーク、S07の相関符号、S08のAPI時刻、R13の公開ループバック機能を、既存取得原本のハッシュを確認して再読した。S10は新規取得。[根拠記録](research/p1-4-latency-sources.md)は原本再読・新規取得・独自の推論を区別する。今回の資料には普遍的な反復回数・誤差上限・校正有効期間の数値はなく、PyRIR側の技術案として別に定義する。

<a name="sweep-averaging"></a>

## P7.3の反復スイープと同期加算平均（2026-12-12）

[反復で何を平均するか](research/p7-3-sweep-averaging.md)に、R17の同期加算と連続取得、R02のスイープ測定の限界、R13とR19の公開設定を既存の読書記録から整理した。今回の再取得ではこれらの原資料への接続が拒否された。R15の[線形平均と振幅平均の違い](https://github.com/pyfar/pyfar/blob/2c1bbd6ef368f15c67c8c51cfa3a45eca365ef2f/pyfar/dsp/dsp.py#L2485-L2504)は新たに公開説明を取得して確認した。固定された逆フィルタと平均の順序、雑音低減の条件、時間ずれの影響は独立に導出した。MATLABアプリ内部で平均する段階は未確認。

## P7.4の残響時間（2026-12-13）

[D085](decisions.md#d085)では試算値・その2倍での再回帰と、時間をずらした平均による交点後の検査、低域の直前1区間を使う仮更新を導入した。いずれもPyRIRの技術判断。[解析解・回帰試験](research/p7-4-post-sensitivity.md)、[別の乱数での評価](research/p7-4-home-checks.md)、[低域の境界](research/p7-4-low-boundary.md)、[スイープ録音の模擬試験](research/p7-4-home-sweep.md)で検証し、D084までの調査結果や規格の条件とは区別する。

[D084](decisions.md#d084)の補正を保った終端試算、交点以降のエネルギー検査と低域の再推定はPyRIR独自の実装。従来の文献調査を引き継ぎ、有限標本の幾何級数による補完と[新旧58条件の比較](research/p7-4-tail-checks.md)で検証した。閾値は文献や規格の指定値とは区別する。

[D083](decisions.md#d083)の局所的な雑音の推定と指標ごとの感度検査は、[D082の文献調査](research/p7-4-rt-sources.md)を基にしたPyRIR独自の追加判定。平均区間・3 dB・5%の組合せを文献や規格の指定条件として扱わない。[無雑音の同一波形を基準にした比較と反例](research/p7-4-noise-checks.md)を記録した。

[D082で採用した処理](decisions.md#d082)は、逆積分、平均雑音パワー減算、交点推定と離散末尾補完を組み合わせた独立実装。[合成信号での検証](research/p7-4-decay-checks.md)と以下の原本・規格や外部実装との照合は別に記録する。pyratoへの依存は追加していない。

[文献ごとの確認箇所・相違と制約](research/p7-4-rt-sources.md)／[独立導出、誤差の比較、設計案](research/p7-4-reverberation.md)。R06～R10・R15に加え、以下の資料、著者公開の学術資料、複数の解析ソフトを調査した。

| ID | 資料 | 論点 | 確認状態 |
| --- | --- | --- | --- |
| R20 | W. T. Chu (1978), *Comparison of reverberation measurements using Schroeder's impulse method and decay-curve averaging method*, JASA 63, 1444–1450 | 平均雑音パワーの減算 | R15の説明経由。原著本文未確認 |
| R21 | M. Guski & M. Vorländer (2014), [Comparison of Noise Compensation Methods for Room Acoustic Impulse Response Evaluations](https://doi.org/10/f5vxx2) | 交点、雑音の減算と末尾補完の併用 | R15の書誌と手法の説明。原著の比較結果は未確認 |
| R22 | C. C. J. M. Hak ほか (2012), [Measuring Room Impulse Responses: Impact of the Decay Range on Derived Room Acoustic Parameters](https://doi.org/10.3813/aaa.918574) | 減衰幅と指標の偏り | phonometryの文献表。原著本文未確認 |
| R23 | [IEC 61260-1:2014](https://webstore.iec.ch/publication/5063) | オクターブ帯域フィルタの仕様 | Relatonの書誌・要旨。規格本文・クラス適合は未確認 |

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


## P4.1の採用版・音声照会の追加確認

2026-11-11にsounddevice 0.5.6の公開ドキュメント・PyPIメタデータ・Windows amd64配布物とPortAudio公開契約を照合した。0.5.3を参照したP1.3の履歴を保持し、採用版の条件は[音声照会の公開資料確認](research/p4-1-audio-sources.md)へ分ける。ASIOのimport前有効化、selectorとstream数、WASAPIの形式・レート変換条件、未開始open、公開APIで取得不能な機器情報を実装へ反映する。物理的な同期・録再の確認ではない。

<a name="monitor-asio"></a>

## P7.2aのASIOモニターでの形式照会と接続（2026-12-12）

1. [sounddevice 0.5.6](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/src/sounddevice.py#L668-L708) の `check_input_settings` と `check_output_settings` は、それぞれ一方向だけで `Pa_IsFormatSupported` を呼ぶ。ストリームの[作成](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/src/sounddevice.py#L915)と[開始](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/src/sounddevice.py#L1128)は別の呼出し。
2. PortAudio v19.7.0の[共通処理](https://github.com/PortAudio/portaudio/blob/v19.7.0/src/common/pa_front.c#L1034-L1261)では、形式照会と接続の両方で `ValidateOpenStreamParameters` を実行する。[ASIOの形式照会](https://github.com/PortAudio/portaudio/blob/v19.7.0/src/hostapi/asio/pa_asio.cpp#L1492-L1555)は、機器がまだ開いていない場合にドライバを読み込み、対応チャンネル数や標本周波数を確認して解放する。[ASIOの接続](https://github.com/PortAudio/portaudio/blob/v19.7.0/src/hostapi/asio/pa_asio.cpp#L2045-L2176)では同一機器、チャンネルの選択と数を確認し、実際の標本周波数を検証・設定する。
3. [学校PCで以前取得した一覧](research/school-p63-devices-02.json)は `PortAudio V19.7.0-devel, revision unknown`。上記公開版と今回使われたDLLとの完全一致やメーカー内部の処理時間は未確認。呼出しを減らせる根拠と、実機での短縮幅は区別する。[D068](decisions.md#d068)
