"""Input defaults follow the final content focus on each app activation."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from vocabulary.input_language import InputLanguagePolicy


@pytest.fixture
def modes(window, qtbot):
    calls = []
    window.input_language.backend = None
    window.input_language = InputLanguagePolicy(window, backend=SimpleNamespace(
        set_mode=lambda hwnd, chinese: calls.append(chinese)))
    window.input_language.application_state_changed(Qt.ApplicationState.ApplicationActive)
    qtbot.wait(10)
    calls.clear()
    return calls


@pytest.mark.parametrize('field,chinese', [('word', False), ('phonetic', False),
                                         ('translation', True), ('search', False), ('list', False)])
def test_content_focus_selects_expected_mode(window, qtbot, modes, field, chinese):
    block = window.blocks[0]
    editor = {'word': block.word, 'phonetic': block.phonetic,
              'translation': block.rows[0].translation, 'search': window.search_box,
              'list': window.table}[field]
    editor.setFocus()
    qtbot.waitUntil(lambda: bool(modes))
    assert modes[-1] is chinese, (QApplication.focusWidget(), editor, editor.property('inputLanguage'))


@pytest.mark.parametrize('translation', [False, True])
def test_return_to_app_resets_mode_even_when_focus_is_unchanged(window, qtbot, modes, translation):
    policy = window.input_language
    editor = window.blocks[0].rows[0].translation if translation else window.blocks[0].word
    editor.setFocus()
    qtbot.waitUntil(lambda: bool(modes))
    modes.clear()  # Simulate the user changing input mode in another app.
    policy.application_state_changed(Qt.ApplicationState.ApplicationInactive)
    policy.application_state_changed(Qt.ApplicationState.ApplicationActive)
    qtbot.waitUntil(lambda: bool(modes))
    assert modes == [translation]


def test_late_activation_uses_latest_focus_and_cancels_on_deactivation(window, qtbot, modes):
    policy = window.input_language
    window.blocks[0].rows[0].translation.setFocus()
    window.blocks[0].word.setFocus()
    qtbot.waitUntil(lambda: bool(modes))
    assert modes == [False]
    modes.clear()
    window.blocks[0].rows[0].translation.setFocus()
    policy.application_state_changed(Qt.ApplicationState.ApplicationInactive)
    qtbot.wait(10)
    assert not modes


def test_delayed_switch_does_not_touch_another_window(window, qtbot, modes):
    other = QWidget()
    qtbot.addWidget(other)
    other.show()
    other.activateWindow()
    qtbot.waitUntil(other.isActiveWindow)
    modes.clear()
    window.input_language.application_state_changed(Qt.ApplicationState.ApplicationActive)
    qtbot.wait(10)
    assert not modes


def test_native_chinese_and_english_modes(window, qtbot):
    if QApplication.platformName() != 'windows':
        pytest.skip('Requires Windows IME')
    import ctypes
    from ctypes import wintypes

    backend = window.input_language.backend
    if backend.user.GetKeyboardLayout(0) & 0x3ff != 4:
        pytest.skip('Requires an installed Chinese IME')
    backend.imm.ImmGetOpenStatus.argtypes = [wintypes.HANDLE]
    backend.imm.ImmGetOpenStatus.restype = wintypes.BOOL
    for editor, chinese in ((window.blocks[0].word, False),
                            (window.blocks[0].rows[0].translation, True),
                            (window.blocks[0].word, False)):
        editor.setFocus()
        qtbot.wait(30)
        context = backend.imm.ImmGetContext(int(window.winId()))
        assert context
        try:
            assert bool(backend.imm.ImmGetOpenStatus(context)) is chinese
            conversion, sentence = wintypes.DWORD(), wintypes.DWORD()
            assert backend.imm.ImmGetConversionStatus(context, ctypes.byref(conversion), ctypes.byref(sentence))
            assert bool(conversion.value & 1) is chinese
        finally:
            backend.imm.ImmReleaseContext(int(window.winId()), context)
