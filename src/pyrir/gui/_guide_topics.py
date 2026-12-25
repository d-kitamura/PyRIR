"""設定ガイドの読込みと、画面の言葉や利用者の困りごとを使った検索。"""

import re
import sys
import unicodedata
from dataclasses import dataclass
from functools import cache
from importlib.metadata import distribution
from pathlib import Path


@dataclass(frozen=True)
class Topic:
    title: str
    summary: tuple[str, ...]
    key: str
    heading: str = ""
    markdown: str = ""
    related: tuple[str, ...] = ()


# 設定値の説明は共通ガイドに置き、ここではGUIでボタンを押したときの動作を案内する。
# 操作のF1からは、同じ設定を使う別の操作やCLIの引数説明に直接飛ばさない。
_ACTIONS = (
    Topic(
        "初めて測定するとき",
        (
            "最初はアンプやスピーカーの音量を下げてください。",
            "1. 「接続」で「デバイス情報を更新」を押し、同じ機器の入出力を選びます。",
            "2. 「測定」の「レベルモニター」で「無音で開始」を押すと、"
            "測定音を鳴らさずにマイクの反応を確認できます。確認後は「モニター停止」を押します。",
            "3. 「測定条件」に戻って保存先を選び、「レベル確認」で音を1回鳴らします。"
            "音量と「スイープ回数」を確かめて「測定開始」を押します。",
            "4. 「結果」でグラフを確認します。過去の測定も開けます。",
        ),
        "start",
        related=("refresh", "monitor", "level-check", "measure", "history"),
    ),
    Topic(
        "接続",
        (
            "録音に使う入力と、測定音を出す出力を選びます。",
            "「デバイス情報を更新」を押し、接続方式を選びます。マイクとスピーカーをつないだ機器と端子を指定します。",
            "「接続テスト」で選んだ条件を確認できます。テストでは測定音は出ません。",
        ),
        "connection-page",
        related=("refresh", "p12", "wasapi-mode", "p13", "output-device", "check"),
    ),
    Topic(
        "測定",
        (
            "測定音と保存先を決め、音量を確かめてから録音します。",
            "「測定条件」で測定音の長さや大きさを選びます。「レベルモニター」で音量を調整し、モニターを止めてから測定します。",
            "機器の遅れを調べたいときは「I/O遅延の測定」を開きます。",
        ),
        "measurement-page",
        related=("conditions", "p56", "destination", "measure", "delay"),
    ),
    Topic(
        "結果",
        (
            "録音やグラフを確認します。機器をつながずに過去の測定も開けます。",
            "「測定データ一覧」の「フォルダを開く」で、測定を保存した場所を選びます。比べたい測定にチェックを入れてください。",
            "上のタブで「残響時間」や「位相応答」を直接開けます。「スペクトログラム」では、録音信号とインパルス応答を切り替えられます。",
        ),
        "results-page",
        related=("history", "compare", "impulse", "p61", "result-details"),
    ),
    Topic(
        "今回の保存先",
        (
            "このあと録音するデータの保存場所を確認できます。",
            "「測定条件」で選んだ親フォルダと新規セッション名を組み合わせて表示します。変更するときは元の欄に戻ります。",
            "既に同じ名前のフォルダがあるときは、新しい名前を付けてください。",
        ),
        "destination",
        related=("p29", "session-name", "open-result"),
    ),
    Topic(
        "エラーの詳細",
        (
            "操作に失敗したときのメッセージを全文で確認できます。",
            "まず画面下の案内を確認してください。解決しないときは「原文をコピー」で詳しい内容を控えられます。",
            "人に見せる前に、ファイルの場所や利用者名などの個人情報が含まれていないか確かめてください。",
        ),
        "error-details",
        related=("check", "destination", "result-details"),
    ),
    Topic(
        "デバイス情報を更新",
        (
            "機器をつないだら、このボタンで使える機器の一覧を取り直します。音は出ません。",
            "機器が見つからないときは、電源やケーブルと、パソコンが機器を認識しているかを確認します。",
            "つなぎ直したときは、一覧が同じでも「設定をリセット」を押し、"
            "機器と使う端子を選び直してください。",
        ),
        "refresh",
        related=("reset", "p12", "p13", "output-device"),
    ),
    Topic(
        "設定をリセット",
        (
            "機器の一覧を残して、接続先と接続設定を選び直せます。",
            "サンプルレートなども初期値に戻ります。使う機器と端子を選び、"
            "接続の確認をやり直してください。",
            "機器をつなぎ直したときは、先に「デバイス情報を更新」を押します。",
        ),
        "reset",
        related=("refresh", "p01", "check"),
    ),
    Topic(
        "接続テスト",
        (
            "入力と出力の設定を別々に確認します。音は出ません。",
            "ボタンの下に結果が表示されます。「入出力の同時接続」が「未実施」なら、個別の確認だけが終わった状態です。",
            "片方だけ失敗したら、その機器とチャンネル、サンプルレートを確認してください。",
            "「共通クロックの確認」が表示された場合は、同時接続のテストや測定の前に、"
            "機器の仕様で録音と再生のクロックが共通か確かめてください。",
        ),
        "check",
        related=("p41", "p40", "p14", "output-channel", "p01", "monitor"),
    ),
    Topic(
        "レベルモニターを無音で開始",
        (
            "測定音を鳴らさずに、マイクが音を拾っているか確かめます。",
            "「無音で開始」を押すと「準備中」と経過秒数が出ます。"
            "「動作中」に変わったらマイクに向かって話します。"
            "入力の棒が動かないときは、端子と入力チャンネルを確認してください。",
            "出力は「無音」のままです。マイクの音をスピーカーに送り返したり、"
            "録音を保存したりしません。",
            "「モニター停止」を押すと、最初の表示までに何秒かかったか確認できます。",
        ),
        "monitor",
        related=("p56", "monitor-repeat", "p14", "level-check"),
    ),
    Topic(
        "測定信号を反復（音が出ます）",
        (
            "音量を下げてから押してください。止めるまで測定音を繰り返し鳴らします。",
            "「測定条件」で出力レベルを確認します。保存済みの測定信号を使うときは"
            "「詳細設定を表示」にチェックを入れて信号を確認します。前後の無音も含めて繰り返します。",
            "「準備中」はまだ「未取得」です。「動作中」でも測定音の前後は「無音」です。"
            "出力の棒が動くのに音が出ないときは、止めて機器側の送り先を確認してください。",
            "入力のクリップ候補が増えたら、いったん止めて機器の入力ゲインや出力を下げてください。"
            "音量は自動で変わりません。",
            "録音は保存しません。「モニター停止」を押し、停止後に「測定条件」に戻ります。"
            "保存先を確かめて「測定開始」を押します。",
        ),
        "monitor-repeat",
        related=("p56", "p05", "p48", "monitor-stop"),
    ),
    Topic(
        "レベル確認（音が出ます）",
        (
            "音量を下げてから押してください。測定音を1回鳴らして録音します。",
            "「スイープ回数」を変えても、レベル確認は1回です。初期設定では前後の無音も含めて10秒間録音します。",
            "録音が終わると、入出力の大きさと、録音が大きすぎて波形がつぶれた可能性"
            "（クリップ候補）を確認できます。音量は自動で変わりません。",
            "ここではインパルス応答（IR）を計算しません。「測定開始」を押すと、"
            "もう一度音が出て、別の録音が保存されます。",
        ),
        "level-check",
        related=("p05", "monitor", "measure", "p51"),
    ),
    Topic(
        "測定開始（音が出ます）",
        (
            "スピーカーから測定音を鳴らし、マイクで録音してインパルス応答（IR）を求めます。",
            "入出力と保存先を確認し、最初は小さな音で試してください。"
            "「スイープ回数」に音を何回鳴らすか入力します。初期設定は5回で、録音は合計50秒です。",
            "2回以上なら、録音信号を平均して1件の結果にまとめます。"
            "測定中はマイクやスピーカーを動かさないでください。",
            "途中で止めるには「停止」を押します。保存処理が終わるまでお待ちください。",
        ),
        "measure",
        related=("p57", "monitor", "level-check", "p29", "p51"),
    ),
    Topic(
        "測定条件",
        (
            "何秒間、どのくらいの大きさで音を鳴らすかを決め、保存先を選びます。",
            "「平坦帯域」は、振幅や位相を調べる周波数の範囲です。両端の周波数は「詳細設定を表示」で変更できます。",
            "時間のグラフは録音開始から終了までを示します。色の付いた部分が測定音、斜線は音を出さずに録音する区間です。右端で合計の録音時間が分かります。",
            "「詳細設定を表示」にチェックを入れると、フェードや解析、WAV保存の設定を変更できます。",
            "初めは音量を下げ、1回だけ鳴らす「レベル確認」を使います。録音が大きすぎないことを確かめてから「測定開始」を押します。",
        ),
        "conditions",
        related=("p05", "p04", "p57", "p10", "p11", "advanced", "p29", "level-check", "measure"),
    ),
    Topic(
        "詳細設定を表示",
        (
            "チェックを入れると、測定音の始まりや終わり、解析する周波数の範囲などを調整できます。",
            "初めはそのまま測定できます。設定を変えてからチェックを外しても、変更した値が使われます。",
            "前に保存した測定信号を使う場合は、ここで「測定信号の選び方」を変更します。WAVファイルの設定や配置のメモもここにあります。",
        ),
        "advanced",
        related=("p48", "p08", "p09", "p10", "p11", "p15", "p16", "p52"),
    ),
    Topic(
        "I/O遅延の測定",
        (
            "録音と再生にかかる機器の遅れを測り、音が届くまでの時間と区別できます。",
            "部屋の響きを調べるだけなら、I/O遅延測定は省略できます。",
            "① ループバック接続と保存先設定　音量を下げ、図を見てケーブルをつなぎます。「I/O遅延測定の保存先」と「セッション名」を確認します。",
            "② 機器の設定の記録　記入はすべて任意です。記録を残したいときだけ「記録欄を表示（任意）」を選びます。",
            "③ I/O遅延測定の実施　音量を確認して「I/O遅延測定を開始」を押します。進み具合はボタンの上に表示されます。",
            "④ I/O遅延測定の結果とRIR測定への反映　判定と遅延のばらつきを確認します。"
            "「安定」なら「RIR測定への反映」に自動でチェックが入ります。機器の遅れを差し引かずに測る場合は、チェックを外します。",
            "音量を下げてマイクとスピーカーの接続に戻し、「測定条件」から部屋のインパルス応答（RIR）を測ります。",
        ),
        "delay",
        related=(
            "loopback",
            "calibration-parent",
            "calibration-name",
            "p49",
            "calibrate",
            "p21",
            "p22",
        ),
    ),
    Topic(
        "ループバックのつなぎ方",
        (
            "機器の遅れを測るため、同じ機器の出力と入力をケーブルでつなぎます。先に音量を下げ、以下の手順を確認してください。",
            "① 先にアンプやスピーカーをミュートし、機器の出力音量と入力ゲインを下げます。入力音を出力に戻す機能（ダイレクトモニターなど）を切ります。音が回り続けるのを防ぐためです。",
            "② マイク用の電源（+48 V）を切り、入力をLINEにします。機器に合うケーブルで、ライン出力（LINE OUT）とライン入力（LINE IN）をつなぎます。図はどちらも1番の例です。アンプのスピーカー出力は使わないでください。",
            "③ 「接続」で、つないだ端子のチャンネルを選びます。「測定」の「I/O遅延の測定」で保存先を確認します。機器の設定の記録は任意です。",
            "④ 小さな音量から始めます。「レベルモニター」で「測定信号を反復」を使うと、入力の反応を確認できます。クリップ候補が増えるときは音量を下げます。",
            "⑤ 「モニター停止」を押し、「I/O遅延の測定」で「I/O遅延測定を開始」を押します。測定が終わったら音量を下げてケーブルを外し、マイクとスピーカーの配線に戻します。",
        ),
        "loopback",
        related=("calibrate", "p49", "p14", "output-channel", "monitor-repeat", "p21"),
    ),
    Topic(
        "I/O遅延測定を開始（測定信号を出力）",
        (
            "測定信号がケーブルを通って機器に戻るまでの時間を測ります。通常は5回です。",
            "先に「ループバックのつなぎ方」で図を確認してください。スピーカーを消音し、入力音を出力に戻す機能も切ります。",
            "「I/O遅延測定の保存先」と「セッション名」を確認してから押します。"
            "機器の設定の記録は任意です。「I/O遅延測定結果のフォルダ」やIDは空欄で構いません。",
            "「開始できません」と表示されたら、信号は出ていません。ボタンの上に表示された内容を確認してください。",
            "測定中は、何回目の録音か、測定音を送っているかを確認できます。"
            "送信の表示は、アプリが機器に送った信号を示します。ケーブルを通って入力に届くかは、事前に「レベルモニター」で確かめてください。",
            "測定後は手順4で「I/O遅延測定の結果」と「遅延の最大値と最小値の差」を確認します。"
            "差が小さいほど、測定ごとの遅れがそろっています。各回の値は「結果」で見られます。",
            "「安定」なら「RIR測定への反映」に自動でチェックが入ります。機器をパソコンにつなぎ直したり、ドライバの設定を変えたりした場合は、I/O遅延を測り直します。",
        ),
        "calibrate",
        related=("loopback", "calibration-parent", "calibration-name", "p17", "p49", "p21", "p55"),
    ),
    Topic(
        "保存済みの測定信号を確認（無音）",
        (
            "以前の測定信号を読み込んで設定を確認します。音は出ません。",
            "信号を保存したフォルダと「信号の記録ID」を指定してから押します。"
            "出力レベル、長さ、サンプルレートを確かめてください。",
            "信号を作り直すときは「測定信号の選び方」を「画面の設定から生成」に戻します。",
        ),
        "inspect-excitation",
        related=("p48", "signal-folder", "signal-id", "p05", "p01"),
    ),
    Topic(
        "フォルダを開く",
        (
            "測定ごとのフォルダが入った場所を選びます。「測定データ一覧」に新しい順に並びます。",
            "測定のフォルダを1つ選んでも、同じ場所にあるほかの測定を探せます。",
            "測定に使った機器は不要です。録音や測定条件のファイルはまとめて保管してください。",
        ),
        "open-result",
        related=("history", "compare", "p29"),
    ),
    Topic(
        "測定データ一覧",
        (
            "「フォルダを開く」で測定を保存した場所を選びます。後から追加した測定は「更新」で確認できます。",
            "画面上の測定名を押すと一覧が開閉します。「比較」を押すと、測定名を押すたびに比較に追加できます。",
            "チェック済みの名前を押すと、選択を保ったまま詳細を切り替えられます。"
            "通常は、未選択の名前を押すとその測定だけを表示します。横のチェック欄なら複数の測定を選べます。",
            "「スペクトログラム」と「切り出さない場合と比較」では1件ずつ表示します。"
            "名前かチェック欄を押すと対象が替わります。"
            "複数の測定を比べていた場合は、別の表示に切り替えると元のチェックと順番が戻ります。",
            "Ctrl+Hで一覧に移ります。上下の矢印で移動し、スペースでチェックを切り替え、"
            "Enterで名前を選べます。",
        ),
        "history",
        related=(
            "open-result",
            "history-refresh",
            "compare",
            "compare-conditions",
            "plot",
            "p58",
            "p59",
            "p61",
        ),
    ),
    Topic(
        "開いているフォルダを更新",
        (
            "保存したばかりの測定が一覧にないときは「更新」を押します。",
            "今開いている場所をもう一度調べます。別の場所に保存した場合は「フォルダを開く」で選び直してください。",
        ),
        "history-refresh",
        related=("history", "open-result"),
    ),
    Topic(
        "このI/O遅延測定の結果を測定画面で確認",
        (
            "開いた結果を「測定」→「I/O遅延の測定」の手順4に表示します。次のRIR測定に使う設定です。",
            "保存済みのRIRの位相を補正する場合は、「結果」→「位相応答」で「補正に使うI/O遅延」を選びます。",
            "選択中の結果をもう一度確認しても、チェックの状態は変わりません。別の結果を呼び出したときは、自動でチェックは入りません。機器の接続と設定が変わっていないことを確認してから「RIR測定への反映」にチェックを入れます。",
        ),
        "review-calibration",
        related=("p21", "calibration-id", "p50", "phase-delay", "p22"),
    ),
    Topic(
        "条件を比較",
        (
            "チェックした測定の設定や録音結果を、横に並べて比べられます。",
            "「違い・不明のみ」を選ぶと、表示値に差がある項目や、記録が足りない項目に絞れます。",
            "同じ表示でも、機器のつなぎ方やマイクの位置まで同じとは限りません。"
            "録音の大きさを比べるときは、出力レベルや録音時のゲインも確かめてください。",
        ),
        "compare-conditions",
        related=("compare-filter", "compare-value", "compare", "history", "p57", "p22"),
    ),
    Topic(
        "違い・不明のみ",
        (
            "測定によって値が違う行と、記録が足りずに比べられない行を残します。",
            "同じ値の行も見たいときはチェックを外します。チェックを変えても、グラフに重ねる測定は変わりません。",
        ),
        "compare-filter",
        related=("compare-conditions", "compare-value"),
    ),
    Topic(
        "選択したセルの全文",
        (
            "「条件を比較」でセルを選ぶと、表に収まらない長い名前やメモもここで読めます。",
            "この欄をクリックし、Ctrl+Aで全文を選び、Ctrl+Cでコピーできます。保存した内容は編集できません。",
        ),
        "compare-value",
        related=("compare-conditions", "compare-filter"),
    ),
    Topic(
        "録音信号",
        (
            "マイクなどから録音した音を、録音開始を0秒として表示します。",
            "「時間波形」で音が入った時刻や大きさを、「スペクトログラム」で音の高さの変化を確認できます。",
            "スイープを繰り返した測定では、各回の波形を平均した1回分を表示します。",
        ),
        "recording",
        related=("plot", "p58", "p57", "result-details"),
    ),
    Topic(
        "インパルス応答",
        (
            "測定音と録音信号から、音が届いてから消えるまでの様子を求めたものです。",
            "「時間波形」の0秒は計算で生じる遅れを差し引いた位置です。機器の遅れと音が伝わる時間は残ります。",
            "「残響時間」で帯域ごとの響きの長さを確認できます。レベル確認だけの録音にはインパルス応答はありません。",
        ),
        "impulse",
        related=("plot", "p58", "p61", "p59", "spectrum"),
    ),
    Topic(
        "グラフの拡大と移動",
        (
            "見たい位置にマウスを合わせ、ホイールを回すと横方向に拡大・縮小できます。「＋」「−」は表示の中央を基準に横軸を変えます。",
            "Ctrlを押しながら回すと、縦と横を同じ倍率で拡大・縮小できます。",
            "左ボタンを押したままドラッグすると、グラフを動かせます。「リセット」でズームをリセットし、最初の表示に戻ります。",
            "「インパルス応答」→「時間波形」で「基本波応答を切り出してFFT」を選んだときは、切り出しの線から離れた場所をドラッグします。",
            "「数値表」には、いまの横軸の範囲で表示している点が並びます。",
        ),
        "plot",
        related=(
            "zoom-reset",
            "numeric-table",
            "recording",
            "impulse",
            "p58",
            "p61",
            "p59",
            "spectrum",
            "p22",
            "compare",
        ),
    ),
    Topic(
        "時間波形",
        (
            "音の振れ幅が時間とともにどう変わるかを確認します。",
            "「録音信号」の横軸は録音開始からの時間です。「インパルス応答」では、機器の遅れを含む時刻で音の到着や反射を見られます。",
            "細かく見るにはマウスを合わせてホイールを回します。周波数ごとの変化は「スペクトログラム」で確認できます。",
        ),
        "waveform",
        related=("recording", "impulse", "plot", "p58", "p59"),
    ),
    Topic(
        "ズームをリセット",
        (
            "拡大や移動をしたグラフを、最初の表示範囲に戻します。",
            "切り出し範囲や解析の設定は変わりません。「開始点を確認」の画面では、音が届く前後に戻ります。",
        ),
        "zoom-reset",
        related=("plot", "gate-zoom", "gate-reset"),
    ),
    Topic(
        "数値表",
        (
            "グラフに描いた点の時刻や周波数と、その位置での値を表で確認できます。",
            "点が多いときは、区間ごとの最大・最小などを表示します。細かく見るにはグラフを横方向に拡大してから、表に戻ってください。",
            "複数の測定を比べているときは、表の上で表示する測定を選べます。",
        ),
        "numeric-table",
        related=("table-source", "plot", "p22", "result-details"),
    ),
    Topic(
        "数値表に表示する測定",
        (
            "A、Bなどの記号と名前を見て、数値を読みたい測定を1件選びます。",
            "グラフに重ねる測定は変わりません。別の測定と比べるときは、行番号が同じでも時刻や周波数が合うか確認してください。",
        ),
        "table-source",
        related=("numeric-table", "compare"),
    ),
    Topic(
        "測定の詳細",
        (
            "録音が有効か、音が大きすぎた可能性（クリップ候補）があるか、何を保存できたかを確認します。",
            "複数の測定を選んでいるときは、一覧でチェック済みの名前を押すと、その測定の詳細に切り替わります。",
            "「I/O遅延と補正」には録音時の記録が残ります。「未選択」でも、「位相応答」で補正に使うI/O遅延を後から選べます。",
            "条件を並べて確認するには「条件を比較」を開きます。",
        ),
        "result-details",
        related=("p51", "history", "compare-conditions", "phase-delay"),
    ),
    Topic(
        "位相応答",
        (
            "周波数ごとに、測定音と録音から求めた波のずれを角度で示します。",
            "位相は1回転ごとに折り返すので、180°付近から−180°付近に点が飛ぶことがあります。",
            "最初は機器の遅れも含みます。「I/O遅延を除いて表示」で補正前後を比べられます。",
            "「補正に使うI/O遅延」では、RIRの録音後に測った遅延も選べます。測定時の記録は変わりません。",
        ),
        "phase",
        related=("phase-delay", "p22", "phase-target", "p60", "spectrum", "p59"),
    ),
    Topic(
        "振幅応答",
        (
            "「振幅応答」で音の伝わりやすさを、「位相応答」で波のずれを周波数ごとに見られます。",
            "インパルス応答のある測定を選ぶと、両方を自動で計算します。"
            "レベル確認だけの録音には、振幅応答と位相応答はありません。",
            "「周波数軸」は低い音を広く見られる「対数」が初期設定です。"
            "100 Hzごとの間隔を一定にしたいときは「線形」を選びます。",
            "初めはインパルス応答の全長を使います。「基本波応答を切り出してFFT」にチェックを入れると、"
            "「インパルス応答」→「時間波形」で計算に使う範囲を確認できます。",
            "「振幅応答」→「グラフ」で「切り出さない場合と比較」にもチェックを入れると、"
            "同じ測定の切り出しあり・なしを重ねて見られます。",
            "グラフは測定に使った評価帯域を表示します。最初に表示する位相には機器の遅れも含まれます。"
            "「位相応答」で「補正に使うI/O遅延」を選ぶと、「I/O遅延を除いて表示」がオンになります。",
        ),
        "spectrum",
        related=("p59", "p60", "plot", "phase", "p22", "compare", "p10", "p26", "p27"),
    ),
    Topic(
        "重ねて比較",
        (
            "「測定データ一覧」で、比べたい測定にチェックを入れます。"
            "時間波形や振幅・位相のグラフは3件以上でも重ねられます。",
            "「スペクトログラム」では、最初にチェックしたAだけを表示します。"
            "「振幅応答」で「切り出さない場合と比較」を選んだときも、Aだけを使います。",
            "一覧で名前かチェック欄を押すと、別の測定を一時的にAとして表示できます。"
            "「時間波形」などに切り替えると、元のチェックと順番が戻ります。",
            "「数値表」を押すと、タブの下に測定を選ぶプルダウンが出ます。"
            "「測定の詳細」は、"
            "一覧でチェック済みの名前を押すと切り替わります。",
            "時間波形の時刻や各測定のレベルは自動でそろえません。"
            "数値表の同じ行でも時刻や周波数が異なることがあります。",
            "「残響時間」では、測定ごとに響きの始まりを0秒、0 dBにそろえて曲線を重ねます。",
            "「I/O遅延を除いて表示」を選ぶと、補正できる測定だけを表示します。"
            "「対象のRIR」でA、Bなどを選ぶと、測定ごとに「補正に使うI/O遅延」を指定できます。",
        ),
        "compare",
        related=(
            "history",
            "compare-conditions",
            "plot",
            "p58",
            "p61",
            "p59",
            "spectrum",
            "p22",
            "phase-target",
        ),
    ),
    Topic(
        "モニター停止",
        (
            "入力の監視と測定音の繰り返しを止めます。録音は保存しません。",
            "停止後も最大ピークとクリップ候補の数を確認できます。実際に測るときは「測定条件」に戻ります。",
        ),
        "monitor-stop",
        related=("p56", "measure", "stop"),
    ),
    Topic(
        "停止",
        (
            "録音と再生を止めるには、動作中に画面右下の「停止」を押すか、メイン画面でEscキーを押します。",
            "レベルモニターは「モニター停止」でも止められます。録音は保存しません。"
            "停止後も、最大ピークとクリップ候補の数を確認できます。",
            "レベル確認、RIR測定、I/O遅延測定では、途中まで録音したデータの保存を待ってください。"
            "保存できた内容は「結果」で確認します。",
        ),
        "stop",
        related=("p56", "open-result"),
    ),
)

