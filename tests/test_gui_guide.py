"""Windows/Linuxの製品と同じQt部品で、日本語ヘルプの参照先と復帰を確認する。"""

import re
import sys

import matplotlib.font_manager as fm
import pytest
from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QFontDatabase, QFontInfo, QRawFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget

from pyrir.gui import common
from pyrir.gui.common import (
    attach_help,
    brand_icon,
    help_button,
    help_topic,
    install_theme,
    plot_font_path,
)
from pyrir.gui.guide import GuideDialog, guide_topics, open_guide, search_topics


def test_installed_topic_anchors_match_guide():
    topics = guide_topics()
    assert {f"p{i:02d}" for i in range(1, 62)} <= topics.keys()
    assert topics["p37"] is not topics["p38"]
    assert "小さすぎる場合" in topics["p07"].markdown
    assert "大きすぎる場合" in topics["p07"].markdown
    assert "float32" in topics["bit-depth"].markdown
    assert "MLS" in topics["excitation-method"].markdown
    assert topics["p07"].markdown != topics["p08"].markdown
    assert "<a name=" not in topics["p07"].markdown
    assert "このオプション選択はI/O遅延の事前測定が必要です" in topics["p33"].markdown
    assert len({topic.title for topic in topics.values()}) == len(topics)
    for topic in topics.values():
        assert search_topics(topic.title, topics)[0] is topic
        # 管理番号はアンカーと旧番号からの検索にだけ使い、詳しい説明にも表示しない。
        text = "\n".join((topic.title, topic.heading, *topic.summary, topic.markdown))
        assert not re.search(r"P[0-9]", text), topic.key
        assert "校正" not in text, topic.key
        for key in re.findall(r"\]\(#([^)]*)\)", topic.markdown):
            assert key in topics, (topic.key, key)
        assert topic.title and len(topic.summary) >= 2
        assert all(key in topics for key in topic.related)
        assert all("**" not in line and "`" not in line for line in topic.summary)
        if topic.heading:
            assert topic.markdown and topic.summary[0] not in topic.markdown


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("接続テスト", "check"),
        ("サンプリング周波数", "p01"),
        ("サンプルレート（手入力可）", "p01"),
        ("既定のサンプルレート", "p01"),
        ("共通クロックの確認", "p40"),
        ("確認欄へ移動", "p40"),
        ("同時接続 押せない", "p41"),
        ("同時接続 グレーアウト", "p41"),
        ("希望レイテンシ", "p44"),
        ("希望レイテンシ（high / low / 秒）", "p44"),
        ("スイープ開始（Hz）", "p02"),
        ("測定信号の選び方", "p48"),
        ("入力ゲインのメモ（任意）", "input-gain"),
        ("レベル確認", "level-check"),
        ("レベルモニター", "p56"),
        ("機器と経路の記録", "p49"),
        ("ドライバ版", "driver-version"),
        ("機器の接続・起動識別子", "p50"),
        ("電気ループバックによる事前測定", "loopback"),
        ("ループバック接続と保存先設定", "loopback"),
        ("I/O遅延測定の保存先を選択", "calibration-parent"),
        ("セッション名", "calibration-name"),
        ("機器の設定の記録", "p49"),
        ("記録欄を表示（任意）", "p49"),
        ("I/O遅延測定の実施", "calibrate"),
        ("I/O遅延測定を開始（測定信号を出力）", "calibrate"),
        ("I/O遅延測定の結果とRIR測定への反映", "p21"),
        ("遅延の最大値と最小値の差", "p17"),
        ("同じ接続のまま、この結果を次のRIR測定に使う", "p21"),
        ("接続とクロックを確認し、この結果を次のRIR測定に使う", "p21"),
        ("I/O遅延測定結果のフォルダを選択", "calibration-folder"),
        ("測定結果のID", "calibration-id"),
        ("測定ブロックID", "p53"),
        ("測定に使う信号", "excitation-method"),
        ("詳細設定を表示", "advanced"),
        ("I/O遅延の測定", "delay"),
        ("スイープ回数", "p57"),
        ("WASAPI 排他", "wasapi-mode"),
        ("出力チャンネル", "output-channel"),
        ("出力ゲインのメモ（任意）", "output-gain"),
        ("無音で開始", "monitor"),
        ("測定信号を反復（音が出ます）", "monitor-repeat"),
        ("モニター停止", "monitor-stop"),
        ("I/O遅延を除いて表示", "p22"),
        ("位相補正", "p22"),
        ("補正に使うI/O遅延", "phase-delay"),
        ("別のフォルダを選択…", "phase-delay"),
        ("測定時の設定", "phase-delay"),
        ("対象のRIR", "phase-target"),
        ("位相応答", "phase"),
        ("最大ピーク", "p56"),
        ("未取得", "p56"),
        ("音が出ない", "monitor-repeat"),
        ("クリップ候補", "p56"),
        ("後無音", "p07"),
        ("ホストapi", "p12"),
        ("要求ブロック長", "p43"),
        ("残響が切れる", "p07"),
        ("残響", "p61"),
        ("残響時間", "p61"),
        ("響きの長さ", "p61"),
        ("T20", "p61"),
        ("Ｔ３０", "p61"),
        ("T60（参考）", "p61"),
        ("RT60", "p61"),
        ("シュレーダー積分", "p61"),
        ("EDC", "p61"),
        ("決定係数", "p61"),
        ("雑音を確認", "decay-noise"),
        ("雑音の確認", "decay-noise"),
        ("雑音", "decay-noise"),
        ("雑音の推定値", "decay-noise"),
        ("雑音を測った区間", "decay-noise"),
        ("薄緑の帯", "decay-noise"),
        ("暗騒音", "decay-noise"),
        ("雑音との交点", "decay-noise"),
        ("後期の傾き", "decay-noise"),
        ("区間パワー [dB]", "decay-noise"),
        ("短区間の平均パワー", "decay-noise"),
        ("交点候補", "decay-noise"),
        ("確認区間", "decay-noise"),
        ("低域の再推定", "decay-noise"),
        ("通常の区間", "decay-noise"),
        ("再推定の区間", "decay-noise"),
        ("紫の斜線", "decay-noise"),
        ("雑音（仮）", "decay-noise"),
        ("強い点", "decay-noise"),
        ("赤丸", "decay-noise"),
        ("一部算出", "p61"),
        ("算出不可", "p61"),
        ("再推定", "p61"),
        ("手前の1区間", "p61"),
        ("生活音", "p61"),
        ("残響時間の試算", "decay-trials"),
        ("交点後の響きを見積もり直したときの時間の差", "decay-trials"),
        ("回帰終了時に残るエネルギーのうち補った割合", "decay-trials"),
        ("積分の終端", "p61"),
        ("無補正", "p61"),
        ("雑音の推定値を変えたときの時間の差", "p61"),
        ("交点後の成分が回帰下端のエネルギーに占める割合の試算", "p61"),
        ("補正せずに末尾まで積分したときの時間の差", "p61"),
        ("雑音を減らす", "p57"),
        ("開始点を確認", "decay-start"),
        ("残響時間の回帰", "decay-interval"),
        ("測定・帯域ごとの残響時間と判定", "decay-table"),
        ("残響解析の開始位置と時間波形", "decay-start"),
        ("マイク", "p13"),
        ("クリップ", "level-check"),
        ("音量", "p05"),
        ("音が小さい　dBFS", "p05"),
        ("Npost", "p07"),
        ("測定データ一覧", "history"),
        ("測定結果", "history"),
        ("Ctrl+H", "history"),
        ("フォルダを開く", "open-result"),
        ("重ねる", "compare"),
        ("比較", "compare"),
        ("チェックが消えた", "compare"),
        ("比較に戻る", "compare"),
        ("数値表に表示する測定", "table-source"),
        ("条件を比較", "compare-conditions"),
        ("違い・不明のみ", "compare-filter"),
        ("録音信号", "recording"),
        ("インパルス応答", "impulse"),
        ("時間波形", "waveform"),
        ("スペクトログラム", "p58"),
        ("FFT長", "spec-fft"),
        ("シフト長", "spec-shift"),
        ("窓関数", "spec-window"),
        ("周波数軸", "spec-axis"),
        ("カラー上限", "color-ceiling"),
        ("カラーレンジ", "color-auto"),
        ("色の上限", "color-ceiling"),
        ("カラー下限", "color-floor"),
        ("カラーバー", "p58"),
        ("dB re 1", "p58"),
        ("振幅 [dB re 1]", "p58"),
        ("dB rel", "p58"),
        ("色の下限", "color-floor"),
        ("周波数グラフの表示下限", "p28"),
        ("対数", "spec-axis"),
        ("線形", "spec-axis"),
        ("直流成分", "spec-axis"),
        ("矩形窓", "spec-window"),
        ("ハン窓", "spec-window"),
        ("ハミング窓", "spec-window"),
        ("ブラックマン窓", "spec-window"),
        ("周波数解析のFFT長", "p26"),
        ("STFT", "p58"),
        ("色の意味", "p58"),
        ("短時間フーリエ変換", "p58"),
        ("基本波応答を切り出してFFT", "p59"),
        ("高調波ひずみ", "p59"),
        ("高調波歪み", "p59"),
        ("切り出し範囲", "p59"),
        ("切り出さない場合と比較", "gate-compare"),
        ("切り出しあり", "p59"),
        ("切り出しなし", "p59"),
        ("範囲を拡大", "gate-zoom"),
        ("調整する測定", "gate-target"),
        ("切り出しの開始時刻（秒）", "gate-start"),
        ("切り出しの終了時刻（秒）", "gate-stop"),
        ("自動に戻す", "gate-reset"),
        ("振幅応答", "spectrum"),
        ("振幅応答の周波数軸", "p60"),
        ("位相応答の周波数軸", "p60"),
        ("横軸 線形", "p60"),
        ("ズームをリセット", "zoom-reset"),
        ("ホイール", "plot"),
        ("左ドラッグ", "plot"),
        ("平行移動", "plot"),
        ("本測定のスイープ回数", "p57"),
        ("同期加算平均", "p57"),
        ("平均", "p57"),
        ("ノイズ低減", "p57"),
    ],
)
def test_search_prioritizes_controls_and_everyday_words(query, first):
    topics = guide_topics()
    matches = search_topics(query, topics)
    assert matches[0] is topics[first]
    assert len(matches) == len(set(matches))


