# P4.2 — 有限長録再の公開契約の確認

確認: 2026-11-11（Asia/Tokyo）。固定依存sounddevice 0.5.6の導入済み公開docstringと、対応する限定実装箇所を読み、P4.2の停止・callback・時刻の契約を確認した。ライブラリ全体の監査やWindows実機試験を行ったという意味ではない。

確認ファイルは`.venv/lib/python3.12/site-packages/sounddevice.py`。SHA-256は`d77bf40ba945491538dd6a93b5fb8f45d051c10689f0e10c0b928ef89f172891`で、P4.1で識別した[0.5.6の公開source](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/src/sounddevice.py)と同じ識別値。今回は導入済みファイルを読み、ネットワークから再取得したとはしない。ライセンス・配布物・Windows ASIO DLLの採用根拠は[P4.1確認記録](p4-1-audio-sources.md)を維持する。

| 確認箇所（導入済みファイルの行） | 公開契約 | P4.2への反映 |
| --- | --- | --- |
| 1618–1651 | 作成したstreamは非稼働。blocksize 0はhostが決める可変フレーム数を許す。固定blockは追加バッファを生む場合がある | 明示openとstartを分け、blocksize既定0。可変長と最終端数を処理する |
| 1686以降のlatency説明 | low／highは機器の既定遅延、数値は秒で指定する希望値 | 安定性を優先する初期候補としてhighを採用。希望値・API報告値・実測往復値を分離 |
| 1726–1737、1787–1788 | callbackの入出力はframes×channels。出力は未初期化で、例外時にも全体を埋める必要がある | 全出力を0にしてから選択chへ必要な励振をコピー。余剰フレームと非選択chは0 |
| 1760–1773 | ADC入力先頭・DAC出力先頭・callback実行時刻はstreamの時間基準。状態flagは欠落・挿入等を通知 | 時刻とカウンタを対応させて記録。配列の先頭を物理的な同時刻とみなさない |
| 1775–1785 | CallbackStopは生成済み出力を再生し終えるまで継続。CallbackAbortは速やかに終了。他の例外は呼出し元へ伝播しない | 通常終了とcancelを区別し、callback例外を診断へ保持してabortする |
| 1794–1815 | callbackは高優先度。ファイル操作・待機・メモリ確保などの不定な負荷を避ける。PortAudio操作も原則不可 | 配列と記録領域を事前確保し、重い解析・保存・診断の組立てはcallback外で行う |
| 1816–1831 | finished callbackは非稼働になると通知され、出力の正常停止では生成済みデータの再生完了を待つ | 予定標本数に加えて終了通知と非稼働を確認する |
| 1132–1171 | stop／abort／closeの既定はignore_errors=True。stopは待機出力を再生し、abortは待たず、active状態のcloseは待機出力を破棄する | ignore_errors=Falseを明示し、後始末の失敗を成功扱いしない |
| 2029–2041、2192–2213 | callbackによるprimingは明示設定時に起こり、入力が0の場合がある。never_drop_inputにも使用条件がある | 両設定をFalseへ明示固定し、依存のグローバル既定に左右されないようにする |

同じファイルのネイティブ操作の公開引数には、open／start／stop／abort／closeを安全に強制中断するタイムアウト指定がない。P4.2の期限はPython側の取得・終了待機を制限するもので、ドライバ呼出しのハングを必ず解消する保証とはしない。

[遅延仕様§2](../latency-spec.md#2-配列の原点とapi時刻)は、API時刻の欠落・0・不連続だけで正常な音声取得を無効にしないことを定めている。時刻診断は保持し、input/output underflow／overflowなど音声の健全性と分ける。API時刻・latencyから原録音を自動整列したり、ループバックの実測値を代用したりしない。

ここで確認した契約と故障注入試験の結果は区別する。具体的な設定・状態・保存規約は[取得ガイド](../acquisition.md)とD035、実行済みの試験・実機の未確認範囲は[現在地](../status.md)を参照する。
