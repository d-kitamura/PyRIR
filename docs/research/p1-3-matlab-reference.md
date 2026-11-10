# P1.3 — Impulse Response Measurer の公開設定との比較

確認日: 2026-11-10 UTC。ユーザーの提案を受け、MathWorksの公式公開ヘルプを参照した。
目的は設定項目・値の意味・操作上の区別を比較すること。MATLABの非公開コードは参照せず、公開ページに掲載されたコードの移植・実行も行っていない。
PyRIRの数式は既存の公開文献と独立導出に基づく。以下の値をPyRIRの承認済み既定値とは扱わない。

## 1. 取得した資料と版

いずれもHTTP 200で取得。各HTMLの `mwDocMetadata.release` とページ表示は **R2026b**。
HTML本文・画像は一時領域で確認し、リポジトリには転載しない。ハッシュは取得版の識別用であり、動作検証の証拠ではない。

| ID | 公開資料・確認箇所 | SHA-256（取得HTML） |
| --- | --- | --- |
| MW-A | [Impulse Response Measurer](https://www.mathworks.com/help/audio/ref/impulseresponsemeasurer-app.html): Description、Parameters/Method、Version History | `1cd533f0f7e65ae9cb042b7a7b039c4bba7b620b0c7847682f92934bcb626284` |
| MW-B | [Measure and Manage Impulse Responses](https://www.mathworks.com/help/audio/ug/impulse-response-measurer-walkthrough.html): Configure Audio I/O System、Configure IR Acquisition Method、Acquire IR Measurements、Export IR Measurements | `618a627379610ec32469c948b41a149f91d2512d4e0a9fb16bb44bb2a06badf6` |
| MW-C | [sweeptone](https://www.mathworks.com/help/audio/ref/sweeptone.html): Description、Default Parameters例、Input Arguments、Name-Value Arguments、Version History | `87fab08af71afd78a0511d3492fe4e9d407369dac2e40b2d7f32de35afb2c54b` |
| MW-D | [impzest](https://www.mathworks.com/help/audio/ref/impzest.html): WarmupRuns、NumHarmonics、PaddingLength、SweepFrequencyRange | `330f23e004533af7e283fa67057879a0623337e12a8ae509affb948f4bdd6e56` |

取得時刻: MW-A/Dは11:11:58 UTC、MW-B/Cは11:12:33–34 UTC。
以前のR13取得失敗とは異なり、今回の参照は公式本文の取得成功に基づく。環境設定の変更・Publishは行っていない。

## 2. アプリの既定値として確認できた範囲

MW-Aで明示された方式の既定は **MLS**。PyRIRの初期ESSはユーザー決定D002を維持する。
MW-Bの取得例には「Swept Sineを既定設定で使用する」という説明があり、対応する画面とエクスポート表で次の値を確認できる。
これは**公式の既定設定例の記載**であり、ローカルMATLABを起動して新規設定を検証したものではない。

| 項目 | 公開資料で確認した値・規約 | 証拠の種類と留保 |
| --- | --- | --- |
| Number of Runs | 1 | MW-Bの既定設定例の画面・保存表。独立したCapture操作を2回行う例であり、1測定内の反復回数2とは異なる |
| Duration per Run | 10秒 | MW-Bの既定設定例。スイープ単体ではなく、終端無音を含む1 runの時間 |
| Excitation Level | −6 dBFS | MW-Bの既定設定例の画面・保存表。音圧や電圧の校正値とは異なる |
| サンプルレート | 44100 Hzの表示例 | MW-Bの機器設定・保存表。すべての機器での固定既定値とは断定しない |
| ドライバ・フレーム長 | ASIO、frame=`auto`の表示例 | MW-Bの機器設定例。サンプルレートとフレーム長の有効値はデバイスに依存すると本文に明記 |
| Latency Compensation | 例ではNone | MW-Bで本例は遅延測定しないと明記。アプリ全体の既定値であるとの断定は避ける |
| 開始・終了周波数、スイープ単体時間、終端無音の数値既定 | 今回確認したアプリ文面・画面では数値未確認 | APIの既定値をそのままアプリの値に置き換えない |
| 終端無音 | `End silence = Duration per Run − Sweep duration` | MW-Aに読み取り専用の値と明記。MW-Bによれば、この区間も録音を継続する |
| ESSの時間上限 | スイープ＋終端無音の合計60秒 | MW-AのParameters。Version Historyには「60秒未満」という表現もあり、境界の実機動作は未確認 |

画像も目視で照合した。

- [アプリの全体画面](https://www.mathworks.com/help/audio/ref/impulseresponsemeasurer-app-001.png): SHA-256 `62ea15813299c34da5b1ddb9b6766be662f1beb447cc8c51a6fca3f002c545d5`。
- [MW-BのESS取得画面](https://www.mathworks.com/help/audio/ug/irm-swept-sine-twice-mono.png): SHA-256 `3ba772f5c9e6189fc795e344476b38a590ce059ceea293eef49d97dfee1a1f9c`。画像内の取得日は2026-02-03。ヘルプの現在の版表示と、画像を作成したアプリの版が同じとは確認できない。
- MW-Bには別にMLSの設定説明画像もあり、2 runs・0.5秒・−6 dBFSが表示される。これは前述のESS既定設定例と混ぜない。

## 3. 公開APIの既定値はアプリと分ける

MW-Cの `sweeptone` は別の公開APIである。**R2026bでは信号生成の仕様変更がある**ため、GUIの画面や過去版から実波形を推測しない。

| 引数・動作 | R2026bの公開APIの既定 | 記載箇所 |
| --- | --- | --- |
| `swDur` | 目標6秒、許容範囲0.5–60秒 | Input Arguments。現在は実時間そのものの指定ではない |
| 実際のスイープ時間 | 約6.157秒 | Descriptionと既定例。公開された時間調整式では約6.156970秒になる |
| `silDur` | 4秒 | Input Arguments |
| `fs` | 44100 Hz | Input Arguments |
| `ExcitationLevel` | −6 dB、許容範囲−42–0 dB | Name-Value Arguments。振幅を `10^(a/20)` 倍する規約 |
| `SweepFrequencyRange` | 10–22000 Hz | 既定例・Name-Value Arguments。最大周波数はfs/2以下というAPI条件 |
| フェード | R2026bでsine窓からKaiser–Bessel由来の窓へ変更 | Version History。PyRIRのP1.2で定義したsin²窓とは別 |

R2026bでは高調波解析への対応に伴い、SSSの位相条件に合わせてスイープ時間を調整すると説明している。
既定APIの実スイープ約6.157秒＋無音4秒は約10.157秒であり、GUIの既定設定例の「1 run 10秒」を内訳6.157＋4秒だと断定できない。
PyRIRは通常ESSの終端を含まない標本化・明示したNsを基準にしているため、この時間調整方式へ自動的に切り替えない。

MW-Cの振幅例にあるV表記は、PyRIRの機器出力電圧やSPLを決定する根拠にはしない。デジタル振幅比と実際の校正量を区別する。
MW-Dの `WarmupRuns` はMLS入力で1、sweeptone入力で0が既定。これはAPIの規約であり、GUIの高度設定値やPyRIRの必須ウォームアップ回数を決定するものではない。
同APIの高調波数3・PaddingLength 0という既定も確認したが、初期LTI測定の要件に高調波分離を追加する理由にはしない。

## 4. PyRIRの仕様検討に使う点

- スイープ単体時間、録音を続ける終端無音、録音しない反復間の休止、最初の待ち時間を区別する。MW-Bは反復間の休止中は録音しないと明示する。
- 反復数を増やす目的は雑音低減等だが、測定時間・変動・平均化の意味を別に説明する。表示される例示回数を全環境の精度保証としない。
- レベル確認、入力・出力チャンネルの確認、未加工データと取得状態・設定の保存、ループバック遅延の選択という公開機能は参考にできる。
- WindowsのASIO／WASAPI／DirectSoundという選択肢は対応表の調査対象として参考にする。実際のsounddevice／PortAudioとの対応可否は別途確認する。
- R2026a以降のアプリは異なる録再デバイスも選べると説明されるが、PyRIRはD011の単一インターフェース・共通クロックの範囲を維持する。
- 6秒程度のスイープと数秒の録音尾部、1回の初期取得、低いレベルからの調整という候補を比較する入口にする。具体的なPyRIRの値は、測定モデル・数値評価・利用者の判断に基づいてD015で決める。

今回確認したのは公式公開仕様・例示画面であり、MATLABとの出力一致試験、MATLABの実機測定、PyRIRの精度検証ではない。

## 追加のユーザー報告 — 保存の精度と用途

2026-11-11（Asia/Tokyo）、ユーザーから「Impulse Response MeasurerはMATファイルへdouble、WAVへ32bit floatで保存するようだ」との報告があった。[原文](../history/2026-11-11.md)を保持する。
これはユーザーによる確認情報であり、今回エージェントは対象の版・実ファイル・公式保存仕様を照合していない。上記の公開資料確認済みの表へ既定値として混ぜない。
PyRIRでは独立した理由からD028の厳密なNPY正本＋既定onのfloat32 WAVを採用しており、マスターと交換用の役割を理解する参考にする。両製品の出力一致・時間原点の一致を保証する情報ではない。