def test_number_search_ignores_cross_references():
    topics = guide_topics()
    for number in range(1, 62):
        assert search_topics(f"P{number}", topics) == [topics[f"p{number:02d}"]]
    assert search_topics(" Ｐ０７ ", topics) == [topics["p07"]]
    assert search_topics("P 38", topics) == [topics["p38"]]
    assert search_topics("P99", topics) == []


def test_sweep_help_explains_how_to_average_and_which_limits_apply():
    topics = guide_topics()
    assert "p57" in topics["measure"].related
    assert "#p57" in topics["p51"].markdown
    brief = "".join(topics["p57"].summary)
    assert "1以上の整数" in brief and "初期値は5回" in brief
    assert "2回以上" in brief and "1件" in brief and "動かさず" in brief
    details = topics["p57"].markdown
    assert "同期加算平均" in details and "逆フィルタ" in details
    assert "約4.8 dB" in details and "約7.0 dB" in details
    assert "クリップ候補" in details and "停止" in details
    assert "30,000件" in details and "10,000件" in details
    for target in ("p17", "p45", "p46", "p47", "p56"):
        assert f"#{target}" in details


def test_help_distinguishes_measurement_level_check_and_calibration():
    topics = guide_topics()

    def brief(key):
        return "".join(topics[key].summary)

    assert "初期値は5秒" in brief("p04") and "合計50秒" in brief("p04")
    assert "右端" in brief("conditions") and "詳細設定を表示" in brief("conditions")
    assert "10秒間" in brief("level-check") and "合計50秒" in brief("measure")
    assert "1回10秒" in brief("p17") and "合計50秒" in brief("p17")
    assert "10回なら100秒" in brief("p55")
    assert "平坦帯域" in brief("conditions") and "p10" in topics["conditions"].related
    assert "I/O遅延測定の保存先" in brief("delay") and "すべて任意" in brief("delay")
    assert "記録欄を表示" in brief("p49") and "空欄" in brief("p49")
    assert "接続ごとに識別子" in brief("p50")
    assert "Python API・CLI" in topics["p49"].markdown
    assert "遅延の最大値と最小値の差" in brief("calibrate")
    assert "0.1サンプル" in topics["p17"].markdown
    assert "暫定" in topics["p17"].markdown
    assert "機器に送った信号" in brief("calibrate")
    assert "保存先の親フォルダ" in brief("calibration-parent")
    assert "新規セッション名" in brief("calibration-name")
    for key in ("calibration-folder", "calibration-id", "p53"):
        assert "空欄で構いません" in brief(key) or "入力する必要はありません" in brief(key)


