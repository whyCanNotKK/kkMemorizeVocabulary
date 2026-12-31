from datetime import date

import pytest
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog

from vocabulary.domain import Sense, WordEntry, DEFAULT_SHORTCUTS, MACOS, PHYSICAL_CTRL, ValidationError
from vocabulary.learning import StudyContext
from vocabulary.shortcuts import SettingsDialog, normalize_shortcut
from vocabulary.storage import Repository


REGION_MODIFIER = Qt.KeyboardModifier.MetaModifier if MACOS else Qt.KeyboardModifier.ControlModifier


def press(qtbot, key=Qt.Key.Key_Tab, modifiers=None):
    if modifiers is None:
        modifiers = REGION_MODIFIER if key == Qt.Key.Key_Tab else Qt.KeyboardModifier.ControlModifier
    qtbot.keyClick(QApplication.focusWidget(), key, modifiers)


def test_switch_regions_remembers_input_and_list_without_saving(window, repo, qtbot):
    entry = repo.save(WordEntry('saved', [Sense('n.', 'meaning')]))
    window.refresh()
    window.table.select_entry(entry.id)
    index = window.table.currentIndex()
    field = window.blocks[0].rows[0].translation
    field.setPlainText('draft')
    field.setFocus()
    draft = window.form_value()
    press(qtbot)
    assert window.table.hasFocus() and window.table.currentIndex() == index
    press(qtbot)
    assert field.hasFocus() and field.textCursor().atEnd()
    assert window.form_value() == draft and repo.get(entry.id).text == 'saved'


def test_switch_regions_search_collapsed_and_stale_input(window, qtbot):
    window.blocks[0].phonetic.setFocus()
    window.set_form_collapsed(True)
    window.search_box.setFocus()
    press(qtbot)
    assert not window.form_collapsed and window.blocks[0].phonetic.hasFocus()
    window.reset_form()
    window.table.setFocus()
    press(qtbot)
    assert window.blocks[0].word.hasFocus()
    press(qtbot)
    assert window.table.hasFocus()  # Empty lists still form a valid focus region.


def test_region_switch_commits_inline_and_keeps_failed_editor(window, repo, qtbot, monkeypatch):
    entry = repo.save(WordEntry('saved', [Sense('n.', 'meaning')]))
    window.refresh()
    window.table.edit(window.model.index(0, 1))
    editor = window.table.delegate.editor
    editor.setText('updated')
    with monkeypatch.context() as failure:
        failure.setattr(window.model, 'commit_edit', lambda *args: False)
        press(qtbot)
        assert editor.hasFocus() and window.table.delegate.editor is editor
        assert repo.get(entry.id).text == 'saved'
    press(qtbot)
    assert window.blocks[0].word.hasFocus()
    assert window.table.delegate.editor is None and repo.get(entry.id).text == 'updated'


@pytest.mark.parametrize('blocked', ['loading', 'drag', 'popup', 'modal', 'suspended'])
def test_region_switch_respects_protected_context(window, qtbot, monkeypatch, blocked):
    field = window.blocks[0].word
    field.setFocus()
    if blocked == 'loading':
        monkeypatch.setattr(window, '_list_loading', True)
    elif blocked == 'drag':
        monkeypatch.setattr(window.table, '_drag_candidate', (1, None))
    elif blocked == 'suspended':
        window.shortcuts.set_suspended(True)
    elif blocked == 'popup':
        field = window.blocks[0].rows[0].pos
        field.setFocus()
        field.showPopup()
    else:
        dialog = QDialog(window)
        qtbot.addWidget(dialog)
        dialog.setModal(True)
        dialog.show()
        dialog.activateWindow()
        qtbot.waitUntil(dialog.isActiveWindow)
    before = QApplication.focusWidget()
    assert not window.can_switch_focus_region(before)
    press(qtbot)
    assert not window.table.hasFocus()
    if blocked == 'popup':
        field.hidePopup()


def start_study(window, repo, monkeypatch):
    repo.save(WordEntry('saved', [Sense('n.', 'meaning')]))
    context = StudyContext(date(2026, 12, 1), False)
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: context))
    window.set_filter('study17')
    window.study_page.table.setFocus()
    return window.study_page, context


def test_study_shortcut_matches_button_and_preserves_focus(window, repo, qtbot, monkeypatch):
    page, context = start_study(window, repo, monkeypatch)
    assert page.timer_button.isEnabled() and not page.timer.running
    press(qtbot, Qt.Key.Key_P)
    assert page.timer.running and page.table.hasFocus()
    history = repo.study_task_history(context)
    assert history is not None
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier, '', True)
    QApplication.sendEvent(page.table, event)
    assert page.timer.running
    press(qtbot, Qt.Key.Key_P)
    assert not page.timer.running and page.table.hasFocus()
    press(qtbot)  # No form region on the study page.
    assert page.table.hasFocus() and window.filter_name == 'study17'
    press(qtbot, Qt.Key.Key_P)
    assert page.timer.running
    qtbot.mouseClick(page.timer_button, Qt.MouseButton.LeftButton)
    assert not page.timer.running


