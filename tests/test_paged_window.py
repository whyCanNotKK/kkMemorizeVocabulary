"""Real worker-thread reads, debounce and bounded caches through MainWindow."""
from datetime import date
from threading import Event

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QWidget

from vocabulary.domain import RelatedWord, Sense, WordEntry
from vocabulary.learning import StudyContext
from vocabulary.list_query import PageReader
from vocabulary.transfer import parse_entries
from vocabulary.window import MainWindow


def seed(repo, count=3):
    repo.import_entries([WordEntry(f"word-{number:04}", [Sense("n.", "definition")])
                         for number in range(count)])
    return [row[0] for row in repo.connection.execute("SELECT id FROM words ORDER BY sort_order,id")]


def settled(qtbot, window, *, category=None, keyword=None, page=None):
    def ready():
        cache = window._display_cache
        return (cache is not None and not window._list_loading
                and (category is None or cache.category == category)
                and (keyword is None or cache.keyword == keyword)
                and (page is None or cache.page_number == page))
    qtbot.waitUntil(ready, timeout=5000)


@pytest.fixture
def make_window(qtbot, themed_app, repo):
    repo.write_list_page_size(500)
    windows = []

    def make():
        value = MainWindow(repo)
        windows.append(value)
        qtbot.addWidget(value)
        value.show()
        value.activateWindow()
        # Let the initial window focus settle before testing explicit handoffs.
        qtbot.wait(30)
        settled(qtbot, value)
        return value

    yield make
    for value in windows:
        value._closing = True
        value._search_timer.stop()
        value.table.delegate.cancel()
        value.study_page.table.delegate.cancel()
        value._baseline = value.form_value()
        value.list_jobs.shutdown()
        value.study_page.timer.dispose()
        value.hide()


def test_initial_window_loads_only_first_500_and_page_changes_are_real_queries(
        make_window, repo, qtbot):
    ids = seed(repo, 502)
    window = make_window()
    assert window._display_cache.total == 502
    assert [entry.id for entry in window._display_cache.entries] == ids[:500]
    assert len(window.model.rows) == 500
    assert all(row.hidden for row in window.model.rows)
    window.change_page(2)
    settled(qtbot, window, page=2)
    assert [entry.id for entry in window._display_cache.entries] == ids[500:]
    assert window.pagination.page_count == 2
    assert window.table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.id == ids[500]


def test_default_size_and_resize_query_only_the_active_page(make_window, repo, qtbot, monkeypatch):
    repo.write_list_page_size(100)
    ids = seed(repo, 123)
    calls = []
    original = PageReader.query_page

    def read(reader, *args, **kwargs):
        calls.append((args, kwargs))
        return original(reader, *args, **kwargs)

    monkeypatch.setattr(PageReader, 'query_page', read)
    window = make_window()
    assert len(window._display_cache.entries) == 100 and len(calls) == 1
    window.change_page(2)
    settled(qtbot, window, page=2)
    window.set_global_hidden(False)
    calls.clear()
    window.apply_list_page_size(5)
    settled(qtbot, window, page=1)
    assert len(calls) == 1 and calls[0][1]['page_size'] == 5
    assert window._display_cache.page_count == window.pagination.page_count == 25
    assert window._display_cache.ids == set(ids[:5])
    assert window._display_cache.revealed_ids == set(ids[:5])
    assert all(not cache.entries for key, cache in window.list_state.normal.items() if key != 'pending')
    window.change_page(2)
    settled(qtbot, window, page=2)
    calls.clear()
    window.move_word(ids[6], 0)
    assert not calls
    assert [entry.id for entry in repo.query_page('pending', page_number=2, page_size=5).entries[:2]] == [ids[6], ids[5]]
    assert [entry.id for entry in repo.query_page('pending', page_size=5).entries] == ids[:5]


def test_resize_during_old_read_rejects_old_result(make_window, repo, qtbot, monkeypatch):
    seed(repo, 123)
    window = make_window()
    started, release = Event(), Event()
    original = PageReader.query_page

    def read(reader, *args, **kwargs):
        if kwargs['page_size'] == 500:
            started.set()
            assert release.wait(5)
        return original(reader, *args, **kwargs)

    monkeypatch.setattr(PageReader, 'query_page', read)
    window.refresh()
    try:
        qtbot.waitUntil(started.is_set)
        window.apply_list_page_size(25)
        release.set()
        settled(qtbot, window, page=1)
        assert window._display_cache.page_size == 25
        assert len(window._display_cache.entries) == 25
    finally:
        release.set()