def test_delay_help_distinguishes_fresh_results_from_saved_references():
    topics = guide_topics()
    for key in ("delay", "calibrate", "p21"):
        summary = "".join(topics[key].summary)
        assert "「安定」" in summary and "自動でチェックが入ります" in summary
    assert "自動でチェックは入りません" in "".join(topics["review-calibration"].summary)
    assert "チェックを外します" in "".join(topics["p21"].summary)
    assert "保存済みのRIRには反映されません" in "".join(topics["p21"].summary)
    assert "回数不足" in topics["p21"].markdown and "代表候補" in topics["p21"].markdown
    assert "p21" in topics["p22"].related
    assert "未選択" in "".join(topics["p22"].summary)
    assert "空欄でも" in topics["p22"].markdown


def test_result_help_covers_history_automatic_spectrum_and_zoom():
    topics = guide_topics()
    assert topics["history"].title == "測定データ一覧"
    history = "".join(topics["history"].summary)
    assert "チェック" in history and "Ctrl+H" in history
    assert "全解除" not in history and "検索" not in history
    assert "スペース" in history and "Enter" in history
    comparison = "".join(topics["compare"].summary)
    assert "3件以上" in comparison and "数値表" in comparison
    assert "最初にチェックしたA" in comparison and "タブの下に測定を選ぶプルダウン" in comparison
    for text in (history, comparison):
        assert "切り出さない場合と比較" in text
        assert "スペクトログラム" in text and "名前かチェック欄" in text
        assert "元のチェックと順番" in text
    spectrum = "".join(topics["spectrum"].summary)
    assert "自動" in spectrum and "振幅応答" in spectrum and "位相応答" in spectrum
    plot = "".join(topics["plot"].summary)
    assert "ホイール" in plot and "横方向" in plot
    assert "Ctrl" in plot and "同じ倍率" in plot and "ズームをリセット" in plot
    assert "左ボタン" in plot and "ドラッグ" in plot
    assert "時間波形" in plot and "基本波応答を切り出してFFT" in plot
    assert "スペクトログラム" in "".join(topics["recording"].summary)
    assert "クリップ候補" in "".join(topics["result-details"].summary)
    assert "result-details" in topics["numeric-table"].related


