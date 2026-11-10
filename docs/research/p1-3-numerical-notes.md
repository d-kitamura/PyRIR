# P1.3 — 候補設定の数値確認とDC処理の比較

実施: 2026-11-10、Linuxクラウド。これは**仕様策定用の限定した確認**であり、製品コードの試験・Windows録再・実測精度の確認ではない。
数値確認時点ではD015-A/Bは回答待ちだったが、その後同日にユーザーが両推奨案を承認した。[測定仕様](../measurement-spec.md)と[数値受入基準](../numerical-acceptance.md)を参照する。ここに記載した数値確認の条件・結果は変更していない。

## 1. 環境と再現

- Python 3.12.14、NumPy 2.3.5、SciPy 1.17.0。
- 実行Python: `/opt/codex/runtimes/codex-primary-runtime/dependencies/python/bin/python`（以下の`python`）。
- `/workspace/.venvs/pyrir`はRuff等の開発ツール用。NumPy未導入のため、このvenvでは数式確認を実行していない。アプリ依存の採用・固定はP2.1。
- 逆設計確認は数GiBの空きメモリを使う。最終の再現実行は約8.45秒、子プロセス最大RSS 1,739,740 KiB（約1.66 GiB）。Pythonの`resource.getrusage(RUSAGE_CHILDREN)`で確認したLinux上の単一実行で、Windowsの必要性能を決める値ではない。

```bash
cd /workspace/PyRIR
python docs/research/p1_3_inverse_feasibility.py > /tmp/pyrir-p13-inverse-root.json
python docs/research/p1_3_dc_checks.py > /tmp/pyrir-p13-dc-root.json
/workspace/.venvs/pyrir/bin/ruff check docs/research/p1_3_*.py
/workspace/.venvs/pyrir/bin/ruff format --check docs/research/p1_3_*.py
```

[逆設計スクリプト](p1_3_inverse_feasibility.py)はNumPy/SciPy、[DCスクリプト](p1_3_dc_checks.py)はNumPyと標準ライブラリを使用する。標準出力へJSONを出すだけで、成果物を上書きしない。
再実行したJSONは保存済みの[逆設計結果](p1-3-inverse-feasibility.json)、[DC結果](p1-3-dc-results.json)と構造・数値を含め完全一致した。
環境・数値ライブラリの版が変わる場合はビット一致を要求せず、同じ基準を改めて評価する。

## 2. 推奨候補プロファイルの逆設計

48 kHz、有音10秒、前1秒・後4秒、20–20000 Hz、平坦25–18000 Hz、前後各480標本のフェード、公称A=0.1。
実際のfloat32出力をfloat64参照へ戻して評価した。Nx=720000、エネルギーEx=2397.860241114354、α=1e−8、λ=2.3978602411143538e−5。
判定値は観測結果を見る前に提案した値で、スクリプトと結果JSONにも保持する。

候補M=2^21と比較用2M=2^22を、共通のG=2^24・2G=2^25で評価。各有限qを新たなFFT長へゼロ埋めして変換し、Dをそれぞれ除いた。
4帯域端（20、25、18000、20000 Hz）と6点（20.137、24.891、25.117、997.123、17999.731、19997.113 Hz）は有限和による直接DTFTでも評価した。

| 指標 | M=2^21 | M=2^22 | 基準 |
| --- | --- | --- | --- |
| 細グリッドの総誤差 max abs(K−B) | 2.69977e−6 | 4.27422e−7 | ≤1e−4 |
| 正則化の偏り max abs(R−B) | 5.18271e−8 | 5.18271e−8 | ≤1e−5 |
| 細グリッドの有限FIR誤差 max abs(K−R) | 2.69977e−6 | 4.27422e−7 | ≤8e−5 |
| グリッド倍密度化による最大値の変化 | 5.79044e−8 | 1.01587e−8 | ≤1e−6 |
| 直接DTFTの10点での最大総誤差 | 1.45834e−6 | 2.41141e−7 | ≤1e−4 |
| 平坦帯域の最大振幅誤差（細グリッド） | 2.11938e−5 dB | 2.30654e−6 dB | 複素誤差とは別に報告 |
| 平坦帯域の最大位相誤差（細グリッド） | 3.26796e−7 rad | 5.15692e−8 rad | 複素誤差とは別に報告 |

