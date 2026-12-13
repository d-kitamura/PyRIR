"""結果の子タブと本文。表示ごとの操作欄をタブと本文の間に置けるようにする。"""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QStackedWidget, QTabBar


class ResultViews(QStackedWidget):
    """表示中のページを基準に、子タブの追加・削除の前後で選択を同期する。"""

    def __init__(self, panel):
        super().__init__(panel)
        self._bar = QTabBar(panel)
        self._bar.setObjectName("viewTabs")
        self._bar.setAccessibleName("信号や応答の表示方法")
        self._bar.setDrawBase(False)
        self._bar.setExpanding(False)
        self._bar.setUsesScrollButtons(True)
        self._bar.currentChanged.connect(self.setCurrentIndex)
        self.currentChanged.connect(self._bar.setCurrentIndex)
        # QTabWidgetから分けた後も、表や図の操作欄から子タブを切り替えられる。
        for keys, step in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):
            shortcut = QShortcut(QKeySequence(keys), panel)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda step=step: self._cycle(step))

    def _cycle(self, step):
        for distance in range(1, self.count()):
            index = (self.currentIndex() + step * distance) % self.count()
            if self._bar.isTabEnabled(index):
                self.setCurrentIndex(index)
                return

    def tabBar(self):
        return self._bar

    def tabText(self, index):
        return self._bar.tabText(index)

    def addTab(self, widget, title):
        self.insertTab(self.count(), widget, title)

    def insertTab(self, index, widget, title):
        # スペクトログラムを途中に挿入すると、同じ数値表でも番号が変わる。
        # 両方の並びが一致してから選択位置を合わせ、途中の変更を通知しない。
        with QSignalBlocker(self), QSignalBlocker(self._bar):
            self.insertWidget(index, widget)
            self._bar.insertTab(index, title)
            self._bar.setCurrentIndex(self.currentIndex())

    def removeTab(self, index):
        with QSignalBlocker(self), QSignalBlocker(self._bar):
            self.removeWidget(self.widget(index))
            self._bar.removeTab(index)
            self._bar.setCurrentIndex(self.currentIndex())