def test_fundamental_fft_help_explains_default_range_editing_and_time_reference(qapp):
    window = QWidget()
    dialog = open_guide(window, "spectrum")
    try:
        topics = guide_topics()
        for key in ("plot", "spectrum", "compare"):
            assert "p59" in topics[key].related
        assert topics["p59"].title in dialog.body.toPlainText()
        assert "#p59" in topics["p22"].markdown and "#p59" in topics["p58"].markdown
        dialog.body.anchorClicked.emit(QUrl("#p59"))
        short = dialog.body.toPlainText()
        assert "初めはインパルス応答の全長" in short and "チェックを外す" in short
        assert "時間波形" in short and "切り出さない場合と比較" in short
        assert "Aだけ" in short
        assert "ドラッグ" in short and "秒数" in short and "自動に戻す" in short
        dialog.details.click()
        details = dialog.body.toPlainText()
        assert "調整する測定" in details and "比較中の測定に共通" in details
        assert "第2高調波" in details and "その影響は残ります" in details
        assert "切り出しあり" in details and "切り出しなし" in details and "凡例" in details
        assert "元のチェックと順番" in details and "最初にチェックしたA" in details
        assert "4秒遅れ" in details and "録り逃します" in details
        assert "終了のサンプルは含みません" in details and "最短は2サンプル" in details
        assert "元のIRの0秒" in details and "未補正ラグ" in details
        assert "I/O遅延の補正" in details and "Tukey窓" in details
        assert "数値表" in details and "全長を使います" in details
    finally:
        dialog.close()
        window.close()


def test_gate_controls_link_to_individual_gui_help(qapp):
    from pyrir.gui.results import ResultsPage

    page = ResultsPage()
    try:
        panel = page.gate
        topic = guide_topics()["p59"]
        assert not panel.toggle.isChecked()
        assert panel.toggle.text() == topic.title
        assert not panel.compare.isChecked() and panel.compare.isHidden()
        for field, key in (
            (panel.toggle, "p59"),
            (panel.compare, "gate-compare"),
            (panel.target, "gate-target"),
            (panel.start, "gate-start"),
            (panel.stop, "gate-stop"),
            (panel.reset, "gate-reset"),
            (panel.enlarge, "gate-zoom"),
        ):
            assert help_topic(field) == key
            assert guide_topics()[key].summary[0] in field.accessibleDescription()
            if key != "p59":
                assert key in topic.related
        for label in (
            panel.compare.text(),
            panel.reset.text(),
            panel.enlarge.text(),
            panel.target.accessibleName(),
        ):
            assert label and label in topic.markdown
        for field in (panel.start, panel.stop):
            assert (
                search_topics(field.accessibleName(), guide_topics())[0]
                is guide_topics()[help_topic(field)]
            )
    finally:
        page.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_response_axis_help_distinguishes_graph_and_spectrogram(qapp):
    from pyrir.gui.results import ResultsPage

    page = ResultsPage()
    try:
        topics = guide_topics()
        topic = topics["p60"]
        assert "p60" in topics["spectrum"].related
        assert "#p60" in topics["p22"].markdown and "#p60" in topics["p58"].markdown
        axis = page.frequency
        assert help_topic(axis) == "p60" and axis.accessibleName() == topic.title
        assert topic.summary[0] in axis.toolTip()
        assert axis.currentText() == "対数" and "対数（初期設定）" in topic.markdown
        assert {axis.itemText(i) for i in range(axis.count())} == {"対数", "線形"}
        summary = "".join(topic.summary)
        assert "振幅応答" in summary and "位相応答" in summary
        assert "線形" in summary and "横軸" in summary and "スペクトログラムの縦軸" in summary
        assert "評価帯域" in topic.markdown and "#p26" in topic.markdown
        assert search_topics(axis.accessibleName(), topics)[0] is topic
        assert topic in search_topics("周波数軸", topics)
    finally:
        page.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_reverberation_help_distinguishes_times_and_links_to_recording_duration(qapp):
    window = QWidget()
    dialog = open_guide(window, "plot")
    try:
        topics = guide_topics()
        for key in ("plot", "history", "compare"):
            assert "p61" in topics[key].related
        assert "#p61" in topics["p07"].markdown and "#p61" in topics["p59"].markdown
        dialog.body.anchorClicked.emit(QUrl("#p61"))
        short = dialog.body.toPlainText()
        assert "1 kHz" in short and "T30" in short and "60 dB" in short
        assert "「—」" in short and "T20" in short and "T60" in short
        assert "一部算出" in short and "開始点を確認" in short
        assert "オレンジの横線" in short and "未補正" in short and "雑音を確認" in short
        assert "シュレーダー積分" not in short
        dialog.details.click()
        details = dialog.body.toPlainText()
        for interval in ("−5〜−25 dB", "−5〜−35 dB", "−5〜−65 dB"):
            assert interval in details
        assert "T60（参考）" in details and "0.8秒" in details
        assert "シュレーダー積分" in details and "暗騒音" in details
        assert "雑音を確認" in details and "要確認" in details
        assert "開始点を確認" in details and "未補正" in details
        assert "後期の傾き" in details and "最も強い区間" in details
        assert "3等分" in details and "3 dB以内" in details and "薄緑の帯" in details
        assert "積分の終端" in details and "5%以内" in details and "「※」付き" in details
        assert "交点の前と後" in details and "回帰下端" in details and "10%" in details
        assert "125 Hz・250 Hz" in details and "再推定" in details
        assert "手前の1区間" in details and "2回続けて" in details
        assert "9.97 dB" in details and "10 dB" in details
        assert "自宅" in details and "同じ帯域・同じ指標" in details
        assert "4Δ" in details and "Δ/2" in details and "最も大きい1区間" in details
        assert "無補正の試算は参考" in details and "900%" in details
        assert "一部算出" in details and "算出不可" in details
        assert "R²" in details and "0.99未満" in details
        assert "複数の測定" in details and "FFT用の切り出し" in details
        assert "#p07" in topics["p61"].markdown
        dialog.body.anchorClicked.emit(QUrl("#p07"))
        assert topics["p07"].title in dialog.body.toPlainText()
    finally:
        dialog.close()
        window.close()


