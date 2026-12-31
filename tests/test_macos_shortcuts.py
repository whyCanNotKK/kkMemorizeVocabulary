"""AppKit must consume Option speech before Qt or the input method sees it."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from vocabulary.domain import DEFAULT_SHORTCUTS, RelatedWord, Sense, WordEntry
from vocabulary.macos_shortcuts import MacSpeechMonitor


OPTION = 1 << 19
LETTERS = "JQWERTYUIOP"
CODES = (38, 12, 13, 14, 15, 17, 16, 32, 34, 31, 35)


class LocalEvents:
    def __init__(self):
        self.handler = None

    def addLocalMonitorForEventsMatchingMask_handler_(self, mask, handler):
        assert mask == 1 << 10 and self.handler is None
        self.handler = handler
        return self

    def removeMonitor_(self, token):
        assert token is self and self.handler is not None
        self.handler = None


def key(letter, flags=OPTION, repeat=False, code=None):
    return SimpleNamespace(modifierFlags=lambda: flags, isARepeat=lambda: repeat,
                           charactersIgnoringModifiers=lambda: letter, keyCode=lambda: code)


@pytest.fixture
def monitor(window, monkeypatch):
    events = LocalEvents()
    appkit = SimpleNamespace(NSEvent=events, NSEventMaskKeyDown=1 << 10,
                             NSEventModifierFlagDeviceIndependentFlagsMask=0xffff0000,
                             NSEventModifierFlagCapsLock=1 << 16, NSEventModifierFlagOption=OPTION)
    bridge = MacSpeechMonitor(window.shortcuts, appkit)
    spoken = []
    monkeypatch.setattr(window.speech, "speak", spoken.append)
    yield bridge, events, spoken
    bridge.close()


def example():
    return WordEntry("main", [Sense("n.", "meaning")], [
        RelatedWord(f"word{i}", [Sense("n.", "")]) for i in range(10)], phonetic="draft")


def test_option_consumed_before_input_with_selection(window, monitor, qtbot):
    _, events, spoken = monitor
    window.reset_form(example())
    block = window.blocks[0]
    for field in (block.word, block.phonetic, block.rows[0].translation, window.blocks[1].word):
        field.setFocus()
        qtbot.wait(5)
        field.selectAll()
        selection = field.selectedText if hasattr(field, "selectedText") else lambda: field.textCursor().selectedText()
        before = selection()
        assert before
        spoken.clear()
        for letter, code in zip(LETTERS, CODES):
            # Only a nil result stops AppKit from starting input or accent composition.
            assert events.handler(key(letter.lower(), code=code)) is None
            assert events.handler(key(letter.lower(), code=code, repeat=True)) is None
        assert spoken == ["main"] + [f"word{i}" for i in range(10)]
        assert field.hasFocus() and selection() == before


def test_inline_draft_and_disabled_contexts(window, monitor, repo, qtbot):
    _, events, spoken = monitor
    entry = repo.save(example())
    window.refresh()
    window.table.set_entry_revealed(entry.id, True)
    assert window.table.edit_field((entry.id, 0, 0, 1))
    editor = window.table.delegate.editor
    editor.setText("draft")
    editor.phonetic.setText("draft")
    editor.phonetic.setFocus()
    qtbot.wait(10)
    editor.phonetic.setSelection(1, 2)
    assert editor.phonetic.selectedText() == "ra"
    for code in CODES:
        assert events.handler(key("", code=code)) is None
    assert spoken == ["main", "draft"] + [f"word{i}" for i in range(1, 10)]
    assert editor.phonetic.hasFocus() and editor.phonetic.selectedText() == "ra"
    assert repo.get(entry.id) == entry
    spoken.clear()
    window._list_loading = True
    assert events.handler(key("j")) is None
    window._list_loading = False
    window.search_box.setFocus()
    for letter in LETTERS:
        assert events.handler(key(letter)) is None
    assert not spoken


def test_only_active_option_speech_chords_are_consumed(window, monitor, qtbot):
    bridge, events, spoken = monitor
    window.blocks[0].word.setText("main")
    window.blocks[0].word.setFocus()
    for flags in (0, 1 << 20, OPTION | (1 << 17), OPTION | (1 << 18), OPTION | (1 << 20)):
        event = key("j", flags=flags)
        assert events.handler(event) is event
    for event in (key("x"), key("1"), key("a", code=12)):
        assert events.handler(event) is event
    assert events.handler(key("q")) is None  # No related word.
    assert not spoken
    window.shortcuts.update(dict(window.shortcuts.values, speak="Alt+H"))
    old = key("j")
    assert events.handler(old) is old
    assert events.handler(key("h")) is None
    window.shortcuts.update(DEFAULT_SHORTCUTS)
    assert events.handler(key("J", flags=OPTION | (1 << 16) | 32)) is None
    assert spoken == ["main", "main"]
    window.shortcuts.set_suspended(True)
    assert events.handler(old) is old
    window.shortcuts.set_suspended(False)
    other = QDialog(window)
    qtbot.addWidget(other)
    other.show()
    other.activateWindow()
    qtbot.waitUntil(other.isActiveWindow)
    assert events.handler(old) is old
    assert spoken == ["main", "main"]
    bridge.close()
    assert events.handler is None


def test_cocoa_dispatch_before_input(window, monkeypatch):
    if QApplication.platformName() != "cocoa":
        pytest.skip("Requires macOS Qt Cocoa and AppKit")
    import AppKit

    spoken = []
    monkeypatch.setattr(window.speech, "speak", spoken.append)
    window.reset_form(example())
    field = window.blocks[0].word
    field.setFocus()
    field.selectAll()
    app = AppKit.NSApplication.sharedApplication()
    make_event = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_
    for letter, code, symbol in zip(LETTERS, CODES, "∆œ∑´®†¥¨ˆøπ"):
        event = make_event(AppKit.NSEventTypeKeyDown, (0, 0), OPTION, 0, app.keyWindow().windowNumber(),
                           None, "" if letter in "EUI" else symbol, letter.lower(), False, code)
        app.sendEvent_(event)
    assert spoken == ["main"] + [f"word{i}" for i in range(10)]
    assert field.selectedText() == "main"
    # A dead key must not leave an accent pending for the next normal letter.
    for letter, code in (("e", 14), ("u", 32), ("i", 34)):
        field.setText("main")
        field.setCursorPosition(4)
        for flags, text, raw, keycode in ((OPTION, "", letter, code), (0, "e", "e", 14)):
            app.sendEvent_(make_event(AppKit.NSEventTypeKeyDown, (0, 0), flags, 0, app.keyWindow().windowNumber(),
                                      None, text, raw, False, keycode))
        assert field.text() == "maine"
    assert spoken[-3:] == ["word2", "word6", "word7"]
