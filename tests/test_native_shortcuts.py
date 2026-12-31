import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from vocabulary.native_shortcuts import WindowHotkeys
from vocabulary.domain import RelatedWord, Sense, WordEntry
from vocabulary.word_clipboard import decode


class KeyboardStub:
    def __init__(self, window):
        self.window = window
        self.installed = 0
        self.removed = []
        self.foreign = False

    def foreground(self):
        return -1 if self.foreign else int(self.window.winId())

    def modifiers(self):
        return 0

    def install(self, callback):
        self.installed += 1
        return self.installed

    def uninstall(self, handle):
        self.removed.append(handle)


@pytest.fixture
def native(window, monkeypatch):
    api = KeyboardStub(window)
    bridge = WindowHotkeys(window.shortcuts, api=api)
    monkeypatch.setattr(window.shortcuts, "native", bridge)
    yield bridge, api
    bridge.close()


@pytest.mark.parametrize("field_name", ["word", "pos", "translation"])
@pytest.mark.parametrize("action", ["add_sense", "add_related"])
def test_native_chord_reaches_form_before_ime_and_fires_once(window, qtbot, native, field_name, action):
    bridge, api = native
    block = window.blocks[0]
    field = block.word if field_name == "word" else getattr(block.rows[0], field_name)
    field.setFocus()
    bridge.refresh()
    assert bridge.handle and bridge.active()
    key = ord("J") if action == "add_sense" else ord("N")
    assert not bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(key, True)
    assert bridge.dispatch_key(key, True)  # Held keys must not repeat structural changes.
    assert bridge.dispatch_key(key, False)
    assert not bridge.dispatch_key(0xA2, False)
    qtbot.wait(20)
    assert len(block.rows) == (2 if action == "add_sense" else 1)
    assert len(window.blocks) == (2 if action == "add_related" else 1)


def test_native_form_f1_fires_once_and_leaves_list_handling_available(window, qtbot, native):
    bridge, _ = native
    window.blocks[0].word.setFocus()
    bridge.refresh()
    before = window.star_button.isChecked()
    assert bridge.dispatch_key(0x70, True)
    assert bridge.dispatch_key(0x70, True)
    assert bridge.dispatch_key(0x70, False)
    qtbot.wait(20)
    assert window.star_button.isChecked() != before
    window.table.setFocus()
    assert not bridge.dispatch_key(0x70, True)
    assert not bridge.dispatch_key(0x70, False)


def test_native_speech_uses_draft_once_and_rechecks_focus(window, qtbot, native, monkeypatch):
    spoken = []
    monkeypatch.setattr(window.speech, "speak", spoken.append)
    window.shortcuts.update(dict(window.shortcuts.values, speak="Ctrl+R"))
    block = window.blocks[0]
    block.word.setText("uncommitted")
    block.rows[0].translation.setFocus()
    bridge, _ = native
    bridge.refresh()
    for change_focus in (False, True):
        bridge.dispatch_key(0xA2, True)
        assert bridge.dispatch_key(ord("R"), True)
        assert bridge.dispatch_key(ord("R"), True)
        assert bridge.dispatch_key(ord("R"), False)
        bridge.dispatch_key(0xA2, False)
        if change_focus:
            window.search_box.setFocus()
        qtbot.wait(10)
        assert spoken == ["uncommitted"]


def test_native_alt_speech_uses_current_order_once(window, qtbot, native, monkeypatch):
    spoken = []
    monkeypatch.setattr(window.speech, "speak", spoken.append)
    window.reset_form(WordEntry("main", [Sense("n.", "")], [
        RelatedWord(f"child{i}", [Sense("n.", "")]) for i in range(11)]))
    window.blocks[-1].word.setFocus()
    bridge, _ = native
    bridge.refresh()
    bridge.dispatch_key(0xA4, True)
    for key in "JQWERTYUIOP":
        assert bridge.dispatch_key(ord(key), True)
        assert bridge.dispatch_key(ord(key), True)
        assert bridge.dispatch_key(ord(key), False)
    bridge.dispatch_key(0xA4, False)
    bridge.dispatch_key(0xA0, True)
    assert not bridge.dispatch_key(0x70, True)
    assert not bridge.dispatch_key(0x70, False)
    bridge.dispatch_key(0xA0, False)
    qtbot.wait(20)
    assert spoken == ["main", *[f"child{i}" for i in range(10)]]