# 項目名にない画面の表記や日常語も、長い技術説明中の偶然の一致より優先する。
_ALIASES = {
    "measurement-page": "測定へ進む",
    "result-details": "取得・品質・保存の詳細",
    "start": "使い方 測定方法 初めて 手順",
    "refresh": "機器が見つからない 表示されない 一覧の更新 再接続",
    "reset": "初期化 選び直す",
    "monitor": "連続レベルモニター レベルメーター リアルタイム 入力レベル",
    "monitor-repeat": "繰り返し再生 測定音を繰り返す 連続再生 音が出ない",
    "level-check": "クリップ クリッピング 音割れ ひずみ 歪み 録音レベル",
    "stop": "中止",
    "loopback": "ループバック接続と保存先設定 ケーブルで機器の遅れを測る 電気ループバックによる事前測定 ケーブル 配線図 つなぎ方 ライン入力 ライン出力",
    "compare": "測定データの比較 比較を終了 比較 結果比較 重ねる 重ね合わせ 複数選択 チェックボックス "
    "チェックが消えた チェックを戻す 比較に戻る Aだけ",
    "history": "測定データ一覧から選択 結果 測定結果 過去の測定 Ctrl+H",
    "history-refresh": "更新",
    "compare-conditions": "条件の違い 測定条件と録音結果の比較",
    "compare-value": "選択した値",
    "numeric-table": "グラフと同じ点の数値表",
    "spectrum": "振幅応答 振幅と位相 周波数応答 FFT 周波数特性",
    "plot": "横軸を拡大 横軸を縮小 表示する測定量 選択した測定量のグラフ グラフ 拡大 縮小 ホイール Ctrl 左ドラッグ 平行移動 パン",
    "p01": "サンプリング周波数 既定のサンプルレート サンプルレート（手入力可）",
    "p05": "音量 音が小さい 音が大きい 公称出力レベル",
    "p06": "録音開始",
    "p07": "残響が切れる 反射 余韻 響きが切れる",
    "p12": "オーディオ接続方式 ホストAPI",
    "wasapi-mode": "共有 排他 WASAPI共有 WASAPI排他 共有モード 排他モード",
    "p13": "マイク 録音デバイス",
    "output-device": "スピーカー アンプ 再生デバイス",
    "bit-depth": "float32 PyRIRの入出力形式",
    "p14": "入力端子 端子",
    "output-channel": "出力端子",
    "p17": "I/O遅延測定の結果 遅延の最大値と最小値の差 安定",
    "p21": "測定時の参照 I/O遅延測定の結果とRIR測定への反映 "
    "同じ接続のまま、この結果を次のRIR測定に使う 接続とクロックを確認し、この結果を次のRIR測定に使う",
    "calibration-parent": "I/O遅延測定の保存先を選択",
    "calibration-folder": "I/O遅延測定結果のフォルダを選択",
    "calibration-id": "代表候補の記録ID",
    "p53": "継続する測定ブロックのID",
    "calibration-clock": "測定時のクロック申告",
    "calibrate": "I/O遅延測定の実施",
    "p22": "位相補正 補正前 補正後 未補正 時間軸の補正 機器の遅れ",
    "phase-delay": "保存済みの位相を補正 補正できない 位相が補正できない 測定時の設定 別のフォルダを選択… 別のフォルダを選択 後から補正 事後補正 未選択",
    "phase-target": "位相補正の対象",
    "p29": "保存先の親フォルダを選択",
    "p30": "WAVの保存 他のソフトで使うWAVファイル",
    "p40": "共通クロックの確認 確認欄へ移動 共通クロックの確認欄へ移動 "
    "共通クロック：同じ機器とドライバを使い、入出力のクロックも共通です",
    "p41": "全二重ストリームの開閉を確認 同時接続 押せない グレーアウト",
    "p43": "フレーム",
    "p44": "待ち時間 音切れ",
    "p48": "測定信号の取得元 測定信号の再利用",
    "signal-folder": "保存済みの測定信号フォルダを選択 raw",
    "signal-id": "励振ID excitation",
    "input-gain": "入力ゲイン 入力ゲインのメモ マイク感度 HA",
    "output-gain": "出力ゲイン 出力ゲインのメモ アンプの音量",
    "p49": "機器と経路の記録 機器と接続の記録 記録欄を表示 機器の設定と配線を記録する",
    "p50": "接続名 機器の接続・起動識別子 接続識別子",
    "driver-version": "ドライバ版",
    "driver-buffer": "ドライバのモード・バッファ バッファ ASIOバッファ バッファサイズ BufferSize",
    "input-mode": "入力モード LINE MIC",
    "dsp-settings": "DSPの設定 DSP ダイレクトモニター",
    "p55": "上限付きの取得 追加測定 遅れがばらついたら5回追加",
    "p56": "表示をリセット レベルモニター ピーク 最大ピーク RMS クリップ候補 メーターの見方 準備中 未取得 初回表示",
    "advanced": "詳細設定",
    "delay": "次のRIR測定でI/O遅延を参照しない 次のRIR測定でI/O遅延を参照する I/O遅延の設定 I/O遅延 I/O遅延測定",
    "excitation-method": "測定に使う信号（励振方式） 励振方式",
    "p57": "平均 反復平均 同期加算平均 本測定のスイープ回数 反復回数 ノイズ低減 雑音を減らす 3回 5回",
    "p58": "スペクトログラムの信号 STFT 短時間フーリエ変換 時間周波数 色の意味 音の高さ viridis "
    "カラーバー 色の範囲 振幅[dBre1] dBre1 dBrel",
    "spec-fft": "窓長",
    "spec-window": "矩形窓 ハン窓 ハミング窓 ブラックマン窓 Hann Hamming Blackman",
    "spec-axis": "周波数軸 対数 線形 対数目盛 線形目盛 直流成分",
    "color-auto": "カラーレンジ 自動調整 色を固定 カラースケール",
    "color-ceiling": "色の上限",
    "color-floor": "色の下限",
    "p59": "基本波 基本波応答 切り出し 切り出し範囲 全長IR 高調波 高調波ひずみ 高調波歪み "
    "切り出しあり 切り出しなし 時間窓 ゲート",
    "gate-start": "開始位置",
    "gate-stop": "終了位置",
    "p60": "横軸 振幅応答の周波数軸 位相応答の周波数軸 対数軸 線形軸",
    "p61": "残響時間が出ない 残響時間を算出できない 残響 響きの長さ T20 T30 T60 RT60 EDC 残響エネルギー減衰曲線 シュレーダー積分 "
    "Schroeder 回帰直線 要確認 R² 決定係数 "
    "残響エネルギー減衰曲線と回帰直線 "
    "一部算出 算出不可 未補正の曲線 試算 無補正 オレンジの横線 再推定 手前の1区間 自宅 生活音 "
    "推定し直した区間 低音の響きがゆっくり減る区間から、交点を推定し直しました。 "
    "積分の終端を変えたときの時間の差 雑音の推定値を変えたときの時間の差 "
    "交点後の成分が回帰下端のエネルギーに占める割合の試算 補正せずに末尾まで積分したときの時間の差",
    "decay-band": "帯域 オクターブ 広帯域",
    "decay-interval": "回帰 減衰曲線",
    "decay-start": "判定の詳細・開始点を確認 残響解析の開始位置と時間波形",
    "decay-noise": "雑音 雑音の確認 雑音との交点 交点 暗騒音 後期の傾き 区間パワー 区間パワー[dB] "
    "短区間の平均パワー 最大0dB 雑音を測った区間 雑音の推定値 薄緑の帯 "
    "交点候補 確認区間 強い点 赤丸 赤い丸 オレンジの帯 橙色 観測範囲外 不採用 "
    "低域の再推定 通常の区間 再推定の区間 紫の斜線 低下幅",
    "decay-trials": "残響時間の判定と回帰区間 時間の差 エネルギーの割合 交点後の響き 交点後のエネルギー "
    "交点後の響きを見積もり直したときの時間の差 回帰終了時に残るエネルギーのうち補った割合",
}

