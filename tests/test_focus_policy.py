"""User-facing focus contracts: real clicks, modal return and late results."""
import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QAbstractButton, QDialog, QFileDialog, QWidget

from vocabulary.domain import WordEntry, Sense, RelatedWord
from vocabulary.draft_reset_dialog import DraftResetDialog


@pytest.mark.parametrize('action', ['visibility', 'star', 'copy', 'blank', 'settings', 'export', 'import', 'cancel'])
def test_passive_actions_preserve_text_selection(window, qtbot, monkeypatch, action):
    field = window.blocks[0].word
    field.setText('abcdef')
    field.setFocus()
    field.setSelection(1, 3)
    if action == 'settings':
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
        target = window.settings_button
    elif action in ('export', 'import'):
        method = 'getSaveFileName' if action == 'export' else 'getOpenFileName'
        monkeypatch.setattr(QFileDialog, method, lambda *a, **k: ('', ''))
        target = getattr(window, action + '_button')
    elif action == 'cancel':
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
        target = window.cancel_button
    else:
        target = {'visibility': window.global_hide_button, 'star': window.star_button,
                  'copy': window.blocks[0].rows[0].copy_button, 'blank': window.form_title}[action]
    qtbot.mouseClick(target, Qt.MouseButton.LeftButton)
    qtbot.wait(20)
    assert field.hasFocus()
    assert field.selectedText() == 'bcd' and field.cursorPosition() == 4
    assert field.text() == 'abcdef'


def test_buttons_and_history_never_own_focus(window, qtbot):
    window.add_related()
    qtbot.wait(10)
    field = window.blocks[-1].word
    field.setFocus()
    for button in window.findChildren(QAbstractButton):
        if button.window() is window and button.isVisible():
            assert button.focusPolicy() == Qt.FocusPolicy.NoFocus
            button.setFocus()
            assert not button.hasFocus()
            with qtbot.assertNotEmitted(button.clicked):
                for key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    qtbot.keyClick(button, key)
    assert field.hasFocus()
    window.set_filter('study17')
    window.study_page.table.setFocus()
    qtbot.mouseClick(window.history_panel.table.viewport(), Qt.MouseButton.LeftButton)
    assert window.study_page.table.hasFocus()


def test_collapse_focuses_list_and_expand_focuses_word(window, qtbot):
    window.blocks[0].word.setFocus()
    qtbot.mouseClick(window.collapse_button, Qt.MouseButton.LeftButton)
    assert window.table.hasFocus()
    qtbot.mouseClick(window.collapse_button, Qt.MouseButton.LeftButton)
    qtbot.wait(10)
    assert window.blocks[0].word.hasFocus()


@pytest.mark.parametrize('cancel', [False, True])
def test_remove_unfocused_sense_preserves_original_input(window, qtbot, monkeypatch, cancel):
    window.reset_form(WordEntry('main', [Sense('n.', 'first'), Sense('v.', 'second')]))
    qtbot.wait(10)
    block = window.blocks[0]
    block.word.setFocus()
    block.word.setSelection(1, 2)
    monkeypatch.setattr('vocabulary.widgets.confirm_remove', lambda *args: not cancel)
    qtbot.mouseClick(block.rows[-1].remove_button, Qt.MouseButton.LeftButton)
    assert block.word.hasFocus() and block.word.selectedText() == 'ai'
    assert len(block.rows) == (2 if cancel else 1)


def test_cancel_delete_related_restores_translation_cursor(window, qtbot):
    window.reset_form(WordEntry('main', [Sense('n.', 'main')], [RelatedWord('child', [Sense('n.', 'first\nlast')])]))
    qtbot.wait(10)
    field = window.blocks[1].rows[0].translation
    field.setFocus()
    cursor = field.textCursor()
    cursor.setPosition(2)
    cursor.setPosition(6, cursor.MoveMode.KeepAnchor)
    field.setTextCursor(cursor)
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
    qtbot.mouseClick(window.remove_related_button, Qt.MouseButton.LeftButton)
    qtbot.wait(10)
    assert field.hasFocus() and field.textCursor().position() == 6 and field.textCursor().anchor() == 2


def test_stale_restore_does_not_override_new_click(window, qtbot):
    field = window.blocks[0].word
    field.setFocus()
    snapshot = window.input_focus.capture()
    qtbot.mouseClick(window.search_box, Qt.MouseButton.LeftButton)
    window.input_focus.restore(snapshot)
    assert window.search_box.hasFocus()