def test_resize_read_failure_preserves_snapshot_size(make_window, repo, qtbot, monkeypatch):
    seed(repo, 501)
    window = make_window()
    window.change_page(2)
    settled(qtbot, window, page=2)
    previous = window._display_cache
    original = PageReader.query_page

    def fail(*args, **kwargs):
        raise OSError('read failed')

    monkeypatch.setattr(PageReader, 'query_page', fail)
    window.apply_list_page_size(25)
    qtbot.waitUntil(lambda: not window._list_loading)
    assert window._display_cache is previous and not previous.valid
    assert window.pagination.page_size == 500 and window.pagination.page_number == 2
    assert window.pagination.summary_label.text() == '当前 501–501'
    window.set_global_hidden(False)
    assert previous.revealed_ids == previous.ids
    window.set_global_hidden(True)
    assert not previous.revealed_ids
    window.reveal(previous.entries[0].id, True)
    assert previous.revealed_ids == previous.ids
    monkeypatch.setattr(PageReader, 'query_page', original)
    window.set_filter('pending')
    settled(qtbot, window, page=1)
    assert window._display_cache.page_size == 25


def test_resize_keeps_search_and_defers_reads_while_studying(make_window, repo, qtbot, monkeypatch):
    seed(repo, 123)
    window = make_window()
    window.search_box.setText('word')
    settled(qtbot, window, keyword='word')
    window.apply_list_page_size(25)
    settled(qtbot, window, keyword='word', page=1)
    assert len(window._display_cache.entries) == 25
    assert window.search_box.text() == 'word'
    assert len(window._display_cache.revealed_ids) == 25
    window.set_filter('study17')
    original = PageReader.query_page
    calls = []

    def read(reader, *args, **kwargs):
        calls.append(True)
        return original(reader, *args, **kwargs)

    monkeypatch.setattr(PageReader, 'query_page', read)
    tasks = list(window.study_page.tasks)
    window.apply_list_page_size(5)
    qtbot.wait(30)
    assert not calls and window.study_page.tasks == tasks
    window.set_filter('all')
    settled(qtbot, window, category='all', keyword='word', page=1)
    assert len(calls) == 1 and len(window._display_cache.entries) == 5


def test_debounce_and_early_enter_share_the_latest_query_intent(
        make_window, repo, qtbot, monkeypatch):
    seed(repo)
    calls = []
    original = PageReader.query_page

    def read(reader, category, keyword="", *args, **kwargs):
        calls.append(keyword)
        return original(reader, category, keyword, *args, **kwargs)

    monkeypatch.setattr(PageReader, "query_page", read)
    window = make_window()
    calls.clear()
    window.search_box.setFocus()
    window.search_box.setText("word-0001")
    qtbot.wait(60)
    assert calls == [] and window._search_timer.isActive()
    qtbot.keyClick(window.search_box, Qt.Key.Key_Return)
    settled(qtbot, window, keyword="word-0001", page=1)
    assert calls == ["word-0001"]
    assert window.table.hasFocus()
    assert window.table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.text == "word-0001"
    assert all(not row.hidden for row in window.model.rows)


def test_late_old_query_cannot_replace_new_results(
        make_window, repo, qtbot, monkeypatch):
    seed(repo)
    started, release = Event(), Event()
    original = PageReader.query_page

    def read(reader, category, keyword="", *args, **kwargs):
        result = original(reader, category, keyword, *args, **kwargs)
        if keyword == "word-0000":
            started.set()
            release.wait(timeout=2)
        return result

    monkeypatch.setattr(PageReader, "query_page", read)
    window = make_window()
    window.search_box.setText("word-0000")
    qtbot.waitUntil(started.is_set, timeout=2000)
    window.search_box.setText("word-0002")
    qtbot.wait(180)
    release.set()
    settled(qtbot, window, keyword="word-0002")
    qtbot.wait(30)
    assert [entry.text for entry in window._display_cache.entries] == ["word-0002"]
    assert window.search_box.text() == "word-0002"


