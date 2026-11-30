from datetime import date

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from vocabulary.domain import RelatedWord, Sense, WordEntry
from vocabulary.learning import StudyContext


@pytest.fixture
def skip_list(window, repo, monkeypatch):
    monkeypatch.setattr(StudyContext, 'now', classmethod(
        lambda cls: StudyContext(date(2026, 11, 16), False)))
    words = [repo.save(WordEntry(name, [Sense('n.', '释义'), Sense('v.', '第二义')],
                                [RelatedWord('child', [Sense('n.', '关联词')])]))
             for name in ('alpha', 'beta', 'gamma', 'done')]
    window.set_filter('study17')
    page = window.study_page
    window.set_global_hidden(False)
    page.complete(words[-1].id, 'study')
    page.toggle_completed(True)
    page.timer.pause()
    page.table.select_entry(words[0].id)
    page.table.setFocus()
    return page, words


def trigger_skip(qtbot, table, entry, trigger):
    if trigger == 'mouse':
        index = table._entry_index(entry.id, column=table.action_column)
        row = index.data(Qt.ItemDataRole.UserRole)
        point = dict(table.action_rects(table.visualRect(index), row))['study'].center()
        qtbot.mouseClick(table.viewport(), Qt.MouseButton.RightButton, pos=point)
    else:
        key = Qt.Key.Key_Return if trigger == 'return' else Qt.Key.Key_Enter
        modifier = (Qt.KeyboardModifier.NoModifier if trigger == 'return'
                    else Qt.KeyboardModifier.KeypadModifier)
        qtbot.keyClick(table, key, modifier)


def test_return_skip_clears_stationary_mouse_target_for_f2(skip_list, qtbot):
    page, words = skip_list
    table = page.table
    target = table._entry_index(words[0].id, owner=0, column=3)
    # A previous test can leave the global cursor at the target's exact position.
    qtbot.mouseMove(table.viewport(), table.viewport().rect().topLeft())
    qtbot.mouseMove(table.viewport(), table.visualRect(target).center())
    assert table._mouse_moved
    qtbot.keyClick(table, Qt.Key.Key_Return)
    assert not table._mouse_moved
    assert table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.id == words[1].id
    qtbot.keyClick(table, Qt.Key.Key_F2)
    index = table.delegate.edit_index
    row = index.data(Qt.ItemDataRole.UserRole)
    assert (row.entry.id, row.owner, row.sense, index.column()) == (words[1].id, -1, 0, 3)


@pytest.mark.parametrize('trigger', ['mouse', 'return', 'keypad'])
def test_skip_cycles_only_pending_words_without_changing_progress(skip_list, window, repo, qtbot, trigger):
    page, words = skip_list
    table = page.table
    before = repo.study_backup()
    ordinary_eye_states = {key: window.list_state.eye_visible[key]
                           for key in ('pending', 'all', 'learned')}
    related = table._entry_index(words[0].id, owner=0, column=3)
    table.setCurrentIndex(related)
    qtbot.keyClicks(table, 'al')
    assert table.study_input.position == 2
    for source, target in ((words[0], words[1]), (words[1], words[2]), (words[2], words[0])):
        trigger_skip(qtbot, table, source, trigger)
        assert table.currentIndex() == table._entry_index(target.id)
        assert table.hasFocus()
        assert table.study_input.position == 0
        assert not page.timer.running
        assert repo.study_backup() == before
        if source is words[2]:
            assert all(row.hidden for row in page.model.rows)
            assert not page.revealed
            assert page.global_hidden and window.global_hidden
            assert not window.global_hide_button.isChecked()
            assert window.global_hide_button.accessibleName() == '隐藏释义'
        QApplication.sendEvent(table, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                                               Qt.KeyboardModifier.NoModifier, '\r', True))
        assert table.currentIndex() == table._entry_index(target.id)
    assert {key: window.list_state.eye_visible[key]
            for key in ('pending', 'all', 'learned')} == ordinary_eye_states
    page.reveal(words[0].id, True)  # Mixed visibility must use the new "hide all" record.
    assert window.next_global_hidden() is False
    window.set_global_hidden()
    assert all(not row.hidden for row in page.model.rows)
    assert not page.global_hidden and window.global_hide_button.isChecked()


