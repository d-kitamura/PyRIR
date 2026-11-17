# 学校URX44V：P4.4校正02の索引確認

2026-11-17（Asia/Tokyo）。[校正01の約1標本差](p4-4-school-calibration-01.md)の再発を
観察するため、条件を変えず別sessionへ5回を1セット取得した結果。
今回受領したのは[session.json原本](p4-4-school-calibration-02-session.json)だけであり、
数値正本や取得診断は未受領。索引構造と記載値の算術確認を、完全な保存物検査と区別する。

- 原索引は5,580 byte、SHA-256
  `5435f7f3b7c3670e5b4fe7755a257d3b5a6d621af15832684771398eedec2bf1`。
- 開始／最終更新は2026-11-17 18:46:28.763262／18:48:20.817609 JST。
- 全体`completed`、phase `finished`。予定／実施／推定／採用各5、未実施0、除外0。
  全回に取得`valid`・720,000標本・推定`success`の記録があり、failureなし。
- `settings`と`setup`は01と完全一致。48 kHz、driver v2.1.11／ASIO Standard・512 Samples、
  LINE L→INPUT 1 XLR、HA表示−8、CH3 D.Gain表示0、STEREO表示0.00。
  これは索引内の選択と申告の一致で、物理設定や未確認DSPを自動認証した意味ではない。
- block ID `68261f7e-b628-420d-bc3b-33d2963f5cc2`、calibration ID
  `dd252492-67ec-4131-aad8-b83666e89db0`、result bundle ID
  `d8e3a5d5-46f3-41dd-86ca-67c6a868b4df`。5つのstream IDは相互に異なり、01とも重ならない。

## 今回の遅延と判定

| 試行 | 主ピーク遅延［標本］ |
| --- | ---: |
| trial-001 | 1623.4883187657756 |
| trial-002 | 1623.4883213057133 |
| trial-003 | 1623.4883284140783 |
| trial-004 | 1623.488326564761 |
| trial-005 | 1623.4883235790403 |

中央値は**1623.4883235790403標本＝33.82267340789667 ms**、
全範囲は**0.000009648302693676669標本**。既定の範囲≤0.1標本を満たし、
索引上の判定は`stable_provisional`（安定条件を満たす暫定校正）。
MADは0.0000029857208119210554標本、標本標準偏差は0.000003889725367840482標本。
製品の`_session_structure`を通し、5値から再計算した全統計が索引と一致した。
細かい表示桁と反復ばらつきは、絶対的な遅延精度を保証するものではない。

| 観測群 | 全範囲［標本］ | 索引上の判定 | 約1標本早い試行 |
| --- | ---: | --- | --- |
| 01 | 0.9999963076766107 | unstable | 2回目（原録音でも確認） |
| 02 | 0.000009648302693676669 | stable_provisional | 今回の索引にはなし |

02の中央値と01の中央値の差は約0.000001719標本で、01の他4回と同じ近傍にある。
追加5回では約1標本差が再発せず、今回の2セットでは「毎回2回目に固定して起きる」とは
いえない。一方で、01の観測を取り消したり、不具合の解消・偶然の外れ値と確定したりはしない。
母集団の発生率や将来のstream開始原点の一致も、この結果だけで推定・保証しない。
01と02を別blockのまま保持し、01の不安定校正を02へ置き換えたり、都合のよい回を選別したりしない。

## 次の操作：完全な保存フォルダーの読込み検査

追加の実録再は行わず、ユーザーPCにある完全な`school-calibration-02`を
`audio calibration-info`で検査し、出力JSONを共有する。
このコマンドは録再・IR再計算をせず、正本NPYのhash・型・形、参照、rawとresult、
設定・取得情報・校正要約等の整合を検査する。`calibration_verified=true`はこの照合が
できた意味であり、物理精度や次の音響測定への校正再利用を認定した意味ではない。
終了値、session/calibrationのstatus、`bundle_warnings`も確認する。

PowerShellでは以下を1行として実行する。CLIのJSONは`ensure_ascii=True`なので、
ASCII指定保存でも日本語はJSONエスケープとして保持される。既存の同名ファイルは上書きしない。

```powershell
$PyrirCalibrationInfo = .\.venv\Scripts\python.exe -m pyrir audio calibration-info school-calibration-02; if ($LASTEXITCODE -ne 0) { throw "保存データの確認に失敗しました。表示されたエラーを共有してください。" }; $PyrirCalibrationInfo | Out-File -FilePath school-calibration-02-info.json -Encoding ascii -NoClobber -ErrorAction Stop
```

次に受領する予定のファイルは`school-calibration-02-info.json`。
現時点でこの実機フォルダーの照合成功やP4.4の実機評価完了とは記録しない。

## 今回の確認範囲

- 添付の構造検査、5値からの中央値・全範囲・MAD・標本標準偏差の再計算、01との
  setup/settings照合、block/stream識別を確認。添付はバイトを変えず保存した。
- 検査コマンドを既存の完全なオフライン再生結果へ実行し、終了値0、ASCIIのJSON、
  `calibration_verified=true`、警告なしを確認。これは今回の02の実機データ検査ではない。
  PowerShell固有の保存部分は実機未実行。
- 検証途中、テスト用symlink経由のフォルダー読込みは既存の保護により拒否された。
  保護を変更せず、実在する元フォルダーを指定して検査した。ユーザーの02で起きた失敗ではない。
- 文書と索引原本だけを更新し、製品・依存・判定基準を変更しない。
  01の原因未特定と`restart_unverified`等の暫定性を維持する。新たな判断待ちはない。