def test_search_cache_and_eye_are_isolated_from_normal_page(
        make_window, repo, qtbot):
    ids = seed(repo)
    window = make_window()
    window.reveal(ids[0], True)
    normal = window.list_state.normal["pending"]
    assert normal.revealed_ids == {ids[0]}
    assert not window.list_state.eye_visible["pending"]
    window.search_box.setText("word-0001")
    settled(qtbot, window, keyword="word-0001")
    assert window.global_hide_button.isHidden()
    assert all(not row.hidden for row in window.model.rows)
    assert window.list_state.normal["pending"] is normal
    assert normal.revealed_ids == {ids[0]}
    window.table.select_entry(ids[1])
    window.table.setFocus()
    qtbot.keyClick(window.table, Qt.Key.Key_Space)
    window.set_global_hidden(True)
    assert all(not row.hidden for row in window.model.rows)
    assert normal.revealed_ids == {ids[0]}
    window.search_box.clear()
    settled(qtbot, window, keyword="")
    assert not window.global_hide_button.isHidden()
    assert {row.entry.id for row in window.model.rows if not row.hidden} == {ids[0]}
    assert window.table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.id == ids[1]


def test_failed_search_keeps_draft_but_export_uses_last_committed_query(
        make_window, repo, qtbot, monkeypatch, tmp_path):
    seed(repo)
    original = PageReader.query_page

    def read(reader, category, keyword="", *args, **kwargs):
        if keyword == "unavailable":
            raise RuntimeError("injected read failure")
        return original(reader, category, keyword, *args, **kwargs)

    monkeypatch.setattr(PageReader, "query_page", read)
    window = make_window()
    window.search_box.setText("word-0000")
    settled(qtbot, window, keyword="word-0000")
    old_cache = window._display_cache
    failures = []
    window.list_jobs.failure.connect(lambda *_: failures.append(True))
    notices = []
    monkeypatch.setattr(window, "show_notice", lambda *args, **kwargs: notices.append(args))
    window.search_box.setText("unavailable")
    qtbot.waitUntil(lambda: bool(failures), timeout=2000)
    assert not window._list_loading and window.table.isEnabled()
    assert window._display_cache is old_cache
    assert window.search_box.text() == "unavailable" and notices == []
    output = tmp_path / "export.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(output), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    window.export_words()
    assert [entry.text for entry in parse_entries(output.read_text(encoding="utf-8"))] == ["word-0000"]


def test_last_word_f4_selects_global_next_word_that_fills_page(
        make_window, repo, qtbot):
    ids = seed(repo, 502)
    window = make_window()
    window.table.select_entry(ids[499])
    window.table.setFocus()
    qtbot.keyClick(window.table, Qt.Key.Key_F4)
    qtbot.waitUntil(lambda: not window._list_loading and window._display_cache.total == 501,
                    timeout=5000)
    assert repo.get(ids[499]).learned
    assert window._display_cache.page_number == 1
    assert window.table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.id == ids[500]
    assert window._display_cache.entries[-1].id == ids[500]


def test_three_reorders_write_without_reloading_any_list(
        make_window, repo, qtbot, monkeypatch):
    entry = repo.save(WordEntry("first", [Sense("n.", "one"), Sense("v.", "two")],
                               [RelatedWord("child-a", [Sense("n.", "a")]),
                                RelatedWord("child-b", [Sense("n.", "b")])]))
    seed(repo, 2)
    window = make_window()
    attempted_reads = []

    def no_read(*args, **kwargs):
        attempted_reads.append((args, kwargs))
        raise AssertionError("a reorder must not reload a word list")

    monkeypatch.setattr(PageReader, "query_page", no_read)
    monkeypatch.setattr(repo, "query_page", no_read)
    monkeypatch.setattr(repo, "list_entries", no_read)
    window.move_word(entry.id, 1)
    window.move_related_word(entry.id, 0, 1)
    window.move_word_sense(entry.id, -1, 0, 1)
    qtbot.wait(30)
    assert not window._list_loading
    assert attempted_reads == []
    assert window._display_cache.entries[1].id == entry.id
    saved = repo.get(entry.id)
    assert [word.text for word in saved.related] == ["child-b", "child-a"]
    assert [sense.pos for sense in saved.senses] == ["v.", "n."]
    resident = next(value for value in window._display_cache.entries if value.id == entry.id)
    assert resident.related == saved.related and resident.senses == saved.senses


