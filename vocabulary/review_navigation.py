"""Route review controls and the search/list arrow-key handoff."""
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

from .shortcut_keys import key_modifiers


def navigation_step(event):
    if key_modifiers(event.key(), event.modifiers()) != Qt.KeyboardModifier.NoModifier:
        return None
    return {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())


class ReviewKeyRouter(QObject):
    """Keep navigation within the list area and its search field."""

    def __init__(self, panel, active_table, search_box=None, search_enter=None, open_settings=None):
        super().__init__(panel)
        self.panel = panel
        self.active_table = active_table
        self.search_box = search_box
        self.search_enter = search_enter
        self.open_settings = open_settings
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, source, event):
        if event.type() != QEvent.Type.KeyPress:
            return False
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            app = QApplication.instance()
            table = self.active_table()
            if (source is table and app.focusWidget() is table
                    and app.activeWindow() is self.panel.window()
                    and not app.activeModalWidget() and not app.activePopupWidget()
                    and table.can_navigate_entries()
                    and not (table.study_mode and table.study_input.position)
                    and self.open_settings is not None):
                event.accept()
                if not event.isAutoRepeat():
                    self.open_settings()
                return True
            return False
        search_enter = (source is self.search_box
                        and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                        and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier)
        step = 1 if search_enter else navigation_step(event)
        modified_arrow = (event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down)
                          and event.modifiers() != Qt.KeyboardModifier.NoModifier)
        if (step is None and not modified_arrow) or not isinstance(source, QWidget):
            return False
        app = QApplication.instance()
        if (source is not app.focusWidget() or not self.panel.isVisible()
                or app.activeWindow() is not self.panel.window()
                or app.activeModalWidget() or app.activePopupWidget()):
            return False
        if source is not self.panel and not self.panel.isAncestorOf(source):
            return False
        table = self.active_table()
        if step is not None and self.search_box is not None and self.search_box.isVisible():
            if source is self.search_box and (event.key() == Qt.Key.Key_Down or search_enter):
                if self.search_enter is not None:
                    self.search_enter()
                    event.accept()
                    return True
                if table.navigate_entries(1, first=True):
                    event.accept()
                    return True
        return False
