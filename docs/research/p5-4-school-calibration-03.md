# P5.4 — 学校URX44Vの事前校正03（索引確認）

確認日: 2026-11-18（Asia/Tokyo）。[session原本](p5-4-school-calibration-03-session.json)を受領した。**5回すべて取得・推定完了の記録だが、2回目が他より約1標本早く、校正はunstable。** この時点では原録音・励振・解析結果の配列は未受領で、索引の構造・設定・算術の確認に限る。完全な保存物検査や原録音からの再推定とは区別する。

## 原本・設定

- 添付`file_00000000518882119ddad5a60d855d93`、5,671 bytes。SHA-256 `e41ae0d21aa86c1d7318c0d15d459da5740781fdfa502a47ced1938cbb67d64a`。原バイト列をそのまま保存した。
- format `pyrir-loopback-session`、schema `1.0.0`。block `b1fdb350-9e67-458d-9ab4-45ac6263c7d1`、calibration `98cdb2c6-9248-4fb0-a2d9-7f04f41ef0c9` version 1。
- 作成／最終更新は2026-11-18 12:30:47.937208／12:32:39.713433 JST。
- `setup`は[setup-03の控え](school-loopback-setup-03.json)と全項目一致。DSP等OFFは利用者申告であり、自動検出・校正の物理的成立の証明ではない。
- `measurement`は[音響レベル確認の条件](school-acoustic-level-config-01.json)と全項目一致。48 kHz、−30 dBFS、スイープ10秒＋前1秒＋後4秒、20–20000 Hz。
- ASIO host2／device28／入力1・出力1、driver v2.1.11／Standard512、要求blocksize0／latency high。逆設計α=1e−8、解析予算4 GiB、探索−0.1〜1秒、WAV on。
- 過去の[校正01](p4-4-school-calibration-01.md)とsettingsを比較すると、measurementの出力レベル−20→−30 dBFS以外は一致する。setupの接続ID・記述・DSP確認範囲は異なり、物理条件が完全一致したとはしない。今回の実x/qそのものの一致検査は原配列受領後に行う。

## 記録上の取得と遅延

全体`completed`、phase `finished`。予定・実施・解析・採用各5、未実施0、除外0。各回`valid`、720,000標本、推定`success`、failure null。stream IDは5回とも異なる。sessionのreasons／warningsは空だが、校正には下記の不安定理由がある。

| 試行 | 遅延［標本］ | 遅延［ms］ |
| --- | ---: | ---: |
| trial-001 | 1623.4883199767182 | 33.8226733328483 |
| trial-002 | 1622.4883160911959 | 33.8018399185666 |
| trial-003 | 1623.4883153817807 | 33.8226732371204 |
| trial-004 | 1623.4883226925213 | 33.8226733894275 |
| trial-005 | 1623.4883187964967 | 33.8226733082604 |

表示桁数は実機の絶対精度を意味しない。各値は既知の逆フィルタオフセットを除いた配列基準の主ピーク指標である。

- 中央値: 1623.4883187964967標本＝33.822673308260345 ms。
- 全範囲: **1.0000066013253672標本＝約20.83347 µs**。
- MAD: 3.4147160477004945e−6標本。
- 標本標準偏差: 0.4472149911196755標本。
- 校正: `unstable`、`provisional=true`、理由`stability_range_exceeded`。全範囲≤0.1標本の観測安定性基準を超える。
- notices: `provisional_pre_only`、`acoustic_start_unverified`、`caller_declared_context`、`restart_unverified`。

`completed`は取得・計算・集約保存を終えた記録で、安定性の合格ではない。小さいMADや4回の近接を根拠に2回目を除外せず、この中央値を現在の音響測定へ通常適用しない。D042のgainに関する運用仮定は、今回実際に記録された試行間の差を無視する方針ではない。

重複キー／非有限値を拒否して読み、製品`_session_structure`の検査に成功した。標準ライブラリstatisticsで5値から中央値・全範囲・MAD・標本標準偏差・秒換算を独立再計算し、索引値と一致した。原配列のロード、callback診断、クリッピング詳細、実x/q、原録音からの遅延再計算はまだ未実施。

## 過去との関係と次の切り分け

P4.4校正01でも2回目が約1標本早く、当時は原録音にも差を確認した。校正02では再発しなかった。今回03は索引上の似たパターンであり、常に2回目に起きる現象や同じ原因とはまだ断定しない。取得開始・driver・機器内部・解析等のどの段階かを、新しい原録音で切り分ける。HAやDSPが原因、利用者操作のミス、ソフト不具合とも現時点で決めつけない。

次は[実機手順§3](../acoustic-validation.md)で、session・5試行のraw manifest/NPY・result manifestだけを`school-calibration-03-review.zip`へまとめて共有する。WAVと巨大なresult配列はZIPからのみ省き、元フォルダー一式は保持する。完全なsessionの抜粋なので、欠落WAVを保存失敗とせず、全体loaderで検査済みとは扱わない。

原録音の区間比較、保存実xと設定、callback counter／flags／API報告、各IR・ピーク位置を順に検査する。原データを移動・正規化・補正したものへ置換せず、配線変更・追加測定・安定するまでの反復を先に求めない。数値基準や製品コードも変更していない。