def test_normal_tab_caches_and_study_content_are_independent(
        make_window, repo, qtbot, monkeypatch):
    monkeypatch.setattr(StudyContext, "now", classmethod(
        lambda cls: StudyContext(date(2026, 11, 1), False)))
    ids = seed(repo)
    calls = []
    original = PageReader.query_page

    def read(reader, category, *args, **kwargs):
        calls.append(category)
        return original(reader, category, *args, **kwargs)

    monkeypatch.setattr(PageReader, "query_page", read)
    window = make_window()
    window.reveal(ids[0], True)
    window.set_filter("all")
    settled(qtbot, window, category="all")
    assert all(row.hidden for row in window.model.rows)
    window.reveal(ids[1], True)
    calls.clear()
    window.set_filter("pending")
    settled(qtbot, window, category="pending")
    assert calls == []
    assert {row.entry.id for row in window.model.rows if not row.hidden} == {ids[0]}
    window.set_filter("study17")
    assert window.filter_name == "study17" and window.pagination.isHidden()
    assert window.study_page.tasks
    first_task = window.study_page.tasks[0].entry
    normal_entry = next(entry for entry in window.list_state.normal["pending"].entries
                        if entry.id == first_task.id)
    assert first_task is not normal_entry
    window.set_global_hidden(False)
    assert window.list_state.eye_visible["study17"]
    assert not window.list_state.eye_visible["pending"]
    window.set_filter("pending")
    settled(qtbot, window, category="pending")
    assert {row.entry.id for row in window.model.rows if not row.hidden} == {ids[0]}


def test_search_tab_waits_for_requery_before_cycling_current_word(
        make_window, repo, qtbot):
    ids = seed(repo)
    window = make_window()
    window.search_box.setText("word")
    settled(qtbot, window, keyword="word")
    assert window.table.edit_field((ids[0], -1, 0, 3))
    editor = window.table.delegate.editor
    editor.setPlainText("updated translation")
    qtbot.keyClick(editor, Qt.Key.Key_Tab)
    qtbot.waitUntil(lambda: not window._list_loading and window.table.delegate.editor is not None,
                    timeout=3000)
    row = window.table.delegate.edit_index.data(Qt.ItemDataRole.UserRole)
    assert row.entry.id == ids[0]
    assert window.table.delegate.edit_index.column() == 1
    assert repo.get(ids[0]).senses[0].translation == "updated translation"


@pytest.mark.parametrize("action", ["filter", "page"])
def test_saving_search_editor_does_not_cancel_requested_filter_or_page(
        make_window, repo, qtbot, action):
    ids = seed(repo, 501 if action == "page" else 3)
    window = make_window()
    window.search_box.setText("word")
    settled(qtbot, window, keyword="word", page=1)
    assert window.table.edit_field((ids[0], -1, 0, 3))
    window.table.delegate.editor.setPlainText("saved before leaving")
    if action == "filter":
        assert window.set_filter("all")
        settled(qtbot, window, category="all", keyword="word")
    else:
        window.change_page(2)
        settled(qtbot, window, category="pending", keyword="word", page=2)
    # The old editor's queued 0ms flush must not replace the explicit action.
    qtbot.wait(60)
    assert not window._list_loading
    assert window._display_cache.category == ("all" if action == "filter" else "pending")
    assert window._display_cache.page_number == (1 if action == "filter" else 2)
    assert repo.get(ids[0]).senses[0].translation == "saved before leaving"


def test_clearing_search_reuses_normal_cache_with_selected_word_and_visibility(
        make_window, repo, qtbot, monkeypatch):
    ids = seed(repo)
    window = make_window()
    window.reveal(ids[0], True)
    normal = window.list_state.normal["pending"]
    window.search_box.setText("word-0001")
    settled(qtbot, window, keyword="word-0001")
    window.table.select_entry(ids[1])
    calls = []
    original = PageReader.query_page

    def read(reader, *args, **kwargs):
        calls.append((args, kwargs))
        return original(reader, *args, **kwargs)

    monkeypatch.setattr(PageReader, "query_page", read)
    window.search_box.clear()
    settled(qtbot, window, keyword="")
    qtbot.wait(30)
    assert calls == []
    assert window._display_cache is normal
    assert {row.entry.id for row in window.model.rows if not row.hidden} == {ids[0]}
    assert window.table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.id == ids[1]


def test_saving_matching_new_word_during_debounce_keeps_saved_target_and_form_focus(
        make_window, repo, qtbot):
    seed(repo, 2)
    window = make_window()
    block = window.blocks[0]
    block.word.setText("word-new")
    block.rows[0].pos.set_pos("n.")
    block.rows[0].translation.setPlainText("new definition")
    window.search_box.setFocus()
    window.search_box.setText("word")
    assert window._search_timer.isActive()
    block.word.setFocus()
    assert window._save_form()
    settled(qtbot, window, keyword="word")
    qtbot.wait(window._search_timer.interval() + 70)  # Wait past the superseded debounce deadline.
    assert not window._search_timer.isActive()
    assert window.table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.text == "word-new"
    assert window.blocks[0].word.hasFocus()
    assert window.search_box.text() == "word"


