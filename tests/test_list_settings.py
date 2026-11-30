"""List preferences, decimal input, and the narrowly scoped Esc action."""
import pytest
from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QMessageBox

from vocabulary.domain import Sense, ValidationError, WordEntry
from vocabulary.shortcuts import SettingsDialog
from vocabulary.storage import Repository
from vocabulary.study_transfer import serialize_study_backup
from vocabulary.transfer import serialize_entries


def seed(repo, count=123):
    repo.import_entries([WordEntry(f'word-{i:04}', [Sense('n.', 'meaning')]) for i in range(count)])


def test_preference_defaults_persists_and_is_not_transferred(repo):
    assert repo.list_page_size() == 100
    before = repo.content_revision
    words = serialize_entries(repo.list_entries())
    backup = serialize_study_backup(repo.study_backup())
    repo.write_list_page_size(5)
    assert repo.content_revision == before
    assert serialize_entries(repo.list_entries()) == words
    assert serialize_study_backup(repo.study_backup()) == backup
    repo.replace_study_progress(repo.study_backup())
    assert repo.list_page_size() == 5
    reopened = Repository(repo.path)
    try:
        assert reopened.list_page_size() == 5
    finally:
        reopened.close()
    for value in (0, 4, 501, -1, 1.5, True, '100'):
        with pytest.raises(ValidationError):
            repo.write_list_page_size(value)
    assert repo.list_page_size() == 5


@pytest.mark.parametrize('text,expected', [('2', 5), ('0', 5), ('999', 500), ('', 100),
                                          ('025', 25), ('9' * 200, 500)])
@pytest.mark.parametrize('finish', ['blur', 'escape', 'close'])
def test_number_clamps_only_at_edit_completion(window, repo, qtbot, text, expected, finish):
    dialog = SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    qtbot.waitUntil(dialog.hasFocus)
    editor = dialog.page_size.lineEdit()
    dialog.page_size.setFocus()
    qtbot.waitUntil(dialog.page_size.hasFocus)
    editor.selectAll()
    qtbot.keyClick(editor, Qt.Key.Key_Backspace)
    qtbot.keyClicks(editor, text)
    assert repo.list_page_size() == 100
    if finish == 'blur':
        dialog.setFocus()
    elif finish == 'escape':
        qtbot.keyClick(editor, Qt.Key.Key_Escape)
    else:
        dialog.close()
    assert dialog.page_size.value() == expected
    assert editor.text() == str(expected)
    assert repo.list_page_size() == expected


