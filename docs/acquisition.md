# 有限長の録再取得 API と CLI（P4.2）

更新: 2026-12-12（Asia/Tokyo）。用意したfloat32励振を同じ音声ストリームで再生し、生録音と取得診断を返す。通常は1回。P7.3の[本測定](acoustic-measurement.md#repetitions)では同じ励振を連続再生できる。独立に録再を開始する電気ループバック校正は[校正API／CLI](loopback-calibration.md)を参照する。

設計判断は[D035](decisions.md)、設定の目安は[パラメータガイド](parameter-guide.md)、callbackの契約は[採用版の確認記録](research/p4-2-acquisition-sources.md)を参照する。ソフトウェア試験とWindows 11実機の確認範囲は[現在地](status.md)に記録する。P4.1の未開始open成功は、今回の録再成功や実測精度を証明するものではない。

## 1. 取得の契約

- 入力は`StoredExcitation`、`AudioInventory`、`AudioSelection`。既に確定した実float32励振を使い、録再時に理想式から再生成・正規化・レート変換をしない。信号は有限・1次元、振幅は±1 FS以内、測定設定の予定長と一致させる。
- 励振には前無音と後無音が既に含まれる。1回なら予定長は`Nx=Ny=len(excitation.samples)`で、取得時に無音を追加して予定長を変更しない。十分な後無音の選択は[測定仕様§4](measurement-spec.md#4-録音長と尾部)に従う。
- 共通クロックの同一インターフェースを、同じhost APIから開く。ASIOは同じdevice entryの入力・出力を使う。`clock_evidence`は必須の利用者申告であり、物理同期の検証結果ではない。
- 保存一覧と現在の一覧を照合し、チャンネル・レート・個別形式を検査してからストリームを開く。P4.1の診断をそのまま再使用して現在の条件検査を省略しない。一覧不一致時は新しく列挙して明示的に選び直す。
- アプリ側はfloat32で処理する。ASIOは選択chをselectorへ変換して各1ch、その他はP37/P38のstream ch数で開く。選択していない出力chは常に0とし、選択した入力chだけを保存する。

出力の確定スナップショットと録音バッファ、callback記録領域は開始前に確保する。callbackでは出力全体をゼロ化した後に必要な励振だけを代入し、入力を予定範囲までコピーする。最後のcallbackの余剰出力は0、予定長を超える入力は録音列へ含めず、callback全フレーム数と保持した標本数を別に記録する。取得不足を後からゼロ埋めして成功にはしない。

## 2. API

```python
from pyrir.acquisition import AcquisitionConfig, AcquisitionControl, acquire
from pyrir.acquisition_storage import save_acquisition

# excitation は StoredExcitation、inventory / selection は
# audio devices で確認した同一インターフェースの一覧・明示選択。
control = AcquisitionControl()
result = acquire(
    excitation,
    inventory,
    selection,
    config=AcquisitionConfig(),
    control=control,
    enable_asio=True,  # WindowsでASIOを使う場合
)
saved = save_acquisition("capture-001", result)
print(result.outcome, result.status)
```

`acquire`は有限長の処理が完了するまで待つ関数である。別の制御スレッド等から`control.request_stop()`で正常な停止要求、`control.cancel()`でキャンセル要求を送れる。独立した録再には新しい制御オブジェクトを使う。GUIの校正では一連の試行で制御オブジェクトを共有し、中断した場合は次の試行も開始しない。

`request_stop()`は既にcallbackへ渡した出力を再生し終えて停止し、`cancel()`は未再生バッファを破棄する停止を要求する。どちらも予定どおり最後まで取得した成功とは区別する。要求がなく予定数に達した場合は、生成済み出力の終了通知と非稼働状態を確認してから正常終了とする。

終了通知の直後は稼働中と報告するバックエンドがある。この場合は既存の取得期限まで短い間隔で状態を再照会する。非稼働を確認できれば、必要な停止操作とcloseを行う。期限内に非稼働を確認できないときは `timed_out` と `stream_active_after_finished` を記録し、全長の入力があっても無効とする。[D055](decisions.md#d055--録再終了の通知とストリームの停止を確認する順序)

型・設定・信号・一覧・資源の不正は開始前の例外として返す。開始処理以降のopen／start／callback／待機／stop／abort／closeの運用上のエラーは、理由・段階・取得済み列とともに結果へ残す。`KeyboardInterrupt`による中断も取得結果を保持する。処理の詳細と終了コードはCLIの節を参照する。

### 結果の見方

| `outcome` | 意味 | 取得状態 |
| --- | --- | --- |
| `completed` | 所定の取得・出力終了・後始末を完了 | 健全性条件を満たした場合だけ`valid` |
| `stopped` | 利用者が正常停止を要求 | `invalid`。予定測定としては中断 |
| `cancelled` | キャンセル／割込みで停止 | `invalid` |
| `timed_out` | 取得・終了待ちの期限を超過 | `invalid` |
| `failed` | 機器操作・callback・欠損・後始末等の失敗 | `invalid` |

`samples`は実際に保持できた先頭からのfloat32列で、結果は読取専用コピーを持つ。開始試行前は`None`、開始を試みてもまだ標本が届かなければ空列になり得る。全長の列があっても欠損やclose失敗があれば無効であり、長さだけで成功へ昇格しない。

`start_attempted`はstartを呼ぶ前に記録し、`stream_started`はstartが正常に返った場合だけtrueとなる。startが例外を返すまでにcallbackが実行される場合もあるため、`stream_started=false`から「取得データは一切ない」とは判断しない。

`submitted_samples`はcallback出力へ渡した予定励振の標本数で、DACで再生済みの標本数とは異なる。キャンセルやabortでは待機出力が破棄され得る。`playback_completed`は出力終了を確認できたかを表し、物理的なスピーカー音の確認ではない。

GUIの「I/O遅延の測定」では、制御側が録再の終了を待つ間にこの標本数を読み、前の無音、スイープ、後ろの無音、全標本を渡した段階を区別する。最初の標本を渡すまでは準備中とし、確認の間に終わった短い区間は表示を省く。音声コールバック内でGUIへの通信は行わない。

入力／出力のunderflow・overflowは種類ごとに記録し、影響した試行を無効として停止する。切断時に早期終了・callback途絶・API例外としてしか観測できなければ、その観測を保存する。「機器が物理的に抜けた」とは推測しない。callbackの例外は通常のPython例外のように呼出し元へ伝わらないため、取得層で捕捉して診断へ引き継ぐ。

録音の絶対振幅が−0.1 dBFS以上なら`result.quality`・保存した品質情報・CLI要約へクリッピング候補の警告を残す。警告だけで取得を無効とはしない。非有限入力は原値を保持して無効にする。SNR・アナログ段の非飽和・線形性・音響的妥当性をソフトウェアが保証するものではない。

### 本測定から反復を指定した場合

[本測定のスイープ回数](parameter-guide.md#p57)は `acquire(..., repetitions=1)` に渡す。2回以上では周期長Nxの励振をR回つないで出力し、連続した入力をNy = R × Nx標本取得する。コールバックが周期の境界をまたいでも間に標本を挿入しない。取得は平均前の値を返す。全周期がそろったかの検査と平均は音声コールバックの外で行う。取得単独のCLIは従来どおり1回で、反復は `audio measure --repetitions` で指定する。

待機時間と管理領域はNyで見積もる。ブロック長を固定したときは必要な診断件数が事前に分かる。機器側で長さが決まる場合は、診断件数の上限に達した時点で取得を無効として停止する。反復の診断形式は1.1.0。回数・周期長を記録し、列名を共通化して全件を保持する。[診断容量](parameter-guide.md#p46)／[判断の根拠](decisions.md#d072)

## 3. 時刻とcallback診断

各callbackの連番、全体の標本カウンタ、フレーム数、入力を保持した範囲、出力へ渡した範囲、ADC／DAC／callback時刻、状態flagを記録する。フレーム数はP43が0なら毎回異なり得る。時刻・flag・部分列を対応付けられるよう、診断領域の上限超過を黙って切り捨てず無効結果として扱う。

ADC／DAC時刻は同じstream時間基準のAPI報告で、入力と出力の先頭が物理的に同時だった意味ではない。時刻が欠落・0・非有限・不連続なら状態を残すが、その報告だけを理由に正常な音声取得を無効とはしない。異なるstreamの時刻を共通原点として引かず、API時刻・latencyによる配列の自動整列や補正を行わない。[遅延仕様§2](latency-spec.md#2-配列の原点とapi時刻)に従い、物理的な往復遅延は後続の電気的ループバックで測る。

`start_requested_at`と`finished_at`はソフトウェア側のUTC時刻で、ADC／DAC時刻とは別である。メーカーのdriver版、物理端子・ゲイン・DSPなど公開APIから取得できない条件を、表示名やPortAudio版から埋めない。

## 4. 保存

`result.to_recording()`は既存の`Recording`へ生float32列、予定励振への参照、取得状態・完了状態・理由・品質警告を渡す。保存する励振は予定した実波形であり、中断試行でも全標本がDACへ出たとはしない。`save_acquisition`はその`Recording`を[既存の保存API](storage.md)で新しいフォルダへ保存する。

CLIで保存済み励振を選んだ場合は、元励振の作成時刻・producer・originを既存の`RecordMetadata`で保持し、参照元bundle IDと励振record IDも保存する。取得時の環境を、過去の励振生成時の環境へ置き換えない。APIで既知の出自を渡す場合も`save_acquisition(..., metadata=...)`を使い、不明値は推測しない。

取得の`status`と長さの`completion`は独立に記録する。例えば全長取得後のclose失敗は`status="invalid", completion="complete"`であり、部分列なら`completion="partial"`となる。未開始は`not_started`と理由を残す。`context`は現時点では`None`で、校正に使う機器・経路宣言を自動で完成させない。

詳細な取得設定・選択・一覧・callback記録・エラーは、既存の文字列snapshotである`recording.acquisition.flags["pyrir_acquisition_v1"]`へJSON文字列として保存する。保存スキーマの既存キー・型を変更せず、再読込時もこの診断を保持する。読み取り例は次のとおり。

```python
import json
from pyrir.storage import load_bundle

bundle = load_bundle("capture-001")
recording = bundle.records[recording_record_id]
diagnostics = json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"])
```

保存loaderはこの文字列snapshotを保持する。`AcquisitionResult`へ自動再構築したり、診断内の全取得契約を型付き結果として再検証したりするものではない。読み取り時の保存整合性と、取得当時の状態の評価を区別する。

交換用float32 WAVは既定on。`save_acquisition(..., wav=False)`またはCLIの`--no-wav`でoffにできる。WAV失敗とJSON＋NPY正本の保存失敗を分けるD029、既存物を上書きしないD028/D032は維持する。今回のraw録再結果にはIRがないため、IRのWAV保存形式P33を新たに選ぶ操作はない。取得開始前には、予約4 MiB＋エスケープしたメタデータJSONのbyte数＋診断容量×1024 byteをmanifest上限16 MiBと照合し、過大な診断要求を拒否する。取得作業の見積もりは16N＋4096C byte（Nは予定標本数、Cは診断容量）。これらの事前検査後も保存I/O等の失敗は別途確認し、診断を削って成功扱いしない。

## 5. CLI

`audio acquire`は**指定した保存済み励振を実際に再生して録音する**。`audio devices/check`の未開始照会と区別する。先にP4.1の条件確認を行い、同じ機器を使うDAW・通話アプリ等を閉じ、選んだ物理出力・入力と出力レベルを確認する。

入力は既存のJSON＋NPY bundle内の`StoredExcitation`で、bundleとrecord IDを両方明示する。例えば既存APIで励振だけを準備する場合は以下のように保存できる。この準備処理は録再を開始しない。

```python
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.storage import StoredExcitation, save_bundle

config = MeasurementConfig()
excitation = StoredExcitation(generate_excitation(config), config)
save_bundle("excitation-001", [excitation])
```

`python -m pyrir inspect excitation-001`で対象の励振record IDを確認する。以下のPowerShell例の`EXCITATION_RECORD_ID`はその実IDへ置き換える。host API `2`／device `24`はVolt 4のP4.1で観測した一覧の例に限り、現在の一覧で再確認する。他のPC・接続へ固定して使わない。

```powershell
.\.venv\Scripts\python.exe -m pyrir audio acquire --excitation-bundle excitation-001 --excitation-record EXCITATION_RECORD_ID --inventory volt4-devices-02.json --host-api 2 --input-device 24 --output-device 24 --input-channel 1 --output-channel 1 --sample-rate 48000 --clock-evidence "USB接続した1台の初代Volt 4のASIO入力と出力を使用" --enable-asio --output capture-001
```

P4.2のCLIは生録音と診断の保存までを行う。IR推定・校正や同じ試行の自動やり直しは行わない。出力先は存在しないフォルダで、親はあらかじめ存在する場所を選ぶ。入力のbundle・ID・一覧・設定と保存先を確認してから機器を操作する。開始後にCtrl+Cで中断した場合も、取得済み列と中断理由を保存する。

| 終了コード | 意味 |
| --- | --- |
| `0` | 有効な取得結果と正本を保存。WAV警告は別に確認 |
| `3` | 中断・欠損等で無効な取得結果を正本へ保存 |
| `2` | 入力・設定・読込・資源条件のエラー |
| `1` | backend導入・初期化等または保存のエラー |

設定は`--blocksize`、`--latency`、`--timeout`、`--max-callback-records`、`--memory-budget-bytes`、WAVは`--no-wav`で変更できる。意味・既定値・過不足の注意はP43–P48とP29/P30に記載する。読込の既定予算4 GiB（P32）と取得作業の既定256 MiB（P47）は別である。

## 6. 停止・タイムアウトの限界と検証範囲

取得と出力終了の待機は単調時計で期限を管理し、期限を超えた場合はabort・closeを試み、部分結果を無効として残す。一方、PortAudioのopen／start／stop／abort／closeはネイティブドライバ呼出しであり、Pythonの待機期限でハングした呼出しそのものを安全に強制中断できるとは保証しない。実機で応答しなくなる場合は、その状態を記録して別途調査する。

ストリームの引数は明示し、`never_drop_input=False`、`prime_output_buffers_using_stream_callback=False`、`clip_off=True`、`dither_off=True`を使用する。通常のpriming通知一般を欠損と同一視せず、この設定で想定していない`priming_output`が届いた場合は対象の取得条件不成立として診断へ残す。stop／abort／closeは`ignore_errors=False`で後始末の失敗も検出する。

後始末が失敗した結果は`failed`であり、機器が確実に停止・解放されたとは扱わない。残ったエラーとドライバの状態を確認する。部分録音を保存できたことも、機器の解放成功を証明するものではない。

故障注入で変動block・端数・チャンネル・停止・欠損・時刻不明・例外・終了通知・資源上限・保存往復を検証する。これらのソフトウェア試験でWindows実機の連続録再や遅延精度が検証済みになるわけではない。P4.3–P4.4では実機と電気的ループバック、P5ではスピーカーからマイクへの音響経路を確認する。