@pytest.mark.parametrize("cancel_action", ["query", "filter", "failure"])
def test_deferred_search_edit_does_not_open_after_its_intent_is_canceled(
        make_window, repo, qtbot, monkeypatch, cancel_action):
    ids = seed(repo)
    hold_next, started, release = Event(), Event(), Event()
    original = PageReader.query_page

    def read(reader, *args, **kwargs):
        result = original(reader, *args, **kwargs)
        if hold_next.is_set():
            hold_next.clear()
            started.set()
            release.wait(timeout=2)
            if cancel_action == "failure":
                raise RuntimeError("injected deferred-edit read failure")
        return result

    monkeypatch.setattr(PageReader, "query_page", read)
    window = make_window()
    window.search_box.setText("word")
    settled(qtbot, window, keyword="word")
    assert window.table.edit_field((ids[0], -1, 0, 3))
    editor = window.table.delegate.editor
    editor.setPlainText("saved before deferred navigation")
    hold_next.set()
    qtbot.keyClick(editor, Qt.Key.Key_Tab)
    qtbot.waitUntil(started.is_set, timeout=2000)
    assert window._pending_edit_target is not None
    if cancel_action == "query":
        window.search_box.setText("word-0002")
    elif cancel_action == "filter":
        assert window.set_filter("all")
    release.set()
    if cancel_action == "query":
        settled(qtbot, window, keyword="word-0002")
    elif cancel_action == "filter":
        settled(qtbot, window, category="all", keyword="word")
    else:
        qtbot.waitUntil(lambda: not window._list_loading, timeout=2000)
    qtbot.wait(30)
    assert window._pending_edit_target is None
    assert window.table.delegate.editor is None
    assert repo.get(ids[0]).senses[0].translation == "saved before deferred navigation"


def test_study_search_shortcut_focuses_search_after_real_async_all_tab_load(
        make_window, repo, qtbot, monkeypatch):
    monkeypatch.setattr(StudyContext, "now", classmethod(
        lambda cls: StudyContext(date(2026, 11, 1), False)))
    seed(repo)
    window = make_window()
    assert window.set_filter("study17")
    window.study_page.table.setFocus()
    qtbot.keyClick(window.study_page.table, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    settled(qtbot, window, category="all", keyword="")
    qtbot.waitUntil(window.search_box.hasFocus, timeout=2000)
    assert window.filter_name == "all"
    assert not window.search_box.isHidden()



def test_second_page_drag_uses_category_offset_and_keeps_first_page_unchanged(make_window, repo, qtbot):
    ids = seed(repo, 1002)
    window = make_window()
    window.change_page(2)
    settled(qtbot, window, page=2)
    window.move_word(ids[501], 0)
    assert not window._list_loading
    assert window._display_cache.page_number == 2
    assert [entry.id for entry in window._display_cache.entries[:2]] == [ids[501], ids[500]]
    assert [entry.id for entry in repo.query_page('pending', page_number=1, page_size=500).entries] == ids[:500]
    assert [entry.id for entry in repo.query_page('pending', page_number=2, page_size=500).entries[:2]] == [ids[501], ids[500]]


@pytest.mark.parametrize("new_text,expected", [("banana", []), ("apple-pie", ["apple-pie"])])
def test_study_edit_revalidates_cached_search(make_window, repo, qtbot, monkeypatch, new_text, expected):
    # These tests need a newly drawn word; afternoons deliberately draw none.
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: StudyContext(date(2026, 11, 27), False)))
    entry = repo.save(WordEntry("apple", [Sense("n.", "fruit")]))
    window = make_window()
    window.search_box.setText("apple")
    settled(qtbot, window, keyword="apple")
    window.set_filter("study17")
    table = window.study_page.table
    assert table.edit_field((entry.id, -1, 0, 1))
    table.delegate.editor.setText(new_text)
    assert table.delegate.submit()
    qtbot.waitUntil(lambda: not window._pending_entries)
    assert not window.list_state.search.valid
    window.set_filter("pending")
    settled(qtbot, window, category="pending", keyword="apple")
    assert [entry.text for entry in window._display_cache.entries] == expected
    assert window._display_cache.total == len(expected)


