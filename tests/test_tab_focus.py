"""Focus traversal stays inside the active editing area."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QAbstractButton, QPushButton

from vocabulary.domain import RelatedWord, Sense, WordEntry


@pytest.mark.parametrize('area', ['startup', 'window', 'search', 'list', 'form_button', 'form_blank'])
@pytest.mark.parametrize('backwards', [False, True])
def test_tab_outside_word_inputs_does_not_move_focus(window, qtbot, area, backwards):
    if area == 'startup':
        assert QApplication.focusWidget() is window
    else:
        control = {'window': window, 'search': window.search_box, 'list': window.table,
                   'form_button': window.add_related_button, 'form_blank': window.editor_panel}[area]
        control.setFocus()
    before = QApplication.focusWidget()
    qtbot.keyClick(before, Qt.Key.Key_Backtab if backwards else Qt.Key.Key_Tab,
                   Qt.KeyboardModifier.ShiftModifier if backwards else Qt.KeyboardModifier.NoModifier)
    assert QApplication.focusWidget() is before


@pytest.mark.parametrize('editing', [False, True])
def test_form_tab_cycles_all_live_inputs_without_leaving_form(window, repo, qtbot, editing):
    entry = WordEntry('main', [Sense('n.', 'first'), Sense('v.', 'second')],
                      [RelatedWord('child', [Sense('adj.', 'related')])])
    window.reset_form(repo.save(entry) if editing else entry)
    window.blocks[1].add_sense()
    window.blocks[0].move_sense(0, 1)
    qtbot.wait(10)
    before = window.form_value()
    saved = repo.list_entries()
    inputs = [field for block in window.blocks for field in block.input_order()]
    inputs[0].setFocus()
    for expected in inputs[1:] + inputs[:1]:
        qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        assert expected.hasFocus(), (inputs.index(expected), QApplication.focusWidget())
        assert window.form_scroll.viewport().rect().intersects(
            expected.rect().translated(expected.mapTo(window.form_scroll.viewport(), expected.rect().topLeft())))
    for expected in list(reversed(inputs)):
        qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        assert expected.hasFocus()
    assert window.form_value() == before and repo.list_entries() == saved


@pytest.mark.parametrize('backwards', [False, True])
def test_form_pos_popup_tab_returns_to_input_cycle(window, qtbot, backwards):
    block = window.blocks[0]
    pos = block.rows[0].pos
    pos.setFocus()
    pos.showPopup()
    qtbot.keyClick(pos.view(), Qt.Key.Key_Backtab if backwards else Qt.Key.Key_Tab,
                   Qt.KeyboardModifier.ShiftModifier if backwards else Qt.KeyboardModifier.NoModifier)
    expected = block.phonetic if backwards else block.rows[0].translation
    assert expected.hasFocus() and not pos.view().isVisible()


def test_page_buttons_skip_tab_including_dynamic_buttons(window, qtbot):
    assert all(not button.focusPolicy() & Qt.FocusPolicy.TabFocus
               for button in window.findChildren(QAbstractButton)
               if button.isVisible() and button.window() is window)
    dynamic = QPushButton('dynamic', window.centralWidget())
    dynamic.show()
    assert not dynamic.focusPolicy() & Qt.FocusPolicy.TabFocus
    dynamic.hide()
    dynamic.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    dynamic.show()
    assert not dynamic.focusPolicy() & Qt.FocusPolicy.TabFocus
    window.search_box.setFocus()
    for _ in range(20):
        qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        assert not isinstance(QApplication.focusWidget(), QAbstractButton)