# まとめて読む項目から各欄へ進み、各欄からも操作手順に戻れるようにする。
_RELATED = {
    "p01": ("check", "p41", "p40"),
    "p12": ("wasapi-mode", "p39", "p13", "output-device"),
    "wasapi-mode": ("p12", "p01", "check"),
    "p13": ("p14", "output-device", "p40"),
    "output-device": ("output-channel", "p13", "p40"),
    "p14": ("p13", "p37", "output-channel", "monitor"),
    "output-channel": ("output-device", "p38", "p14", "monitor-repeat"),
    "stream-settings": ("p37", "p38", "bit-depth", "p43", "p44"),
    "p37": ("p14", "p38", "stream-settings"),
    "p38": ("output-channel", "p37", "stream-settings"),
    "p40": ("calibration-clock", "p41"),
    "p41": ("check", "p40", "monitor"),
    "p56": ("monitor", "monitor-repeat", "monitor-stop"),
    "p48": ("signal-folder", "signal-id", "inspect-excitation"),
    "signal-folder": ("signal-id", "p48", "inspect-excitation"),
    "signal-id": ("signal-folder", "p48", "inspect-excitation"),
    "p21": (
        "phase-delay",
        "calibration-folder",
        "calibration-id",
        "p53",
        "calibration-clock",
        "p50",
        "loopback",
        "p22",
    ),
    "p22": ("phase-delay", "phase-target", "p21", "p17", "p49"),
    "phase-delay": ("phase-target", "p22", "p21", "p17", "history"),
    "phase-target": ("phase-delay", "p22", "compare"),
    "calibration-parent": ("calibration-name", "calibrate", "p29"),
    "calibration-name": ("calibration-parent", "calibrate", "session-name"),
    "calibration-folder": ("calibration-id", "p21", "calibration-parent"),
    "calibration-id": ("calibration-folder", "p21", "p54"),
    "calibration-clock": ("p40", "p21"),
    "p29": ("session-name", "open-result"),
    "session-name": ("p29", "open-result"),
    "p49": (
        "driver-name",
        "driver-version",
        "driver-buffer",
        "input-mode",
        "dsp-settings",
        "p50",
        "input-gain",
        "output-gain",
        "loopback",
    ),
    "driver-name": ("driver-version", "driver-buffer", "p49"),
    "driver-version": ("driver-name", "p49"),
    "driver-buffer": ("p43", "wasapi-mode", "p49"),
    "p50": ("p49", "p21"),
    "input-mode": ("input-gain", "loopback", "p49"),
    "dsp-settings": ("input-mode", "p49"),
    "input-gain": ("output-gain", "p49", "monitor"),
    "output-gain": ("input-gain", "p49", "level-check"),
    "p17": ("loopback", "calibrate", "p21"),
    "p58": (
        "spec-fft",
        "spec-shift",
        "spec-window",
        "spec-axis",
        "color-auto",
        "color-ceiling",
        "color-floor",
    ),
    "spec-fft": ("spec-shift", "spec-window", "p58"),
    "spec-shift": ("spec-fft", "p58"),
    "spec-window": ("spec-fft", "p58"),
    "spec-axis": ("p58", "p60"),
    "color-auto": ("color-ceiling", "color-floor", "p58"),
    "color-ceiling": ("color-floor", "color-auto", "p58"),
    "color-floor": ("color-ceiling", "color-auto", "p58"),
    "p59": ("gate-target", "gate-start", "gate-stop", "gate-reset", "gate-zoom", "gate-compare"),
    "gate-target": ("p59", "gate-start", "gate-stop"),
    "gate-start": ("gate-stop", "gate-zoom", "gate-reset", "p59"),
    "gate-stop": ("gate-start", "gate-zoom", "gate-reset", "p59"),
    "gate-reset": ("p59", "gate-zoom"),
    "gate-zoom": ("p59", "zoom-reset"),
    "gate-compare": ("p59", "compare"),
    "p60": ("spectrum", "spec-axis"),
    "p61": (
        "decay-band",
        "decay-interval",
        "decay-source",
        "decay-table",
        "decay-noise",
        "decay-start",
        "decay-trials",
    ),
    "decay-band": ("p61", "decay-interval"),
    "decay-interval": ("p61", "decay-band", "decay-table"),
    "decay-source": ("p61", "compare"),
    "decay-start": ("p61", "decay-trials", "decay-noise"),
    "decay-table": ("p61", "decay-start", "decay-trials"),
    "decay-noise": ("p61", "decay-trials"),
    "decay-trials": ("p61", "decay-noise", "decay-start"),
}


