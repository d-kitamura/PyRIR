# P1.1 — 今回確認できた公開 API 文書

確認日: 2026-11-10（日本時間）。状態: **公開 API 文書の指定範囲を確認済み**。
これは通信制限下での先行確認の記録。その後のR01/R02/R03/R04本文確認とP1.1完了は[論文読書記録](p1-1-literature-review.md)を参照。
本書はライブラリの関数仕様と取得処理の制約を記録する。ESS の測定原理に関する査読文献の代替にはしない。
確認した Git コミットは参照資料の版を固定するためのもので、PyRIR が採用する依存バージョンの決定ではない。
API の docstring・公開ヘッダーの説明を読み、以下は独自の要約として記述した。関数の実装コードや文書全文は転記していない。

## 1. 取得元と確認範囲

取得ログ `/tmp/pyrir-p11-sources/manifest.json` の3件の成功記録について、取得ファイルの SHA-256 が記録値と一致することを確認した。
一時ファイルの永続性には依存せず、以下の不変 URL とハッシュを参照元とする。

| 資料 | 不変 URL | 今回読んだ範囲 |
| --- | --- | --- |
| SciPy `_waveforms.py` | [固定コミットの原本](https://raw.githubusercontent.com/scipy/scipy/2bc4099d1e83526edfab71b8af1c88b72af623d1/scipy/signal/_waveforms.py) | `chirp` の Parameters、Returns、Notes、Examples の docstring |
| SciPy `_signaltools.py` | [固定コミットの原本](https://raw.githubusercontent.com/scipy/scipy/2bc4099d1e83526edfab71b8af1c88b72af623d1/scipy/signal/_signaltools.py) | `fftconvolve`、`correlate`、`correlation_lags` の docstring |
| PortAudio `include/portaudio.h` | [固定コミットの原本](https://raw.githubusercontent.com/PortAudio/portaudio/1ca0eeedb678c3cca80f3306c474d69a7a4b5278/include/portaudio.h) | `PaTime`、`PaStreamParameters`、`Pa_IsFormatSupported`、`PaStreamCallbackTimeInfo`、callback 状態フラグ、`PaStreamCallback`、`Pa_OpenStream`、`PaStreamInfo`、`Pa_GetStreamTime` の公開説明 |

原本の識別情報:

```text
SciPy commit: 2bc4099d1e83526edfab71b8af1c88b72af623d1
scipy/signal/_waveforms.py
SHA-256: bfd8eed7f21572a65a4d8d00c0d04e6a1b490dc2edd5784a6cb09d9db588f469
scipy/signal/_signaltools.py
SHA-256: 85be0fa304bd86261fadcec817ccfa36a89ef03090bbbcb681c79d4eaf1a5ab4

PortAudio commit: 1ca0eeedb678c3cca80f3306c474d69a7a4b5278
include/portaudio.h
SHA-256: e952a9550d139ff482c85f55212785c554c0a564b81085aaf0af53ae23ac131c
```

SciPy の確認には、原本から抽出した `chirp.txt`、`fftconvolve.txt`、`correlate.txt`、`correlation_lags.txt` を使用した。
上のハッシュは抽出テキストではなく取得した原本全体の識別値であり、原本全体を精読したという意味ではない。

## 2. SciPy の仕様から確認したこと

### `chirp`

- `method='logarithmic'` の瞬時周波数は `f(t) = f0 * (f1/f0)**(t/t1)` と説明され、geometric / exponential chirp とも呼ばれる。
- 周波数の単位は時刻単位あたりの cycles。位相は `2*pi*f(t)` の積分で、引数 `phi` は度。既定の実数出力は cosine。
- `f0` と `f1` は非ゼロで同符号という API 条件がある。API は音響測定に適した帯域・時間・レベルを自動選定するものではない。
- **計画への反映:** 時間単位、cycles/radians、初期位相、sin/cos の違いを P1.2 の信号仕様で明示する。API の既定値を測定の既定値に直結させない。
- **確認の限界:** この docstring からは、ESS 逆フィルタの正規化や SSS の高調波位相条件、測定精度の保証は得られない。

### `fftconvolve`

- `mode='full'` は離散線形畳み込み全体で、1次元入力長 `N` と `M` に対し長さは `N+M-1`。
- `same` は第1入力の長さに合わせて full の中央部分を返す。`valid` はゼロ埋めに依存しない部分を返す。
- **計画への反映:** 全畳み込みと切り出しを別の操作として仕様化し、切り出しによる時間原点・尾部の変化を追跡する。
- **確認の限界:** FFT による畳み込みが使えることは、逆フィルタが測定系を正しく復元する証拠ではない。独自 FFT 処理で循環畳み込みを避ける条件は別途定義する。

### `correlate` と `correlation_lags`

- `correlate(x, y, 'full')` の1次元定義は第1系列と、ラグだけずらした第2系列の複素共役との積和。ラグ範囲は `-(M-1)` から `N-1`。
- `correlation_lags` は入力長と mode に対応するラグ配列を返す。相関配列の添字そのものとラグを混同しない。
- `correlate` の文書は偶数長の `same` における `correlate2d` との1添字差にも注意を促している。
- **計画への反映:** 遅延測定では引数順序、ラグ符号、長さ、mode を仕様化し、正負の既知遅延と異なる入力長で検証する。
- **確認の限界:** API の相関例は、音響伝搬時間や直接音の到来を正確に推定できることの保証ではない。極性反転、複数ピーク、経路フィルタ、低 SNR の扱いも別途必要。

## 3. PortAudio の仕様から確認したこと

- 全二重ストリームの `sampleRate` は入力・出力に共通の要求値。`PaStreamInfo.sampleRate` は実周波数を把握できなければ要求値のままになるため、返却値を独立したクロック精度測定と扱わない。
- `suggestedLatency` は希望値であり、開いたストリームの `inputLatency` / `outputLatency` と大きく異なる場合がある。後者も実装が利用できる情報に基づく推定値。
- callback には入力バッファ先頭の ADC 時刻、出力バッファ先頭の DAC 時刻、callback 呼出時刻が渡される。同じストリームの `Pa_GetStreamTime()` と共通の時間基準で、時刻の原点自体は未規定。
- 固定の `framesPerBuffer` は host API によって追加バッファと遅延を生む場合がある。全二重であることだけを、開始オフセットや遅延の一定性の証拠にしない。
- underflow / overflow フラグは入力のゼロ挿入・破棄、出力の挿入・破棄等を示す。波形ファイルが生成されたことだけでは取得成功と判定できない。
- callback は期限を守る必要があり、ファイルアクセス、メモリ確保、予測不能に待つ処理等を避ける説明がある。重い解析・保存を取得処理から分離する根拠となる。
- **計画への反映:** 要求値・API 報告値・電気ループバック実測値を別々に保存する。D019 の往復遅延測定を、API 報告値の単純な合算で代替しない。
- **確認の限界:** API 文書は、特定の Windows 機器や host API の時刻精度・共有ハードウェアクロックを実測で証明するものではない。D011 の対象条件と実機検証は維持する。

## 4. 資料の記載と数学的推論を分ける

以下は API 文書そのものの結論ではなく、PyRIR の設計のために整理する一般的な数学的推論。
測定用の採用仕様と数値精度の確認は P1.2 以降で行う。

- LTI の畳み込みモデルに逆フィルタを適用しても、有限帯域・有限長の励振との畳み込みが理想デルタになるとは限らない。実効カーネルを介した誤差と雑音の影響を評価する必要がある。
- 単一の既知遅延を持ち、相関ピークで識別できる信号なら、録音系列を第1引数、参照系列を第2引数とした相関で遅延の符号を検証できる。実際の音響応答の最大ピークが直接音に一致するとは限らない。
- 共通サンプルレートの API 引数、共通の時刻 API、ハードウェアの共通クロック、別セッション間で再利用できる一定の往復遅延は、それぞれ異なる条件。

## 5. 当時の未取得資料と残作業（履歴）

以下は環境公開前の記録。その後R01/R02/R04を取得し、さらにユーザー提供のR03著者稿で本文照合を完了した。以下の当時の未取得状態は履歴として保持する。

Farina の著者公開 PDF、Novak の著者サイト、DOI、Crossref の取得要求はプロキシで 403 となり、本文・書誌の追加照合はできなかった。
`www.angelofarina.it`、`ant-novak.com`、`doi.org`、`api.crossref.org` を通信許可に加えるドラフトが提案されているが、利用者による環境設定の Save と、その後の接続確認を待つ状態。
ドラフト保存を実際のアクセス許可適用や論文の取得成功とは扱わない。リダイレクト先が別ホストなら追加確認が必要になる。

`sounddevice.py` はコミット `283f40d6ebdedda2c0d609c41a6a14476c1dc87e` の指定パス取得が 404 だったため、今回の確認済み資料には含めない。
過去に確認した sounddevice のインストール文書とは別の取得記録である。

主要論文について、実際に読んだ節・ページ・式、ESS と SSS の前提、非線形性・有限長・雑音の注意点を対応付ける作業が残る。
現段階で完了したのは上記 API 文書の限定的な確認であり、P1.1 の中核論文レビュー完了、測定コードの実装、実機検証を意味しない。
