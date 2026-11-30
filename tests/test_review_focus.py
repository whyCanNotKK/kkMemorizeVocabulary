"""Review routing leaves content inputs and separate dialogs in control."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout

from vocabulary.domain import Sense, WordEntry


def test_search_and_form_inputs_keep_navigation_keys(window, repo, qtbot):
    repo.save(WordEntry("word", [Sense("n.", "释义")]))
    window.refresh()
    table = window.table
    table.setCurrentIndex(window.model.index(0, 1))
    for field in (window.search_box, window.blocks[0].word, window.blocks[0].rows[0].translation):
        field.setFocus()
        qtbot.keyClicks(field, "ws")
        assert (field.text() if hasattr(field, "text") else field.toPlainText()) == "ws"
        for key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            qtbot.keyClick(field, key)
        assert QApplication.focusWidget() is field
    window.add_related_button.setFocus()
    qtbot.keyClick(window.add_related_button, Qt.Key.Key_W)
    assert not table.hasFocus()


@pytest.mark.parametrize("modal", [False, True])
def test_other_window_keeps_its_keyboard_focus(window, qtbot, modal):
    dialog = QDialog(window)
    dialog.setModal(modal)
    layout = QVBoxLayout(dialog)
    control = QPushButton("对话框按钮", dialog)
    layout.addWidget(control)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    control.setFocus()
    qtbot.wait(20)
    for key in (Qt.Key.Key_W, Qt.Key.Key_S, Qt.Key.Key_Up, Qt.Key.Key_Down):
        qtbot.keyClick(control, key)
        assert dialog.isActiveWindow()
        assert not window.table.hasFocus()
    dialog.close()
