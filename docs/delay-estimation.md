# 主ピーク遅延・事前校正・座標補正（P2.5）

D044-2（2026-11-19）で[代表遅延判定の保存・再解析・明示補正](bounded-calibration.md)を追加した。利用者が候補IDを選んだときは主群中央値を補正に使う。通常校正の選択は従来の安定条件に従い、全試行とばらつきを保持する。

更新: 2026-11-10。全長IRを入力として主ピークの分数標本ラグを推定し、事前の電気ループバック結果をまとめ、選んだ校正に対する派生座標を作るオフラインAPI。
取得条件は呼出し側の記録を照合する。音声デバイスを開くこと、Windowsの取得状態を検証すること、ファイル保存やGUIの実装は、この工程には含めない。
推定量と手順の正本は[遅延仕様](latency-spec.md)、設定の目安は[設定ガイドP17・P19–P22](parameter-guide.md#6-電気ループバックの校正遅延表示)を参照する。

## 1. 測る指標と読む順序

指標は、**指定範囲の離散IR絶対主ピークの近傍を補間した時刻**である。
直接音の自動判定、最初の非ゼロ標本、補間した波形全域の絶対最大を意味しない。
強い反射や経路フィルタでピークが変わり、電気側と音響側の差にもスピーカー・マイク・経路の影響が残り得る。補正結果を純粋な空気伝搬時間とは表示しない。

1. [`DelayConfig` / `CalibrationConfig`](../src/pyrir/config.py): 既定の探索範囲−0.1〜1.0秒、事前5回。
2. [`pyrir.delay`](../src/pyrir/delay.py): 全長IRの候補、有限sinc補間、未確定状態と数値確認。
3. [`pyrir.calibration`](../src/pyrir/calibration.py): 取得記録、全有効試行の集計、適合性と暫定状態。
4. [`pyrir.correction`](../src/pyrir/correction.py): 選んだ校正を使う時間・位相の派生座標。

P2.4の切出し・窓を使った`IRView`ではなく、P2.3の全長`ImpulseResponse`を推定へ渡す。
窓が変えたピークを、全長IRの主ピークと黙って置き換えない。入力の原録音・励振・逆フィルタ・既知Dは結果から追跡できる。

## 2. 全長有限列からの主ピーク推定

元のIRを`z[n]`、既知の逆処理オフセットをD、選んだ整数標本をi0とする。

```text
p(u) = Σ[n=0..Nz−1] z[n] sinc(u − (n−i0))
sinc(v) = sin(πv)/(πv), sinc(0) = 1
lag_samples = i0 − D + u_peak
delay_s = lag_samples / fs
```

全係数を含む有限列の外側を0として定義する。近傍だけを切り取る補間ではなく、未収録の真の尾部が0と確認されたという意味でもない。
前無音を含む実励振から逆処理しているため、前無音・D・API報告遅延を追加で差し引かない。

`estimate_peak_delay(source, config=None)`は要求した秒範囲を未補正ラグに換算し、IRが持つ連続ラグ区間と交差させる。
要求した`config`と実際の探索区間を別に残す。秒の境界は整数へ丸めて置き換えず、離散候補を選ぶ際だけ下限のceil・上限のfloorを使う。
補間範囲も`u∈[−1,1]`と実際の探索区間の交差に限る。範囲を広げても、取得されていない情報は増えない。

離散最大の同率幅は`64*eps_float64*最大絶対値`。内側の隣接2標本の同率は一つの主ローブとして補間できるが、離れた同率群は曖昧、3標本以上の平坦部は未確定とする。
同率群の一部を含め、候補が探索境界や配列端に触れる場合も値を採用しない。他の局所候補の位置・相対振幅・距離は診断に使い、SNRの合否へ転用しない。

局所格子1/32・1/64標本で候補を調べ、bounded最適化と解析導関数の停留点探索を行う。
位置許容値1e−10標本・最大100反復、格子細分化による推定差1e−5標本以下を使う。これらは数値探索の条件であり、実機の時間精度ではない。
大きな絶対添字を三角関数へ入れず整数の偶奇と局所座標を用い、整数付近では最近傍項を分離する。評価の内部で共通倍率を除いても、保存したIRの振幅・原点は変更しない。

結果`PeakDelayEstimate`は原IR・要求条件・成立状態と理由、整数候補・分数補間量・採用ラグと秒、候補一覧、格子比較、資源見積もり・推定法の版を保持する。
未確定の場合の遅延値は`None`であり、成功した0秒と区別する。

| 記録する内容 | 属性 |
| --- | --- |
| 原IR・要求した秒範囲 | `source`、`config` |
| 成立状態・理由 | `status`、`reason` |
| 採用ラグ・秒・元の尺度での符号付きピーク | `lag_samples`、`delay_s`、`peak_value` |
| 整数候補・補間量 | `integer_lag_samples`、`fractional_offset_samples` |
| 実際の連続ラグ範囲（両端を含む） | `search_start_lag_samples`、`search_stop_lag_samples` |
| 候補・同率標本数 | `candidates`、`tied_sample_count` |
| 格子比較・資源・方式版 | `grid_difference_samples`、`estimated_workspace_bytes`、`method_version` |

`candidates`は最大8件の`PeakCandidate`で、`lag_samples`、`value`、`relative_magnitude`、`distance_from_selected_samples`を保持する。
要求範囲とIRが重ならない場合は実範囲の始点が終点より大きくなり、`insufficient_search_interval`として値を採用しない。

| 状況 | 結果の読み方 |
| --- | --- |
| `success` | 定義した数値指標を計算できた。SNR・直接音・実機精度は認定しない |
| 零列・区間内に必要な標本がない | 推定不能。範囲と録音を確認する |
| 離れた同率群・平坦部 | 候補が一つに定まらない。値を0で補わない |
| 探索・補間の境界 | 範囲や記録の余白を点検する。取得不足を範囲指定だけで補わない |
| 最適化・停留点・格子比較の未達 | 数値確認未達。条件を黙って変えて成功扱いしない |

不正な型・非有限入力は`TypeError`/`ValueError`で拒否する。予定外の資源超過は`DelayMemoryError`を含む`MemoryError`で停止する。
数値的な最大値が存在しても、雑音しかない可能性は残る。利用者の測定条件と原波形を確認する必要がある。

## 3. 事前試行を集計する校正

初期の手順はD016-Aで選択された事前5回のみであり、結果はすべて暫定参照となる。
同じ音響測定ブロック内の各試行を記録し、原IRと推定結果を保持する。取得状態の宣言は呼出し側から受け取り、数値APIがドライバ状態を調べたとは扱わない。

各`LoopbackTrial`には試行ID、推定結果、取得条件の`AcquisitionContext`、取得状態と拒否理由を残す。
取得状態が不明・無効、推定未確定、録音にクリッピング候補がある試行は、理由付きで集計対象外になる。
有効な値が他と離れていても、自動的に外れ値として除かない。失敗試行を結果から消してばらつきを小さく見せず、再試行も別のIDで残す。

`summarize_loopback(trials, calibration_id=..., version=..., config=None)`で校正を作る。
IDは非空文字列、版は正整数で明示し、`config`の既定は`CalibrationConfig(repetitions=5)`。
予定回数は実際の有効回数と分け、結果を予定回数へ切り詰めたり不足分を0で補ったりしない。

有効な分数標本値`d_j`について中央値・最小最大・全範囲・未換算MAD・標本標準偏差を計算する。
標準偏差の分母はN−1、N=1では`None`。MADは中央値からの絶対偏差の中央値で、正規分布を仮定した係数を掛けない。
結果`LoopbackCalibration`は全`trials`、個別試行の有効条件を通った`included_trial_ids`、理由付きの`exclusions`、参照試行と解析条件の`analysis_signature`を保持する。
`included_trial_ids`に試行があっても、群の構成が不一致なら校正全体は`incompatible`であり、代表遅延を返さない。
統計は`median_samples`、`minimum_samples`、`maximum_samples`、`range_samples`、`mad_samples`、`sample_std_samples`、中央値の秒換算`delay_s`から確認できる。

| 集計状態 | 適用上の意味 |
| --- | --- |
| 有効値なし・条件不一致 | `no_valid_trials` / `incompatible`。通常の補正へ適用できない。原結果と理由を保持する |
| 有効値はあるが5回未満 | `insufficient_count`。回数不足を付記した暫定参照。反復安定性を確認済みとはしない |
| 有効5回以上・範囲≤0.1標本 | `stable_provisional`。事前群で観測した安定性を付記できるが、暫定状態は解除しない |
| 有効5回以上・範囲>0.1標本 | `unstable`。通常の補正に適用しない。有効な外れ値は残す |

0.1標本は観測した反復ばらつきの工学的目標であり、絶対精度の上限でも、個々の音響試行で開始対応が同じだったことの証明でもない。
1つのstreamを継続して取得した回数を、独立した開始し直しの回数として扱わない。stream識別子の重複を避けるだけで、実際のハードウェア再開始を検証したことにはならない。
試行IDの重複は不正入力として拒否する。有効試行のstream ID重複、ブロック・取得構成・電気経路・解析条件・電気側の探索範囲の不一致は、校正群を`incompatible`とする。

## 4. 校正と音響測定の適合性

校正はID・版・音響測定ブロックに紐付け、明示して選ぶ。別ブロックへ自動的に流用しない。
取得構成、実励振、測定設定・解析帯域、逆フィルタと推定法の版を照合する。構成記録が等しいことだけで、機器や共通クロックが物理的に成立したと判断しない。

`AcquisitionContext`の`configuration`と`path`は、文字列のキーと値からなる不変のtupleとして渡す。
順序を正規化して比較し、重複キーや必須項目の欠落を拒否する。追加の項目は保持して照合する。
以下の記録はハードウェアを操作する設定ではなく、取得時の事実を呼出し側が記録するための項目である。

| 区分 | 必須の項目 |
| --- | --- |
| 識別 | `block_id`、`stream_id` |
| `configuration` | `os`、`driver`、`driver_version`、`audio_library`、`audio_library_version`、`host_api`、`host_mode`、`device`、`input_channel`、`output_channel`、`buffer`、`lifecycle`、`clock`、`conversion` |
| `path` | `input_mode`、`dsp`。任意の `input_gain`・`output_gain` は非空文字列で記録できる |
| 再開始の確認状態 | `restart_verified`。既定Falseで、未確認のまま真として扱わない |

サンプルレート・実励振・解析条件は推定結果の原IRから照合する。
実励振と逆FIR係数は長さとlittle-endian float64表現のSHA-256、測定設定・正則化・M/D・方式版も合わせて比較する。作業予算と予定録音長Nyは応答そのものを変える条件ではないため、この一致条件へは含めない。
`LoopbackTrial.acquisition_status`は`"valid"`、`"invalid"`、`"unknown"`を明示する。数値ピークが見つかったことを理由に、未知の取得状態を`"valid"`へ変更しない。
クリッピング候補は原録音の最大絶対値が`10**(-0.1/20)`以上かで確認する。非クリップだけでアナログ系の非飽和や十分なSNRが成立したとはしない。

`check_calibration_compatibility(calibration, estimate, context)`は、適用可否`can_apply`、理由`reasons`、経路差`path_difference`、注意情報`notices`を返す。

電気側と音響側の探索範囲は異なって構わない。それぞれの範囲内の主ピーク差という意味を保持する。
電気側の範囲を変更した場合は原IRから再解析し、新しい校正版を作る。
入力モード・DSP等の経路差は明示した参考差分として残し、共通部分だけを取り除けたとはしない。予定した電気接続から音響接続への配線切替そのものは失効条件としない。

再接続・再起動・ドライバ・レート・バッファ等が変わった後は、新しい条件・ブロックで校正する。
P2.5のオフラインAPIが変更を自動検出するわけではなく、取得層が正しい記録を渡す必要がある。実取得との接続とその検証はP4で行う。

P5.3の[校正適用ガイド](calibration-application.md)では、保存済み校正を1回の実録再へ明示接続する。同じblockの継続と現在の6項目を確認し、現在の取得結果からcontextを記録する。保存qを再利用して実x・設定・αを照合し、未補正IRと別の時間軸を保存する。P7.1a以降、電気試行間の集計と音響測定への適用のどちらでも、入出力ゲインの記録・未記録やその値だけで判定は変わらない。取得時に記入した値と旧版の診断は履歴に残る。

## 5. 波形を保持する補正

未補正の主ピーク時刻をτ_total、選択した校正の中央値をτ_loopとする。

```text
t_corrected[i] = (i−D)/fs − τ_loop
τ_residual = τ_total − τ_loop
H_corrected(f) = H_array(f) exp(+j2πfτ_loop)
```

補正は原IRを移動・補間せず時間座標を変える。負時刻を切り捨てず、負の差分も0へ丸めない。
周波数位相を合わせる場合も振幅は変えない。分数標本の補正を整数へ丸める、循環移動する、ピークを必ず0にする操作ではない。
原結果と適用した校正ID・版・暫定状態を派生結果に残し、校正の更新で以前の結果を黙って変えない。
初期は補正なし。選択した校正の適合性を確認して明示的に適用し、未補正表示は保持した原結果を使う。

`apply_delay_correction(view, estimate, calibration, context)`は、P2.4の`IRView`と全長IRの成功した推定値を受け取り、`DelayCorrection`を返す。
`view.source`と`estimate.source`は同じ原IRオブジェクトでなければならない。切出し・窓を指定したviewにも座標を適用できるが、残差は全長IRで推定した主ピークの差であり、窓付き波形の新しい最大位置ではない。
`samples`は元のviewの標本列を参照し、新しい読取専用`times_s`、`residual_delay_samples`、`residual_delay_s`、校正と適合性の記録を保持する。

`correct_frequency_response(response, correction)`は、同じviewから作った未補正の`FrequencyResponse`に位相を加え、`CorrectedFrequencyResponse`を返す。
新しい複素列`values`とwrapped位相`phase_rad`を持ち、元の周波数、dB値、位相有効マスク、評価帯域マスクは保持する。
単位複素数の乗算にも丸めがあるため、`abs(values)`の最終bitまでの一致は要求しない。`magnitude_db`は理論上変わらない元のdB値をそのまま参照する。
整数遅延の位相はFFT格子に対する剰余演算、分数部は局所の位相として評価し、大きな角度を直接三角関数へ渡す誤差を避ける。

不適合な校正や原IRの取り違えは`CorrectionError`で拒否する。適合性まで評価した場合は、その結果を例外の`compatibility`から参照できる。評価前の型・原IRの取り違えでは適合性結果がない場合がある。
二重適用する入力型は受け付けず、未補正へ戻るときは`correction.view`と元の周波数応答を使う。
P2.4の描画APIへ補正結果を渡すと、図には暫定補正と経路差の有無が表示される。自動保存・GUI起動は行わない。

## 6. 数値基準・資源・未実施の範囲

無雑音の独立な解析帯域核で遅延誤差≤1e−3標本、格子・記録長の細分化差≤1e−5標本、整数並進と倍率・極性の不変性≤1e−8標本を確認対象とする。
分数遅延の期待値を推定器自身のsinc補間や周期FFTシフトから作らず、帯域関数の解析積分と独立な数値積分を使う。雑音・反射・経路変形では指標の変化を報告し、無雑音の数値目標をSNR基準へ転用しない。
数学的な根拠と以前の限定確認は[P1.4検討記録](research/p1-4-delay-notes.md)、今回の製品試験・OS・未実施事項は[現在地](status.md)を参照する。

遅延推定は元のP16予算を引き継ぎ、`96*Nsource+32*Nsearch` byteを主要な配列の確保前に検査する。
時間座標補正は`32*Nselected`、周波数位相補正は`128*Nfreq` byteを見積もり、超過は`CorrectionMemoryError`で停止する。
実RSSや空きメモリの保証ではなく、補間で全係数を使う計算時間の上限でもない。資源不足で係数や精度を黙って減らさない。
保存スキーマはP3、音声取得とWindows 11実機による開始対応・反復性の確認はP4、GUIはP7に残る。

## 7. 小さい合成系での使用例

以下はAPIを読むための合成例であり、実測の推奨帯域・録音長・機器設定ではない。
既知の整数遅延13標本を持つループバック相当の合成録音へ、異なる小さい雑音を加えて5条件を作り、音響相当の53標本から差を取る。
記録はすべて`synthetic`と明記し、`restart_verified=False`を維持する。新しいstream名を作っても、現実の独立取得を実施したことにはならない。

```python
import numpy as np

from pyrir.analysis import frequency_response
from pyrir.calibration import AcquisitionContext, LoopbackTrial, summarize_loopback
from pyrir.config import DelayConfig, MeasurementConfig
from pyrir.correction import apply_delay_correction, correct_frequency_response
from pyrir.delay import estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.windowing import prepare_impulse_response

measurement = MeasurementConfig(
    sample_rate_hz=1024,
    start_frequency_hz=32,
    passband_start_hz=64,
    passband_stop_hz=400,
    stop_frequency_hz=450,
    sweep_duration_s=256 / 1024,
    pre_silence_s=0,
    post_silence_s=0,
    fade_in_s=2 / 1024,
    fade_out_s=2 / 1024,
)
x = generate_excitation(measurement)
design = design_inverse(x, measurement, recording_samples=x.size + 53)
search = DelayConfig(search_start_s=0, search_stop_s=0.1)

configuration = tuple({
    "os": "synthetic", "driver": "synthetic", "driver_version": "1",
    "audio_library": "synthetic", "audio_library_version": "1",
    "host_api": "synthetic", "host_mode": "synthetic",
    "device": "synthetic common-clock model",
    "input_channel": "0", "output_channel": "0",
    "buffer": "synthetic", "lifecycle": "synthetic independent records",
    "clock": "synthetic common clock", "conversion": "none in model",
}.items())
path = tuple({
    "input_mode": "synthetic", "input_gain": "1",
    "output_gain": "1", "dsp": "none in model",
}.items())

def context(stream_id):
    return AcquisitionContext(
        block_id="synthetic-block-1", stream_id=stream_id,
        configuration=configuration, path=path, restart_verified=False,
    )

trials = []
for index in range(5):
    y = np.pad(0.5 * x.astype(np.float64), (13, 0))
    y += np.random.default_rng(index).normal(0, 1e-6, y.size)
    original = estimate_impulse_response(y, design)
    peak = estimate_peak_delay(original, search)
    trials.append(LoopbackTrial(
        trial_id=f"synthetic-loop-{index}", estimate=peak,
        context=context(f"synthetic-stream-{index}"),
        acquisition_status="valid",  # この合成配列の成立条件を明示した宣言
    ))

calibration = summarize_loopback(
    trials, calibration_id="synthetic-calibration", version=1,
)
print(calibration.status, calibration.valid_count, calibration.provisional)
print(calibration.median_samples, calibration.range_samples)
print(calibration.notices)  # 実機の再開始・各音響取得の開始対応は未確認

y_acoustic = np.pad(0.5 * x.astype(np.float64), (53, 0))
acoustic = estimate_impulse_response(y_acoustic, design)
acoustic_peak = estimate_peak_delay(acoustic, search)
view = prepare_impulse_response(acoustic)
corrected = apply_delay_correction(
    view, acoustic_peak, calibration, context("synthetic-acoustic-stream"),
)
response = frequency_response(view)
corrected_response = correct_frequency_response(response, corrected)
print(corrected.residual_delay_samples)  # 約40標本。雑音で最終桁は変わる
assert corrected.samples is view.samples
assert corrected_response.magnitude_db is response.magnitude_db
```

校正を適用しない場合は`view`と`response`をそのまま使う。
表示する場合は任意の描画依存を導入し、`plot_time_response(corrected)`、`plot_frequency_response(corrected_response)`へ渡す。保存は呼出し側がFigureに対して明示する。
この例の`acquisition_status="valid"`を、状態不明な実録音へそのまま流用しない。音響側の適合性検査も、取得の正常性を新しく認定する処理ではない。
掲載例はクラウドのCPython 3.12.14環境で実行し、`stable_provisional`・5条件・`provisional=True`、中央値約13.000000408標本、全範囲約4.22e−6標本、残差約39.999999592標本を確認した。両図のPNG出力も確認した。これらは合成例の値であり、実機の反復精度や利用者の取得条件への合格値ではない。
