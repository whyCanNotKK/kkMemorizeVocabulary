import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from vocabulary.domain import Sense, WordEntry


def draft(window):
    window.reset_form(WordEntry('draft', [Sense('n.', 'meaning')]))
    window.blocks[0].word.setFocus()


@pytest.mark.parametrize('target', ['list', 'search', 'window', 'collapsed', 'study'])
@pytest.mark.parametrize('remap', [False, True])
def test_save_key_outside_form_does_not_save_draft(window, repo, qtbot, target, remap):
    draft(window)
    if remap:
        window.shortcuts.update(dict(window.shortcuts.values, save='Alt+S'))
    if target == 'collapsed':
        window.set_form_collapsed(True)
    if target == 'study':
        window.set_filter('study17')
    widget = {'list': window.table, 'search': window.search_box, 'window': window,
              'collapsed': window.table, 'study': window.study_page.table}[target]
    widget.setFocus()
    before = window.form_value()
    assert window.save_button.text() == '保存'
    qtbot.keyClick(widget, Qt.Key.Key_S if remap else Qt.Key.Key_Return,
                   Qt.KeyboardModifier.AltModifier if remap else Qt.KeyboardModifier.ControlModifier)
    assert repo.list_entries() == [] and window.form_value() == before
    assert QApplication.focusWidget() is widget


@pytest.mark.parametrize('editing', [False, True])
def test_save_label_hides_without_changing_button_size(window, repo, qtbot, editing):
    if editing:
        window.reset_form(repo.save(WordEntry('saved', [Sense('n.', 'meaning')])))
    field = window.blocks[0].rows[0].translation
    field.setFocus()
    qtbot.wait(1)
    full = window.save_button.text()
    size = window.save_button.size()
    assert 'Ctrl+Enter' in full
    for target in (window.table, window.search_box, window):
        target.setFocus()
        qtbot.wait(1)
        assert window.save_button.text() == '保存' and window.save_button.size() == size
        field.setFocus()
        qtbot.wait(1)
        assert window.save_button.text() == full and window.save_button.size() == size
    dialog = QDialog(window)
    qtbot.addWidget(dialog)
    dialog.setModal(True)
    dialog.show()
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    assert window.save_button.text() == '保存' and window.save_button.size() == size


@pytest.mark.parametrize('editing', [False, True])
def test_form_save_key_and_mouse_save_still_work(window, repo, qtbot, editing):
    if editing:
        entry = repo.save(WordEntry('original', [Sense('n.', 'meaning')]))
        window.refresh()
        window.list_action(entry.id, 'edit')
        window.blocks[0].word.setText('draft')
    else:
        draft(window)
    qtbot.keyClick(window.blocks[0].word, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert [entry.text for entry in repo.list_entries()] == ['draft']
    qtbot.wait(10)
    assert (window.table if editing else window.blocks[0].word).hasFocus()
    if editing:
        window.list_action(entry.id, 'edit')
    window.blocks[0].word.setText('second')
    window.blocks[0].rows[0].pos.set_pos('n.')
    window.table.setFocus()
    qtbot.mouseClick(window.save_button, Qt.MouseButton.LeftButton)
    assert {entry.text for entry in repo.list_entries()} == ({'second'} if editing else {'draft', 'second'})
    qtbot.wait(10)
    assert (window.table if editing else window.blocks[0].word).hasFocus()


def test_form_pos_popup_save_uses_form_scope(window, repo, qtbot):
    draft(window)
    combo = window.blocks[0].rows[0].pos
    combo.setFocus()
    combo.showPopup()
    qtbot.keyClick(combo.view(), Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert [entry.text for entry in repo.list_entries()] == ['draft']


def test_remapped_inline_save_does_not_save_lower_form(window, repo, qtbot):
    entry = repo.save(WordEntry('saved', [Sense('n.', 'meaning')]))
    window.refresh()
    draft(window)
    window.shortcuts.update(dict(window.shortcuts.values, save='Alt+S'))
    window.table.edit(window.model.index(0, 1))
    editor = window.table.delegate.editor
    editor.setText('updated')
    assert window.save_button.text() == '保存'
    qtbot.keyClick(editor, Qt.Key.Key_S, Qt.KeyboardModifier.AltModifier)
    assert window.table.delegate.editor is None and repo.get(entry.id).text == 'updated'
    assert len(repo.list_entries()) == 1 and window.blocks[0].word.text() == 'draft'