def test_native_list_important_chord_and_f1_share_scope(window, repo, qtbot, native):
    entry = repo.save(WordEntry('saved', [Sense('n.', 'meaning')]))
    window.refresh()
    window.table.select_entry(entry.id)
    window.table.setFocus()
    draft = window.form_value()
    bridge, _ = native
    bridge.refresh()
    for modifier, key, expected in ((0xA2, ord('I'), False), (None, 0x70, True)):
        if modifier is not None:
            bridge.dispatch_key(modifier, True)
        assert bridge.dispatch_key(key, True)
        assert bridge.dispatch_key(key, True)
        assert bridge.dispatch_key(key, False)
        if modifier is not None:
            bridge.dispatch_key(modifier, False)
        qtbot.wait(20)
        assert repo.get(entry.id).important == expected
        assert window.form_value() == draft
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord('I'), True)
    window.search_box.setFocus()
    bridge.dispatch_key(ord('I'), False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(20)
    assert repo.get(entry.id).important


def test_native_chords_release_for_foreign_window_and_suspended_recorder(window, native):
    bridge, api = native
    bridge.refresh()
    assert bridge.handle
    api.foreign = True
    assert not bridge.dispatch_key(0xA2, True)
    assert not bridge.dispatch_key(ord("J"), True)
    bridge.refresh()
    assert bridge.handle is None and api.removed
    api.foreign = False
    bridge.refresh()
    assert bridge.handle
    window.shortcuts.set_suspended(True)
    assert bridge.handle is None
    assert not bridge.dispatch_key(ord("J"), True)
    window.shortcuts.set_suspended(False)
    assert bridge.handle


def test_native_chords_follow_saved_remapping_and_leave_editing_keys_alone(window, qtbot, native):
    window.blocks[0].word.setFocus()
    bridge, api = native
    window.shortcuts.update(dict(window.shortcuts.values, add_sense="Alt+H"))
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert not bridge.dispatch_key(ord("J"), True)
    assert not bridge.dispatch_key(ord("A"), True)
    bridge.dispatch_key(0xA2, False)
    bridge.dispatch_key(0xA4, True)
    assert bridge.dispatch_key(ord("H"), True)
    bridge.dispatch_key(ord("H"), False)
    bridge.dispatch_key(0xA4, False)
    qtbot.wait(20)
    assert len(window.blocks[0].rows) == 2


@pytest.mark.parametrize("key", ["N", "M", "J", "K", "I"])
def test_native_form_shortcuts_outside_form_are_not_consumed(window, qtbot, native, key):
    bridge, _ = native
    window.search_box.setFocus()
    before = window.form_value()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert not bridge.dispatch_key(ord(key), True)
    bridge.dispatch_key(ord(key), False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(10)
    assert window.form_value() == before and window.search_box.hasFocus()


@pytest.mark.parametrize("key", ["N", "J", "I"])
def test_queued_native_form_shortcut_is_discarded_after_focus_leaves_form(window, qtbot, native, key):
    bridge, _ = native
    window.blocks[0].word.setFocus()
    bridge.refresh()
    before = window.form_value()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord(key), True)
    window.search_box.setFocus()
    bridge.dispatch_key(ord(key), False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(10)
    assert window.form_value() == before and window.search_box.hasFocus()


def test_queued_native_chord_is_discarded_after_configuration_changes(window, qtbot, native):
    window.blocks[0].word.setFocus()
    bridge, api = native
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord("J"), True)
    window.shortcuts.update(dict(window.shortcuts.values, add_sense="Alt+H"))
    qtbot.wait(20)
    assert len(window.blocks[0].rows) == 1


def test_native_alt_digits_switch_tabs_before_ime(window, qtbot, native):
    bridge, api = native
    for number, page in [(2, "all"), (3, "learned"), (4, "study17"), (1, "pending")]:
        window.setFocus()
        bridge.refresh()
        bridge.dispatch_key(0xA4, True)
        assert bridge.dispatch_key(ord(str(number)), True)
        assert bridge.dispatch_key(ord(str(number)), False)
        bridge.dispatch_key(0xA4, False)
        qtbot.wait(20)
        assert window.filter_name == page


@pytest.mark.parametrize("digit", [ord("1"), 0x61], ids=["top-row", "numpad"])
def test_native_copy_digits_are_scoped_and_dispatched_once(window, qtbot, native, monkeypatch, digit):
    window.reset_form(WordEntry("draft", [Sense("n.", "")]))
    bridge, api = native
    calls = []
    copy = window.copy_whole_word
    monkeypatch.setattr(window, "copy_whole_word", lambda *args: (calls.append(args), copy(*args)))
    window.blocks[0].word.setFocus()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(digit, True)
    assert bridge.dispatch_key(digit, True)
    assert bridge.dispatch_key(digit, False)
    qtbot.waitUntil(lambda: len(calls) == 1)
    assert decode(QApplication.clipboard().text()).text == "draft"
    window.search_box.setFocus()
    assert not bridge.dispatch_key(digit, True)
    bridge.dispatch_key(0xA2, False)
    assert window.filter_name == "pending"


def test_native_clear_copied_words_preserves_new_clipboard_content(window, qtbot, native):
    bridge, _ = native
    window.search_box.setFocus()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    for replaced in (False, True):
        window.copy_whole_word(RelatedWord("pot", [Sense("n.", "锅")]))
        assert bridge.dispatch_key(ord("Q"), True)
        assert bridge.dispatch_key(ord("Q"), False)
        if replaced:
            QApplication.clipboard().setText("ordinary")
        qtbot.wait(20)
        assert QApplication.clipboard().text() == ("ordinary" if replaced else "")
        assert not window.pagination.copied_words.text()
    bridge.dispatch_key(0xA2, False)


def test_native_visibility_shortcut_fires_once_and_follows_remapping(window, qtbot, native):
    bridge, api = native
    window.blocks[0].word.setFocus()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord("O"), True)
    assert bridge.dispatch_key(ord("O"), True)
    bridge.dispatch_key(ord("O"), False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(20)
    assert not window.global_hidden
    window.shortcuts.update(dict(window.shortcuts.values, toggle_visibility="Alt+D"))
    bridge.dispatch_key(0xA2, True)
    assert not bridge.dispatch_key(ord("O"), True)
    bridge.dispatch_key(0xA2, False)
    bridge.dispatch_key(0xA4, True)
    assert bridge.dispatch_key(ord("D"), True)
    bridge.dispatch_key(ord("D"), False)
    bridge.dispatch_key(0xA4, False)
    qtbot.wait(20)
    assert window.global_hidden


def test_native_vertical_navigation_repeats_and_preserves_draft(window, qtbot, native):
    window.reset_form(WordEntry('main', [Sense('n.', 'first'), Sense('v.', 'second')],
                               [RelatedWord('child', [Sense('n.', 'third')])]))
    qtbot.wait(10)
    fields = [row.translation for block in window.blocks for row in block.rows]
    fields[0].setFocus()
    draft = window.form_value()
    bridge, _ = native
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord('S'), True)
    assert bridge.dispatch_key(ord('S'), True)
    qtbot.waitUntil(fields[-1].hasFocus)
    bridge.dispatch_key(ord('S'), False)
    assert bridge.dispatch_key(ord('W'), True)
    qtbot.waitUntil(fields[1].hasFocus)
    bridge.dispatch_key(ord('W'), False)
    bridge.dispatch_key(0xA2, False)
    assert window.form_value() == draft


