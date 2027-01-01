from datetime import date
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QLocale, QObject, Qt, Signal
from PySide6.QtGui import QHelpEvent, QKeyEvent, QKeySequence
from PySide6.QtWidgets import QApplication, QToolTip

from vocabulary import macos_speech, shortcuts, speech
from vocabulary.speech import _english_engine
from vocabulary.domain import DEFAULT_SHORTCUTS, RELATED_SPEECH_KEYS, RelatedWord, Sense, ValidationError, WordEntry
from vocabulary.learning import StudyContext
from vocabulary.storage import Repository
from vocabulary.study_transfer import parse_study_backup, serialize_study_backup
from vocabulary.transfer import parse_entries, serialize_entries


class Engine(QObject):
    errorOccurred = Signal(int, str)

    def __init__(self):
        super().__init__()
        self.events = []

    def say(self, text):
        self.events.append(text)

    def stop(self):
        self.events.append(None)

    @property
    def words(self):
        return [text for text in self.events if text is not None]


@pytest.fixture
def engine(monkeypatch):
    value = Engine()
    monkeypatch.setattr(speech, "_english_engine", lambda: value)
    return value


@pytest.mark.parametrize("backends, expected", [
    ({"winrt": ["zh_CN", "en_GB"], "sapi": ["zh_CN", "en_US"]}, ("sapi", "en_US")),
    ({"winrt": ["zh_CN"], "sapi": ["en_AU"]}, ("sapi", "en_AU")),
    ({"mock": ["en_US"], "winrt": ["zh_CN"], "sapi": []}, None),
    ({"broken": ["en_US"], "other": ["en_GB"]}, ("other", "en_GB")),
    ({"empty": ["en_US"], "wrong": ["en_US"]}, None),
])
def test_select_verified_english_voice_across_engines(monkeypatch, backends, expected):
    class SpeechStub:
        class State:
            Ready, Error = range(2)

        @staticmethod
        def availableEngines():
            return list(backends)

        def __init__(self, name):
            self.name = name

        def state(self):
            return self.State.Error if self.name == "broken" else self.State.Ready

        def availableLocales(self):
            return [QLocale(code) for code in backends[self.name]]

        def setLocale(self, locale):
            self.current = locale

        def availableVoices(self):
            return [] if self.name == "empty" else [self]

        def locale(self):
            return QLocale("zh_CN") if self.name == "wrong" else self.current

        def setVoice(self, voice):
            self.selected = voice

        def voice(self):
            return self.selected

    monkeypatch.setattr(speech, "QTextToSpeech", SpeechStub)
    selected = _english_engine()
    assert ((selected.name, selected.locale().name()) if selected else None) == expected


def test_speech_replaces_previous_and_reports_errors(window, engine, monkeypatch):
    monkeypatch.setattr(speech, "sys", SimpleNamespace(platform="win32"))
    window.speech.speak("  ice cream  ")
    window.speech.speak("apple")
    assert engine.events == ["ice cream", None, "apple"]
    engine.errorOccurred.emit(1, "audio error")
    assert "朗读失败" in window.toast.label.text()
    monkeypatch.setattr(speech, "_english_engine", lambda: None)
    window.speech.speak("apple")
    assert "安装英语语音" in window.toast.label.text()
    window.blocks[0].speak_button.click()
    assert "输入单词拼写" in window.toast.label.text()
    assert engine.words == ["ice cream", "apple"]


def shortcut(qtbot, chord=DEFAULT_SHORTCUTS["speak"]):
    key = QKeySequence.fromString(chord, QKeySequence.PortableText)[0]
    qtbot.keyClick(QApplication.focusWidget(), key.key(), key.keyboardModifiers())


def speaker(table, entry, owner=-1):
    index = table._entry_index(entry.id, owner, column=table.action_column)
    rect = table.visualRect(index)
    actions = dict(table.action_rects(rect, index.data(Qt.ItemDataRole.UserRole)))
    assert list(actions).index("speak") == int("drag" in actions)
    assert all(rect.contains(target) for target in actions.values())
    assert all(actions["speak"].right() < target.left()
               for name, target in actions.items() if name not in ("drag", "speak"))
    if owner >= 0:
        assert list(actions) == ["speak"]
    return actions["speak"].center()


def save_example(repo, learned=False):
    return repo.save(WordEntry("run", [Sense("v.", "跑")],
                               [RelatedWord("running", [Sense("n.", "跑步"), Sense("adj.", "流动的")])],
                               learned=learned))


