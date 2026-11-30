import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication, QToolTip

from vocabulary.pagination import PaginationBar, page_slots


@pytest.mark.parametrize('total,current,expected', [
    (0, None, []),
    (1, 1, [1]),
    (11, 6, list(range(1, 12))),
    (12, 1, [*range(1, 9), None, None, 12]),
    (12, 5, [*range(1, 9), None, None, 12]),
    (12, 6, [*range(1, 9), None, None, 12]),
    (12, 7, [1, None, None, *range(5, 13)]),
    (12, 12, [1, None, None, *range(5, 13)]),
    (13, 7, [1, None, None, *range(5, 10), None, None, 13]),
    (20, 6, [*range(1, 9), None, None, 20]),
    (20, 7, [1, None, None, *range(5, 10), None, None, 20]),
    (20, 10, [1, None, None, *range(8, 13), None, None, 20]),
    (20, 14, [1, None, None, *range(12, 17), None, None, 20]),
    (20, 15, [1, None, None, *range(13, 21)]),
])
def test_page_slots_examples(total, current, expected):
    assert page_slots(current, total) == expected


def test_page_slots_invariants_across_page_counts():
    for total in [*range(1, 151), 1000, 10000]:
        for current in range(1, total + 1):
            slots = page_slots(current, total)
            pages = [value for value in slots if value is not None]
            assert len(slots) == min(total, 11)
            assert pages == sorted(set(pages))
            assert pages[0] == 1 and pages[-1] == total
            assert set(range(max(1, current - 2), min(total, current + 2) + 1)) <= set(pages)
            dots = {i for i, value in enumerate(slots) if value is None}
            assert dots <= {1, 2, 8, 9}
            assert (1 in dots) == (2 in dots) and (8 in dots) == (9 in dots)


def test_all_page_buttons_show_the_same_paging_shortcut(qtbot, themed_app):
    bar = PaginationBar()
    qtbot.addWidget(bar)
    bar.show()
    for current, total in [(1, 1), (6, 12), (7, 12), (10, 20)]:
        bar.set_page(current, total * 500, page_size=500)
        for control in bar.page_buttons.values():
            assert control.toolTip() == control.parentWidget().toolTip() == 'Ctrl+←/→'
        control = bar.page_buttons[current]
        point = control.rect().center()
        QApplication.sendEvent(control, QHelpEvent(QEvent.Type.ToolTip, point, control.mapToGlobal(point)))
        assert QToolTip.isVisible() and QToolTip.text() == 'Ctrl+←/→'
        QToolTip.hideText()


def test_navigation_is_requested_without_committing_new_page(qtbot, themed_app):
    bar = PaginationBar()
    qtbot.addWidget(bar)
    bar.show()
    bar.set_page(2, 1100, page_size=500)
    requested = []
    bar.pageRequested.connect(requested.append)
    qtbot.mouseClick(bar.page_buttons[3], Qt.MouseButton.LeftButton)
    assert requested == [3]
    assert bar.page_number == 2 and bar.page_buttons[2].property('active')
    assert bar.summary_label.text() == '当前 501–1000'
    qtbot.mouseClick(bar.page_buttons[2], Qt.MouseButton.LeftButton)
    assert requested == [3]
    bar.set_page(3, 1100, page_size=500)
    assert not bar.page_buttons[3].isEnabled() and bar.page_buttons[2].isEnabled()
    bar.set_loading(True)
    assert all(not control.isEnabled() for control in bar.page_buttons.values())
    assert '正在更新' in bar.summary_label.text()
    bar.set_loading(False)
    assert bar.page_buttons[1].isEnabled() and not bar.page_buttons[3].isEnabled()


def test_empty_single_page_and_reduced_page_count(qtbot):
    bar = PaginationBar()
    qtbot.addWidget(bar)
    bar.show()
    assert bar.page_number is None and bar.page_count == 0 and not bar.page_buttons
    assert bar.summary_label.text() == '当前 0–0'
    bar.set_page(1, 1, page_size=500)
    assert list(bar.page_buttons) == [1] and not bar.page_buttons[1].isEnabled()
    assert bar.summary_label.text() == '当前 1–1'
    bar.set_page(10, 10000, page_size=500)
    bar.set_page(10, 600, page_size=500)
    assert bar.page_number == 2 and list(bar.page_buttons) == [1, 2]
    assert bar.summary_label.text() == '当前 501–600'


def test_fixed_slots_switch_numbers_and_inert_ellipses(qtbot, themed_app):
    bar = PaginationBar()
    qtbot.addWidget(bar)
    bar.resize(820, 50)
    bar.show()
    bar.set_page(6, 6000, page_size=500)
    controls = [control for _, control, _ in bar._slots]
    requested = []
    bar.pageRequested.connect(requested.append)
    for slot, control, ellipsis in bar._slots:
        if ellipsis.isVisible():
            assert ellipsis.text() == '...' and ellipsis.focusPolicy() == Qt.FocusPolicy.NoFocus
            qtbot.mouseClick(ellipsis, Qt.MouseButton.LeftButton)
        else:
            assert not control.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert not requested
    bar.set_page(7, 6000, page_size=500)
    assert [control for _, control, _ in bar._slots] == controls
    assert list(bar.page_buttons) == [1, *range(5, 13)]
    qtbot.mouseClick(bar.page_buttons[5], Qt.MouseButton.LeftButton)
    assert requested == [5]
    assert bar.page_number == 7


@pytest.mark.parametrize('total', [11, 12, 20, 2000])
def test_eleven_slots_fit_minimum_window_width(qtbot, themed_app, total):
    bar = PaginationBar()
    qtbot.addWidget(bar)
    bar.resize(820, 50)
    bar.set_page(total // 2, total * 500, page_size=500)
    bar.show()
    qtbot.wait(5)
    assert len({slot.width() for slot, _, _ in bar._slots if slot.isVisible()}) == 1
    assert bar.rect().contains(bar.summary_label.geometry())
    for slot, control, ellipsis in bar._slots:
        if slot.isVisible():
            assert bar.rect().contains(slot.geometry())
            widget = control if control.isVisible() else ellipsis
            assert slot.rect().contains(widget.geometry())