def _guide_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "share" / "pyrir" / "parameter-guide.md"
    # 開発中は現在のチェックアウトを使い、wheelではRECORDから実際の導入先を得る。
    # --user や --target では sys.prefix/share 以下とは限らない。
    root = Path(__file__).resolve().parents[3]
    source = root / "docs" / "parameter-guide.md"
    if (root / "src" / "pyrir" / "gui" / Path(__file__).name).resolve() == Path(__file__).resolve():
        if source.is_file():
            return source
    installed = distribution("pyrir")
    for record in installed.files or ():
        if record.parts[-3:] == ("share", "pyrir", "parameter-guide.md"):
            if (saved := Path(record.locate())).is_file():
                return saved
    # pip --target は一時配置時の RECORD を保持し、share/ をパッケージと並べて移動する。
    target = Path(installed.locate_file("share/pyrir/parameter-guide.md"))
    if target.is_file():
        return target
    raise FileNotFoundError("設定ヘルプの原稿がありません。PyRIRの導入状態を確認してください。")


@cache
def guide_topics() -> dict[str, Topic]:
    document = _guide_path().read_text(encoding="utf-8")
    # 見出しごとに専用のIDを持たせる。重複時の上書きで別の説明を開かないようにする。
    headings = re.finditer(r'^<a name="([^"]+)"></a>\n\n### (.+)$', document, re.M)
    result = {entry.key: entry for entry in _ACTIONS}
    for heading in headings:
        key = heading[1]
        # 共通原稿の管理番号は検索とリンクにだけ使い、画面では項目名から始める。
        display_heading = re.sub(r"^P[0-9]{2} +", "", heading[2])
        if key in result:
            raise ValueError(f"ヘルプの見出しが重複しています。{key}")
        text = document[heading.end() :]
        boundary = re.search(r"^(?:<a name=|#{1,3} )", text, re.M)
        body = text[: boundary.start()] if boundary else text
        # 同梱原稿の中は移動できる。別文書のリンクは出典名を保って本文として表示する。
        body = re.sub(r"\[([^]\n]+)\]\((?!#)[^ )]+\)", r"\1", body)
        # 見出し直後の引用だけを短い説明にする。式・旧版の説明は詳細に残す。
        intro = re.match(r"> \*\*(.+?)\*\*\n((?:> [^\n]+\n)+)", body.lstrip())
        if intro:
            summary = tuple(line[2:] for line in intro[2].splitlines())
            details = body.lstrip()[intro.end() :].strip()
            entry = Topic(intro[1], summary, key, display_heading, details, _RELATED.get(key, ()))
        else:
            # 更新前の共通ガイドでも本文を読めるようにする。
            entry = Topic(display_heading, (), key, display_heading, body.strip())
        result[key] = entry
    return result