def test_study_shortcut_disabled_outside_study_and_without_tasks(window, qtbot):
    window.table.setFocus()
    press(qtbot, Qt.Key.Key_P)
    assert not window.study_page.timer.running
    window.set_filter('study17')
    window.study_page.table.setFocus()
    assert not window.can_toggle_study_timer(QApplication.focusWidget())
    press(qtbot, Qt.Key.Key_P)
    assert window.study_page.timer.history is None


def test_study_shortcut_does_not_restart_completed_task(window, repo, qtbot, monkeypatch):
    page, context = start_study(window, repo, monkeypatch)
    word = page.tasks[0].entry
    page.set_global_hidden(False)
    page.complete(word.id, 'study')
    assert not page.timer_button.isVisible()
    before = list(repo.connection.iterdump())
    press(qtbot, Qt.Key.Key_P)
    assert list(repo.connection.iterdump()) == before and not page.timer.running


@pytest.mark.parametrize('action,new_key', [('switch_focus_region', Qt.Key.Key_Tab), ('toggle_study_timer', Qt.Key.Key_L)])
def test_new_shortcuts_record_persist_conflict_and_restore(window, repo, qtbot, action, new_key):
    dialog = SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    dialog.buttons[action].click()
    qtbot.keyClick(dialog.editors[action], new_key, Qt.KeyboardModifier.AltModifier)
    expected = 'Alt+Tab' if action == 'switch_focus_region' else 'Alt+L'
    assert window.shortcuts.values[action] == expected
    reopened = Repository(repo.path)
    try:
        assert reopened.shortcuts()[action] == expected
    finally:
        reopened.close()
    with pytest.raises(ValidationError):
        window.shortcuts.update(dict(window.shortcuts.values, save=expected))
    dialog.restore()
    assert window.shortcuts.values == DEFAULT_SHORTCUTS


def test_existing_shortcuts_survive_new_default_collision(repo):
    with repo.connection:
        repo.connection.execute("DELETE FROM settings WHERE key IN ('switch_focus_region','toggle_study_timer')")
    repo.write_shortcuts({'save': 'Ctrl+P'})
    reopened = Repository(repo.path)
    try:
        assert reopened.shortcuts()['save'] == 'Ctrl+P'
        assert reopened.shortcuts()['toggle_study_timer'] == f'{PHYSICAL_CTRL}+Shift+P'
        assert reopened.shortcuts()['switch_focus_region'] == DEFAULT_SHORTCUTS['switch_focus_region']
    finally:
        reopened.close()


def test_modified_backtab_normalizes_to_shift_tab():
    assert normalize_shortcut(f'{PHYSICAL_CTRL}+Shift+Tab') == f'{PHYSICAL_CTRL}+Shift+Tab'
    assert normalize_shortcut(f'{PHYSICAL_CTRL}+Backtab') == f'{PHYSICAL_CTRL}+Shift+Tab'


def test_region_switch_overrides_old_deferred_input_focus(window, qtbot):
    window.blocks[0].word.setFocus()
    window.add_related()
    press(qtbot)
    qtbot.wait(10)
    assert window.table.hasFocus()


def test_remapped_region_and_timer_keys_replace_defaults(window, repo, qtbot, monkeypatch):
    window.shortcuts.update(dict(window.shortcuts.values, switch_focus_region=f'{PHYSICAL_CTRL}+Shift+Tab', toggle_study_timer='Alt+L'))
    window.blocks[0].word.setFocus()
    press(qtbot, Qt.Key.Key_Backtab, REGION_MODIFIER | Qt.KeyboardModifier.ShiftModifier)
    assert window.table.hasFocus()
    press(qtbot)
    assert window.table.hasFocus()
    page, _ = start_study(window, repo, monkeypatch)
    press(qtbot, Qt.Key.Key_P)
    assert not page.timer.running
    press(qtbot, Qt.Key.Key_L, Qt.KeyboardModifier.AltModifier)
    assert page.timer.running


def test_study_timer_failed_inline_commit_keeps_running_state(window, repo, qtbot, monkeypatch):
    page, _ = start_study(window, repo, monkeypatch)
    page.set_global_hidden(False)
    page.table.edit(page.table.model().index(0, 1))
    editor = page.table.delegate.editor
    monkeypatch.setattr(page.table.model(), 'commit_edit', lambda *args: False)
    press(qtbot, Qt.Key.Key_P)
    assert not page.timer.running and page.table.delegate.editor is editor