@pytest.mark.parametrize('field', ['page_size', 'words_per_group', 'groups_per_day'])
def test_numbers_filter_typing_and_paste(window, qtbot, field):
    dialog = SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    dialog.show()
    number = getattr(dialog, field)
    number.setFocus()
    editor = number.lineEdit()
    editor.selectAll()
    QApplication.clipboard().setText('-12.3a ５')
    qtbot.keyClick(editor, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert editor.text() == '123'
    qtbot.keyClicks(editor, '-.a ')
    assert editor.text() == '123'
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    assert number.value() == 123
    assert dialog.isVisible()


def test_settings_escape_commits_once_and_only_reloads_current_list(window, repo, qtbot, monkeypatch):
    seed(repo)
    window.refresh()
    window.set_filter('all')
    window.set_filter('pending')
    window.change_page(2)
    window.blocks[0].word.setText('unfinished draft')
    window.table.setFocus()
    calls, writes = [], []
    original = window.list_jobs.reader.query_page
    write = repo.write_list_page_size
    monkeypatch.setattr(window.list_jobs.reader, 'query_page',
                        lambda *a, **k: (calls.append((a, k)), original(*a, **k))[1])
    monkeypatch.setattr(repo, 'write_list_page_size', lambda value: (writes.append(value), write(value))[1])
    opened = []

    def interact():
        dialog = QApplication.activeModalWidget()
        opened.append(dialog)
        assert isinstance(dialog, SettingsDialog)
        titles = {label.text(): label for label in dialog.findChildren(QLabel)}
        assert titles['单词列表设置'].y() < titles['十七天背单词设置'].y()
        editor = dialog.page_size.lineEdit()
        dialog.page_size.setFocus()
        editor.selectAll()
        qtbot.keyClicks(editor, '25')
        assert not calls and not writes
        qtbot.keyClick(editor, Qt.Key.Key_Escape)

    QTimer.singleShot(20, interact)
    qtbot.keyClick(window.table, Qt.Key.Key_Escape)
    qtbot.waitUntil(window.table.hasFocus)
    assert len(opened) == 1 and QApplication.activeModalWidget() is None
    assert writes == [25] and len(calls) == 1
    assert window._display_cache.page_number == 1
    assert len(window._display_cache.entries) == 25
    assert window.pagination.summary_label.text() == '当前 1–25'
    assert not window.list_state.normal['all'].valid
    assert window.blocks[0].word.text() == 'unfinished draft'
    window.apply_list_page_size(25)
    assert len(calls) == 1
    window.set_filter('all')
    assert len(calls) == 2 and len(window._display_cache.entries) == 25


def test_save_failure_preserves_old_preference_and_page(window, repo, qtbot, monkeypatch):
    dialog = SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    errors = []
    monkeypatch.setattr(QMessageBox, 'critical', lambda *args: errors.append(args[-1]))
    with repo.connection:
        repo.connection.execute("""CREATE TRIGGER fail_page BEFORE INSERT ON settings
            WHEN NEW.key='list.page_size' BEGIN SELECT RAISE(ABORT,'disk full'); END""")
    dialog.page_size.setValue(50)
    assert dialog.page_size.value() == repo.list_page_size() == 100
    assert dialog._saved_page_size == 100 and 'disk full' in errors[0]


@pytest.mark.parametrize('page', ['pending', 'all', 'learned', 'study17'])
def test_escape_opens_from_each_table_only(window, qtbot, monkeypatch, page):
    window.set_filter(page)
    table = window.current_table()
    opened = []
    monkeypatch.setattr(window, 'open_settings', lambda: opened.append(True))
    table.setFocus()
    qtbot.waitUntil(table.hasFocus)
    qtbot.keyClick(table, Qt.Key.Key_Escape)
    assert opened == [True]
    opened.clear()
    QApplication.sendEvent(table, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                           Qt.KeyboardModifier.NoModifier, '', True, 1))
    qtbot.keyClick(table, Qt.Key.Key_Escape, Qt.KeyboardModifier.ControlModifier)
    assert not opened
    window.settings_button.setFocus()
    qtbot.keyClick(window.settings_button, Qt.Key.Key_Escape)
    assert not opened


def test_escape_does_not_open_from_inputs_editors_or_dialogs(window, repo, qtbot, monkeypatch):
    seed(repo, 1)
    window.refresh()
    opened = []
    monkeypatch.setattr(window, 'open_settings', lambda: opened.append(True))
    for widget in (window.search_box, window.blocks[0].word):
        widget.setFocus()
        qtbot.keyClick(widget, Qt.Key.Key_Escape)
    window.table.setFocus()
    window.table.edit_field((window._display_cache.entries[0].id, -1, 0, 1))
    assert window.table.delegate.editor is not None
    qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Escape)
    assert not opened
    for dialog in (QDialog(window), QFileDialog(window)):
        qtbot.addWidget(dialog)
        if isinstance(dialog, QFileDialog):
            dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
        dialog.setModal(True)
        dialog.show()
        qtbot.waitUntil(lambda: QApplication.activeModalWidget() is dialog)
        # A key sent to the table while a dialog owns the app must also be ignored.
        QApplication.sendEvent(window.table, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                       Qt.KeyboardModifier.NoModifier))
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        assert not opened
    window.table.setFocus()
    window.busy_overlay.active = True
    try:
        qtbot.keyClick(window.table, Qt.Key.Key_Escape)
        assert not opened
    finally:
        window.busy_overlay.active = False
