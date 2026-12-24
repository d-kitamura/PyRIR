"""画面共通の書体、配色、ロゴおよび項目別ヘルプ。"""

import sys
from pathlib import Path

from PySide6.QtCore import QDir, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTabBar,
    QWidget,
)

from ._guide_topics import guide_topics
from .guide import open_guide

_ASSETS = Path(__file__).parent / "assets"
QDir.setSearchPaths("pyrir", [str(_ASSETS)])
_BUNDLED_FONT = _ASSETS / "BIZUDPGothic-Regular.ttf"
_MEIRYO_NAMES = ("Meiryo", "メイリオ")


def plot_font_path() -> Path:
    """Qtの書体選択に対応した、Matplotlibで読める日本語フォントを返す。"""
    app = QApplication.instance()
    selected = app.property("pyrirPlotFontPath") if app is not None else None
    return Path(selected) if selected else _BUNDLED_FONT


def _meiryo_plot_path() -> Path:
    from matplotlib.font_manager import FontProperties, findfont, get_font

    try:
        path = findfont(FontProperties(family=list(_MEIRYO_NAMES)), fallback_to_default=False)
        face = get_font(path)
        # QtはTTC内の書体を個別に選べるが、Aggにファイルを渡すと先頭の書体を使う。
        # 実際に描く書体と字種を確かめ、別書体の同名ファイルや欧文代替を避ける。
        if face.family_name in _MEIRYO_NAMES and all(
            face.get_char_index(ord(c)) for c in "測定周波数0123456789−"
        ):
            return Path(path)
    except (ValueError, RuntimeError, OSError):
        # OSへの追加・削除直後などで、Qtで使える書体をAggが読めない場合もある。
        pass
    return _BUNDLED_FONT


def install_theme(app: QApplication) -> None:
    """Qtのポイントサイズ・高DPI対応を使い、OSの高コントラスト指定を尊重する。"""
    if app.property("pyrirThemeInstalled"):
        return
    # スタイルシート中のSVGは、起動時の作業フォルダに依存せず同梱先から読む。
    style_sheet = (_ASSETS / "theme.qss").read_text(encoding="utf-8")
    family = None
    if sys.platform == "win32":
        family = next((name for name in _MEIRYO_NAMES if QFontDatabase.hasFamily(name)), None)
    if family:
        app.setProperty("pyrirPlotFontPath", str(_meiryo_plot_path()))
    else:
        font_id = QFontDatabase.addApplicationFont(str(_BUNDLED_FONT))
        if font_id < 0:
            raise RuntimeError(
                "同梱の日本語フォントを読み込めません。PyRIRの導入状態を確認してください。"
            )
        family = QFontDatabase.applicationFontFamilies(font_id)[0]
    font = QFont(family)
    # OSの平滑化・ヒンティング設定とQtのDPI換算を使う。システム文字を縮小しない。
    font.setPointSizeF(max(11 if sys.platform == "win32" else 10.5, app.font().pointSizeF()))
    font.setFeature(QFont.Tag("tnum"), 1)
    app.setFont(font)
    native_palette = app.palette()
    # PySideではstyleHintsのPythonラッパーを破棄すると、子のヒントも無効になる。
    app._pyrir_style_hints = app.styleHints()
    hints = app._pyrir_style_hints.accessibility()

    def apply_contrast(preference: Qt.ContrastPreference) -> None:
        if preference == Qt.ContrastPreference.HighContrast:
            app.setStyleSheet("")
            # 起動後にOSテーマを変えた場合も、その時点のシステム色へ戻す。
            app._pyrir_style_hints.unsetColorScheme()
            system = QPalette()
            system.setResolveMask(0)
            app.setPalette(system)
            return
        # Windows 11スタイルは矢印やタブの描画で、paletteに加えてQtの
        # colorSchemeも参照する。アプリの明るい背景と同じモードを要求する。
        app._pyrir_style_hints.setColorScheme(Qt.ColorScheme.Light)
        palette = QPalette(native_palette)
        for role, color in (
            (QPalette.ColorRole.Window, "#f0f6fa"),
            (QPalette.ColorRole.WindowText, "#172f43"),
            (QPalette.ColorRole.Base, "#ffffff"),
            (QPalette.ColorRole.AlternateBase, "#f0f6fa"),
            (QPalette.ColorRole.Text, "#172f43"),
            (QPalette.ColorRole.Button, "#ffffff"),
            (QPalette.ColorRole.ButtonText, "#172f43"),
            (QPalette.ColorRole.Highlight, "#08648f"),
            (QPalette.ColorRole.HighlightedText, "#ffffff"),
            (QPalette.ColorRole.PlaceholderText, "#536776"),
            (QPalette.ColorRole.Link, "#08648f"),
        ):
            palette.setColor(role, QColor(color))
        for role in (
            QPalette.ColorRole.WindowText,
            QPalette.ColorRole.Text,
            QPalette.ColorRole.ButtonText,
        ):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#526674"))
        app.setPalette(palette)
        app.setStyleSheet(style_sheet)

    apply_contrast(hints.contrastPreference())
    hints.contrastPreferenceChanged.connect(apply_contrast)
    app.setProperty("pyrirThemeInstalled", True)