def test_dialog_buttons_keep_their_keyboard_contract(window, qtbot):
    dialog = DraftResetDialog(window.cancel_button, 'confirm?', window)
    qtbot.addWidget(dialog)
    dialog.confirm_button.setAutoDefault(True)
    dialog.cancel_button.setAutoDefault(True)
    dialog.show()
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    assert dialog.cancel_button.hasFocus()
    qtbot.keyClick(dialog.cancel_button, Qt.Key.Key_Tab)
    assert dialog.confirm_button.hasFocus()
    qtbot.keyClick(dialog.confirm_button, Qt.Key.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_search_clear_keeps_form_input_focus(window, repo, qtbot):
    repo.save(WordEntry('word', [Sense('n.', 'meaning')]))
    window.refresh()
    window.search_box.setText('word')
    field = window.blocks[0].word
    field.setText('draft')
    field.setFocus()
    field.setSelection(1, 2)
    qtbot.mouseClick(window.search_box._clear_button, Qt.MouseButton.LeftButton)
    assert window.search_box.text() == ''
    assert field.hasFocus() and field.selectedText() == 'ra'


def test_cancel_list_delete_returns_to_form_input(window, repo, qtbot):
    entry = repo.save(WordEntry('word', [Sense('n.', 'meaning')]))
    window.refresh()
    table = window.table
    table.select_entry(entry.id)
    field = window.blocks[0].word
    field.setText('draft')
    field.setFocus()
    field.setSelection(1, 2)
    index = table._entry_index(entry.id, column=table.action_column)
    rect = dict(table.action_rects(table.visualRect(index), index.data(Qt.ItemDataRole.UserRole)))['trash']
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    qtbot.wait(20)
    assert field.hasFocus() and field.selectedText() == 'ra'
    assert repo.get(entry.id) == entry


@pytest.mark.parametrize('field', ['list', 'search', 'form', 'word', 'phonetic', 'translation'])
def test_window_switch_preserves_search_result_focus_and_edit(window, repo, qtbot, field):
    entry = repo.save(WordEntry('import', [Sense('n.', 'original')]))
    window.refresh()
    window.search_box.setText('import')
    table = window.table
    table.select_entry(entry.id)
    if field in ('word', 'phonetic', 'translation'):
        table.edit(table.model().index(0, 3 if field == 'translation' else 1))
        editor = table.delegate.editor
        target = editor.phonetic if field == 'phonetic' else editor
    else:
        target = {'list': table, 'search': window.search_box, 'form': window.blocks[0].word}[field]
    target.setFocus()
    if field == 'translation':
        target.setPlainText('draft')
        cursor = target.textCursor()
        cursor.setPosition(2)
        target.setTextCursor(cursor)
    elif field != 'list':
        if field != 'search':
            target.setText('draft')
        target.setSelection(1, 2)
    assert QApplication.focusWidget() is target

    other = QWidget()
    qtbot.addWidget(other)
    other.show()
    other.activateWindow()
    qtbot.waitUntil(other.isActiveWindow)
    qtbot.wait(10)  # Let deferred FocusOut handlers run while the window is inactive.
    assert other.isActiveWindow()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    qtbot.wait(10)
    assert QApplication.focusWidget() is target
    assert repo.get(entry.id) == entry
    if field == 'translation':
        assert target.toPlainText() == 'draft' and target.textCursor().position() == 2
    elif field != 'list':
        assert target.selectedText() == ('mp' if field == 'search' else 'ra')
    if field == 'word':
        window.blocks[0].word.setFocus()
        qtbot.waitUntil(lambda: table.delegate.editor is None)
        assert repo.get(entry.id).text == 'draft'


def test_restore_does_not_activate_over_another_window(window, qtbot):
    window.blocks[0].word.setFocus()
    snapshot = window.input_focus.capture()
    other = QDialog()
    qtbot.addWidget(other)
    other.show()
    other.activateWindow()
    qtbot.waitUntil(other.isActiveWindow)
    window.input_focus.restore(snapshot)
    qtbot.wait(10)
    assert other.isActiveWindow() and not window.isActiveWindow()


def test_empty_list_background_preserves_input_and_selection(window, qtbot):
    field = window.blocks[0].word
    field.setText('draft')
    field.setFocus()
    field.setSelection(1, 2)
    qtbot.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
    assert field.hasFocus() and field.selectedText() == 'ra'


def test_settings_restores_reverse_selection_with_surrogate_pair(window, qtbot):
    field = window.blocks[0].word
    field.setText('ab🙂cd')
    field.setFocus()
    field.setSelection(5, -3)
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
    qtbot.mouseClick(window.settings_button, Qt.MouseButton.LeftButton)
    qtbot.wait(10)
    assert field.hasFocus() and field.selectedText() == '🙂c'
    assert field.cursorPosition() == 2


def test_closing_window_does_not_redirect_focus(window, monkeypatch):
    field = window.blocks[0].word
    field.setFocus()
    attempted = []
    monkeypatch.setattr(field, 'setFocus', lambda *args: attempted.append(True))
    window._closing = True
    window.input_focus._focus_changed(field, window.save_button)
    assert not attempted


@pytest.mark.parametrize('action', ['related', 'sense', 'clear'])
def test_new_input_deferred_focus_yields_to_later_click(window, qtbot, action):
    window.blocks[0].word.setFocus()
    if action == 'related':
        window.add_related()
    elif action == 'sense':
        window.blocks[0].add_sense()
    else:
        window.blocks[0].word.setText('draft')
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().accept())
        window.cancel_form()
    qtbot.mouseClick(window.search_box, Qt.MouseButton.LeftButton)
    qtbot.wait(10)
    assert window.search_box.hasFocus()
