"""同梱ガイドの短い説明から詳細へ進める、検索付きの設定ヘルプ。"""

from html import escape

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QKeySequence, QShortcut, QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ._guide_topics import Topic, guide_topics, search_topics


class GuideDialog(QDialog):
    """元の操作画面を開いたまま検索・参照できる。Escapeで測定条件へ戻る。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("PyRIR  設定ヘルプ")
        self.resize(880, 570)
        self.return_widget: QWidget | None = None
        self.topics = guide_topics()
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("設定名や困りごとを入力　例：音量、残響、P07")
        label = QLabel("検索")
        label.setBuddy(self.search)
        self.search.setAccessibleName("設定名・困りごと・P番号で検索")
        self.count = QLabel()
        bar = QHBoxLayout()
        bar.addWidget(label)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.count)
        layout.addLayout(bar)

        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        self.topics_list = QListWidget()
        self.topics_list.setAccessibleName("設定と操作の一覧")
        self.topics_list.setMinimumWidth(150)
        self.topics_list.setWordWrap(True)
        self.topics_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.topics_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.topics_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        # 行ごとの左右余白はQtが折り返し幅に含めないため、一覧全体にだけ付ける。
        self.topics_list.setStyleSheet(
            "QListWidget { padding: 0 4px; } QListWidget::item { padding: 6px 0; }"
        )
        self.body = QTextBrowser()
        self.body.setAccessibleName("項目の説明")
        font = self.body.font()
        font.setPointSizeF(font.pointSizeF() + 1)
        self.body.setFont(font)
        self.body.document().setDocumentMargin(20)
        self.body.setOpenLinks(False)
        self.body.anchorClicked.connect(self._follow)
        self.body.setTabChangesFocus(True)
        self.split.addWidget(self.topics_list)
        self.split.addWidget(self.body)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([280, 580])
        layout.addWidget(self.split, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close = buttons.button(QDialogButtonBox.StandardButton.Close)
        close.setText("閉じる")
        close.setAutoDefault(False)
        buttons.rejected.connect(self.reject)
        self.details = QPushButton("詳しく知る")
        self.details.setCheckable(True)
        self.details.setAutoDefault(False)
        self.details.clicked.connect(self._render)
        footer = QHBoxLayout()
        hint = QLabel("Ctrl+F で検索　Esc で元の画面へ")
        hint.setProperty("muted", True)
        hint.setWordWrap(True)
        footer.addWidget(hint, 1)
        footer.addWidget(self.details)
        footer.addWidget(buttons)
        layout.addLayout(footer)

        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self.topics_list.setFocus)
        self.topics_list.currentItemChanged.connect(self._read)
        QShortcut(QKeySequence.StandardKey.Find, self).activated.connect(self._focus_search)
        self._filter("")

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _filter(self, query: str) -> None:
        self.topics_list.clear()
        matches = search_topics(query, self.topics)
        self.count.setText(f"{len(matches)} 件")
        for entry in matches:
            label = f"{entry.title}　{entry.numbers}" if entry.numbers else entry.title
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, entry.keys[0])
            self.topics_list.addItem(item)
        if matches:
            self.topics_list.setCurrentRow(0)
        else:
            self.details.hide()
            self.body.setPlainText(
                "該当する項目がありません。短い言葉か項目番号（例：P07）を試してください。"
            )

    def _read(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        entry = self.topics[item.data(Qt.ItemDataRole.UserRole)]
        self.details.setVisible(bool(entry.markdown and entry.summary))
        self.details.setChecked(False)
        self._render()

    def _summary_html(self, entry: Topic) -> str:
        # 原稿はプレーンテキストとして表示。式の不等号などをHTMLタグと解釈させない。
        parts = [f"<h2>{escape(entry.title)}</h2>", f"<p><b>{escape(entry.summary[0])}</b></p>"]
        parts.extend(f"<p>{escape(line)}</p>" for line in entry.summary[1:])
        if entry.related:
            parts.append("<p><b>関連する項目</b></p>")
            parts.extend(
                f'<p><a href="#{key}">{escape(self.topics[key].title)}</a></p>'
                for key in entry.related
            )
        if entry.numbers:
            parts.append(f"<p>設定ガイド　{entry.numbers}</p>")
        return "".join(parts)

    def _render(self) -> None:
        item = self.topics_list.currentItem()
        if item is None:
            return
        entry = self.topics[item.data(Qt.ItemDataRole.UserRole)]
        detailed = self.details.isChecked()
        self.details.setText("短い説明に戻る" if detailed else "詳しく知る")
        if detailed or not entry.summary:
            self.body.setMarkdown(f"## {entry.heading}\n\n{entry.markdown}")
        else:
            self.body.setHtml(self._summary_html(entry))

        # Qtの既定の日本語行間は狭いため、OSの書体・拡大率に応じて相対的に広げる。
        cursor = self.body.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        block = QTextBlockFormat()
        block.setLineHeight(150, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        block.setBottomMargin(10)
        cursor.mergeBlockFormat(block)
        self.body.verticalScrollBar().setValue(0)

    def _follow(self, link: QUrl) -> None:
        key = link.fragment().lower()
        if key in self.topics:
            self.select_topic(key)

    def select_topic(self, key: str) -> None:
        self.search.clear()
        entry = self.topics.get(key.lower(), self.topics["start"])
        for row in range(self.topics_list.count()):
            item = self.topics_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == entry.keys[0]:
                if item is self.topics_list.currentItem():
                    self._read(item)
                else:
                    self.topics_list.setCurrentItem(item)
                break
        self._focus_search()

    def done(self, result: int) -> None:
        super().done(result)
        if self.return_widget is not None and self.return_widget.isEnabled():
            self.return_widget.window().activateWindow()
            self.return_widget.setFocus(Qt.FocusReason.OtherFocusReason)


def open_guide(parent: QWidget, key: str) -> GuideDialog:
    owner = parent.window()
    previous = QApplication.focusWidget() if parent is owner else parent
    dialog = owner.findChild(GuideDialog, options=Qt.FindChildOption.FindDirectChildrenOnly)
    if dialog is None:
        dialog = GuideDialog(owner)
    dialog.return_widget = previous
    dialog.select_topic(key)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