@pytest.mark.parametrize('trigger', ['mouse', 'return', 'keypad'])
def test_only_shown_pending_word_hides_all_and_keeps_focus(skip_list, window, repo, qtbot, trigger):
    page, words = skip_list
    for word in words[1:3]:
        page.complete(word.id, 'study')
    table = page.table
    table.select_entry(words[0].id)
    table.setFocus()
    qtbot.keyClicks(table, 'al')
    current = table.currentIndex()
    before = repo.study_backup()
    trigger_skip(qtbot, table, words[0], trigger)
    assert table.currentIndex() == current and table.hasFocus()
    assert table.study_input.position == 0
    assert all(row.hidden for row in page.model.rows)
    assert page.global_hidden and not window.global_hide_button.isChecked()
    assert repo.study_backup() == before


@pytest.mark.parametrize('trigger', ['mouse', 'return', 'keypad'])
def test_hidden_skip_reveals_source_before_moving_and_keeps_target_hidden(skip_list, repo, qtbot, trigger):
    page, words = skip_list
    table = page.table
    page.set_global_hidden(True)
    before = repo.study_backup().records
    counts = page.new_count.accessibleName(), page.review_count.accessibleName()
    revealed_before_leaving = []
    table.revealRequested.connect(lambda word_id, expanded: revealed_before_leaving.append(
        (word_id, expanded, word_id in page.revealed,
         table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.id)))
    for source, target in ((words[0], words[1]), (words[1], words[2]), (words[2], words[0])):
        trigger_skip(qtbot, table, source, trigger)
        assert revealed_before_leaving[-1] == (source.id, True, True, source.id)
        expected = source if source is words[2] else target
        assert table.currentIndex() == table._entry_index(expected.id)
        assert all(not row.hidden for row in page.model.rows if row.entry.id == source.id)
        if target is not words[0]:
            assert table.currentIndex().data(Qt.ItemDataRole.UserRole).hidden
        assert table.hasFocus()
        assert repo.study_backup().records == before
        assert (page.new_count.accessibleName(), page.review_count.accessibleName()) == counts
    assert page.timer.running  # Single-word reveal uses the existing timer entry point.
    trigger_skip(qtbot, table, words[2], trigger)
    assert table.currentIndex() == table._entry_index(words[0].id)
    assert all(row.hidden for row in page.model.rows)
    assert repo.study_backup().records == before


@pytest.mark.parametrize('trigger', ['mouse', 'return', 'keypad'])
def test_hidden_single_remaining_word_is_revealed_and_keeps_focus(skip_list, repo, qtbot, trigger):
    page, words = skip_list
    for word in words[1:3]:
        page.complete(word.id, 'study')
    page.set_global_hidden(True)
    table = page.table
    table.select_entry(words[0].id)
    table.setFocus()
    before = repo.study_backup().records
    trigger_skip(qtbot, table, words[0], trigger)
    assert table.currentIndex() == table._entry_index(words[0].id)
    assert not table.currentIndex().data(Qt.ItemDataRole.UserRole).hidden
    assert table.hasFocus() and repo.study_backup().records == before


def test_failed_reveal_does_not_skip(skip_list, monkeypatch, qtbot):
    page, words = skip_list
    page.set_global_hidden(True)
    monkeypatch.setattr(page, 'start_timer', lambda: False)
    table = page.table
    for trigger in ('mouse', 'return', 'keypad'):
        trigger_skip(qtbot, table, words[0], trigger)
        assert table.currentIndex() == table._entry_index(words[0].id)
        assert table.currentIndex().data(Qt.ItemDataRole.UserRole).hidden


@pytest.mark.parametrize('hidden', [False, True])
def test_right_skip_uses_clicked_word_and_completed_enter_is_inert(skip_list, qtbot, hidden):
    page, words = skip_list
    table = page.table
    if hidden:
        page.reveal(words[2].id, False)
    trigger_skip(qtbot, table, words[2], 'mouse')
    assert table.currentIndex() == table._entry_index(words[2].id if hidden else words[0].id)
    if hidden:
        assert words[2].id in page.revealed
        trigger_skip(qtbot, table, words[2], 'mouse')
        assert table.currentIndex() == table._entry_index(words[0].id)
    assert all(row.hidden for row in page.model.rows)
    table.select_entry(words[-1].id)
    current = table.currentIndex()
    trigger_skip(qtbot, table, words[-1], 'return')
    assert table.currentIndex() == current


def test_skip_does_not_leave_invalid_inline_editor(skip_list, qtbot):
    page, words = skip_list
    table = page.table
    table.edit(table._entry_index(words[0].id))
    editor = table.delegate.editor
    editor.setText('')  # Main spelling is required while related words exist.
    trigger_skip(qtbot, table, words[1], 'mouse')
    assert table.delegate.editor is editor and editor.text() == ''
    assert table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.id == words[0].id
    table.delegate.cancel()


