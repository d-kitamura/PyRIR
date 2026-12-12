"""設定ガイドの読込みと、画面の言葉や利用者の困りごとを使った検索。"""

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from importlib.metadata import distribution
from pathlib import Path


@dataclass(frozen=True)
class Topic:
    title: str
    summary: tuple[str, ...]
    keys: tuple[str, ...]
    heading: str = ""
    markdown: str = ""
    related: tuple[str, ...] = ()

    @property
    def numbers(self) -> str:
        """本文を共有する P37 と P38 は両方の番号を案内する。"""
        return " / ".join(key.upper() for key in self.keys if re.fullmatch(r"p[0-9]{2}", key))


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
            "音量と「本測定のスイープ回数」を確かめて「測定開始」を押します。",
            "4. 「結果」でグラフを確認します。過去の測定も開けます。",
        ),
        ("start",),
        related=("refresh", "monitor", "level-check", "measure"),
    ),
    Topic(
        "デバイス情報を更新",
        (
            "機器をつないだら、このボタンで使える機器の一覧を取り直します。音は出ません。",
            "機器が見つからないときは、電源やケーブルと、パソコンが機器を認識しているかを確認します。",
            "つなぎ直したときは、一覧が同じでも「設定をリセット」を押し、"
            "機器と使う端子を選び直してください。",
        ),
        ("refresh",),
        related=("reset", "p12", "p13"),
    ),
    Topic(
        "設定をリセット",
        (
            "機器の一覧を残して、接続先と接続設定を選び直せます。",
            "サンプルレートなども初期値に戻ります。使う機器と端子を選び、"
            "接続の確認をやり直してください。",
            "機器をつなぎ直したときは、先に「デバイス情報を更新」を押します。",
        ),
        ("reset",),
        related=("refresh", "p01", "check"),
    ),
    Topic(
        "接続テスト",
        (
            "入力と出力の設定を別々に確認します。音は出ません。",
            "片方だけ失敗したら、その機器とチャンネル、サンプルレートを確認してください。",
            "両方とも成功したら、入力と出力を同時に使えるかも無音で確認できます。"
            "マイクの反応は「測定」の「レベルモニター」で確かめます。",
        ),
        ("check",),
        related=("p41", "p14", "p01", "monitor"),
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
        ("monitor",),
        related=("p56", "monitor-repeat", "p14", "level-check"),
    ),
    Topic(
        "測定信号を反復（音が出ます）",
        (
            "音量を下げてから押してください。止めるまで測定音を繰り返し鳴らします。",
            "「測定条件」で出力レベルを確認します。保存済みの測定信号を使うときは"
            "「詳細設定」で信号を確認します。前後の無音も含めて繰り返します。",
            "「準備中」はまだ「未取得」です。「動作中」でも測定音の前後は「無音」です。"
            "出力の棒が動くのに音が出ないときは、止めて機器側の送り先を確認してください。",
            "入力のクリップ候補が増えたら、いったん止めて機器の入力ゲインや出力を下げてください。"
            "音量は自動で変わりません。",
            "録音は保存しません。「モニター停止」を押し、停止後に「測定条件」に戻ります。"
            "保存先を確かめて「測定開始」を押します。",
        ),
        ("monitor-repeat",),
        related=("p56", "p05", "p48", "stop"),
    ),
    Topic(
        "レベル確認（音が出ます）",
        (
            "音量を下げてから押してください。測定音を1回鳴らして録音します。",
            "録音が終わると、入出力の大きさと、録音が大きすぎて波形がつぶれた可能性"
            "（クリップ候補）を確認できます。音量は自動で変わりません。",
            "ここではインパルス応答（IR）を計算しません。「測定開始」を押すと、"
            "もう一度音が出て、別の録音が保存されます。",
        ),
        ("level-check",),
        related=("p05", "monitor", "measure", "p51"),
    ),
    Topic(
        "測定開始（音が出ます）",
        (
            "スピーカーから測定音を鳴らし、マイクで録音してインパルス応答（IR）を求めます。",
            "入出力と保存先を確認し、最初は小さな音で試してください。"
            "「本測定のスイープ回数」に音を何回鳴らすか入力します。",
            "2回以上なら、録音信号を平均して1件の結果にまとめます。"
            "測定中はマイクやスピーカーを動かさないでください。",
            "途中で止めるには「停止」を押します。保存処理が終わるまでお待ちください。",
        ),
        ("measure",),
        related=("p57", "monitor", "level-check", "p29", "p51"),
    ),
    Topic(
        "事前校正を開始（音が出ます）",
        (
            "機器の出力を入力へ戻して、信号が往復する時間を測ります。校正は任意です。",
            "開始前にスピーカーへの出力と入力の送り返しを止め、機器の説明書で"
            "端子と信号レベルが適切か確認してください。通常のマイク測定とは配線が異なります。",
            "測定時にこの校正を使うには、同じ接続と起動状態が続いていることを確認し、"
            "参照する校正を選びます。",
        ),
        ("calibrate",),
        related=("p17", "p49", "p21", "p55"),
    ),
    Topic(
        "保存済みの測定信号を確認（無音）",
        (
            "以前の測定信号を読み込んで設定を確認します。音は出ません。",
            "信号を保存したフォルダと「信号の記録ID」を指定してから押します。"
            "出力レベル、長さ、サンプルレートを確かめてください。",
            "信号を作り直すときは「測定信号の選び方」を「画面の設定から生成」に戻します。",
        ),
        ("inspect-excitation",),
        related=("p48", "p05", "p01"),
    ),
    Topic(
        "フォルダを開く",
        (
            "測定ごとのフォルダが入った場所を選びます。「測定データ一覧」に新しい順に並びます。",
            "測定のフォルダを1つ選んでも、同じ場所にあるほかの測定を探せます。",
            "測定に使った機器は不要です。録音や測定条件のファイルはまとめて保管してください。",
        ),
        ("open-result",),
        related=("history", "compare", "p29"),
    ),
    Topic(
        "測定データ一覧",
        (
            "「フォルダを開く」で測定を保存した場所を選びます。後から追加した測定は「更新」で確認できます。",
            "見たい測定の名前を押します。複数の測定を比べるときは、名前の横にチェックを入れます。",
            "チェック済みの名前を押すと、選択を保ったまま詳細を切り替えられます。"
            "チェックのない名前を押すと、その測定だけを表示します。",
            "「スペクトログラム」では1件ずつ表示します。名前かチェック欄を押すと対象が替わります。"
            "複数の測定を比べていた場合は、別の表示に切り替えると元のチェックと順番が戻ります。",
            "Ctrl+Hで一覧に移ります。上下の矢印で移動し、スペースでチェックを切り替え、"
            "Enterで名前を選べます。",
        ),
        ("history",),
        related=("open-result", "compare", "compare-conditions", "plot", "p58"),
    ),
    Topic(
        "条件を比較",
        (
            "チェックした測定の設定や録音結果を、横に並べて比べられます。",
            "「違い・不明のみ」を選ぶと、表示値に差がある項目や、記録が足りない項目に絞れます。",
            "同じ表示でも、機器のつなぎ方やマイクの位置まで同じとは限りません。"
            "録音の大きさを比べるときは、出力レベルや録音時のゲインも確かめてください。",
        ),
        ("compare-conditions",),
        related=("compare", "history", "p57", "p22"),
    ),
    Topic(
        "グラフと数値表",
        (
            "上の「録音信号」「インパルス応答」では、下の「時間波形」「スペクトログラム」を選べます。"
            "「振幅応答」「位相応答」は「グラフ」で見られます。",
            "見たい位置にマウスを合わせ、ホイールを回すと横方向に拡大・縮小できます。"
            "Ctrlを押しながら回すと、縦と横を同じ倍率で拡大・縮小できます。",
            "マウスの左ボタンを押したままドラッグすると、見たい位置までグラフを動かせます。"
            "「ズームをリセット」で最初の表示に戻ります。",
            "「録音信号」の0秒は録音開始です。スイープを繰り返したときは平均した波形を表示します。",
            "「インパルス応答」は、測定音から求めた音の伝わり方です。"
            "0秒は計算で生じる遅れを引いた位置です。入出力機器の遅れは波形に残ります。",
            "点が多いときは一部を表示します。「数値表」で波形や周波数応答の表示点を確認できます。",
        ),
        ("plot",),
        related=("p58", "spectrum", "p22", "compare", "p57", "p23"),
    ),
    Topic(
        "振幅応答と位相の見方",
        (
            "「振幅応答」で音の伝わりやすさを、「位相応答」で波のずれを周波数ごとに見られます。",
            "インパルス応答のある測定を選ぶと、両方を自動で計算します。"
            "レベル確認だけの録音には、振幅応答と位相応答はありません。",
            "グラフは測定に使った評価帯域を表示します。最初に表示する位相には機器の遅れも含まれます。"
            "校正を適用できた測定では「I/O遅延を除いて表示」を選べます。",
        ),
        ("spectrum",),
        related=("plot", "p22", "compare", "p10", "p26", "p27"),
    ),
    Topic(
        "重ねて比較",
        (
            "「測定データ一覧」で、比べたい測定にチェックを入れます。"
            "時間波形や振幅・位相のグラフは3件以上でも重ねられます。",
            "比較中に「スペクトログラム」を開くと、最初にチェックしたAだけを表示します。"
            "一覧で名前かチェック欄を押すと、別の測定を一時的にAとして表示できます。"
            "「時間波形」などに切り替えると、元のチェックと順番が戻ります。",
            "「数値表」では表の上で測定を選べます。「取得・品質・保存の詳細」は、"
            "一覧でチェック済みの名前を押すと切り替わります。",
            "時間やレベルは自動でそろえません。同じ行でも時刻や周波数が異なることがあります。",
            "「I/O遅延を除いて表示」を選ぶと、補正できる測定だけを表示します。"
            "補正値はそれぞれの測定で保存した値です。",
        ),
        ("compare",),
        related=("history", "compare-conditions", "plot", "p58", "spectrum", "p22"),
    ),
    Topic(
        "停止",
        (
            "画面右下の「停止」か、メイン画面でEscキーを押すと、録音と再生が止まります。",
            "レベルモニターは「モニター停止」でも止められます。録音は保存しません。"
            "停止後も、最大ピークとクリップ候補の数を確認できます。",
            "レベル確認、測定、事前校正では、途中まで録音したデータの保存を待ってください。"
            "保存できた内容は「結果」で確認します。",
        ),
        ("stop",),
        related=("p56", "open-result"),
    ),
)