def test_noise_help_explains_both_graphs_on_open_and_links_back_to_reverberation(qapp):
    window = QWidget()
    dialog = open_guide(window, "p61")
    try:
        topics = guide_topics()
        assert "decay-noise" in topics["p61"].related
        assert "雑音を確認" in dialog.body.toPlainText()
        dialog.body.anchorClicked.emit(QUrl("#decay-noise"))
        short = dialog.body.toPlainText()
        assert "点をつないだ線" in short and "最も強い区間を0 dB" in short
        assert "後期の傾き" in short and "横線" in short and "雑音の推定値" in short
        assert "薄緑の帯" in short
        assert "交点" in short and "同じ強さ" in short
        assert "EDC" in short and "T30" in short and "計算結果は変わりません" in short
        assert "※" in short and "—" in short and "R²" in short
        assert "オレンジ" in short and "交点候補" in short and "雑音（仮）" in short
        assert "確認区間" in short and "赤丸" in short
        assert "強い点" in short and "開始点を確認" in short
        assert "p61" in topics["decay-noise"].related
        dialog.details.click()
        details = dialog.body.toPlainText()
        assert "区間パワー" in details and "雑音を測った区間" in details
        for label in ("交点候補", "雑音（仮）", "確認区間", "強い点"):
            assert label in details
        assert "15 dB" in details and "5点" in details
        assert "通常の区間" in details and "再推定の区間" in details and "紫の斜線" in details
        assert "低域の再推定" in details and "平均する時間" in details
        assert "赤丸だけでは原因を特定できません" in details and "判定には使いません" in details
        assert "開始点を確認" in details and "決定係数" in details
        assert "T20" in details and "T30" in details and "回帰直線" in details
        dialog.body.anchorClicked.emit(QUrl("#p61"))
        assert topics["p61"].summary[0] in dialog.body.toPlainText()
    finally:
        dialog.close()
        window.close()


def test_decay_trial_help_distinguishes_time_changes_from_energy_fractions(qapp):
    window = QWidget()
    dialog = open_guide(window, "decay-noise")
    try:
        topics = guide_topics()
        for key in ("p61", "decay-noise"):
            assert "decay-trials" in topics[key].related
            assert key in topics["decay-trials"].related
        dialog.body.anchorClicked.emit(QUrl("#decay-trials"))
        short = dialog.body.toPlainText()
        assert "時間の差" in short and "0.404秒" in short
        assert "割合" in short and "参考値" in short
        dialog.details.click()
        details = dialog.body.toPlainText()
        assert "選択中" in details and "5%以内" in details
        assert "2倍" in details and "最大 2.00%" in details
        assert "補った割合" in details and "10%以下" in details
        assert "割合が10%を超えても" in details and "実際の誤差" in details
        assert "交点より前に生活音" in details and "T20とT30の差" in details
        dialog.body.anchorClicked.emit(QUrl("#decay-noise"))
        assert topics["decay-noise"].summary[0] in dialog.body.toPlainText()
    finally:
        dialog.close()
        window.close()


