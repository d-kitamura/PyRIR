"""設定項目の説明を、インストールした共通原稿から表示する。"""

import re
from dataclasses import dataclass
from functools import cache
from importlib.metadata import distribution
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True)
class _Topic:
    title: str
    markdown: str
    keys: tuple[str, ...]


def _guide_path() -> Path:
    # 開発中は現在のチェックアウトを使い、wheelではRECORDから実際の導入先を得る。
    # --user や --target では sys.prefix/share 以下とは限らない。
    root = Path(__file__).resolve().parents[3]
    source = root / "docs" / "parameter-guide.md"
    if (root / "src" / "pyrir" / "gui" / "guide.py").resolve() == Path(__file__).resolve():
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
def guide_topics() -> dict[str, _Topic]:
    document = _guide_path().read_text(encoding="utf-8")
    # 原稿の安定したアンカーから項目を選ぶ。P37/P38 のように一つの本文を共有するIDもある。
    headings = re.finditer(r'^((?:<a name="[^"]+"></a>)+)\n\n### (.+)$', document, re.M)
    result = {}
    for heading in headings:
        keys = tuple(re.findall(r'<a name="([^"]+)"></a>', heading[1]))
        text = document[heading.end() :]
        boundary = re.search(r"^(?:<a name=|#{1,3} )", text, re.M)
        body = text[: boundary.start()] if boundary else text
        # 同梱原稿の中は移動できる。別文書のリンクは出典名を保って本文として表示する。
        body = re.sub(r"\[([^]\n]+)\]\((?!#)[^ )]+\)", r"\1", body)
        entry = _Topic(heading[2], body.strip(), keys)
        for key in keys:
            result[key] = entry
    return result


class GuideDialog(QDialog):
    """元の操作画面を開いたまま検索・参照できる。Escapeで測定条件へ戻る。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("PyRIR  設定ヘルプ")
        self.resize(820, 540)
        self.return_widget: QWidget | None = None
        self.topics = guide_topics()
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("例　後無音、P07")
        label = QLabel("項目名・番号で検索")
        label.setBuddy(self.search)
        self.search.setAccessibleName(label.text())
        layout.addWidget(label)
        layout.addWidget(self.search)
        self.split = QSplitter()
        self.topics_list = QListWidget()
        self.topics_list.setAccessibleName("設定項目")
        self.body = QTextBrowser()
        self.body.setAccessibleName("項目の説明")
        self.body.setOpenLinks(False)
        self.body.anchorClicked.connect(self._follow)
        self.split.addWidget(self.topics_list)
        self.split.addWidget(self.body)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([235, 545])
        layout.addWidget(self.split, 1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText("閉じる")
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.search.textChanged.connect(self._filter)
        self.topics_list.currentItemChanged.connect(self._read)
        self._filter("")

    def _filter(self, query: str) -> None:
        query = query.strip().casefold()
        self.topics_list.clear()
        for key, entry in self.topics.items():
            if key != entry.keys[0] or query not in entry.title.casefold():
                continue
            item = QListWidgetItem(entry.title)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.topics_list.addItem(item)
        if self.topics_list.count():
            self.topics_list.setCurrentRow(0)
        else:
            self.body.setPlainText(
                "該当する項目がありません。項目名の一部かP番号で検索してください。"
            )

    def _read(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        entry = self.topics[item.data(Qt.ItemDataRole.UserRole)]
        self.body.setMarkdown(f"## {entry.title}\n\n{entry.markdown}")
        self.body.verticalScrollBar().setValue(0)

    def _follow(self, link: QUrl) -> None:
        key = link.fragment().lower()
        if key in self.topics:
            self.select_topic(key)

    def select_topic(self, key: str) -> None:
        self.search.clear()
        if entry := self.topics.get(key.lower()):
            for row in range(self.topics_list.count()):
                item = self.topics_list.item(row)
                if item.data(Qt.ItemDataRole.UserRole) == entry.keys[0]:
                    self.topics_list.setCurrentItem(item)
                    break
        self.search.setFocus()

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