@pytest.mark.parametrize("selected,expected", [(0, (0, 1)), (1, (0, 3)), (2, (1, 3))])
def test_inactive_sense_location_survives_deletion(make_window, repo, qtbot, selected, expected):
    entry = repo.save(WordEntry("apple", [Sense("n.", "one"), Sense("v.", "two"), Sense("adj.", "three")]))
    window = make_window()
    window.reveal(entry.id, True)
    window.table.setCurrentIndex(window.table._entry_index(entry.id, -1, selected, 3))
    window.set_filter("all")
    settled(qtbot, window, category="all")
    window.reveal(entry.id, True)
    assert window.table.edit_field((entry.id, -1, 0, 3))
    window.table.delegate.editor.setPlainText("")
    assert window.table.delegate.submit()
    qtbot.waitUntil(lambda: not window._pending_entries)
    window.set_filter("pending")
    settled(qtbot, window, category="pending")
    index = window.table.currentIndex()
    row = index.data(Qt.ItemDataRole.UserRole)
    assert (row.sense, index.column()) == expected
    assert row.entry.id == entry.id and not row.hidden


def test_failed_page_request_preserves_committed_page_highlight(make_window, repo, qtbot, monkeypatch):
    seed(repo, 501)
    window = make_window()
    def fail(*args, **kwargs):
        raise OSError("injected page failure")
    monkeypatch.setattr(PageReader, "query_page", fail)
    qtbot.mouseClick(window.pagination.page_buttons[2], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not window._list_loading)
    assert window.pagination.page_buttons[1].property('active')
    assert window._display_cache.page_number == 1
    assert len(window._display_cache.entries) == 500
    assert window.pagination.page_buttons[2].isEnabled()


@pytest.mark.parametrize("refreshing", [False, True])
def test_form_edit_reveals_last_hidden_word_without_changing_eye(make_window, repo, qtbot, refreshing):
    entry = repo.save(WordEntry("apple", [Sense("n.", "fruit")]))
    window = make_window()
    window.list_action(entry.id, "edit")
    window.blocks[0].rows[0].translation.setPlainText("updated")
    if refreshing:
        window.refresh()
    qtbot.mouseClick(window.save_button, Qt.MouseButton.LeftButton)
    settled(qtbot, window)
    assert window.revealed == {entry.id}
    assert not window.model.rows[0].hidden
    assert window.global_hidden


def test_form_reorder_tracks_duplicate_senses_by_original_widgets(make_window, repo, qtbot):
    entry = repo.save(WordEntry("apple", [Sense("n.", "same"), Sense("n.", "same"), Sense("v.", "last")]))
    window = make_window()
    window.reveal(entry.id, True)
    window.table.setCurrentIndex(window.table._entry_index(entry.id, -1, 1, 3))
    window.reset_form(entry)
    block = window.blocks[0]
    block.rows.insert(0, block.rows.pop(1))
    assert window._save_form()
    index = window.table.currentIndex()
    assert index.data(Qt.ItemDataRole.UserRole).sense == 0
    assert index.column() == 3


def test_study_edit_can_add_an_absent_search_hit(make_window, repo, qtbot, monkeypatch):
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: StudyContext(date(2026, 11, 27), False)))
    entry = repo.save(WordEntry("banana", [Sense("n.", "fruit")]))
    window = make_window()
    window.search_box.setText("apple")
    settled(qtbot, window, keyword="apple")
    assert window._display_cache.total == 0
    window.set_filter("study17")
    table = window.study_page.table
    assert table.edit_field((entry.id, -1, 0, 1))
    table.delegate.editor.setText("apple")
    assert table.delegate.submit()
    qtbot.waitUntil(lambda: not window._pending_entries)
    window.set_filter("pending")
    settled(qtbot, window, category="pending", keyword="apple")
    assert [entry.id for entry in window._display_cache.entries] == [entry.id]


