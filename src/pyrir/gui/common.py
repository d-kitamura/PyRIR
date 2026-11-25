"""画面共通の書体、配色、ロゴおよび項目別ヘルプ。"""

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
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

from .guide import guide_topics, open_guide

_FONT = Path(__file__).parent / "assets" / "NotoSansJP.ttf"


def font_path() -> Path:
    """目盛とQt入力欄に同じ日本語書体を使えるようにする。"""
    return _FONT


def install_theme(app: QApplication) -> None:
    """Qtのポイントサイズ・高DPI対応を使い、OSの高コントラスト指定を尊重する。"""
    if app.property("pyrirThemeInstalled"):
        return
    font_id = QFontDatabase.addApplicationFont(str(font_path()))
    if font_id < 0:
        raise RuntimeError(
            "同梱の Noto Sans JP を読み込めません。PyRIRの導入状態を確認してください。"
        )
    family = QFontDatabase.applicationFontFamilies(font_id)[0]
    font = QFont(family)
    # 小数点・マイナスを含む表を読みやすくし、利用者のOSの文字サイズを下限とする。
    font.setPointSizeF(max(10.5, app.font().pointSizeF()))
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
            system = QPalette()
            system.setResolveMask(0)
            app.setPalette(system)
            return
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
        for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#667781"))
        app.setPalette(palette)
        app.setStyleSheet(_STYLE)

    apply_contrast(hints.contrastPreference())
    hints.contrastPreferenceChanged.connect(apply_contrast)
    app.setProperty("pyrirThemeInstalled", True)


_STYLE = """
QFrame#sidebar, QWidget#sidebar { background: #142f47; }
QLabel#wordmark { color: white; }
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
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { padding: 3px 5px; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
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
    title = guide_topics()[key].title
    widget.setProperty("pyrirHelp", key)
    hint = f"F1で「{title}」のヘルプを開きます。"
    previous = widget.toolTip()
    widget.setToolTip(f"{previous}\n{hint}" if previous else hint)
    widget.setAccessibleDescription(hint)


def show_help(parent: QWidget, topic: str = "") -> None:
    open_guide(parent, topic or help_topic(QApplication.focusWidget()))


def help_button(widget: QWidget, topic: str) -> QPushButton:
    """無効な選択肢の隣でも説明を読めるよう、対象とは別のボタンを作る。"""
    key = topic.lower()
    title = guide_topics()[key].title
    button = QPushButton("?")
    button.setProperty("helpButton", True)
    button.setProperty("pyrirHelp", key)
    button.setAccessibleName(f"{title}のヘルプ")
    button.setToolTip(button.accessibleName())
    button.clicked.connect(lambda: open_guide(widget, key))
    return button
