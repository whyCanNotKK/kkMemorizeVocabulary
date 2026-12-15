"""Only actual text editors should request an IME context from Qt."""
from datetime import date

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent, QInputMethodEvent, QInputMethodQueryEvent
from PySide6.QtWidgets import QApplication

from vocabulary.domain import Sense, WordEntry
from vocabulary.learning import StudyContext


@pytest.fixture(params=['pending', 'all', 'learned', 'study17'])
def ime_table(window, repo, monkeypatch, request):
    monkeypatch.setattr(StudyContext, 'now', classmethod(
        lambda cls: StudyContext(date(2026, 11, 2), False)))
    entry = repo.save(WordEntry('word', [Sense('n.', '释义')],
                               learned=request.param == 'learned'))
    window.set_filter(request.param)
    table = window.current_table()
    table.revealRequested.emit(entry.id, True)
    table.setFocus()
    return table


def ime_enabled(widget):
    query = QInputMethodQueryEvent(Qt.InputMethodQuery.ImEnabled)
    QApplication.sendEvent(widget, query)
    return bool(query.value(Qt.InputMethodQuery.ImEnabled))


def test_list_reactivation_does_not_enable_ime(ime_table):
    table = ime_table
    # Qt normally enables IME for every editable current cell, even when no
    # editor is open. Exercise both selection changes and Alt+Tab focus return.
    for column in (1, 2, 3, 0, 1):
        table.setCurrentIndex(table.model().index(0, column))
        assert not ime_enabled(table)
        QApplication.sendEvent(table, QFocusEvent(
            QEvent.Type.FocusIn, Qt.FocusReason.ActiveWindowFocusReason))
        assert not ime_enabled(table)
        assert not table.testAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled)


def test_translation_editor_still_accepts_chinese(ime_table):
    table = ime_table
    index = table.model().index(0, 3)
    table.setCurrentIndex(index)
    table.edit(index)
    editor = table.delegate.editor
    assert editor is not None
    assert ime_enabled(editor)
    event = QInputMethodEvent()
    event.setCommitString('中文')
    QApplication.sendEvent(editor, event)
    assert '中文' in editor.toPlainText()
    table.delegate.cancel()


def test_form_and_search_keep_ime_support(window):
    for editor in (window.search_box, window.blocks[0].word,
                   window.blocks[0].rows[0].translation):
        assert ime_enabled(editor)


def test_native_list_context_stays_disabled_after_editor_return(ime_table, qtbot):
    if QApplication.platformName() != 'windows':
        pytest.skip('Requires the Windows Qt platform, not offscreen')
    import ctypes
    from ctypes import wintypes

    imm = ctypes.WinDLL('imm32')
    imm.ImmGetContext.argtypes = [wintypes.HWND]
    imm.ImmGetContext.restype = wintypes.HANDLE
    imm.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
    imm.ImmReleaseContext.restype = wintypes.BOOL
    table = ime_table
    hwnd = int(table.window().winId())

    def has_context():
        context = imm.ImmGetContext(hwnd)
        if context:
            imm.ImmReleaseContext(hwnd, context)
        return bool(context)

    table.setCurrentIndex(table.model().index(0, 3))
    table.edit(table.currentIndex())
    qtbot.waitUntil(lambda: table.delegate.editor.hasFocus())
    assert has_context()  # Real text entry still has a native IME context.
    table.delegate.cancel()
    table.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
    qtbot.waitUntil(table.hasFocus)
    assert not has_context()
