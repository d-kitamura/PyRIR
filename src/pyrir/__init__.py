"""PyRIRの数値コア基盤。

P2.1の設定と配列境界、P2.2の励振生成を提供する。IR推定・音声取得は後続工程。
設定は ``pyrir.config``、配列の明示変換は ``pyrir.arrays`` から読み込む。
通常ESSの生成は ``pyrir.excitation.generate_excitation`` を使う。
パッケージの読み込みだけではデバイス選択や録再を開始しない。
"""