M倍増による差は粗グリッド2.627830421e−6、細グリッド2.627830418e−6で、上限1e−5を満たした。
直接DTFT点の倍増差は、各点の`abs(K_M−B)+abs(K_2M−B)`を上界として確認。6格子外点の最大上界3.57728e−7、4帯域端の最大上界1.67580e−6で、同じ基準を満たす。
両フィルタ・両グリッド・直接10点の総誤差／偏り／有限FIR誤差と、収束・細分化条件を確認した。

したがって、この候補1条件では小さいM=2097152を保持できる。D=1048576、κの全長2817151、線形畳み込みFFT長4194304。
κ[D]≈0.790729であり、有限帯域のカーネルをピーク1へ正規化してはいけない。循環折返しとの差のL1上界は約4.91489e−7で、連続目標への総誤差上界とは別である。
初期の作業メモリ見積もり式では約2.34 GiB。観測RSSとの一致を保証する式ではなく、資源不足時には設計失敗として明示する。

保存済み指標の基準確認は次のように再実行できる。これは製品テストではない。

```python
import json
from pathlib import Path

r = json.loads(Path("/tmp/pyrir-p13-inverse-root.json").read_text())
limits = r["proposed_limits_declared_before_probe"]
for row in r["results"]:
    points = row["grids"] + row["off_grid_direct_DTFT"] + row["band_edge_direct_DTFT"]
    for point in points:
        for field in ("total_complex_error", "regularization_bias", "finite_FIR_error"):
            assert point[field] <= limits["sampled_" + field]
        difference = point.get("M_doubling_difference")
        if difference is not None:
            assert difference <= limits["sampled_M_doubling_difference"]
    assert row["grid_refinement_maximum_change"] <= limits["grid_refinement_maximum_change"]
left, right = r["results"]
for key in ("off_grid_direct_DTFT", "band_edge_direct_DTFT"):
    for a, b in zip(left[key], right[key], strict=True):
        assert a["frequency_hz"] == b["frequency_hz"]
        assert (a["total_complex_error"] + b["total_complex_error"]
                <= limits["sampled_M_doubling_difference"])
```

## 3. DC処理候補の比較

DCの確認は別の小さな例で、上記の48 kHz既定候補の全条件試験ではない。
fs=4096 Hz、スイープ4096標本、前512・後1024標本、M=16384、帯域端20/25/1600/1800 Hz、公称A=0.1、α=1e−8。
既知FIRはh[64]=0.8、h[128]=−0.2、h[512]=0.03。無雑音の応答を欠落なく記録し、定数c=0.01を加えた。

qの和は約−2.92e−17とほぼゼロでも、有限区間の定数入力の応答`c(w*q)`はゼロではない。
期待値w*qはFFTと別の累積和の差で計算し、恒等式の算術許容値1e−12で照合した。

| 処理 | 清浄な基準解析との全ラグ最大差 | 解釈 |
| --- | --- | --- |
| cを加え、補正なし | 9.18708e−5 | 有限記録の端点過渡が残る |
| cを加え、真に静穏な前区間の平均を減算 | 約1.11e−16 | この条件では定数cを正しく推定できる |
| cを加え、全記録平均を減算 | 1.71835e−6 | 信号自身の平均約1.87040e−4まで引くため、清浄な基準と異なる |
| 清浄な録音から全記録平均を減算 | 1.71835e−6 | DCを加えていなくても結果を変える反例 |

さらに2 Hz、振幅0.002の外乱を加えると、刺激前平均は約0.01159135となり、真の定数0.01から約0.00159135偏った。
有限記録窓を含む予測との算術差は1e−12未満。刺激前平均が純粋な機器DCを表すという前提は一般には成り立たない。
この結果は補正を常に禁止する根拠ではなく、自動加工と基準解析を分け、区間・推定値・補正後の派生結果を残す理由である。

## 4. レビューと残る検証

独立レビューで、公称Aとfloat32丸め後peak、IIR尾部の周波数誤差に必要なXの因子、時間領域と周波数領域の算術基準の違いを明確化した。
Ruffの静的検査・整形確認、本文記載の結果確認コード、Markdownのローカル参照先・コードブロック・表列数、Git差分の空白検査を実施した。
全行列での製品試験、任意条件での資源見積もり・探索実装、Windows実機、ループバック、音響測定は未実施。
今回の標本評価を連続全周波数の証明、製品の精度達成、SNRや絶対音圧の保証へ読み替えない。