def test_background_commit_invalidates_without_querying_inactive_pages(make_window, repo, qtbot, monkeypatch):
    from vocabulary.transfer_jobs import run_repository_task
    seed(repo)
    window = make_window()
    window.set_filter("all")
    settled(qtbot, window, category="all")
    calls = []
    original = PageReader.query_page
    def read(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(PageReader, "query_page", read)
    run_repository_task(repo, window.busy_overlay, "test", "import_entries",
                        [WordEntry("new", [Sense("n.", "new")])])
    assert calls == []
    assert not window.list_state.normal["pending"].valid
    assert not window.list_state.normal["all"].valid
    window.set_filter("pending")
    settled(qtbot, window, category="pending")
    assert window._display_cache.total == 4
    assert len(calls) == 1



def test_committed_form_change_rejects_inflight_old_search(make_window, repo, qtbot, monkeypatch):
    entry = repo.save(WordEntry("apple", [Sense("n.", "fruit")]))
    window = make_window()
    started, release = Event(), Event()
    original = PageReader.query_page
    def read(reader, *args, **kwargs):
        result = original(reader, *args, **kwargs)
        if not started.is_set():
            started.set()
            release.wait(3)
        return result
    monkeypatch.setattr(PageReader, "query_page", read)
    window.search_box.setText("apple")
    qtbot.waitUntil(started.is_set)
    try:
        window.reset_form(entry)
        window.blocks[0].word.setText("banana")
        assert window._save_form()
    finally:
        release.set()
    settled(qtbot, window, keyword="apple")
    assert window._display_cache.total == 0
    assert not window._display_cache.entries
    assert repo.get(entry.id).text == "banana"


def test_import_later_failure_still_presents_committed_words(make_window, repo, qtbot, tmp_path, monkeypatch):
    from vocabulary.transfer import write_entries
    seed(repo)
    window = make_window()
    path = tmp_path / "import.json"
    write_entries(path, [WordEntry("new", [Sense("n.", "new")])])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: errors.append(a[-1]))
    def fail(*args, **kwargs):
        raise RuntimeError("later stage failed")
    monkeypatch.setattr(window, "resolve_word_conflicts", fail)
    window.import_words()
    settled(qtbot, window)
    assert errors == ["later stage failed"]
    assert window._display_cache.total == 4
    assert "new" in [entry.text for entry in window._display_cache.entries]

