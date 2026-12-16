"""Qt's implicit type-to-select must not act as a vocabulary shortcut."""
import pytest
from PySide6.QtCore import Qt

from vocabulary.domain import Sense, WordEntry


@pytest.mark.parametrize("page", ["pending", "learned", "all"])
@pytest.mark.parametrize("modifier", [Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier])
def test_letter_press_does_not_select_prefix_or_scroll(window, repo, qtbot, page, modifier):
    entries = [repo.save(WordEntry(text, [Sense("n.", "meaning")], learned=page == "learned"))
               for text in ["alpha", *[f"middle-{i}" for i in range(40)], "lemon"]]
    window.set_filter(page)
    window.refresh()
    for entry in (entries[0], entries[-1]):
        window.reveal(entry.id, True)
    table = window.table
    table.setCurrentIndex(table._entry_index(entries[0].id, -1, 0, 1))
    table.setFocus()
    table.scrollToTop()
    qtbot.wait(20)
    before = table.view_state()
    qtbot.keyClick(table, Qt.Key.Key_L, modifier=modifier)
    assert table.view_state() == before
    assert table.delegate.editor is None and table.hasFocus()
