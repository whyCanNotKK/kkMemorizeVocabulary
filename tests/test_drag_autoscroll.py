import pytest
from PySide6.QtCore import QPoint, Qt

from vocabulary.domain import RelatedWord, Sense, WordEntry
from vocabulary.drag_reorder import drag_scroll_delta, edge_scroll_delta


def test_edge_scroll_starts_slow_and_accelerates_outside():
    height = 400
    assert edge_scroll_delta(height // 2, height) == 0
    speeds = [edge_scroll_delta(y, height) for y in (370, 390, 400, 420, 480, 600)]
    assert 0 < speeds[0] <= speeds[1] <= speeds[2] < speeds[3] < speeds[4] <= speeds[5]
    assert speeds[2] <= 3
    assert speeds[-1] <= 20
    assert [edge_scroll_delta(height - y, height) for y in (370, 390, 400, 420, 480, 600)] == [-s for s in speeds]


def test_scroll_stops_at_owner_boundaries_and_clamps_the_last_step():
    assert drag_scroll_delta(-500, 400, 100, 0, 2000, 100, 1000) == 0
    assert drag_scroll_delta(-500, 400, 102, 0, 2000, 100, 1000) == -2
    assert drag_scroll_delta(900, 400, 698, 0, 2000, 100, 1000) == 2
    assert drag_scroll_delta(900, 400, 700, 0, 2000, 100, 1000) == 0
    assert drag_scroll_delta(900, 400, 499, 0, 500, 0, 2000) == 1
    assert drag_scroll_delta(-500, 400, 0, 0, 2000, 0, 2000) == 0
    assert edge_scroll_delta(-10000, 400) == -20
    assert edge_scroll_delta(10000, 400) == 20


@pytest.mark.parametrize("area", ["list", "form"])
@pytest.mark.parametrize("direction", [-1, 1])
def test_drag_continues_scrolling_outside_with_distance_speed(window, repo, qtbot, area, direction):
    if area == "list":
        for i in range(70):
            repo.save(WordEntry(f"word-{i}", [Sense("n.", "word")]))
        window.refresh()
        table = window.table
        viewport = table.viewport()
        rect = table.visualRect(table.model().index(0, table.model().columnCount() - 1))
        handle = viewport
        origin = dict(table.action_rects(rect))["drag"].center()
        scroll = table
        tick = table._auto_scroll_drag
    else:
        window.reset_form(WordEntry("parent", [Sense("n.", "parent")],
                          [RelatedWord(f"child-{i}", [Sense("n.", "child")]) for i in range(30)]))
        qtbot.wait(40)
        scroll = window.form_scroll
        viewport = scroll.viewport()
        handle = window.blocks[1].indicator
        scroll.ensureWidgetVisible(handle)
        origin = handle.rect().center()
        tick = window.form_drag._scroll
    qtbot.mousePress(handle, Qt.MouseButton.LeftButton, pos=origin)
    qtbot.mouseMove(handle, origin + QPoint(15, 0), delay=20)
    if area == "list":
        assert table._drag_active
        table._drag_scroll.stop()
    else:
        assert window.form_drag.active
        window.form_drag.timer.stop()
    bar = scroll.verticalScrollBar()
    bar.setValue(400)
    before = bar.value()
    assert 0 < before < bar.maximum()
    def step(distance):
        point = QPoint(viewport.width() + 20,
                       -distance if direction < 0 else viewport.height() + distance)
        qtbot.mouseMove(handle, handle.mapFromGlobal(viewport.mapToGlobal(point)), delay=1)
        old = bar.value()
        tick()
        return direction * (bar.value() - old)
    near = step(1)
    far = step(120)
    assert 0 < near <= 3 < far <= 20
    if area == "list":
        target = table._drag_target
        source_id = table._drag_candidate[0]
    else:
        target = window.form_drag.target
        source = window.blocks[1]
    assert target > 0  # Outside scrolling advances the preview with the revealed content.
    point = QPoint(viewport.width() + 20, -120 if direction < 0 else viewport.height() + 120)
    qtbot.mouseRelease(handle, Qt.MouseButton.LeftButton,
                       pos=handle.mapFromGlobal(viewport.mapToGlobal(point)))
    if area == "list":
        assert repo.list_entries()[target].id == source_id
    else:
        assert window.blocks[target + 1] is source