def brand_icon() -> QIcon:
    """無音の基線、主ピーク、両極性の減衰を描いたP7.1の模式図。"""
    vertices = [
        (4, 23),
        (8, 23),
        (10.5, 6.5),
        (13, 31.5),
        (16, 16),
        (18.5, 26.5),
        (21, 19.5),
        (23.5, 24.5),
        (26, 21.5),
        (28.5, 23.7),
        (31, 22.6),
        (33, 23),
        (36, 23),
    ]
    pixmap = QPixmap(160, 160)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(4, 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#91dafa"))
        painter.drawRoundedRect(QRectF(0, 0, 40, 40), 9, 9)
        pen = QPen(QColor("#103653"), 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in vertices]))
    return QIcon(pixmap)


def brand_widget() -> QWidget:
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(4, 4, 4, 4)
    logo = QLabel()
    logo.setPixmap(brand_icon().pixmap(QSize(32, 32), widget.devicePixelRatioF()))
    layout.addWidget(logo)
    wordmark = QLabel("PyRIR")
    wordmark.setObjectName("wordmark")
    font = widget.font()
    font.setPointSizeF(16)
    font.setBold(True)
    wordmark.setFont(font)
    layout.addWidget(wordmark)
    widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
    return widget


def add_state_label(
    row: QHBoxLayout, name: str, alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignVCenter
) -> QLabel:
    """状態を示す見出しと値を並べる。OSの高コントラスト設定でも見出しが残る。"""
    caption = QLabel("状態")
    caption.setObjectName("stateCaption")
    value = QLabel()
    value.setObjectName(name)
    value.setTextFormat(Qt.TextFormat.PlainText)
    row.addWidget(caption, 0, alignment)
    row.addWidget(value, 0, alignment)
    return value


# 測定データによって子タブの並びが変わるため、位置に依存せず画面の名前で引く。
_TAB_TOPICS = {
    "測定条件": "conditions",
    "I/O遅延の測定": "delay",
    "レベルモニター": "p56",
    "録音信号": "recording",
    "インパルス応答": "impulse",
    "振幅応答": "spectrum",
    "位相応答": "phase",
    "時間波形": "waveform",
    "グラフ": "plot",
    "スペクトログラム": "p58",
    "残響時間": "p61",
    "数値表": "numeric-table",
    "測定の詳細": "result-details",
    "取得・品質・保存の詳細": "result-details",
    "条件を比較": "compare-conditions",
}


def help_topic(widget: QWidget | None) -> str:
    """スピンボックス内部のエディタ等も、親の設定項目へ結び付ける。"""
    while widget is not None:
        if isinstance(widget, QTabBar):
            return _TAB_TOPICS.get(widget.tabText(widget.currentIndex()), "")
        if topic := widget.property("pyrirHelp"):
            return str(topic)
        if widget.isWindow():
            break
        widget = widget.parentWidget()
    return ""


def attach_help(widget: QWidget, topic: str) -> None:
    key = topic.lower()
    entry = guide_topics()[key]
    widget.setProperty("pyrirHelp", key)
    hint = f"F1で「{entry.title}」のヘルプを開きます。"
    if entry.summary:
        hint = entry.summary[0] + "\n" + hint
    previous = widget.toolTip()
    widget.setToolTip(f"{previous}\n{hint}" if previous else hint)
    widget.setAccessibleDescription(hint)


def show_help(parent: QWidget, topic: str = "") -> None:
    open_guide(parent, topic or help_topic(QApplication.focusWidget()))


def help_button(widget: QWidget, topic: str) -> QPushButton:
    """無効な選択肢の隣でも説明を読めるよう、対象とは別のボタンを作る。"""
    key = topic.lower()
    entry = guide_topics()[key]
    button = QPushButton("?")
    button.setProperty("helpButton", True)
    button.setProperty("pyrirHelp", key)
    button.setAccessibleName(f"{entry.title}のヘルプ")
    button.setToolTip(entry.summary[0] if entry.summary else button.accessibleName())

    def open_topic():
        # 説明図の案内や無効な入力欄など、元の項目を選べないときは「?」へ戻す。
        can_focus = widget.isEnabled() and widget.focusPolicy() != Qt.FocusPolicy.NoFocus
        open_guide(widget if can_focus else button, key)

    button.clicked.connect(open_topic)
    return button