def test_native_edit_shortcut_loads_selected_word_once(window, repo, qtbot, native, monkeypatch):
    entry = repo.save(WordEntry('edit', [Sense('n.', '编辑')]))
    window.refresh()
    window.table.setCurrentIndex(window.model.index(0, 1))
    window.table.setFocus()
    calls = []
    original = window.list_action
    monkeypatch.setattr(window, 'list_action', lambda *args: (calls.append(args), original(*args)))
    bridge, api = native
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord('E'), True)
    assert bridge.dispatch_key(ord('E'), True)
    bridge.dispatch_key(ord('E'), False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(20)
    assert calls == [(entry.id, 'edit')]
    assert window.edit_id == entry.id and window.blocks[0].word.hasFocus()


@pytest.mark.parametrize("page", ["pending", "study17"])
def test_native_search_shortcut_focuses_search(window, qtbot, native, page):
    assert window.set_filter(page)
    source = window.blocks[0].word if page == "pending" else window.current_table()
    source.setFocus()
    bridge, _ = native
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord("F"), True)
    assert bridge.dispatch_key(ord("F"), False)
    bridge.dispatch_key(0xA2, False)

    qtbot.waitUntil(window.search_box.hasFocus)
    assert window.filter_name == ("all" if page == "study17" else page)


