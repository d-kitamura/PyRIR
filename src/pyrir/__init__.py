"""PyRIRの数値コア基盤。

設定・配列境界、励振生成、有限逆FIR設計とオフラインIR推定を提供する。
設定は ``pyrir.config``、配列の明示変換は ``pyrir.arrays`` から読み込む。
通常ESSの生成は ``pyrir.excitation.generate_excitation`` を使う。
逆設計とIR推定は ``pyrir.inverse``、全長の線形畳み込みは ``pyrir.convolution``。
パッケージの読み込みだけではデバイス選択や録再を開始しない。
"""