def test_shift_enter_cycles_pending_words_backwards_and_preserves_completed_words(skip_list, repo, qtbot):
    page, words = skip_list
    table = page.table
    before = repo.study_backup()
    # Starting at the first shown word wraps to the last pending word, not 'done'.
    qtbot.keyClick(table, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert table.currentIndex() == table._entry_index(words[2].id)
    assert all(row.hidden for row in page.model.rows)
    qtbot.keyClick(table, Qt.Key.Key_Enter,
                   Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.KeypadModifier)
    assert table.currentIndex() == table._entry_index(words[1].id)
    assert words[2].id in page.revealed
    qtbot.keyClick(table, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert table.currentIndex() == table._entry_index(words[0].id)
    # First hidden word reveals and stays; a second press wraps and hides all.
    qtbot.keyClick(table, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert table.currentIndex() == table._entry_index(words[0].id)
    assert words[0].id in page.revealed
    qtbot.keyClick(table, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert table.currentIndex() == table._entry_index(words[2].id)
    assert all(row.hidden for row in page.model.rows)
    table.select_entry(words[-1].id)
    qtbot.keyClick(table, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert table.currentIndex() == table._entry_index(words[-1].id)
    assert repo.study_backup().records == before.records
    assert repo.study_backup().words == before.words



@pytest.mark.parametrize('page', ['pending', 'all', 'learned'])
@pytest.mark.parametrize('count', [1, 3])
@pytest.mark.parametrize('backwards', [False, True])
def test_ordinary_enter_reveals_last_then_hides_page_and_wraps(window, repo, qtbot, page, count, backwards):
    words = [repo.save(WordEntry(f'word-{i}', [Sense('n.', '词')],
                                [RelatedWord('child', [Sense('n.', '关联')])], learned=page == 'learned'))
             for i in range(count)]
    window.set_filter(page)
    table = window.table
    before = repo.list_entries()
    boundary, destination = (words[0], words[-1]) if backwards else (words[-1], words[0])
    modifier = Qt.KeyboardModifier.ShiftModifier if backwards else Qt.KeyboardModifier.NoModifier
    table.select_entry(boundary.id)
    table.setFocus()
    qtbot.keyClick(table, Qt.Key.Key_Return, modifier)
    assert table.currentIndex() == table._entry_index(boundary.id)
    assert all(not row.hidden for row in table.model().rows if row.entry.id == boundary.id)
    qtbot.keyClick(table, Qt.Key.Key_Enter, modifier | Qt.KeyboardModifier.KeypadModifier)
    assert table.currentIndex() == table._entry_index(destination.id)
    assert table.hasFocus() and all(row.hidden for row in table.model().rows)
    assert window.global_hidden and not window.global_hide_button.isChecked()
    assert repo.list_entries() == before


@pytest.mark.parametrize('page', ['pending', 'all', 'learned'])
@pytest.mark.parametrize('backwards', [False, True])
def test_enter_search_wrap_keeps_results_shown_and_normal_cache_unchanged(window, repo, qtbot, page, backwards):
    outside = repo.save(WordEntry('outside', [Sense('n.', '外部')], learned=page == 'learned'))
    words = [repo.save(WordEntry(f'match-{i}', [Sense('n.', '词')], learned=page == 'learned'))
             for i in range(2)]
    window.set_filter(page)
    window.reveal(outside.id, True)
    normal = window.list_state.normal[page]
    normal_revealed = set(normal.revealed_ids)
    normal_eye = window.list_state.eye_visible[page]
    window.search_box.setText('match')
    table = window.table
    boundary, destination = (words[0], words[-1]) if backwards else (words[-1], words[0])
    modifier = Qt.KeyboardModifier.ShiftModifier if backwards else Qt.KeyboardModifier.NoModifier
    table.select_entry(boundary.id)
    table.setFocus()
    qtbot.keyClick(table, Qt.Key.Key_Return, modifier)
    assert table.currentIndex() == table._entry_index(destination.id)
    assert all(not row.hidden for row in table.model().rows)
    assert window.global_hide_button.isHidden()
    assert normal.revealed_ids == normal_revealed
    assert window.list_state.eye_visible[page] == normal_eye
    qtbot.keyClick(table, Qt.Key.Key_Return, modifier)
    assert table.currentIndex() == table._entry_index(boundary.id)
    assert all(not row.hidden for row in table.model().rows)
    assert normal.revealed_ids == normal_revealed
    assert window.list_state.eye_visible[page] == normal_eye
    assert window.search_box.text() == 'match'
    window.search_box.clear()
    assert {row.entry.id for row in table.model().rows if not row.hidden} == {outside.id}
    assert window.list_state.eye_visible[page] == normal_eye
