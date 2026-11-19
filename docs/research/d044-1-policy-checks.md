# D044-1 — 判定APIの検証記録

確認日: 2026-11-19（Asia/Tokyo）。[固定規則とAPI](../bounded-calibration.md)。今回の工程はオフラインの代表候補判定であり、上限付き実機録再・保存形式・補正接続の検証ではない。

## 数値規則と独立な基準

- 新規[test_calibration_policy.py](../../tests/test_calibration_policy.py)の74試験が成功。小さな製品IR容器へ既知の遅延を設定し、ピーク推定の物理精度と候補選択の検査を分けた。
- 最大所属集合を求める製品の整列区間探索に対し、試験側は全ての非空部分集合を列挙して最大集合を求める。固定seedの値と順序に対して候補・所属・中央値・拒否を照合した。
- 独立レビューでも4種類の値から長さ1〜6を作る全5,460列について、内部の最大集合探索と全部分集合列挙の所属集合が一致した。これは公開APIの件数5/10以外への対応を意味しない。
- 幅0.1、群外差0.9／1.1の両端と`nextafter`で直外の値を確認。同率最大群、8/10と7/10以下、5対5、正負の差、取得順の単発端点・連続群外、初回既安定10回の拒否を確認した。
- invalid／unknown／明示拒否／ピーク不成立／非有限／clip、block／構成／経路／stream／探索／実x/q／方式差を確認。11件目で長いiterableを打ち切り、過剰数を先頭10件へ切り詰めない。
- 原録音・全試行・全体統計を保持し、候補成立でも通常校正はunstable／can_reference=False。既存の補正API・未登録保存型の拒否を確認し、候補を補正可能な新保存物と扱っていない。
- 校正03と04の保存5ラグを別々の数値例として確認し、いずれも全体unstable・追加数5・代表候補None。合成IR容器上の判定回帰で、原録音の再解析や新規の実機10回校正ではない。両群を合算していない。

## パッケージと回帰

- Linux x64／CPython 3.12.14。依存・lock・CI定義は無変更。
- Ruff check／formatで全src/testsを確認。sdistを作り、そのsdistからwheelをビルドした。
- `.venv`へwheelを導入し、`pyrir.calibration_policy.__file__`が`site-packages`配下であることを確認して全試験を実施。**1,868 passed、1 skipped、88.80秒**。対象外はWindows junctionの試験1件。テストには今回の74件を含む。
- `pip check`成功。検証後は通常開発用editable導入へ戻し、import元とpip checkを再確認した。パッケージimportがsounddevice／取得層を初期化しないことも試験した。
- 文書の相対リンク、差分の空白、wheel内の新moduleと作業ソースのバイト一致を確認。
- [GitHub CI](https://github.com/d-kitamura/PyRIR/actions/runs/44465579081)は実装`150f33a84c81bf5d2e21ce5fcfa5eb7bb6315ba8`で両OS成功。Ubuntu 24.04/CPython 3.12.14: 1,868 passed、1 skipped、105.48秒。Windows Server 2025/CPython 3.12.10: 1,868 passed、1 skipped、139.84秒。Windowsの対象外1件はPOSIX named pipe。runログZIPの各テストstepから件数を確認した。JST14:30:07〜14:32:43がLinux job、14:30:06〜14:33:23がWindows job。音声検査は列挙のみで、Windows 11実機の追加録再成功へ読み替えない。

| 対象 | SHA-256 |
| --- | --- |
| `src/pyrir/calibration_policy.py` | `6da231c7c6a758230dd95254f0da2b6d897cee8860daf28a418dee23aa8d6642` |
| `tests/test_calibration_policy.py` | `9ecc39f700ded06a98df738cf2feb5db277040580e2598c36fc992655fe5331b` |
| ローカルwheel | `99b3893d160ea9fefb0e7b557b643ec0b42febb533d4db2b3c9fd3cc41aaa222` |

実行ログ・ビルド物は`/workspace/analysis/d044-1-*`へ保持し、Gitへ依存wheelや大きな測定配列は追加しない。物理的な開始原点・将来の変動率・絶対精度は今回検証していない。

CIログZIP SHA-256: `34a46e42b32705392e414d1e4cfd10d630eb2decbcfc0e10e51ec9b8d3e9e667`。`gh run view --log`では本文が空だったため、run logs APIのZIPを取得してstep本文を確認した。