def test_noise_checkbox_f1_and_question_mark_open_same_help(qapp):
    from pyrir.gui.window import MainWindow

    window = MainWindow()
    try:
        # 解析や音声機器を使わず、残響時間の操作欄とメイン画面のF1を組み合わせる。
        page = window.results
        view = page.decay
        window.navigation.button(2).click()
        page.panel.show()
        page._set_child_tabs("ir")
        page.tabs.setCurrentWidget(view)
        window.show()
        window.activateWindow()
        check = view.diagnostics
        check.setFocus()
        qapp.processEvents()
        assert check.hasFocus() and help_topic(check) == "decay-noise"
        topic = guide_topics()["decay-noise"]
        assert topic.title == check.text() and topic.summary[0] in window.field_tip.text()
        assert help_topic(view.interval) == "decay-interval"
        QTest.keyClick(check, Qt.Key.Key_F1)
        qapp.processEvents()
        dialog = window.findChild(GuideDialog)
        assert dialog is not None
        short = dialog.body.toPlainText()
        assert topic.summary[0] in short
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert check.hasFocus()
        check.click()
        button = next(
            button
            for button in view.findChildren(QPushButton)
            if button.property("helpButton") and help_topic(button) == "decay-noise"
        )
        assert button.isVisible() and topic.title in button.accessibleName()
        button.click()
        qapp.processEvents()
        assert window.findChild(GuideDialog).body.toPlainText() == short
        assert check.isChecked()
    finally:
        window.close()
        window.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_spectrogram_help_links_overview_to_calculation_details(qapp):
    window = QWidget()
    dialog = open_guide(window, "plot")
    try:
        topics = guide_topics()
        for key in ("plot", "history", "compare"):
            assert "p58" in topics[key].related
        dialog.body.anchorClicked.emit(QUrl("#p58"))
        summary = dialog.body.toPlainText()
        assert "横は時間" in summary and "黄色" in summary and "紫色" in summary
        assert "dB re 1" in summary and "振幅1を0 dB" in summary
        assert "1件ずつ" in summary and "最初にチェックしたA" in summary
        assert "名前かチェック欄" in summary and "元のチェック" in summary
        assert "色の範囲を自動調整" in summary and "信号ごと" in summary
        assert "カラー上限" in summary and "カラー下限" in summary and "固定" in summary
        assert "FFT長" in summary and "シフト長" in summary and "窓関数" in summary
        assert "周波数軸" in summary and "対数" in summary and "線形" in summary
        assert "1/4" in summary and "ハン窓" in summary
        assert "STFT" not in summary
        dialog.details.click()
        details = dialog.body.toPlainText()
        assert "対数目盛" in details and "対数では0 Hzを表示できません" in details
        assert "線形なら0 Hz" in details and "0 Hz（直流成分）" in details
        assert "0 Hzとサンプルレートの半分の周波数は2倍しません" in details
        assert "時間の範囲を保ち" in details and "縦軸は新しい目盛の全域に戻ります" in details
        assert "数値表" in details and "時間波形" in details
        assert "短時間フーリエ変換" in details and "ハン窓" in details
        assert "4,096標本" in details and "1,024標本" in details
        assert "−120 dB" in details and "viridis" in details
        assert "最大値を0 dBにそろえる処理はありません" in details
        assert "数字の1" in details and "振幅0.0001は−80 dB" in details
        assert "dBFS" in details and "フルスケール" in details
        assert "高調波の応答" in details and "ひずみ率" in details
        assert "1,200列" in details and "384行" in details
    finally:
        dialog.close()
        window.close()


def test_spectrogram_help_distinguishes_comparison_from_single_selection():
    details = guide_topics()["p58"].markdown
    assert "一時的にA" in details and "元のチェックと順番" in details
    assert "Aにインパルス応答がない場合" in details and "Aの「録音信号」" in details
    assert "最後に選んだ1件" in details and "「数値表」タブの下のプルダウン" in details


def test_spectrogram_color_limits_help_covers_entry_and_effect():
    topics = guide_topics()
    assert "#p58" in topics["p28"].markdown
    details = topics["p58"].markdown
    assert "上限が0 dB" in details and "上限は下限より大きい値" in details
    assert "`20`" in details and "`-20`" in details and "0を使えるのは上限だけ" in details
    assert "`65`" in details and "`-65`" in details and "65.5" in details
    assert "Enter" in details and "別の欄" in details
    assert "空欄" in details and "直前の値に戻します" in details
    assert "拡大・移動した範囲も保ちます" in details
    assert "同じ上下限" in details and "#p28" in details


