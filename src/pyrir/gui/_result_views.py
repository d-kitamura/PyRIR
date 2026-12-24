"""表示内容とグラフ・表の切替。Ctrl+Tab では利用できる関連画面を巡回する。"""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QStackedWidget, QTabBar


class ResultViews(QStackedWidget):
    """波形の種類に応じて関連画面を差し替え、数値表は同じデータを参照する。"""

    def __init__(self, panel):
        super().__init__(panel)
        self._titles = {}
        self._bar = QTabBar(panel)
        self._bar.setObjectName("viewTabs")
        self._bar.setAccessibleName("信号や応答の表示方法")
        self._bar.setDrawBase(False)
        self._bar.setExpanding(False)
        self._bar.setUsesScrollButtons(True)
        self._bar.currentChanged.connect(self._switch)
        for keys, step in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):
            shortcut = QShortcut(QKeySequence(keys), panel)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda step=step: self._cycle(step))

    def _cycle(self, step):
        for distance in range(1, self.count()):
            index = (self.currentIndex() + step * distance) % self.count()
            if self.widget(index).isEnabled():
                self.setCurrentIndex(index)
                return

    def _switch(self, index):
        self.setCurrentWidget(self._modes[index])

    def set_modes(self, graph, table):
        self._modes = (graph, table)
        with QSignalBlocker(self._bar):
            for widget in self._modes:
                self._bar.addTab(self._titles[widget])

    def sync(self, waveform):
        self._titles[self._modes[0]] = "時間波形" if waveform else "グラフ"
        with QSignalBlocker(self._bar):
            self._bar.setTabText(0, self._titles[self._modes[0]])
            self._bar.setVisible(self.currentWidget() in self._modes)
            if self.currentWidget() in self._modes:
                self._bar.setCurrentIndex(self._modes.index(self.currentWidget()))

    def tabBar(self):
        return self._bar

    def tabText(self, index):
        return self._titles[self.widget(index)]

    def addTab(self, widget, title):
        self.insertTab(self.count(), widget, title)

    def insertTab(self, index, widget, title):
        with QSignalBlocker(self):
            self._titles[widget] = title
            self.insertWidget(index, widget)

    def removeTab(self, index):
        with QSignalBlocker(self):
            self.removeWidget(self.widget(index))