@pytest.mark.parametrize("page", ["pending", "all", "learned", "study17"])
def test_speakers_hidden_related_and_search(window, repo, qtbot, monkeypatch, engine, page):
    repo.set_study_auto_speak_trigger("reveal")
    monkeypatch.setattr(StudyContext, "now", classmethod(lambda cls: StudyContext(date(2026, 11, 6), False)))
    window.resize(window.minimumSize())
    entry = save_example(repo, page == "learned")
    window.set_filter(page)
    window.refresh()
    table = window.current_table()
    table.select_entry(entry.id)
    table.setFocus()
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=speaker(table, entry))
    shortcut(qtbot)
    assert table.model().rows[0].hidden and engine.words == ["run", "run"]
    shortcut(qtbot, "Alt+Q")
    assert table.model().rows[0].hidden and engine.words[-1] == "running"
    engine.events.clear()
    if page == "study17":
        assert not window.study_page.timer.running
        qtbot.keyClicks(table, "vr")
        assert table.study_input.position == 1
    else:
        window.search_box.setFocus()
        window.search_box.setText("running")
        shortcut(qtbot)
        assert not engine.words
        table.setFocus()
    point = speaker(table, entry, 0)
    assert point.x() == speaker(table, entry).x()
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert table.currentIndex().data(Qt.ItemDataRole.UserRole).owner == -1
    if page == "study17":
        assert table.study_input.position == 1
    table.setCurrentIndex(table._entry_index(entry.id, 0, 1, 3))
    shortcut(qtbot)
    shortcut(qtbot, "Alt+Q")
    assert engine.words == (["run"] if page == "study17" else []) + ["running", "run", "running"]
    extra = table._entry_index(entry.id, 0, 1, table.action_column)
    assert not table.action_rects(table.visualRect(extra))
    assert repo.get(entry.id) == entry


def test_inline_speech_uses_draft_and_keeps_caret(window, repo, qtbot, engine):
    entry = save_example(repo)
    window.refresh()
    table = window.table
    table.set_entry_revealed(entry.id, True)
    assert table.edit_field((entry.id, 0, 0, 1))
    editor = table.delegate.editor
    editor.setText("runner")
    editor.phonetic.setText("draft")
    editor.phonetic.setFocus()
    qtbot.wait(10)
    editor.phonetic.setSelection(1, 2)
    shortcut(qtbot)
    shortcut(qtbot, "Alt+Q")
    for owner in (0, -1):
        qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=speaker(table, entry, owner))
        qtbot.wait(10)
        assert table.delegate.editor is editor and editor.phonetic.hasFocus()
        assert editor.phonetic.selectedText() == "ra"
    assert engine.words == ["run", "runner", "runner", "run"]
    assert repo.get(entry.id) == entry