def test_spectrogram_settings_match_guide_examples_and_rate_change(qapp):
    from pyrir.gui._spectrogram import SpectrogramView

    view = SpectrogramView()
    try:
        controls = view.controls
        controls.configure(48000)
        topic = guide_topics()["p58"]
        details = topic.markdown
        auto = guide_topics()["color-auto"]
        assert view.auto_color.isChecked() and view.auto_color.text() == auto.title
        assert help_topic(view.auto_color) == auto.key and auto.key in topic.related
        assert "5 dB刻み" in auto.markdown and "80 dB" in auto.markdown
        assert "−140 dB" in auto.markdown and "−60 dB" in auto.markdown
        ceiling = view.color_ceiling
        assert ceiling.accessibleName() == "カラー上限" and help_topic(ceiling) == "color-ceiling"
        assert ceiling.text() == "0" and "上限が0 dB" in details
        floor = view.color_floor
        assert floor.accessibleName() == "カラー下限" and help_topic(floor) == "color-floor"
        assert floor.text() == "-120" and "−120 dB" in details
        # 符号を省略した入力も、説明したとおりに負のdB値になる。
        for text, expected in (("65", "-65"), ("-65", "-65"), ("65.5", "-65.5"), ("0", "-65.5")):
            floor.setText(text)
            floor.editingFinished.emit()
            assert floor.text() == expected
        for text, expected in (("20", "-20"), ("0", "0"), ("-20", "-20"), ("70", "-20")):
            ceiling.setText(text)
            ceiling.editingFinished.emit()
            assert ceiling.text() == expected
        fields = {box.accessibleName(): box for box in controls.findChildren(QComboBox)}
        assert set(fields) == {"FFT長", "シフト長", "窓関数", "周波数軸"}
        for title, key in (
            ("FFT長", "spec-fft"),
            ("シフト長", "spec-shift"),
            ("窓関数", "spec-window"),
            ("周波数軸", "spec-axis"),
        ):
            field = fields[title]
            assert help_topic(field) == key and key in topic.related
            assert guide_topics()[key].summary[0] in field.toolTip()
        assert "fs / 10" in details and "差が同じときは小さい方" in details
        assert "下限は32標本" in details and "上限は262,144点" in details
        assert "窓の長さは選んだFFT長" in details and "fs / N" in details
        assert "周期型" in details and "#p25" in details and "#p26" in details
        assert controls.fft.currentData() == 4096
        assert (
            controls.shift.currentText() == "1/4"
            and controls.window_function.currentText() == "ハン窓"
        )
        axis = fields["周波数軸"]
        assert axis.currentText() == "対数"
        assert {axis.itemText(i) for i in range(axis.count())} == {"対数", "線形"}
        for field in (controls.shift, controls.window_function, axis):
            for row in range(field.count()):
                assert field.itemText(row) in details
        # ガイドの例では既定の半分を選び、別のサンプルレートでも同じ倍率を保つ。
        controls.fft.setCurrentIndex(1)
        axis.setCurrentText("線形")
        assert controls.fft.currentData() == 2048 and "2,048標本" in details
        controls.configure(96000)
        assert controls.fft.currentData() == 4096 and "96 kHz" in details
        assert axis.currentText() == "線形"
        assert floor.text() == "-65.5" and ceiling.text() == "-20"
    finally:
        view.close()


def test_monitor_actions_distinguish_playback_from_silent_input_and_recording():
    topics = guide_topics()
    assert "鳴らさず" in topics["monitor"].summary[0]
    assert "準備中" in "".join(topics["monitor"].summary)
    assert "初回表示までの目安" in topics["p56"].markdown
    assert "繰り返し" in topics["monitor-repeat"].summary[0]
    assert "保存しません" in "".join(topics["monitor-repeat"].summary)
    assert "モニター停止" in "".join(topics["stop"].summary)
    for key in ("monitor", "monitor-repeat", "stop"):
        assert "p56" in topics[key].related
    details = topics["p56"].markdown
    assert "100 ms" in details and "−0.1 dBFS" in details
    assert "標本の数" in details and "#p51" in details
    assert "#p56" in topics["p51"].markdown


def test_phase_help_distinguishes_calibration_from_display(qapp):
    window = QWidget()
    dialog = open_guide(window, "spectrum")
    try:
        topics = guide_topics()
        for key in ("plot", "spectrum", "compare"):
            assert "p22" in topics[key].related
        assert topics["p22"].title in dialog.body.toPlainText()
        dialog.body.anchorClicked.emit(QUrl("#p22"))
        short = dialog.body.toPlainText()
        assert "未補正" in short and "グラフと数値表" in short and "I/O遅延の補正" in short
        assert "I/O遅延を除いて表示" in short and "exp(" not in short
        dialog.details.click()
        details = dialog.body.toPlainText()
        assert "exp(+j2πfτ)" in details and "未定義" in details
        assert "1件でも補正できれば" in details
        assert "補正できる測定だけ" in details and "注記" in details
        assert "未実装" not in details and "GUIスイッチはない" not in details
        dialog.body.anchorClicked.emit(QUrl("#p21"))
        assert topics["p21"].title in dialog.body.toPlainText()
    finally:
        dialog.close()
        window.close()


def test_phase_reference_help_covers_existing_recordings_and_per_rir_selection():
    topics = guide_topics()
    assert "#phase-delay" in topics["p22"].markdown
    assert "未選択" in "".join(topics["p22"].summary)
    delay = topics["phase-delay"]
    short = "".join(delay.summary)
    assert "録音前" in short and "録音後" in short
    assert "別のフォルダを選択…" in short and "測定時の設定" in short
    assert "session.json" in delay.markdown and "result" in delay.markdown
    assert "サンプルレート" in delay.markdown and "遅延の秒数" in delay.markdown
    assert "回数不足" in delay.markdown and "代表候補" in delay.markdown
    assert "アプリを終了するまで" in delay.markdown
    assert "phase-target" in delay.related
    assert "ほかのRIRの補正値は変わりません" in "".join(topics["phase-target"].summary)


def test_screen_and_plot_fonts_render_japanese_and_digits(qapp):
    install_theme(qapp)
    qt_family = QFontInfo(qapp.font()).family()
    raw_font = QRawFont.fromFont(qapp.font())
    assert raw_font.isValid()
    expected_chars = "測定環境周波数東京0123456789−."
    assert all(raw_font.supportsCharacter(ord(c)) for c in expected_chars)
    face = fm.get_font(plot_font_path())
    assert all(face.get_char_index(ord(c)) for c in expected_chars)
    print(f"Qt {qt_family}, {qapp.font().pointSizeF():g} pt / Matplotlib {face.family_name}")
    if sys.platform == "win32" and any(QFontDatabase.hasFamily(f) for f in ("Meiryo", "メイリオ")):
        assert qt_family in ("Meiryo", "メイリオ")
        # 一部の導入環境ではAggから同じTTCを見つけられず、図のみ同梱書体になる。
        assert face.family_name in ("Meiryo", "メイリオ", "BIZ UDPGothic")
        assert qapp.font().pointSizeF() >= 11
    else:
        assert qt_family in ("BIZ UDPGothic", "BIZ UDPゴシック")
        assert face.family_name == "BIZ UDPGothic"
    assert not brand_icon().pixmap(40).isNull()


