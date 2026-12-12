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
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

from ._guide_topics import guide_topics
from .guide import open_guide

_ASSETS = Path(__file__).parent / "assets"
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
    # スタイルシート中のSVGは、起動時の作業フォルダーに依存せず同梱先から読む。
    QDir.setSearchPaths("pyrir", [str(_ASSETS)])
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
        app.setStyleSheet(_STYLE)

    apply_contrast(hints.contrastPreference())
    hints.contrastPreferenceChanged.connect(apply_contrast)
    app.setProperty("pyrirThemeInstalled", True)


_STYLE = """
QFrame#sidebar, QWidget#sidebar { background: #142f47; }
QLabel#wordmark { color: white; }
QLabel#fieldTip { color: #e1f3fc; border-top: 1px solid #54778f; padding-top: 9px; }
QLabel#tipTitle { color: #91dafa; font-weight: bold; }
QFrame#preparation { border-left: 3px solid #08648f; background: #ffffff; }
QLabel#preparationTitle { font-weight: bold; color: #075c83; }
QLabel[attention="true"] { color: #883b07; }
QLabel#pageTitle { font-size: 21pt; font-weight: 700; }
QLabel[muted="true"] { color: #465e70; }
QLabel#statusMessage { background: #e1f3fc; border-left: 3px solid #08648f; padding: 6px 9px; }
QScrollArea, QStackedWidget { border: none; }
QGroupBox {
    background: #ffffff; border: 1px solid #c5d7e3; border-radius: 0;
    margin-top: 1.1em; padding: 0.65em 0.45em 0.4em;
    font-weight: 600;
}
QGroupBox::title { subcontrol-origin: margin; left: 0.55em; padding: 0 0.35em; }
QPushButton {
    border: 1px solid #8fa9bb; border-radius: 0; background: #ffffff;
    padding: 4px 10px; color: #172f43;
}
QPushButton:hover { background: #e1f3fc; }
QPushButton:pressed, QPushButton:checked { background: #c7e9fa; }
QPushButton[primary="true"] { background: #08648f; color: white; border-color: #08648f; }
QPushButton[primary="true"]:hover { background: #064e72; }
QPushButton[danger="true"]:enabled { color: #8b261e; border-color: #ae4f46; }
QPushButton:disabled { background: #eef2f4; color: #667781; border-color: #c5d2da; }
QPushButton[nav="true"] {
    background: transparent; color: #e1f1fc; border: 0; border-left: 3px solid transparent;
    text-align: left; padding: 8px 13px; font-weight: 600;
}
QPushButton[nav="true"]:hover { background: #204564; }
QPushButton[nav="true"]:checked { background: #22516f; border-left-color: #91dafa; color: white; }
QPushButton[helpButton="true"] { color: #08648f; padding: 1px 4px; }
QLineEdit, QSpinBox, QDoubleSpinBox { padding: 3px 5px; }
QTabBar::tab, QHeaderView::section {
    color: #172f43; background-color: #ffffff; border: 1px solid #8fa9bb;
}
/* 矢印の領域はクリックできるまま、立体的なボタンの縁だけを外す。 */
QComboBox {
    combobox-popup: 0;
    padding: 7px 10px;
    border: 1px solid #91a9ba; border-radius: 7px;
    color: #172f43; background-color: #ffffff;
}
QComboBox:hover:enabled { border-color: #347b9e; background-color: #f3faff; }
/* フォーカス枠を太くする分だけ内側の余白を減らし、文字の位置を保つ。 */
QComboBox:focus, QComboBox:on {
    padding: 6px 9px; border: 2px solid #08648f; background-color: #f3faff;
}
QComboBox::drop-down {
    subcontrol-origin: border; subcontrol-position: center right;
    width: 34px; border: none; background: transparent;
}
QComboBox::down-arrow { image: url(pyrir:chevron-down.svg); width: 16px; height: 16px; }
QComboBox::down-arrow:on { image: url(pyrir:chevron-up.svg); }
QComboBox QLineEdit, QComboBox QLineEdit:focus { padding: 0; border: none; background: transparent; }
QComboBox QAbstractItemView, QTableView {
    color: #172f43; background-color: #ffffff;
    selection-color: #ffffff; selection-background-color: #08648f;
}
QComboBox QAbstractItemView {
    border: 1px solid #91a9ba; border-radius: 7px;
    margin-top: 3px; padding: 4px; outline: none;
}
QComboBox QAbstractItemView::item {
    padding: 7px 8px; border-radius: 4px;
}
QComboBox QAbstractItemView::item:selected { color: #ffffff; background-color: #08648f; }
QComboBox QAbstractItemView::item:disabled { color: #526674; background-color: #eef2f4; }
/* 機器やチャンネルの長い一覧だけに適用し、画面全体のスクロールバーには触れない。 */
QComboBox QAbstractItemView QScrollBar:vertical {
    width: 14px; margin: 0; border: none; background: transparent;
}
QComboBox QAbstractItemView QScrollBar::handle:vertical {
    min-height: 26px; margin: 0 3px; border-radius: 4px; background: #7994a6;
}
QComboBox QAbstractItemView QScrollBar::handle:vertical:hover { background: #3b7290; }
QComboBox QAbstractItemView QScrollBar::add-line:vertical,
QComboBox QAbstractItemView QScrollBar::sub-line:vertical { height: 0; border: none; }
QComboBox QAbstractItemView QScrollBar::add-page:vertical,
QComboBox QAbstractItemView QScrollBar::sub-page:vertical { background: transparent; }
QTabBar::tab, QHeaderView::section { padding: 4px 9px; }
QTabBar::tab:selected {
    color: #103653; background-color: #c7e9fa; border-bottom: 2px solid #08648f;
}
QTabBar::tab:!selected:hover { background-color: #e1f3fc; }
QComboBox:disabled, QTabBar::tab:disabled, QHeaderView::section:disabled {
    color: #526674; background-color: #eef2f4; border-color: #c5d2da;
}
QPushButton:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QCheckBox:focus, QListWidget:focus, QTextBrowser:focus, QTabBar::tab:focus {
    border: 2px solid #a74f09;
}
QPushButton[nav="true"]:focus { border: 2px solid #ffcd88; }
"""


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
    logo.setPixmap(brand_icon().pixmap(QSize(36, 36), widget.devicePixelRatioF()))
    layout.addWidget(logo)
    wordmark = QLabel("PyRIR")
    wordmark.setObjectName("wordmark")
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPointSizeF(18)
    font.setBold(True)
    wordmark.setFont(font)
    layout.addWidget(wordmark)
    layout.addStretch()
    return widget


def help_topic(widget: QWidget | None) -> str:
    """スピンボックス内部のエディタ等も、親の設定項目へ結び付ける。"""
    while widget is not None:
        if topic := widget.property("pyrirHelp"):
            return str(topic)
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
    button.clicked.connect(lambda: open_guide(widget, key))
    return button