def _normalize(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


@cache
def _terms(topic: Topic) -> tuple[str, ...]:
    # 毎キー入力で全文の正規化を繰り返さない。
    return (
        _normalize(topic.title),
        " ".join(_normalize(alias) for alias in _ALIASES.get(topic.key, "").split()),
        _normalize(topic.heading),
        _normalize(" ".join(topic.summary)),
        _normalize(topic.markdown),
    )


def search_topics(query: str, topics: dict[str, Topic]) -> list[Topic]:
    """複数語はすべてに一致する項目を返す。P番号のみの検索では本文中の参照を除く。"""
    query = unicodedata.normalize("NFKC", query).strip().casefold()
    original = _normalize(query)
    # 単位などの付いたラベルをそのまま貼り付けた場合も、設定名から引ける。
    if label := re.fullmatch(r"(.+?)\([^()]+\)", query):
        query = label[1].strip()
    if match := re.fullmatch(r"p\s*(\d{1,2})", query):
        key = f"p{int(match[1]):02d}"
        return [topics[key]] if key in topics else []
    words = query.split()
    ranked = []
    for topic in topics.values():
        fields = _terms(topic)
        ranks = [next((i for i, text in enumerate(fields) if word in text), -1) for word in words]
        # 同名の設定やタブを、説明中の部分一致より先に案内する。
        names = (fields[0], *fields[1].split())
        if original in names or query in names:
            ranked.append(((0, 0), topic))
        elif -1 not in ranks:
            ranked.append(((1, sum(ranks)), topic))
    return [topic for _, topic in sorted(ranked, key=lambda pair: pair[0])]