@pytest.mark.parametrize("editing", [False, True])
def test_form_speaker_geometry_and_remapping(window, repo, qtbot, engine, editing):
    entry = save_example(repo)
    window.refresh()
    window.resize(window.minimumSize())
    if editing:
        window.reset_form(entry)
    else:
        window.add_related()
    main, child = window.blocks
    main.word.setText("  apple  ")
    child.word.setText("apples")
    qtbot.wait(20)
    for block in (main, child):
        button = block.speak_button
        assert not button.icon().isNull() and button.focusPolicy() == Qt.FocusPolicy.NoFocus
        row = block.rows[0]
        assert row.drag_handle.geometry().right() < button.x() < row.copy_button.x()
        assert block.rows[0].translation.width() > 80
    assert main.rows[0].translation.width() == child.rows[0].translation.width()
    field = child.rows[0].translation
    field.setFocus()
    draft = window.form_value()
    qtbot.mouseClick(main.speak_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(child.speak_button, Qt.MouseButton.LeftButton)
    assert field.hasFocus()
    shortcut(qtbot)
    with pytest.raises(ValidationError):
        window.shortcuts.update(dict(window.shortcuts.values, speak=window.shortcuts.values["save"]))
    window.shortcuts.update(dict(window.shortcuts.values, speak="Alt+H"))
    assert repo.shortcuts()["speak"] == "Alt+H"
    assert DEFAULT_SHORTCUTS["speak"] not in window.shortcuts.active_bindings
    shortcut(qtbot, "Alt+H")
    assert engine.words == ["apple", "apples", "apple", "apple"]
    assert window.form_value() == draft and field.hasFocus()
    tip = "朗读主词 · " + window.shortcuts.labels()["speak"]
    assert main.speak_button.toolTip() == tip
    assert child.speak_button.toolTip().endswith(shortcuts.display_shortcut("Alt+Q"))
    table = window.table
    point = speaker(table, entry)
    QApplication.sendEvent(table.viewport(), QHelpEvent(
        QEvent.Type.ToolTip, point, table.viewport().mapToGlobal(point)))
    assert QToolTip.text() == tip
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert field.hasFocus() and engine.words[-1] == "run"
    assert repo.get(entry.id) == entry


def test_existing_custom_binding_takes_priority(repo):
    with repo.connection:
        repo.connection.execute("DELETE FROM settings WHERE key='speak'")
    repo.write_shortcuts({"save": DEFAULT_SHORTCUTS["speak"]})
    reopened = Repository(repo.path)
    try:
        keys = reopened.shortcuts()
        assert keys["save"] == DEFAULT_SHORTCUTS["speak"]
        assert keys["speak"].endswith("+Shift+J")
    finally:
        reopened.close()


@pytest.mark.parametrize("old,occupied,expected", [
    ("Ctrl+R", False, DEFAULT_SHORTCUTS["speak"]), ("Meta+R", False, DEFAULT_SHORTCUTS["speak"]),
    ("Ctrl+R", True, "Ctrl+R"), ("Alt+D", False, "Alt+D"),
])
def test_speech_upgrade_is_once_only(repo, old, occupied, expected):
    with repo.connection:
        repo.connection.execute("DELETE FROM settings WHERE key='speech.alt_j'")
    repo.write_shortcuts({"speak": old, "save": DEFAULT_SHORTCUTS["speak"] if occupied else DEFAULT_SHORTCUTS["save"]})
    upgraded = Repository(repo.path)
    try:
        assert upgraded.shortcuts()["speak"] == expected
        upgraded.write_shortcuts({"speak": "Ctrl+R"})
    finally:
        upgraded.close()
    reopened = Repository(repo.path)
    try:
        assert reopened.shortcuts()["speak"] == "Ctrl+R"
    finally:
        reopened.close()


def test_all_ten_speech_chords_are_reserved_and_repaired(window, repo, qtbot, monkeypatch):
    from vocabulary.window import MainWindow
    assert RELATED_SPEECH_KEYS == tuple(f"Alt+{letter}" for letter in "QWERTYUIOP")
    dialog = shortcuts.SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    errors = []
    monkeypatch.setattr(shortcuts.QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    for chord in RELATED_SPEECH_KEYS:
        dialog.record("speak")
        dialog.capture("speak", chord)
        assert "关联词" in errors[-1]
        assert dialog.editors["speak"].text() == shortcuts.display_shortcut(DEFAULT_SHORTCUTS["speak"])
    assert shortcuts.normalize_shortcut("Alt+Shift+Q") == "Alt+Shift+Q"
    repo.write_shortcuts({"save": "Alt+Q", "important": "Alt+W", "speak": "Alt+P",
                          "focus_search": DEFAULT_SHORTCUTS["speak"], "remove_sense": DEFAULT_SHORTCUTS["save"]})
    upgraded = MainWindow(repo)
    qtbot.addWidget(upgraded)
    keys = upgraded.shortcuts.values
    assert keys["focus_search"] == DEFAULT_SHORTCUTS["speak"]
    assert keys["remove_sense"] == DEFAULT_SHORTCUTS["save"]
    assert keys["important"] == DEFAULT_SHORTCUTS["important"]
    assert not set(keys.values()).intersection(RELATED_SPEECH_KEYS)
    assert len(set(keys.values())) == len(keys) and repo.shortcuts() == keys


def test_related_ordinals_follow_form_and_list_order(window, repo, engine, qtbot, monkeypatch):
    entry = repo.save(WordEntry("main", [Sense("v.", "")], [
        RelatedWord(f"word{i}", [Sense("n.", ""), Sense("v.", "")]) for i in range(11)]))
    window.refresh()
    window.reset_form(entry)
    field = window.blocks[-1].word
    field.setFocus()
    for chord in RELATED_SPEECH_KEYS:
        shortcut(qtbot, chord)
    shortcut(qtbot)
    assert engine.words == [f"word{i}" for i in range(10)] + ["main"]
    last = window.blocks[-1]
    assert last.speak_button.toolTip() == "朗读关联词"
    last.speak_button.click()
    assert engine.words[-1] == "word10"
    window.move_form_related(10, 0)
    last.move_sense(1, 0)
    assert last.speak_button.toolTip().endswith(shortcuts.display_shortcut("Alt+Q"))
    assert window.blocks[-1].speak_button.toolTip() == "朗读关联词"
    assert not last.rows[1].speak_button.isVisible()
    last.word.setText("new draft")
    last.word.setFocus()
    shortcut(qtbot, "Alt+Q")
    assert engine.words[-1] == "new draft"
    monkeypatch.setattr("vocabulary.window.confirm_remove", lambda *args: True)
    window.remove_related(last)
    assert window.blocks[-1].speak_button.toolTip().endswith(shortcuts.display_shortcut("Alt+P"))
    table = window.table
    table.set_entry_revealed(entry.id, True)
    table.setFocus()
    table.setCurrentIndex(table._entry_index(entry.id, 10, 0, 1))
    shortcut(qtbot)
    shortcut(qtbot, "Alt+P")
    assert engine.words[-2:] == ["main", "word9"]
    point = speaker(table, entry, 10)
    QApplication.sendEvent(table.viewport(), QHelpEvent(
        QEvent.Type.ToolTip, point, table.viewport().mapToGlobal(point)))
    assert QToolTip.text() == "朗读关联词"
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert engine.words[-1] == "word10"
    window.move_related_word(entry.id, 10, 0)
    table.select_entry(entry.id, scroll=True)
    shortcut(qtbot, "Alt+Q")
    assert engine.words[-1] == "word10"
    point = speaker(table, entry, 0)
    QApplication.sendEvent(table.viewport(), QHelpEvent(
        QEvent.Type.ToolTip, point, table.viewport().mapToGlobal(point)))
    assert QToolTip.text().endswith(shortcuts.display_shortcut("Alt+Q"))


@pytest.mark.parametrize("trigger", ["left", "right", "pos", "return", "reverse", "skip", "edit"])
def test_study_auto_speak_only_on_single_reveal(window, repo, qtbot, engine, monkeypatch, trigger):
    repo.set_study_auto_speak_trigger("reveal")
    monkeypatch.setattr(StudyContext, "now", classmethod(lambda cls: StudyContext(date(2026, 11, 6), False)))
    entry = save_example(repo)
    repo.save(WordEntry("another", [Sense("n.", "")]))
    window.refresh()
    window.reveal(entry.id, True)
    window.set_filter("study17")
    page = window.study_page
    table = page.table
    page.set_global_hidden(False)
    page.render()
    page.set_global_hidden(True)
    table.select_entry(entry.id)
    table.setFocus()
    assert not engine.words
    if trigger in ("left", "right"):
        rect = table.visualRect(table._entry_index(entry.id, column=2))
        qtbot.mouseClick(table.viewport(), Qt.LeftButton if trigger == "left" else Qt.RightButton,
                         pos=rect.center())
    elif trigger == "pos":
        qtbot.keyClicks(table, "v")
    elif trigger == "edit":
        window.prepare_list_edit(entry.id, 3)
    elif trigger == "skip":
        index = table._entry_index(entry.id, column=table.action_column)
        point = dict(table.action_rects(table.visualRect(index)))["study"].center()
        qtbot.mouseClick(table.viewport(), Qt.RightButton, pos=point)
    else:
        qtbot.keyClick(table, Qt.Key_Return, Qt.ShiftModifier if trigger == "reverse" else Qt.NoModifier)
    assert engine.words == ["run"]
    page.reveal(entry.id, True)
    page.render()
    page.reveal(entry.id, False)
    assert engine.words == ["run"]
    monkeypatch.setattr(page, "start_timer", lambda: False)
    page.reveal(entry.id, True)
    assert engine.words == ["run"] and entry.id not in page.revealed


def test_auto_speech_setting_is_local_transactional_and_immediate(window, repo, engine, qtbot, monkeypatch):
    repo.set_study_auto_speak_trigger("reveal")
    monkeypatch.setattr(StudyContext, "now", classmethod(lambda cls: StudyContext(date(2026, 11, 6), False)))
    entry = save_example(repo)
    window.set_filter("study17")
    page = window.study_page
    dialog = shortcuts.SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    toggle = dialog.auto_speak_toggle
    assert toggle.isChecked() and toggle.accessibleName() == "自动朗读"
    backup = serialize_study_backup(repo.study_backup())
    words = serialize_entries(repo.list_entries())
    toggle.click()
    assert not toggle.isChecked()
    assert "auto_speak" not in backup + words
    assert parse_study_backup(backup) == parse_study_backup(serialize_study_backup(repo.study_backup()))
    repo.import_entries(parse_entries(words))
    repo.replace_study_progress(parse_study_backup(backup))
    reopened = Repository(repo.path)
    try:
        assert not reopened.study_auto_speak_enabled()
    finally:
        reopened.close()
    page.reveal(entry.id, True)
    assert not engine.words
    page.table.select_entry(entry.id)
    page.table.setFocus()
    shortcut(qtbot)
    assert engine.words == ["run"]
    with monkeypatch.context() as patch:
        def fail(enabled):
            raise RuntimeError("not saved")
        patch.setattr(repo, "set_study_auto_speak_enabled", fail)
        toggle.click()
        assert not toggle.isChecked() and not repo.study_auto_speak_enabled()
        assert dialog.toast.label.text() == "not saved"
    toggle.click()
    page.reveal(entry.id, False)
    page.reveal(entry.id, True)
    assert engine.words == ["run", "run"]


def test_auto_speech_triggers_are_exclusive_and_persist_when_disabled(window, repo, qtbot, monkeypatch):
    dialog = shortcuts.SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    dialog.show()
    reveal, focus = (dialog.auto_speak_radios[k] for k in ("reveal", "focus"))
    assert (reveal.accessibleName(), focus.accessibleName()) == ("揭示单词释义", "聚焦到单词")
    assert focus.isChecked() and not reveal.isChecked()
    qtbot.mouseClick(reveal, Qt.LeftButton)
    assert repo.study_auto_speak_trigger() == "reveal"
    qtbot.mouseClick(focus, Qt.LeftButton)
    focus.click()
    assert focus.isChecked() and not reveal.isChecked()
    assert repo.study_auto_speak_trigger() == "focus"
    dialog.auto_speak_toggle.click()
    assert not reveal.isEnabled() and not focus.isEnabled()
    reopened = Repository(repo.path)
    try:
        assert not reopened.study_auto_speak_enabled()
        assert reopened.study_auto_speak_trigger() == "focus"
        assert "auto_speak" not in serialize_study_backup(reopened.study_backup())
    finally:
        reopened.close()
    dialog.auto_speak_toggle.click()
    assert focus.isEnabled() and focus.isChecked()
    with monkeypatch.context() as patch:
        def fail(trigger):
            raise RuntimeError("not saved")
        patch.setattr(repo, "set_study_auto_speak_trigger", fail)
        reveal.click()
        assert focus.isChecked() and not reveal.isChecked()
        assert dialog.toast.label.text() == "not saved"
    reveal.click()
    assert reveal.isChecked() and not focus.isChecked()
    assert repo.study_auto_speak_trigger() == "reveal"


@pytest.mark.parametrize("saved", [None, "reveal", "focus"])
def test_auto_speech_default_preserves_existing_preferences(repo, saved):
    repo.set_study_auto_speak_enabled(False)
    if saved is not None:
        repo.set_study_auto_speak_trigger(saved)
    reopened = Repository(repo.path)
    try:
        assert reopened.study_auto_speak_trigger() == (saved or "focus")
        assert not reopened.study_auto_speak_enabled()
    finally:
        reopened.close()


def test_auto_speech_on_focus_only_for_new_selected_group(window, repo, engine, qtbot, monkeypatch):
    monkeypatch.setattr(StudyContext, "now", classmethod(lambda cls: StudyContext(date(2026, 11, 6), False)))
    first = save_example(repo)
    second = repo.save(WordEntry("walk", [Sense("v.", "走")]))
    assert repo.study_auto_speak_trigger() == "focus"
    window.refresh()
    window.table.select_entry(first.id)
    window.reveal(first.id, True)
    assert not engine.words
    window.activate_filter("study17")
    page = window.study_page
    table = page.table
    assert engine.words == ["run"]
    assert not page.timer.running and not page.revealed
    qtbot.keyClick(table, Qt.Key_Down)
    assert engine.words == ["run", "walk"]
    assert not page.timer.running and not page.revealed
    page.set_global_hidden(False)
    page.set_global_hidden(True)
    page.reload()
    page.reveal(second.id, True)
    assert engine.words == ["run", "walk"]
    first_rect = table.visualRect(table._entry_index(first.id, column=1))
    qtbot.mouseClick(table.viewport(), Qt.LeftButton, pos=first_rect.center())
    page.reveal(first.id, True)
    table.setCurrentIndex(table._entry_index(first.id, owner=0, sense=1, column=3))
    table.select_entry(first.id)
    page.render()
    assert engine.words == ["run", "walk", "run"]
    page.complete(first.id, "study")
    assert engine.words == ["run", "walk", "run", "walk"]
    page.toggle_completed(True)
    table.select_entry(first.id)
    assert engine.words[-2:] == ["walk", "run"]
    page.toggle_completed(False)
    page.toggle_completed(True)
    assert engine.words == ["run", "walk", "run", "walk", "run"]
    table.select_entry(first.id)
    assert engine.words == ["run", "walk", "run", "walk", "run", "run"]
    repo.set_study_auto_speak_enabled(False)
    table.select_entry(second.id)
    assert len(engine.words) == 6


def test_focus_speech_skips_transient_selection_and_switches_mode_immediately(
        window, repo, qtbot, engine, monkeypatch):
    repo.set_study_auto_speak_trigger("reveal")
    monkeypatch.setattr(StudyContext, "now", classmethod(lambda cls: StudyContext(date(2026, 11, 6), False)))
    first, second, third = [repo.save(WordEntry(word, [Sense("v.", "test")]))
                            for word in ("run", "walk", "jump")]
    window.activate_filter("study17")
    page = window.study_page
    table = page.table
    dialog = shortcuts.SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    dialog.auto_speak_radios["focus"].click()
    assert not engine.words
    index = table._entry_index(second.id, column=table.action_column)
    point = dict(table.action_rects(table.visualRect(index)))["study"].center()
    qtbot.mouseClick(table.viewport(), Qt.RightButton, pos=point)
    assert table.currentIndex() == table._entry_index(third.id)
    assert engine.words == ["jump"]
    qtbot.keyClick(table, Qt.Key_Return)
    assert engine.words == ["jump"]
    qtbot.keyClick(table, Qt.Key_Return)
    assert engine.words == ["jump", "run"]
    dialog.auto_speak_radios["reveal"].click()
    table.select_entry(second.id)
    assert engine.words == ["jump", "run"]
    page.reveal(second.id, True)
    assert engine.words == ["jump", "run", "walk"]


def test_option_special_characters_match_speech_and_recorder(window, engine, monkeypatch):
    monkeypatch.setattr(shortcuts, "sys", SimpleNamespace(platform="darwin"))
    window.reset_form(WordEntry("main", [Sense("v.", "")], [
        RelatedWord(f"child{i}", [Sense("n.", "")]) for i in range(10)]))
    field = window.blocks[1].word
    field.setFocus()
    for native, letter in zip((12, 13, 14, 15, 17, 16, 32, 34, 31, 35, 38), "QWERTYUIOPJ"):
        event = QKeyEvent(QEvent.KeyPress, Qt.Key_unknown, Qt.AltModifier, 0, native, 0, "œ")
        assert shortcuts.event_chord(event) == "Alt+" + letter
        QApplication.sendEvent(field, event)
    assert engine.words == [f"child{i}" for i in range(10)] + ["main"]
    assert field.text() == "child0"


def test_mac_fallback_uses_english_only_and_cancels_old_requests(window, monkeypatch, qtbot):
    from PySide6.QtCore import QProcess

    class SayStub(QProcess):
        calls = []

        def start(self, executable, args):
            self.calls.append((executable, args, self))

        def readAllStandardOutput(self):
            return b"Mei zh_CN # example\nOliver en_GB # word\nSamantha (English) en_US # hello"

        def write(self, data):
            self.data = data

        def closeWriteChannel(self):
            pass

        def kill(self):
            self.killed = True

    assert macos_speech.english_voice("Mei zh_CN # en_US") is None
    assert macos_speech.english_voice("Oliver en_GB # hello") == "Oliver"
    monkeypatch.setattr(speech, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(speech, "QTextToSpeech", None)
    monkeypatch.setattr(macos_speech, "QProcess", SayStub)
    window.speech.speak("old")
    window.speech.speak("new")
    assert len(SayStub.calls) == 1 and SayStub.calls[0][:2] == ("/usr/bin/say", ["-v", "?"])
    SayStub.calls[0][-1].finished.emit(0, QProcess.NormalExit)
    path, args, process = SayStub.calls[1]
    assert path == "/usr/bin/say" and args == ["-v", "Samantha (English)"]
    assert process.data == b"new"
    window.speech.speak("-v draft")
    assert process.killed and SayStub.calls[2][-1].data == b"-v draft"
    process.finished.emit(1, QProcess.CrashExit)
    assert not window.toast.isVisible()
    window.speech.stop()
    assert SayStub.calls[-1][-1].killed