@pytest.mark.parametrize("other_face", [True, False], ids=["wrong-face", "missing"])
def test_plot_uses_bundled_japanese_fallback_when_meiryo_is_unavailable(monkeypatch, other_face):
    path = fm.findfont(fm.FontProperties(family="DejaVu Sans"), fallback_to_default=False)

    def find_meiryo(prop, *, fallback_to_default):
        assert not fallback_to_default and "Meiryo" in prop.get_family()
        if other_face:
            return path
        raise ValueError("no matching family")

    monkeypatch.setattr(fm, "findfont", find_meiryo)
    face = fm.get_font(common._meiryo_plot_path())
    assert face.family_name == "BIZ UDPGothic"
    assert face.get_char_index(ord("測"))


def test_topic_search_and_keyboard_return_to_editor(qapp):
    window = QWidget()
    layout = QVBoxLayout(window)
    field = QLineEdit("4.0")
    attach_help(field, "P07")
    layout.addWidget(field)
    button = help_button(field, "p07")
    layout.addWidget(button)
    window.show()
    window.activateWindow()
    field.setFocus()
    qapp.processEvents()
    try:
        button.click()
        dialog = window.findChild(GuideDialog)
        assert dialog is not None
        assert "後無音" in dialog.topics_list.currentItem().text()
        dialog.search.setText("p38")
        assert dialog.topics_list.count() == 1
        assert dialog.topics_list.currentItem().text() == guide_topics()["p38"].title
        assert guide_topics()["p38"].summary[0] in dialog.body.toPlainText()
        assert "設定ガイド" not in dialog.body.toPlainText()
        assert "P38" not in dialog.body.toPlainText()
        assert "P07" not in dialog.search.placeholderText()
        dialog.search.setText("存在しない設定名")
        assert dialog.topics_list.count() == 0
        assert "該当する項目がありません" in dialog.body.toPlainText()
        assert "P07" not in dialog.body.toPlainText()
        assert open_guide(field, "P07") is dialog
        dialog.body.anchorClicked.emit(QUrl("#p05"))
        assert dialog.topics_list.currentItem().text() == guide_topics()["p05"].title
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert field.text() == "4.0"
        assert field.hasFocus()
    finally:
        window.close()


def test_short_help_then_details_and_related_actions(qapp):
    window = QWidget()
    window.show()
    dialog = open_guide(window, "")
    qapp.processEvents()
    try:
        topics = guide_topics()
        assert topics["start"].title in dialog.body.toPlainText()
        assert dialog.details.isHidden()
        dialog.body.anchorClicked.emit(QUrl("#level-check"))
        assert topics["level-check"].summary[0] in dialog.body.toPlainText()
        dialog.body.anchorClicked.emit(QUrl("#p05"))
        assert topics["p05"].summary[0] in dialog.body.toPlainText()
        assert not dialog.details.isHidden()
        dialog.select_topic("p07")
        short = dialog.body.toPlainText()
        assert "4秒" in short and "Npost" not in short
        dialog.details.click()
        assert "Npost" in dialog.body.toPlainText()
        assert dialog.body.verticalScrollBar().value() == 0
        dialog.details.click()
        assert short == dialog.body.toPlainText()
        dialog.details.click()
        dialog.select_topic("p07")
        assert short == dialog.body.toPlainText()
        dialog.search.setText("残響")
        QTest.keyClick(dialog.search, Qt.Key.Key_Return)
        assert dialog.topics_list.hasFocus()
        QTest.keyClick(dialog.topics_list, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert dialog.search.hasFocus()
        assert dialog.search.selectedText() == "残響"
    finally:
        dialog.close()
        window.close()


def test_long_names_wrap_in_narrow_list(qapp):
    window = QWidget()
    dialog = GuideDialog(window)
    dialog.show()
    try:
        dialog.resize(580, 420)
        dialog.split.setSizes([155, 425])
        qapp.processEvents()
        listing = dialog.topics_list
        for row in range(listing.count()):
            rect = listing.visualItemRect(listing.item(row))
            assert rect.width() <= listing.viewport().width()
        assert listing.horizontalScrollBar().maximum() == 0
    finally:
        dialog.close()
        window.close()


def test_composite_editor_and_disabled_choice_have_context(qapp):
    spin = QSpinBox()
    attach_help(spin, "p17")
    assert help_topic(spin.findChild(QLineEdit)) == "p17"
    spin.setDisabled(True)
    button = help_button(spin, "p17")
    assert button.isEnabled()
    assert "I/O遅延測定の試行数" in button.accessibleName()