def test_native_delete_shortcut_targets_focused_definition(window, qtbot, native, monkeypatch):
    block = window.blocks[0]
    block.add_sense()
    block.add_sense()
    qtbot.wait(20)
    rows = list(block.rows)
    rows[0].translation.setFocus()
    bridge, api = native
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord("K"), True)
    bridge.dispatch_key(ord("K"), False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(20)
    assert block.rows == rows[1:]


@pytest.mark.parametrize("action", ["add", "remove"])
def test_native_related_actions_follow_focused_middle_word(window, qtbot, native, monkeypatch, action):
    window.reset_form(WordEntry("main", [Sense("n.", "main")],
                               [RelatedWord(name, [Sense("n.", name)]) for name in ("a", "b", "c")]))
    qtbot.wait(10)
    source = window.blocks[2].rows[0].translation
    source.setFocus()
    monkeypatch.setattr("vocabulary.window.confirm_remove", lambda *args: True)
    bridge, api = native
    bridge.refresh()
    key = ord("N" if action == "add" else "M")
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(key, True)
    assert bridge.dispatch_key(key, True)
    bridge.dispatch_key(key, False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(10)
    assert [block.word.text() for block in window.blocks] == (
        ["main", "a", "b", "", "c"] if action == "add" else ["main", "a", "c"])



def test_native_alt_arrows_share_navigation_and_section_actions(window, native, qtbot):
    bridge, _ = native
    window.search_box.setFocus()
    def chord(key):
        bridge.refresh()
        assert not bridge.dispatch_key(0xA4, True)
        assert bridge.dispatch_key(key, True)
        assert bridge.dispatch_key(key, True)
        qtbot.wait(10)
        bridge.dispatch_key(key, False)
        bridge.dispatch_key(0xA4, False)
    chord(0x27)
    assert window.filter_name == 'all' and window.table.hasFocus()
    chord(0x28)
    assert window.form_collapsed and window.table.hasFocus()
    chord(0x26)
    assert not window.form_collapsed and window.blocks[0].word.hasFocus()
    chord(0x25)
    assert window.filter_name == 'pending' and window.table.hasFocus()

def test_native_ctrl_paging_fires_once_and_rechecks_focus(window, repo, qtbot, native):
    repo.import_entries([WordEntry(f'word-{i}', [Sense('n.', 'meaning')]) for i in range(1001)])
    window.refresh()
    window.table.setFocus()
    bridge, _ = native
    bridge.refresh()
    assert not bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(0x27, True)
    assert bridge.dispatch_key(0x27, True)
    assert bridge.dispatch_key(0x27, False)
    assert not bridge.dispatch_key(0xA2, False)
    qtbot.wait(20)
    assert window._display_cache.page_number == 2 and window.table.hasFocus()
    QApplication.sendEvent(window.table, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right,
                                                  Qt.KeyboardModifier.ControlModifier, '', True))
    assert window._display_cache.page_number == 2
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(0x25, True)
    window.search_box.setFocus()
    bridge.dispatch_key(0x25, False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(20)
    assert window._display_cache.page_number == 2
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert not bridge.dispatch_key(0x27, True)
    bridge.dispatch_key(0xA2, False)
    window.table.edit_field((window._display_cache.entries[0].id, -1, 0, 1))
    editor = window.table.delegate.editor
    editor.setText('unsaved name')
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert not bridge.dispatch_key(0x25, True)
    assert not bridge.dispatch_key(0x27, True)
    bridge.dispatch_key(0xA2, False)
    assert window._display_cache.page_number == 2 and editor.hasFocus()


def test_native_region_switch_maps_tab_and_rechecks_scope(window, qtbot, native):
    bridge, _ = native
    window.blocks[0].phonetic.setFocus()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(0x09, True)
    assert bridge.dispatch_key(0x09, True)
    assert bridge.dispatch_key(0x09, False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(10)
    assert window.table.hasFocus()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(0x09, True)
    bridge.dispatch_key(0x09, False)
    bridge.dispatch_key(0xA2, False)
    window.activate_filter('study17')
    qtbot.wait(10)
    assert window.study_page.table.hasFocus()


def test_native_study_timer_chord_fires_once_and_rechecks_page(window, repo, qtbot, native, monkeypatch):
    from datetime import date
    from vocabulary.learning import StudyContext
    repo.save(WordEntry('study', [Sense('n.', 'meaning')]))
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: StudyContext(date(2026, 12, 1), False)))
    window.set_filter('study17')
    window.study_page.table.setFocus()
    bridge, _ = native
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord('P'), True)
    assert bridge.dispatch_key(ord('P'), True)
    bridge.dispatch_key(ord('P'), False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(10)
    assert window.study_page.timer.running
    window.study_page.toggle_timer()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(ord('P'), True)
    bridge.dispatch_key(ord('P'), False)
    bridge.dispatch_key(0xA2, False)
    window.set_filter('pending')
    qtbot.wait(10)
    assert not window.study_page.timer.running


def test_native_save_only_saves_focused_form_and_rechecks_late_focus(window, repo, qtbot, native):
    window.reset_form(WordEntry('draft', [Sense('n.', 'meaning')]))
    field = window.blocks[0].word
    bridge, _ = native
    window.table.setFocus()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert not bridge.dispatch_key(0x0D, True)
    bridge.dispatch_key(0xA2, False)
    field.setFocus()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(0x0D, True)
    bridge.dispatch_key(0x0D, False)
    bridge.dispatch_key(0xA2, False)
    window.table.setFocus()
    qtbot.wait(10)
    assert repo.list_entries() == [] and field.text() == 'draft'
    field.setFocus()
    bridge.refresh()
    bridge.dispatch_key(0xA2, True)
    assert bridge.dispatch_key(0x0D, True)
    bridge.dispatch_key(0x0D, False)
    bridge.dispatch_key(0xA2, False)
    qtbot.wait(10)
    assert [entry.text for entry in repo.list_entries()] == ['draft']
