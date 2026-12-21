"""Bounded page-number navigation, committed only after a successful load."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from .widgets import button
from .list_query import PAGE_SIZE


def page_slots(page_number, page_count):
    """Return ascending page numbers and individual, non-interactive ellipsis slots."""
    if page_count <= 11:
        return list(range(1, page_count + 1))
    if page_number <= 6:
        return [*range(1, 9), None, None, page_count]
    if page_number >= page_count - 5:
        return [1, None, None, *range(page_count - 7, page_count + 1)]
    return [1, None, None, *range(page_number - 2, page_number + 3), None, None, page_count]


class CopiedWordsLabel(QLabel):
    def __init__(self, parent):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._spellings = ''

    def set_spellings(self, text):
        self._spellings = text
        self._render()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._render()

    def _render(self):
        text = f'已复制整词：{self._spellings}' if self._spellings else ''
        visible = self.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, self.contentsRect().width())
        self.setText(visible)
        self.setToolTip(text if visible != text else '')


class PaginationBar(QWidget):
    pageRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.page_number = None
        self.page_count = 0
        self.total = 0
        self.page_size = PAGE_SIZE
        self.loading = False
        self.page_buttons = {}
        self._slots = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(6)
        for _ in range(11):
            slot = QWidget(self)
            slot_layout = QHBoxLayout(slot)
            slot_layout.setContentsMargins(0, 0, 0, 0)
            control = button('', slot)
            control.setObjectName('pageNumber')
            control.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            control.setToolTip('Ctrl+←/→')
            slot.setToolTip('Ctrl+←/→')
            control.clicked.connect(lambda checked=False, control=control: self._request(control.property('page')))
            ellipsis = QLabel('...', slot)
            ellipsis.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ellipsis.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            ellipsis.setObjectName('muted')
            slot_layout.addWidget(control)
            slot_layout.addWidget(ellipsis)
            layout.addWidget(slot)
            self._slots.append((slot, control, ellipsis))
        self.copied_words = CopiedWordsLabel(self)
        layout.addWidget(self.copied_words, 1)
        self.loading_label = QLabel('正在加载…', self)
        self.loading_label.setObjectName('muted')
        self.summary_label = QLabel(self)
        self.summary_label.setObjectName('muted')
        layout.addWidget(self.loading_label)
        layout.addWidget(self.summary_label)
        self.set_page(None, 0)

    def set_page(self, page_number, total, page_size=PAGE_SIZE):
        if page_size < 1 or total < 0:
            raise ValueError('分页数量无效。')
        self.total, self.page_size = total, page_size
        self.page_count = (total + page_size - 1) // page_size
        self.page_number = (max(1, min(page_number or 1, self.page_count))
                            if self.page_count else None)
        self._render_slots()
        self._update_controls()

    def _render_slots(self):
        pages = page_slots(self.page_number, self.page_count)
        width = max(36, self.fontMetrics().horizontalAdvance('8' * len(str(self.page_count))) + 20)
        self.page_buttons = {}
        for index, (slot, control, ellipsis) in enumerate(self._slots):
            slot.setFixedSize(width, 36)
            if index >= len(pages):
                slot.hide()
                continue
            page = pages[index]
            control.setVisible(page is not None)
            ellipsis.setVisible(page is None)
            control.setProperty('page', page)
            active = page is not None and page == self.page_number
            control.setProperty('active', active)
            control.style().unpolish(control)
            control.style().polish(control)
            if page is not None:
                control.setText(str(page))
                control.setAccessibleName(f'第 {page} 页' + ('，当前页' if active else ''))
                self.page_buttons[page] = control
            slot.show()

    def set_loading(self, loading):
        self.loading = bool(loading)
        self._update_controls()

    def _update_controls(self):
        for page, control in self.page_buttons.items():
            control.setEnabled(not self.loading and page != self.page_number)
        self.loading_label.setVisible(self.loading)
        if self.loading:
            self.summary_label.setText('正在更新数量…')
        elif self.page_number is None:
            self.summary_label.setText('当前 0–0')
        else:
            first = (self.page_number - 1) * self.page_size + 1
            last = min(self.page_number * self.page_size, self.total)
            self.summary_label.setText(f'当前 {first}–{last}')

    def _request(self, target):
        if not self.loading and target in self.page_buttons and target != self.page_number:
            self.pageRequested.emit(target)
