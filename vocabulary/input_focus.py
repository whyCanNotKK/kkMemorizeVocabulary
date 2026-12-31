"""Main-window content focus, operation snapshots and input caret placement."""
from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSlider, QApplication,
                              QAbstractSpinBox, QComboBox, QHeaderView, QLineEdit,
                              QPlainTextEdit, QPushButton, QScrollArea, QTextEdit, QWidget)


def alive(widget):
    return widget is not None and shiboken6.isValid(widget)


def preserve_focus(method):
    """Wrap a passive operation; dialog internals retain their own focus policy."""
    @wraps(method)
    def call(self, *args, **kwargs):
        policy = getattr(self.window(), 'input_focus', None)
        if policy is None:
            return method(self, *args, **kwargs)
        with policy.preserve():
            return method(self, *args, **kwargs)
    return call


@dataclass
class FocusSnapshot:
    widget: object
    generation: int
    form_field: object = None
    inline_table: object = None
    text_state: object = None


class InputFocusPolicy(QObject):
    backgroundPressed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.generation = 0
        self.restoring = False
        self.caret_epoch = 0
        self._activation_target = None
        self._pending_return = None
        self._mouse_origin = None
        self._action_origin = None
        self.last_content = None
        self._preserve_depth = 0
        app = QApplication.instance()
        app.focusChanged.connect(self._focus_changed)
        app.installEventFilter(self)

    def role(self, widget):
        if not alive(widget) or widget.window() is not self.window:
            return None
        if widget is self.window:
            return 'parking'
        if isinstance(widget, (QLineEdit, QPlainTextEdit, QTextEdit, QComboBox)):
            return 'input'
        if widget in (getattr(self.window, 'table', None),
                      getattr(getattr(self.window, 'study_page', None), 'table', None)):
            return 'list'
        return None

    def capture(self, widget=None):
        widget = widget if widget is not None else QApplication.focusWidget()
        snapshot = FocusSnapshot(widget, self.generation)
        if not alive(widget):
            return snapshot
        for owner, block in enumerate(getattr(self.window, 'blocks', [])):
            if widget in block.input_order():
                snapshot.form_field = (owner, block.input_order().index(widget))
                break
        for table in (getattr(self.window, 'table', None),
                      getattr(getattr(self.window, 'study_page', None), 'table', None)):
            if table is not None and table.delegate.editor is not None:
                if widget is table.delegate.editor or table.isAncestorOf(widget):
                    snapshot.inline_table = table
        if isinstance(widget, QLineEdit):
            snapshot.text_state = (widget.cursorPosition(), widget.selectionStart(),
                                   widget.selectionEnd() - widget.selectionStart())
        elif isinstance(widget, (QPlainTextEdit, QTextEdit)):
            cursor = widget.textCursor()
            snapshot.text_state = (cursor.position(), cursor.anchor(),
                                   widget.horizontalScrollBar().value(), widget.verticalScrollBar().value())
        return snapshot

    def can_restore(self):
        app = QApplication.instance()
        if app.activeModalWidget():
            return False
        if self.window.isActiveWindow():
            return True
        active = app.activeWindow()
        if active is None and app.applicationState() == Qt.ApplicationState.ApplicationActive:
            self.window.activateWindow()
            return True
        # Closing our own dialog is a return within the active application, not
        # permission to activate the app after the user switched to another app.
        if alive(active) and not active.isVisible() and app.applicationState() == Qt.ApplicationState.ApplicationActive:
            owner = active.parentWidget()
            while owner is not None:
                if owner is self.window:
                    self.window.activateWindow()
                    return True
                owner = owner.parentWidget()
        return False

    def restore(self, snapshot, *, deferred=True):
        if snapshot.generation != self.generation or getattr(self.window, '_closing', False):
            return
        if not self.can_restore():
            if deferred:
                QTimer.singleShot(0, lambda: self.restore(snapshot, deferred=False))
            return
        widget = snapshot.widget
        if not (alive(widget) and widget.isVisible() and widget.isEnabled() and self.role(widget)):
            if snapshot.inline_table is not None:
                widget = self.window.current_table()
            elif snapshot.form_field is not None and not self.window.form_collapsed and self.window.editor_panel.isVisible():
                owner, field = snapshot.form_field
                blocks = self.window.blocks
                widget = (blocks[owner].input_order()[field]
                          if owner < len(blocks) and field < len(blocks[owner].input_order()) else blocks[0].word)
            else:
                widget = self.window.current_table()
        if not widget.isEnabled():
            # A list request owns the temporary parking focus and will restore it.
            widget = self.window
        if not self.window.isActiveWindow():
            self._pending_return = (snapshot, widget)
        self.restoring = True
        self.caret_epoch += 1
        try:
            widget.setFocus(Qt.FocusReason.OtherFocusReason)
            state = snapshot.text_state
            if state is not None and len(state) == 3 and isinstance(widget, QLineEdit):
                position, start, length = state
                # Qt positions count UTF-16 code units, including surrogate pairs.
                limit = len(widget.text().encode('utf-16-le')) // 2
                end = min(start + length, limit)
                if 0 <= start < end:
                    if position == start:
                        widget.setSelection(end, start - end)
                    else:
                        widget.setSelection(start, end - start)
                else:
                    widget.setCursorPosition(min(position, limit))
            elif state is not None and len(state) == 4 and isinstance(widget, (QPlainTextEdit, QTextEdit)):
                position, anchor, horizontal, vertical = state
                cursor = widget.textCursor()
                limit = widget.document().characterCount() - 1
                cursor.setPosition(min(anchor, limit))
                cursor.setPosition(min(position, limit), QTextCursor.MoveMode.KeepAnchor)
                widget.setTextCursor(cursor)
                widget.horizontalScrollBar().setValue(horizontal)
                widget.verticalScrollBar().setValue(vertical)
        finally:
            self.restoring = False

    def capture_action(self):
        snapshot = self._action_origin or self.capture()
        self._action_origin = None
        return snapshot

    def defer_focus(self, widget):
        """Focus newly created content unless the user has navigated since."""
        generation = self.generation

        def apply():
            if (alive(self.window) and not getattr(self.window, '_closing', False)
                    and generation == self.generation and alive(widget)
                    and widget.isVisible() and widget.isEnabled() and self.can_restore()):
                widget.setFocus(Qt.FocusReason.ShortcutFocusReason)

        QTimer.singleShot(0, apply)

    @contextmanager
    def preserve(self):
        snapshot = self.capture_action()
        self._preserve_depth += 1
        try:
            yield snapshot
        finally:
            self._preserve_depth -= 1
            if not self._preserve_depth:
                self.restore(snapshot)

    def _input(self, widget):
        editor = None
        while isinstance(widget, QWidget):
            if widget is self.window:
                return editor
            if editor is None:
                if isinstance(widget, QAbstractSpinBox):
                    editor = widget.lineEdit()
                elif isinstance(widget, (QLineEdit, QPlainTextEdit, QTextEdit)):
                    editor = widget
            widget = widget.parentWidget()
        return None

    @staticmethod
    def _move_to_end(editor):
        if not alive(editor) or editor.isReadOnly():
            return
        if isinstance(editor, QLineEdit):
            editor.end(False)
        else:
            editor.moveCursor(QTextCursor.MoveOperation.End)
            editor.ensureCursorVisible()

    def _focus_changed(self, old, new):
        if not alive(self.window) or getattr(self.window, '_closing', False):
            return
        if self._pending_return is not None and new is self._pending_return[1]:
            snapshot, _ = self._pending_return
            self._pending_return = None
            if snapshot.generation == self.generation:
                self.restore(snapshot, deferred=False)
                self.last_content = new
                return
        if alive(new) and new.window() is self.window:
            if self.role(new) is None:
                target = old if self.role(old) else self.last_content
                if alive(target) and target.isVisible() and target.isEnabled():
                    target.setFocus(Qt.FocusReason.OtherFocusReason)
                else:
                    self.window.setFocus(Qt.FocusReason.OtherFocusReason)
                return
            if self.role(new):
                self.last_content = new
        if not self.restoring and not self._preserve_depth and new is not self._activation_target:
            self._move_to_end(self._input(new))

    def _background_hit(self, source, point):
        if source is self.window.pagination.copied_words:
            return source.target_at(point) is None
        # The form context handles its own passive clicks and drag controls.
        panel = getattr(self.window, 'editor_panel', None)
        if panel is not None and (source is panel or panel.isAncestorOf(source)):
            return False
        parent = source.parentWidget()
        if self.role(parent) == 'list' and source is parent.viewport():
            return not parent.indexAt(point).isValid()
        widget = source
        while widget is not self.window:
            if isinstance(widget, (QAbstractButton, QAbstractItemView, QAbstractSlider,
                                   QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit)):
                return False
            if widget.focusPolicy() != Qt.FocusPolicy.NoFocus and not isinstance(widget, QScrollArea):
                return False
            widget = widget.parentWidget()
        return True

    def eventFilter(self, source, event):
        if not alive(self.window) or getattr(self.window, '_closing', False):
            return False
        kind = event.type()
        main = isinstance(source, QWidget) and source.window() is self.window
        if main and kind == QEvent.Type.Show:
            history = getattr(getattr(self.window, 'history_panel', None), 'table', None)
            if isinstance(source, (QAbstractButton, QAbstractSlider, QHeaderView, QScrollArea)) or source is history:
                source.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                if isinstance(source, QPushButton):
                    source.setAutoDefault(False)
                    source.setDefault(False)
        if (main and kind == QEvent.Type.FocusOut and self.role(source)
                and event.reason() == Qt.FocusReason.MouseFocusReason):
            # Qt moves focus to a scroll area's/input's parent before delivering
            # the child mouse press. Keep the pre-click content for cancellation.
            self._mouse_origin = self.capture(source)
        if main and kind == QEvent.Type.MouseButtonPress:
            origin, self._mouse_origin = self._mouse_origin, None
            self._action_origin = None
            if (event.button() == Qt.MouseButton.LeftButton
                    and not QApplication.activeModalWidget() and not QApplication.activePopupWidget()
                    and self._background_hit(source, event.position().toPoint())
                    and (origin or self.capture()).inline_table is not None):
                self.generation += 1
                if origin is not None:
                    # Undo Qt's implicit table focus before submitting. A failed
                    # save must not be retried by the queued focus-out handler.
                    origin.generation = self.generation
                    self.restore(origin, deferred=False)
                self.backgroundPressed.emit()
                return True
            search = getattr(self.window, 'search_box', None)
            if search is not None and source is search._clear_button and event.button() == Qt.MouseButton.LeftButton:
                snapshot = origin or self.capture()
                snapshot.generation = self.generation
                self.restore(snapshot)
                # Let the native tool button keep its press/release and drag-off
                # cancellation semantics; only undo its parent's implicit focus.
                return False
            target = source if self.role(source) else source.parentWidget()
            if self.role(target) == 'list' and source is target.viewport():
                action = target.action_at(event.position().toPoint()) if origin is not None else None
                if action == 'speak':
                    # Undo the viewport's implicit focus before queued inline submission.
                    origin.generation = self.generation
                    self.restore(origin, deferred=False)
                    return False
                if action in ('trash', 'edit'):
                    origin.generation = self.generation
                    self._action_origin = origin
                    QTimer.singleShot(0, self._clear_action_origin)
                elif not target.indexAt(event.position().toPoint()).isValid():
                    if origin is not None:
                        origin.generation = self.generation
                        self.restore(origin)
                    return True
            if self.role(target) in ('input', 'list') and self._action_origin is None:
                self.generation += 1
        if main and kind == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.generation += 1
        if main and isinstance(source, QAbstractButton) and kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                return True
        # Qt forwards focus events to the style before emitting focusChanged.
        # Only the actual widget determines whether to preserve the caret.
        if kind == QEvent.Type.FocusIn and isinstance(source, QWidget):
            self._activation_target = (source if event.reason() in
                                       (Qt.FocusReason.ActiveWindowFocusReason, Qt.FocusReason.PopupFocusReason) else None)
        if kind == QEvent.Type.FocusIn and not self.restoring and not self._preserve_depth:
            if (main and self.role(source) in ('input', 'list')
                    and event.reason() in (Qt.FocusReason.MouseFocusReason, Qt.FocusReason.TabFocusReason,
                                           Qt.FocusReason.BacktabFocusReason, Qt.FocusReason.ShortcutFocusReason)):
                self.generation += 1
            editor = self._input(source)
            if editor is not None and (event.reason() == Qt.FocusReason.MouseFocusReason
                                       or isinstance(source, QAbstractSpinBox)
                                       or isinstance(editor.parentWidget(), QAbstractSpinBox)):
                caret_epoch = self.caret_epoch
                QTimer.singleShot(0, lambda: self._finish_focus(editor, caret_epoch))
        return False

    def _clear_action_origin(self):
        self._action_origin = None

    def _finish_focus(self, editor, caret_epoch):
        if (alive(editor) and caret_epoch == self.caret_epoch
                and not self.restoring and not self._preserve_depth):
            if self._input(QApplication.focusWidget()) is editor:
                self._move_to_end(editor)
