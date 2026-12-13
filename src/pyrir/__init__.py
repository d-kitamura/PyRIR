"""PyRIRの数値コア基盤。

設定・配列境界、励振生成、有限逆FIR設計、IR推定と派生解析を提供する。
設定は ``pyrir.config``、配列の明示変換は ``pyrir.arrays`` から読み込む。
通常ESSの生成は ``pyrir.excitation.generate_excitation`` を使う。
逆設計とIR推定は ``pyrir.inverse``、全長の線形畳み込みは ``pyrir.convolution``。
切出し・窓は ``pyrir.windowing``、周波数応答は ``pyrir.analysis``。
残響エネルギー減衰曲線と残響時間は ``pyrir.reverberation``。
静的な診断図は任意のplot依存を導入して ``pyrir.plotting`` から使う。
主ピーク遅延は ``pyrir.delay``、事前校正の集計は ``pyrir.calibration``、
上限付き代表候補のオフライン判定は ``pyrir.calibration_policy`` を使う。
明示した校正による座標・位相の派生補正は ``pyrir.correction`` を使う。
正本の保存・読込みとfloat32 WAV書出しは ``pyrir.storage`` を使う。
保存結果の明示的な再計算は ``pyrir.reanalysis``、CLIは ``python -m pyrir``。
音声デバイスの列挙・未開始openの照会は ``pyrir.audio_devices`` を使う。
事前のループバック反復取得と校正sessionの保存は ``pyrir.loopback`` を使う。
単発の音響取得・品質診断・明示選択した校正の適用は ``pyrir.measurement`` を使う。
パッケージの読み込みだけではデバイス選択や録再を開始しない。
"""
