import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from vocabulary.domain import RelatedWord, Sense, WordEntry
from vocabulary.shortcuts import normalize_shortcut, SettingsDialog
from vocabulary.storage import Repository


@pytest.mark.parametrize('column', ['word', 'phonetic', 'pos', 'translation'])
def test_form_vertical_focus_keeps_column_and_draft(window, repo, qtbot, column):
    window.reset_form(WordEntry('main', [Sense('n.', 'first\nsecond'), Sense('v.', 'last')],
                               [RelatedWord('child', [Sense('n.', 'related')])]))
    qtbot.wait(10)
    if column in ('word', 'phonetic'):
        fields = [getattr(block, column) for block in window.blocks]
    else:
        fields = [getattr(row, column) for block in window.blocks for row in block.rows]
    before = window.form_value()
    fields[0].setFocus()
    for field in fields[1:]:
        qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        assert field.hasFocus()
    qtbot.keyClick(fields[-1], Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert fields[-1].hasFocus()
    for field in reversed(fields[:-1]):
        qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
        assert field.hasFocus()
    qtbot.keyClick(fields[0], Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
    assert fields[0].hasFocus()
    assert window.form_value() == before and not repo.list_entries()


def test_search_ctrl_s_empty_result_and_ctrl_w_keep_search_focus(window, qtbot):
    window.search_box.setText('absent')
    window.search_box.setFocus()
    for key in (Qt.Key.Key_S, Qt.Key.Key_W):
        qtbot.keyClick(window.search_box, key, Qt.KeyboardModifier.ControlModifier)
        assert window.search_box.hasFocus()
        assert window.search_box.text() == 'absent'


@pytest.mark.parametrize('chord', ['Ctrl+W', 'Ctrl+S'])
def test_vertical_chords_can_be_configured(chord):
    assert normalize_shortcut(chord) == chord


def test_settings_remap_vertical_navigation_restore_and_persist(window, repo, qtbot):
    dialog = SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    labels = {label.text() for label in dialog.findChildren(QLabel)}
    assert {'快捷换行 · ↑', '快捷换行 · ↓'} <= labels
    assert dialog.editors['navigate_up'].text() == 'Ctrl+W'
    assert dialog.editors['navigate_down'].text() == 'Ctrl+S'
    dialog.record('navigate_up')
    dialog.capture('navigate_up', 'Alt+W')
    dialog.record('navigate_down')
    dialog.capture('navigate_down', 'Alt+S')
    assert dialog.editors['navigate_down'].text() == 'Alt+S'
    window.reset_form(WordEntry('main', [Sense('n.', 'first'), Sense('v.', 'second')]))
    qtbot.wait(10)
    first, second = [row.translation for row in window.blocks[0].rows]
    first.setFocus()
    qtbot.keyClick(first, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert first.hasFocus()
    qtbot.keyClick(first, Qt.Key.Key_S, Qt.KeyboardModifier.AltModifier)
    assert second.hasFocus()
    qtbot.keyClick(second, Qt.Key.Key_W, Qt.KeyboardModifier.AltModifier)
    assert first.hasFocus()
    window.search_box.setFocus()
    repo.save(WordEntry('result', [Sense('n.', '')]))
    window.refresh()
    qtbot.keyClick(window.search_box, Qt.Key.Key_S, Qt.KeyboardModifier.AltModifier)
    assert window.table.hasFocus()
    reopened = Repository(repo.path)
    try:
        assert reopened.shortcuts()['navigate_up'] == 'Alt+W'
        assert reopened.shortcuts()['navigate_down'] == 'Alt+S'
    finally:
        reopened.close()
    dialog.restore()
    assert window.shortcuts.values['navigate_up'] == 'Ctrl+W'
    assert window.shortcuts.values['navigate_down'] == 'Ctrl+S'
    assert window.shortcuts.values['toggle_visibility'] == 'Ctrl+O'


@pytest.mark.parametrize('visibility', ['Ctrl+S', 'Ctrl+Shift+S', 'Alt+O'])
def test_old_settings_add_navigation_and_upgrade_visibility(repo, visibility):
    with repo.connection:
        repo.connection.execute("DELETE FROM settings WHERE key IN ('navigate_up', 'navigate_down')")
    repo.write_shortcuts({'toggle_visibility': visibility})
    for _ in range(2):
        reopened = Repository(repo.path)
        try:
            values = reopened.shortcuts()
            assert values['toggle_visibility'] == ('Alt+O' if visibility == 'Alt+O' else 'Ctrl+O')
            assert values['navigate_up'] == 'Ctrl+W'
            assert values['navigate_down'] == 'Ctrl+S'
            assert len(set(values.values())) == len(values)
        finally:
            reopened.close()
