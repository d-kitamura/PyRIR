# P4.2 — 有限長録再取得層のソフトウェア確認

確認: 2026-11-11（Asia/Tokyo）。契約は[取得ガイド](../acquisition.md)、判断はD035。実オーディオ機器を使わず、同じ公開Stream契約の模擬backendと保存済みの小さい励振を使った試験である。

## 確認した境界

- 可変callback長、最終blockの端数、未選択出力chの無音、ASIO selectorと非ASIOのbuffer chを確認。独立に作った入力列を取得順で照合し、出力・原録音の符号付き零とfloat32のbitを保持した。
- 予定数到達に加えてfinished通知・非稼働・stop／close成功を正常完了の条件とした。drain待ちのタイムアウト、途中inactive、開始前／途中／完了直前のキャンセル、正常停止要求、Ctrl+Cを試験した。
- 入出力それぞれのunderflow／overflow、想定外priming、callback例外・不正buffer、open／start／属性／stop／abort／closeの失敗と複数同時失敗を注入した。失敗したcleanupを成功扱いせず、可能なcloseをfinallyで試みる。
- 時刻の欠落・非有限・0・不連続・取得例外を記録し、それだけで音声を無効にしない。ADC/DAC時刻から波形を移動しない。
- 型・長さ・レート・クロック申告・古い一覧・固定blockで不足するtrace容量・メモリ見積り・16 MiB manifest予算を開始前に検査した。callback中の容量超過は無効として停止し、黙って診断を間引かない。
- 再生用の独立した励振スナップショット、読取専用の結果、開始後0標本・部分列・全長invalid・未開始を保存往復した。非有限入力のpayloadもNPYに保持し、WAV失敗と正本保存を分けた。
- クリッピング候補はwarningとして正本とCLIへ表示し、取得成功を自動で無効へ変えない。保存する詳細診断は文字列snapshotであり、loaderによる物理状態の再検証ではない。
- CLIは実bundleのrecord型・保存先・レートを先に検査し、終了値と取得／保存の成否を分離した。励振の元bundle／recordの出自を保持し、helpや通常importではPortAudioをロードしない。

## 実行結果

- ローカルLinux／Python 3.12.14でsdistからwheelをビルド・導入し、全1,223ケース中**1,222成功・Windows junction専用1件対象外（52.57秒）**。wheel内の全Pythonファイルが最終製品ソースと一致することを確認した。
- 全体試験の後に、追加8件を含む取得層82件を導入済みwheelで確認し、すべて成功（1.92秒）。追加はmanifest容量・固定block・cleanup中断・時刻境界の回帰試験で、製品コードの変更を伴わない。取得保存30件と取得CLI30件を合わせたP4.2の新規試験142件も、導入済みwheelに対してすべて成功（2.95秒）。
- Ruff、整形、依存整合、isolated importでのwheel導入先とPortAudioの遅延読込みを確認した。依存版・lockは変更していない。
- 実装コミット`5a5ae971d76198d5df0863e10bb4eee1e92e591b`の[GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/43026244638)は両OSとも成功。最終1,231ケースをビルド済みwheelに対して実行し、Ubuntu 24.04／Python 3.12.14で**1,230成功・1件対象外（64.40秒）**、Windows Server 2025／Python 3.12.10で**1,230成功・1件対象外（58.43秒）**。対象外はLinuxでWindows junction検査、WindowsでPOSIX名前付きパイプ検査である。両OSでlint・整形・build・依存整合・未開始のbackend照会も成功した。

## 残る実機確認

クラウドはユーザーのWindows 11やVolt 4を操作していない。P4.1で同じ機器の未開始openを確認した事実と、P4.2の実録再の成功は別である。native driver内のハングをPythonの待機期限で強制中断できる保証もない。

次のP4.3でメーカーdriver実版・物理端子対応・レベル条件を記録し、同一クロックの電気的ループバックによる録再、振幅、遅延、末尾、反復・長時間安定性をユーザーと確認する。P4.4の利用者向け校正とP5の音響測定を先行実装・検証済みにはしない。