# 項目名にない画面の表記や日常語も、長い技術説明中の偶然の一致より優先する。
_ALIASES = {
    "start": "使い方 測定方法 初めて 手順",
    "refresh": "機器が見つからない 表示されない 一覧の更新 再接続",
    "reset": "初期化 選び直す",
    "monitor": "連続レベルモニター レベルメーター リアルタイム 入力レベル",
    "monitor-repeat": "繰り返し再生 測定音を繰り返す 連続再生 音が出ない",
    "level-check": "クリップ クリッピング 音割れ ひずみ 歪み 録音レベル",
    "stop": "中止 モニター停止",
    "compare": "比較 結果比較 重ねる 重ね合わせ 複数選択 チェックボックス 数値表に表示する測定 "
    "チェックが消えた チェックを戻す 比較に戻る Aだけ",
    "history": "結果 測定結果 過去の測定 Ctrl+H 開いているフォルダを更新",
    "compare-conditions": "条件の違い 違い・不明のみ",
    "spectrum": "振幅と位相 周波数応答 FFT 周波数特性",
    "plot": "表示する測定量 録音信号 インパルス応答 時間波形 ズームをリセット 拡大 縮小 ホイール "
    "Ctrl 左ドラッグ 平行移動 パン "
    "取得・品質・保存の詳細",
    "p05": "音量 音が小さい 音が大きい 公称出力レベル",
    "p06": "録音開始",
    "p07": "残響 反射 余韻 響きが切れる",
    "p12": "WASAPIのモード 共有 排他",
    "p13": "マイク スピーカー 入力デバイス 出力デバイス",
    "bit-depth": "機器のビット深度",
    "p14": "入力チャンネル 出力チャンネル 端子",
    "p21": "校正結果のフォルダを選択 校正・代表候補の記録ID 測定時の参照 この校正を測定画面で確認",
    "p22": "位相応答 位相補正 補正前 補正後 未補正 時間軸の補正 機器の遅れ",
    "p29": "保存先の親フォルダを選択 新規セッション名",
    "p30": "WAVの保存",
    "p37": "ドライバで開く入力チャンネル数 ドライバで開く出力チャンネル数",
    "p40": "校正時のクロック申告 共通クロック：入力と出力に同じオーディオインターフェースを使用する",
    "p41": "全二重ストリームの開閉を確認",
    "p43": "フレーム",
    "p44": "待ち時間 音切れ",
    "p48": "測定信号の選び方 測定信号の取得元 信号の記録ID 保存済みの測定信号フォルダを選択",
    "p49": "ドライバ名 ドライバ版 ドライバのモード・バッファ 入力モード DSPの設定 "
    "入力ゲインのメモ 出力ゲインのメモ",
    "p56": "ピーク 最大ピーク RMS クリップ候補 メーターの見方 準備中 未取得 初回表示",
    "p57": "平均 反復平均 同期加算平均 スイープ回数 反復回数 雑音 ノイズ低減 雑音を減らす 3回 5回",
    "p58": "STFT 短時間フーリエ変換 時間周波数 色の意味 音の高さ viridis FFT長 窓長 シフト長 "
    "窓関数 矩形窓 ハン窓 ハミング窓 ブラックマン窓 Hann Hamming Blackman "
    "周波数軸 対数 線形 対数目盛 線形目盛 直流成分 カラー下限 カラーバー 色の下限 色の範囲",
}


