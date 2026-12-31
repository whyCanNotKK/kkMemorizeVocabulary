"""Platform shortcut roles, Cocoa key events and existing Mac profiles."""
import runpy
import sys

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from vocabulary import domain, storage
from vocabulary.review_navigation import navigation_step
from vocabulary.shortcuts import ShortcutRecorder, event_chord, normalize_shortcut


def test_default_and_fixed_modifiers_match_the_platform(window):
    mac = domain.MACOS
    exceptions = {"remove_related", "switch_focus_region", "navigate_up", "navigate_down", "clear_copied_words"}
    for action, value in domain.DEFAULT_SHORTCUTS.items():
        modifier = "Meta" if mac and action in exceptions else "Ctrl"
        assert value.split("+")[0] == ("Alt" if action == "speak" else modifier)
    fixed = window.shortcuts.fixed_bindings
    assert fixed["Alt+2"] == "tab_all"
    assert fixed["Alt+Up"] == "section_expand"
    assert fixed["Ctrl+Left"] == "page_previous"
    assert fixed["Ctrl+Num+1"] == "copy_word_1"
    assert fixed["F1"] == "important"
    for owner, letter in enumerate("QWERTYUIOP"):
        assert fixed[f"Alt+{letter}"] == f"speak_related_{owner}"
        assert f"Shift+F{owner + 1}" not in fixed
    assert ("⌥+2" if mac else "Alt+2") in window.filter_buttons["all"].toolTip()
    assert ("⌥+↓" if mac else "Alt+↓") in window.collapse_button.toolTip()
    if mac:
        for value in ("Ctrl+Q", "Ctrl+W", "Ctrl+Tab", "Ctrl+V", "Ctrl+1", "Ctrl+Num+Left", "Alt+Q"):
            with pytest.raises(domain.ValidationError, match="保留"):
                normalize_shortcut(value)
        assert normalize_shortcut("Meta+Tab") == "Meta+Tab"


@pytest.mark.parametrize("previous_profile", [False, True])
def test_mac_upgrade_keeps_custom_bindings_and_only_runs_once(tmp_path, monkeypatch, previous_profile):
    # Exercise the Mac defaults in isolation even in Windows CI.
    with monkeypatch.context() as platform:
        platform.setattr(sys, "platform", "darwin")
        mac = runpy.run_path(domain.__file__)
    assert mac["MACOS"]
    defaults = mac["DEFAULT_SHORTCUTS"]
    assert defaults == dict(add_related="Ctrl+N", remove_related="Meta+M", add_sense="Ctrl+J",
                            remove_sense="Ctrl+K", save="Ctrl+Return", important="Ctrl+I",
                            toggle_visibility="Ctrl+O", edit_selected="Ctrl+E", focus_search="Ctrl+F",
                            switch_focus_region="Meta+Tab", toggle_study_timer="Ctrl+P",
                            navigate_up="Meta+W", navigate_down="Meta+S", speak="Alt+J",
                            clear_copied_words="Meta+Q")
    monkeypatch.setattr(storage, "MACOS", True)
    monkeypatch.setattr(storage, "DEFAULT_SHORTCUTS", defaults)
    monkeypatch.setattr(storage, "shortcut_candidates", mac["shortcut_candidates"])
    path = tmp_path / "mac.sqlite3"
    repo = storage.Repository(path)
    try:
        assert repo.shortcuts() == defaults
        old = dict(add_related="Meta+N", add_sense="Meta+J", remove_sense="Meta+K",
                   edit_selected="Meta+E", focus_search="Meta+F", toggle_visibility="Meta+O",
                   important="Alt+L", save="Ctrl+N")
        if previous_profile:
            old.update(speak="Ctrl+J", toggle_study_timer="Meta+P")
        else:
            old.update(switch_focus_region="Ctrl+Tab", navigate_up="Ctrl+W", navigate_down="Ctrl+S",
                       clear_copied_words="Ctrl+Q")
        repo.write_shortcuts(old)
        with repo.connection:
            repo.connection.execute("DELETE FROM settings WHERE key='shortcuts.mac_command_option'")
            if previous_profile:
                repo.connection.execute("INSERT INTO settings VALUES('shortcuts.mac_control_command','1')")
    finally:
        repo.close()
    repo = storage.Repository(path)
    try:
        assert repo.shortcuts() == dict(defaults, important="Alt+L", save="Ctrl+N", add_related="Meta+Shift+N")
        repo.write_shortcuts({"focus_search": "Meta+F"})
    finally:
        repo.close()
    repo = storage.Repository(path)
    try:
        assert repo.shortcuts()["focus_search"] == "Meta+F"
    finally:
        repo.close()


def test_keypad_flag_on_arrows_and_return_does_not_bypass_fixed_keys(qtbot):
    def key(code, modifiers=Qt.NoModifier):
        return QKeyEvent(QEvent.KeyPress, code, modifiers | Qt.KeypadModifier)

    assert event_chord(key(Qt.Key_Left, Qt.MetaModifier)) == "Meta+Left"
    assert event_chord(key(Qt.Key_Up, Qt.ControlModifier)) == "Ctrl+Up"
    assert event_chord(key(Qt.Key_Enter, Qt.MetaModifier)) == "Meta+Return"
    assert event_chord(key(Qt.Key_1, Qt.MetaModifier)) == "Meta+Num+1"
    assert navigation_step(key(Qt.Key_Down)) == 1
    with pytest.raises(domain.ValidationError, match="保留"):
        normalize_shortcut("Ctrl+Num+Right")
    recorder = ShortcutRecorder()
    qtbot.addWidget(recorder)
    recorded = []
    recorder.captured.connect(recorded.append)
    QApplication.sendEvent(recorder, QKeyEvent(QEvent.KeyPress, Qt.Key_Tab, Qt.MetaModifier))
    assert recorded == ["Meta+Tab"]