@pytest.mark.parametrize('category', ['pending', 'all', 'learned'])
@pytest.mark.parametrize('search', [False, True])
def test_ctrl_arrows_page_real_queries_once_and_keep_list_focus(
        make_window, repo, qtbot, monkeypatch, category, search):
    repo.import_entries([WordEntry(f'word-{number:04}', [Sense('n.', 'definition')],
                                   learned=category == 'learned') for number in range(1001)])
    window = make_window()
    window.set_filter(category)
    settled(qtbot, window, category=category)
    if search:
        window.search_box.setText('word')
        settled(qtbot, window, keyword='word')
    calls = []
    original = PageReader.query_page

    def read(self, *args, **kwargs):
        calls.append(args)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(PageReader, 'query_page', read)
    table = window.table
    table.setFocus()
    table.clearSelection()
    qtbot.keyClick(table, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
    assert not calls and table.hasFocus()
    qtbot.keyClick(table, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    settled(qtbot, window, page=2)
    assert table.hasFocus() and window.pagination.page_buttons[2].property('active')
    assert table.currentIndex().data(Qt.ItemDataRole.UserRole).entry.id == window._display_cache.entries[0].id
    assert table.verticalScrollBar().value() == 0
    assert all(row.hidden is not search for row in window.model.rows)
    assert len(calls) == 1
    QApplication.sendEvent(table, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right,
                                           Qt.KeyboardModifier.ControlModifier, '', True))
    qtbot.wait(10)
    assert window._display_cache.page_number == 2 and len(calls) == 1
    qtbot.keyClick(table, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    settled(qtbot, window, page=3)
    assert len(window._display_cache.entries) == 1
    qtbot.keyClick(table, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    assert len(calls) == 2 and window._display_cache.page_number == 3
    qtbot.keyClick(table, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
    settled(qtbot, window, page=2)
    qtbot.mouseClick(window.pagination.page_buttons[1], Qt.MouseButton.LeftButton)
    settled(qtbot, window, page=1)
    assert len(calls) == 4 and table.hasFocus()
    assert window.applied_keyword() == ('word' if search else '')


def test_ctrl_arrows_leave_inputs_buttons_and_study_page_alone(make_window, repo, qtbot):
    seed(repo, 501)
    window = make_window()
    table = window.table
    word = window._display_cache.entries[0]
    table.revealRequested.emit(word.id, True)
    assert table.edit_field((word.id, -1, 0, 3))
    editor = table.delegate.editor
    editor.setPlainText('unsaved two words')
    editor.setFocus()
    editor.moveCursor(editor.textCursor().MoveOperation.End)
    qtbot.keyClick(editor, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
    assert editor.textCursor().position() < len(editor.toPlainText())
    assert table.delegate.editor is editor and editor.toPlainText() == 'unsaved two words'
    assert repo.get(word.id).senses[0].translation == 'definition'
    table.delegate.cancel()
    for control in (window.search_box, window.blocks[0].word, window.settings_button,
                    window.pagination.page_buttons[2]):
        control.setFocus()
        assert not window.shortcuts.action_enabled('page_next', control)
        qtbot.keyClick(control, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
        assert window._display_cache.page_number == 1
    window.set_filter('study17')
    window.study_page.table.setFocus()
    assert not window.shortcuts.action_enabled('page_next', window.study_page.table)
    qtbot.keyClick(window.study_page.table, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    assert window.filter_name == 'study17' and window.pagination.isHidden()

@pytest.mark.parametrize('failure', [False, True])
def test_ctrl_paging_never_transfers_focus_to_form_during_loading(
        make_window, repo, qtbot, monkeypatch, failure):
    seed(repo, 501)
    window = make_window()
    window.table.setFocus()
    started, release = Event(), Event()
    original = PageReader.query_page

    def read(self, *args, **kwargs):
        started.set()
        release.wait(timeout=3)
        if failure:
            raise OSError('injected page failure')
        return original(self, *args, **kwargs)

    monkeypatch.setattr(PageReader, 'query_page', read)
    transitions = []
    def record(old, new):
        if new is not None:
            transitions.append(new)

    app = QApplication.instance()
    app.focusChanged.connect(record)
    try:
        qtbot.keyClick(window.table, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
        qtbot.waitUntil(started.is_set, timeout=2000)
        assert window._list_loading
        assert not any(window.editor_panel.isAncestorOf(widget) for widget in transitions)
        assert app.focusWidget() is window
        release.set()
        qtbot.waitUntil(lambda: not window._list_loading, timeout=3000)
        assert window._display_cache.page_number == (1 if failure else 2)
        assert window.table.hasFocus()
        assert not any(window.editor_panel.isAncestorOf(widget) for widget in transitions)
    finally:
        release.set()
        app.focusChanged.disconnect(record)


def test_search_reload_finishing_while_away_remembers_list_focus(make_window, repo, qtbot, monkeypatch):
    seed(repo)
    window = make_window()
    window.search_box.setText('word')
    settled(qtbot, window, keyword='word')
    window.table.setFocus()
    other = QWidget()
    qtbot.addWidget(other)
    release = Event()
    query = PageReader.query_page

    def blocked(self, *args, **kwargs):
        release.wait(5)
        return query(self, *args, **kwargs)

    monkeypatch.setattr(PageReader, 'query_page', blocked)
    try:
        window.request_list('pending', 'word', force=True)
        assert QApplication.focusWidget() is window
        other.show()
        other.activateWindow()
        qtbot.waitUntil(other.isActiveWindow)
    finally:
        release.set()
    settled(qtbot, window, keyword='word')
    assert other.isActiveWindow()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    assert window.table.hasFocus()


@pytest.mark.parametrize('fail', [False, True])
def test_late_page_result_does_not_steal_new_input_focus(make_window, repo, qtbot, monkeypatch, fail):
    seed(repo, 12)
    window = make_window()
    window.apply_list_page_size(5)
    settled(qtbot, window, page=1)
    entered, release = Event(), Event()
    query = PageReader.query_page

    def blocked(self, category, keyword='', page_number=1, *args, **kwargs):
        if page_number == 2:
            entered.set()
            release.wait(5)
            if fail:
                raise OSError('query failed')
        return query(self, category, keyword, page_number, *args, **kwargs)

    monkeypatch.setattr(PageReader, 'query_page', blocked)
    window.table.setFocus()
    try:
        qtbot.mouseClick(window.pagination.page_buttons[2], Qt.MouseButton.LeftButton)
        qtbot.waitUntil(entered.is_set)
        field = window.blocks[0].word
        qtbot.mouseClick(field, Qt.MouseButton.LeftButton)
        qtbot.wait(1)
        field.setText('keep editing')
        window._baseline = window.form_value()
        field.setSelection(0, 4)
    finally:
        release.set()
    settled(qtbot, window, page=1 if fail else 2)
    assert field.hasFocus() and field.selectedText() == 'keep'