def _guide_path() -> Path:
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
    # 原稿の安定したアンカーから項目を選ぶ。P37/P38 のように一つの本文を共有するIDもある。
    headings = re.finditer(r'^((?:<a name="[^"]+"></a>)+)\n\n### (.+)$', document, re.M)
    result = {entry.keys[0]: entry for entry in _ACTIONS}
    for heading in headings:
        keys = tuple(re.findall(r'<a name="([^"]+)"></a>', heading[1]))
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
            entry = Topic(intro[1], summary, keys, heading[2], details)
        else:
            # 更新前の共通ガイドでも本文を読めるようにする。
            entry = Topic(heading[2], (), keys, heading[2], body.strip())
        for key in keys:
            result[key] = entry
    return result


def _normalize(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


@cache
def _terms(topic: Topic) -> tuple[str, ...]:
    # 毎キー入力で全文の正規化を繰り返さない。
    return (
        _normalize(topic.title),
        " ".join(_normalize(alias) for alias in _ALIASES.get(topic.keys[0], "").split()),
        _normalize(topic.heading),
        _normalize(" ".join(topic.summary)),
        _normalize(topic.markdown),
    )


def search_topics(query: str, topics: dict[str, Topic]) -> list[Topic]:
    """複数語はすべてに一致する項目を返す。P番号のみの検索では本文中の参照を除く。"""
    query = unicodedata.normalize("NFKC", query).strip().casefold()
    # 単位などの付いたラベルをそのまま貼り付けた場合も、設定名から引ける。
    if label := re.fullmatch(r"(.+?)\([^()]+\)", query):
        query = label[1].strip()
    if match := re.fullmatch(r"p\s*(\d{1,2})", query):
        key = f"p{int(match[1]):02d}"
        return [topics[key]] if key in topics else []
    words = query.split()
    ranked = []
    for key, topic in topics.items():
        if key != topic.keys[0]:
            continue
        fields = _terms(topic)
        ranks = [next((i for i, text in enumerate(fields) if word in text), -1) for word in words]
        if -1 not in ranks:
            # 「インパルス応答」のようなタブ名の完全一致は、
            # 「インパルス応答の切り出し開始位置」等の部分一致より先に案内する。
            exact = query == fields[0] or query in fields[1].split()
            ranked.append(((not exact, sum(ranks)), topic))
    return [topic for _, topic in sorted(ranked, key=lambda pair: pair[0])]
