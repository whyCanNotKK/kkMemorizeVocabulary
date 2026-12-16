"""Drag release keeps the last preview target and the viewport, across UI adapters."""
import pytest
from PySide6.QtCore import QPoint, Qt

from vocabulary.domain import RelatedWord, Sense, WordEntry


def entry(text="parent"):
    return WordEntry(text, [Sense("n.", str(i)) for i in range(5)],
                     [RelatedWord(f"child-{i}", [Sense("n.", str(j)) for j in range(4)])
                      for i in range(8)])


@pytest.mark.parametrize("kind", ["related", "sense"])
def test_form_reorder_preserves_scrolled_view_with_old_input_focus(window, qtbot, kind):
    window.reset_form(entry())
    window.blocks[0].word.setFocus()
    qtbot.wait(40)
    bar = window.form_scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    before = bar.value()
    assert before > 0
    changes = []
    bar.valueChanged.connect(changes.append)
    if kind == "related":
        window.move_form_related(0, 7)
    else:
        window.blocks[-1].move_sense(0, 3)
    qtbot.wait(80)
    assert bar.value() == before
    assert not changes or min(changes) >= before


@pytest.mark.parametrize("kind", ["word", "related", "sense"])
def test_list_outside_release_commits_last_preview(window, repo, qtbot, kind):
    saved = repo.save(entry())
    if kind == "word":
        for i in range(25):
            repo.save(WordEntry(f"word-{i}", [Sense("n.", "word")]))
    window.refresh()
    table = window.table
    if kind != "word":
        window.reveal(saved.id, True)
    qtbot.wait(20)
    owner = 0 if kind == "related" else -1
    rows = table.model().rows
    number = next(i for i, row in enumerate(rows)
                  if row.entry.id == saved.id and (kind == "word" or row.owner == owner)
                  and row.sense == 0)
    column = 5 if kind == "word" else 1 if kind == "related" else 2
    if kind == "word":
        # The drag handle is the first action in the last column.
        rect = table.visualRect(table.model().index(number, table.model().columnCount() - 1))
        origin = QPoint(rect.left() + 17, rect.top() + 18)
    else:
        rect = table.visualRect(table.model().index(number, column))
        origin = QPoint(rect.left() + 10, rect.top() + 18) if kind == "related" else rect.center()
    qtbot.mousePress(table.viewport(), Qt.MouseButton.LeftButton, pos=origin)
    destination = origin + QPoint(0, 50 if kind == "sense" else 100)
    qtbot.mouseMove(table.viewport(), destination, delay=20)
    assert table._drag_active
    target = table._drag_target
    assert target > 0
    outside = QPoint(-10, destination.y())
    qtbot.mouseMove(table.viewport(), outside, delay=20)
    qtbot.mouseRelease(table.viewport(), Qt.MouseButton.LeftButton, pos=outside)
    updated = repo.get(saved.id)
    if kind == "word":
        assert repo.list_entries().index(updated) == target
    else:
        items = updated.related if kind == "related" else updated.senses
        original = saved.related if kind == "related" else saved.senses
        assert items[target] == original[0]


@pytest.mark.parametrize("kind", ["related", "sense"])
def test_form_outside_release_keeps_preview_and_scroll(window, qtbot, kind):
    window.reset_form(entry())
    window.blocks[0].word.setFocus()
    qtbot.wait(30)
    scroll = window.form_scroll
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    if kind == "related":
        items = list(window.blocks[1:])
        handle = items[-1].indicator
        source = len(items) - 1
    else:
        owner = window.blocks[-1]
        items = list(owner.rows)
        handle = items[0].drag_handle
        source = 0
    scroll.ensureWidgetVisible(handle)
    qtbot.wait(20)
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    assert scroll.verticalScrollBar().value() > 0, "handle was scrolled away before press"
    viewport = scroll.viewport()
    qtbot.mousePress(handle, Qt.MouseButton.LeftButton, pos=handle.rect().center())
    point = QPoint(20, 3 if kind == "related" else viewport.height() - 3)
    if kind == "sense":
        point.setY(min(point.y(), items[-1].mapTo(viewport, items[-1].rect().bottomLeft()).y() - 2))
    qtbot.mouseMove(handle, handle.mapFromGlobal(viewport.mapToGlobal(point)), delay=20)
    assert window.form_drag.active
    qtbot.wait(40)
    target = window.form_drag.target
    assert target != source
    position = scroll.verticalScrollBar().value()
    changes = []
    scroll.verticalScrollBar().valueChanged.connect(changes.append)
    outside = point + QPoint(-40, 0)
    qtbot.mouseMove(handle, handle.mapFromGlobal(viewport.mapToGlobal(outside)), delay=20)
    qtbot.mouseRelease(handle, Qt.MouseButton.LeftButton,
                       pos=handle.mapFromGlobal(viewport.mapToGlobal(outside)))
    qtbot.wait(80)
    expected = list(items)
    expected.insert(target, expected.pop(source))
    assert (window.blocks[1:] if kind == "related" else owner.rows) == expected
    assert scroll.verticalScrollBar().value() == position
    assert not changes or min(changes) >= position


@pytest.mark.parametrize("kind", ["word", "related", "sense"])
def test_reorder_preserves_live_list_scroll(window, repo, qtbot, kind):
    for i in range(35):
        repo.save(WordEntry(f"word-{i:02}", [Sense("n.", "word")]))
    window.refresh()
    selected = window._display_cache.entries[6].id
    if kind != "word":
        saved = repo.save(entry("parts"))
        window.refresh()
        selected = saved.id
        window.reveal(selected, True)
    qtbot.wait(20)
    table = window.table
    table.verticalScrollBar().setValue(180)
    before = table.verticalScrollBar().value()
    assert before > 0
    if kind == "word":
        window.move_word(selected, 9)
    elif kind == "related":
        window.move_related_word(selected, 0, 2)
    else:
        window.move_word_sense(selected, -1, 0, 2)
    qtbot.wait(30)
    assert table.verticalScrollBar().value() == before
