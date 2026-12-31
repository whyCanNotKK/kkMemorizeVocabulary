"""Bounded page-number navigation, committed only after a successful load."""
from PySide6.QtCore import QEvent, QRect, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFontMetricsF, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolTip, QWidget

from .widgets import button
from .shortcut_keys import CTRL_LABEL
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
    removeRequested = Signal(str)
    PREFIX = '已复制整词：'
    SEPARATOR = ' · '
    REMOVE_HINT = '删除'
    HOVER_COLOR = '#aa343c'

    def __init__(self, parent):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setMouseTracking(True)
        self._spellings = []
        self._targets = []
        self._hovered = None
        self._pressed = None
        self._menu = QMenu(self)
        self._menu.setToolTipsVisible(True)
        self._menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self._menu.setStyleSheet('QMenu { background: #252e39; border: 1px solid #536476;'
                                 ' menu-scrollable: 1; }'
                                 'QMenu::item { padding: 5px 12px; }'
                                 f'QMenu::item:selected {{ background: {self.HOVER_COLOR}; }}')
        self._menu.triggered.connect(lambda action: self.removeRequested.emit(action.data()))

    def set_spellings(self, spellings):
        self._menu.hide()
        self._spellings = spellings
        self._render()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._render()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._render()

    def _render(self):
        self._pressed = None
        self._targets.clear()
        if self.underMouse():
            QToolTip.hideText()
        text = self.PREFIX + self.SEPARATOR.join(self._spellings) if self._spellings else ''
        area = self.contentsRect()
        metrics = QFontMetricsF(self.font())
        visible = metrics.elidedText(text, Qt.TextElideMode.ElideRight, area.width())
        self.setText(visible)
        self.setToolTip(text if visible != text else '')
        if not visible:
            self._set_hover(None)
            return

        # Measure the centered, visible line. A spelling may itself contain " · ".
        left = area.x() + (area.width() - metrics.horizontalAdvance(visible)) / 2
        height = self.fontMetrics().height()
        top = area.y() + (area.height() - height) // 2

        def add_target(start, end, spelling):
            x = round(left + metrics.horizontalAdvance(visible[:start]))
            right = round(left + metrics.horizontalAdvance(visible[:end]))
            self._targets.append((QRect(x, top, right - x, height), spelling))

        limit = len(visible)
        if visible != text:
            limit -= 1
            add_target(limit, len(visible), '')  # The ellipsis opens the full list.
        start = len(self.PREFIX)
        for spelling in self._spellings:
            if start >= limit:
                break
            end = start + len(spelling)
            add_target(start, min(end, limit), spelling)
            start = end + len(self.SEPARATOR)
        self._set_hover(self.target_at(self.mapFromGlobal(QCursor.pos())) if self.underMouse() else None)

    def target_at(self, point):
        return next((target for target in self._targets if target[0].contains(point)), None)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            target = self.target_at(event.pos())
            if target:
                rect, word = target
                hint = self.REMOVE_HINT if word else self.toolTip()
                QToolTip.showText(event.globalPos(), hint, self, rect, self.toolTipDuration())
                return True
        return super().event(event)

    def _set_hover(self, target):
        if target == self._hovered:
            return
        self._hovered = target
        if target:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()
        self.update()

    def mouseMoveEvent(self, event):
        self._set_hover(self.target_at(event.position().toPoint()))

    def leaveEvent(self, event):
        self._set_hover(None)
        super().leaveEvent(event)

    def paintEvent(self, event):
        if self._hovered:
            rect, word = self._hovered
            if word:
                with QPainter(self) as painter:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(self.HOVER_COLOR))
                    painter.drawRoundedRect(rect.adjusted(-3, -2, 3, 2), 3, 3)
        super().paintEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = self.target_at(event.position().toPoint())

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        target, self._pressed = self._pressed, None
        if not target or target != self.target_at(event.position().toPoint()):
            return
        QToolTip.hideText()
        _, word = target
        if word:
            self.removeRequested.emit(word)
        else:
            self._menu.clear()
            for spelling in self._spellings:
                action = self._menu.addAction(spelling.replace('&', '&&'))
                action.setData(spelling)
                action.setToolTip(self.REMOVE_HINT)
            self._menu.popup(event.globalPosition().toPoint())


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
            control.setToolTip(f'{CTRL_LABEL}+←/→')
            slot.setToolTip(f'{CTRL_LABEL}+←/→')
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
