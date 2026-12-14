from dataclasses import replace
from datetime import date, timedelta

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QHeaderView, QStyleOptionViewItem

from vocabulary.domain import RelatedWord, Sense, WordEntry
from vocabulary.learning import StudyContext, StudyTaskHistory
from vocabulary.storage import Repository
from vocabulary.study_history import (DURATION_COLUMN, EFFICIENCY_COLUMN, INTERVAL_COLUMN, NEW_COLUMN,
                                      REVIEW_COLUMN, STATUS_COLUMN, TOTAL_COLUMN, HistoryModel)


DAY = date(2026, 11, 5)
AM = StudyContext(DAY, False)
PM = StudyContext(DAY, True)


def record(day=DAY, afternoon=0, **changes):
    value = StudyTaskHistory(1, day.isoformat(), afternoon, f'{day.isoformat()}T08:00:00+08:00',
                             None, 1, 0, 5, 7, 2, 3)
    return replace(value, **changes)


def text(model, row, column):
    return model.data(model.index(row, column))


def status(model, row):
    return model.data(model.index(row, STATUS_COLUMN), Qt.ItemDataRole.AccessibleTextRole)


def period_label(model, row):
    return model.index(row, 1).data(Qt.ItemDataRole.ToolTipRole)


def test_empty_shows_today_only_and_today_afternoon_is_omitted_until_1500(qapp):
    model = HistoryModel()
    model.load([], AM)
    assert model.rowCount() == 1
    assert text(model, 0, 0) == DAY.isoformat()
    assert period_label(model, 0) == '上午'
    assert status(model, 0) == '完全没背单词'
    model.load([record(afternoon=1)], AM)
    assert model.rowCount() == 1 and period_label(model, 0) == '上午'
    model.load([record(DAY + timedelta(days=1))], AM)
    assert model.rowCount() == 1  # The displayed range ends today even for a clock-adjusted import.
    model.load([], PM)
    assert model.rowCount() == 2
    assert [period_label(model, row) for row in range(2)] == ['上午', '下午']


def test_gaps_are_virtual_dates_ascending_and_periods_paired(qapp):
    model = HistoryModel()
    earliest = DAY - timedelta(days=2)
    model.load([record(earliest), record(afternoon=1, id=2)], PM)
    assert model.rowCount() == 6
    assert [model.period(row) for row in range(6)] == [
        (earliest, 0), (earliest, 1), (DAY - timedelta(days=1), 0),
        (DAY - timedelta(days=1), 1), (DAY, 0), (DAY, 1)]
    assert status(model, 5) == '当前任务未完成'
    assert text(model, 1, 0) == ''  # Date is shared visually by the pair.
    assert status(model, 2) == status(model, 3) == '完全没背单词'
    assert text(model, 0, DURATION_COLUMN) == '0 m'
    assert text(model, 0, REVIEW_COLUMN) == '3 / 7' and text(model, 0, NEW_COLUMN) == '2 / 5'
    assert model.HEADERS == ('日期', '时段', '开始时间', '结束时间', '记忆间隔',
                             '总时长', '有效用时', '效率', '复习词', '新词', '状态')
    assert model.data(model.index(0, 0), Qt.ItemDataRole.BackgroundRole) == model.data(
        model.index(1, 0), Qt.ItemDataRole.BackgroundRole)
    model.load([record(earliest)], AM)
    assert model.rowCount() == 5
    assert model.period(3) == (DAY - timedelta(days=1), 1) and model.period(4) == (DAY, 0)


def test_memory_interval_uses_latest_completed_period_and_skips_gaps(qapp):
    model = HistoryModel()
    yesterday = DAY - timedelta(days=1)
    earlier = DAY - timedelta(days=3)
    current = record(afternoon=1, started_at=f'{DAY}T15:30:00+08:00')
    morning = record(started_at=f'{DAY}T08:00:00+08:00')
    previous = record(yesterday, 1, status=1, ended_at=f'{yesterday}T16:00:00+08:00')
    first = record(earlier, status=1, ended_at=f'{earlier}T08:00:00+08:00')
    model.load([current, morning, previous, first], PM)
    assert [text(model, row, INTERVAL_COLUMN) for row in range(8)] == [
        '—', '—', '—', '—', '—', '48 h', '16 h', '24 h']

    completed = replace(morning, status=1, ended_at=f'{DAY}T15:00:00+08:00')
    model.load([current, completed, previous, first], PM)
    assert text(model, 7, INTERVAL_COLUMN) == '1 h'
    model.load([current], PM)
    assert text(model, 1, INTERVAL_COLUMN) == '—'


@pytest.mark.parametrize('end_time,expected', [
    ('15:30:01', '0 h'), ('15:30:00', '1 h'), ('14:30:00', '2 h'), ('16:00:01', '—'),
])
def test_memory_interval_rounds_half_hours_up_and_omits_overlaps(qapp, end_time, expected):
    model = HistoryModel()
    morning = record(status=1, ended_at=f'{DAY}T{end_time}+08:00')
    afternoon = record(afternoon=1, started_at=f'{DAY}T16:00:00+08:00')
    model.load([morning, afternoon], PM)
    assert text(model, 1, INTERVAL_COLUMN) == expected


def test_period_icons_are_colored_with_tooltips_and_keep_their_own_records(qapp):
    model = HistoryModel()
    model.load([record(duration_seconds=60), record(afternoon=1, id=2, duration_seconds=3600)], PM)
    images = []
    for row, label in enumerate(('上午', '下午')):
        index = model.index(row, 1)
        assert index.data() == ''
        assert index.data(Qt.ItemDataRole.ToolTipRole) == label
        assert index.data(Qt.ItemDataRole.AccessibleTextRole) == label
        image = index.data(Qt.ItemDataRole.DecorationRole).pixmap(24, 24).toImage()
        pixels = [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())
                  if image.pixelColor(x, y).alpha() > 200]
        assert pixels
        assert any(color.red() > color.blue() if row == 0 else color.blue() > color.red()
                   for color in pixels)
        images.append(image)
    assert images[0] != images[1]
    assert text(model, 0, DURATION_COLUMN) == '1 m'
    assert text(model, 1, DURATION_COLUMN) == '60 m'


@pytest.mark.parametrize('end,active,total,efficiency', [
    ('23:00:29', 15, '0 m', '52%'),
    ('23:00:30', 15, '1 m', '50%'),
    ('23:01:40', 27, '2 m', '27%'),
    ('23:03:20', 5, '3 m', '3%'),
    ('23:03:20', 197, '3 m', '99%'),
    ('23:00:00', 1, '0 m', '—'),
    ('22:59:59', 1, '—', '—'),
    (None, 1, '—', '—'),
])
def test_total_and_efficiency_use_exact_elapsed_seconds(qapp, end, active, total, efficiency):
    model = HistoryModel()
    model.load([record(started_at=f'{DAY}T23:00:00+08:00', ended_at=f'{DAY}T{end}+08:00' if end else None,
                       status=int(end is not None), duration_seconds=active)], PM)
    assert text(model, 0, TOTAL_COLUMN) == total
    assert text(model, 0, EFFICIENCY_COLUMN) == efficiency
    assert text(model, 1, TOTAL_COLUMN) == text(model, 1, EFFICIENCY_COLUMN) == '—'


def test_history_reuses_timing_cache_until_record_changes(qapp):
    model = HistoryModel()
    saved = record(afternoon=1, started_at=f'{DAY}T23:00:30+08:00',
                   ended_at=f'{DAY + timedelta(days=1)}T00:00:00+08:00', status=1, duration_seconds=1785)
    period = (DAY.isoformat(), 1)
    model.load([saved], PM)
    assert text(model, 1, TOTAL_COLUMN) == '60 m'
    assert text(model, 1, EFFICIENCY_COLUMN) == '50%'
    model.load([replace(saved)], PM)
    assert model.records[period] is saved
    model.load([replace(saved, duration_seconds=3570)], PM)
    assert text(model, 1, TOTAL_COLUMN) == '60 m'
    assert text(model, 1, EFFICIENCY_COLUMN) == '100%'


def test_participant_count_includes_finished_future_and_learned_words_but_not_related(repo):
    assert repo.study_participant_count() == 0
    assert repo.study_completed_count() == 0
    entries = [repo.save(WordEntry(f'word-{i}', [Sense('n.', '')],
                                  [RelatedWord('child', [Sense('n.', '')])], learned=i == 2))
               for i in range(4)]
    with repo.connection:
        repo.connection.executemany('''INSERT INTO memorize_vocabulary_17day
            (word_id,group_number,stage,last_completed_on,create_day) VALUES (?,?,?,?,'2026-10-01')''', [
                (entries[0].id, 1, 1, None), (entries[1].id, 1, 15, DAY.isoformat()),
                (entries[2].id, 2, 0, DAY.isoformat())])
    assert repo.study_participant_count() == 3
    assert repo.study_completed_count() == 1
    assert len(repo.study_tasks(AM)) == 1
    reopened = Repository(repo.path)
    try:
        assert reopened.study_participant_count() == 3
        assert reopened.study_completed_count() == 1
    finally:
        reopened.close()


@pytest.mark.parametrize('collapsed', [False, True])
def test_history_header_count_stays_visible_with_matching_counter_style(window, repo, monkeypatch, collapsed, tmp_path, qtbot):
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: PM))
    window.resize(860, 640)
    qtbot.wait(10)
    entry = repo.save(WordEntry('word', [Sense('n.', '')]))
    window.set_filter('study17')
    panel = window.history_panel
    panel.set_collapsed(collapsed)
    assert panel.total_count.isVisible()
    assert panel.total_count.accessibleName() == '合计 0 个单词，彻底完成 0 个单词'
    with repo.connection:
        repo.connection.execute('''INSERT INTO memorize_vocabulary_17day
            (word_id,group_number,stage,last_completed_on,create_day) VALUES (?,1,0,?,'2026-10-01')''', (entry.id, DAY.isoformat()))
    panel.refresh()
    qtbot.wait(20)
    assert panel.total_count.accessibleName() == '合计 1 个单词，彻底完成 1 个单词'
    assert panel.total_count.toolTip() == '合计包括已经背完的和正在背的；彻底完成指第15阶段上下午均已完成'
    assert panel.total_count.textFormat() == Qt.TextFormat.RichText
    for label in (panel.total_count, window.study_page.review_count, window.study_page.new_count):
        assert 'font-size:22px;font-weight:700' in label.text()
    assert panel.total_count.text().count('font-size:22px;font-weight:700') == 2
    assert 'color:#4BEDFC' in panel.total_count.text()
    assert panel.total_count.geometry().left() > panel.collapse_button.geometry().right()
    assert panel.total_count.sizeHint().width() <= panel.total_count.width()
    assert panel.geometry().bottom() < window.centralWidget().height()
    window.grab().save(str(tmp_path / 'history-total.png'))


def test_history_total_updates_on_draw_completion_clear_restore_delete_and_reentry(window, repo, monkeypatch):
    now = [PM]
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: now[0]))
    entry = repo.save(WordEntry('word', [Sense('n.', '词')]))
    window.set_filter('study17')
    page, panel = window.study_page, window.history_panel
    assert not panel.collapsed and panel.total_count.accessibleName() == '合计 0 个单词，彻底完成 0 个单词'
    now[0] = AM
    page.reload()
    assert panel.total_count.accessibleName() == '合计 1 个单词，彻底完成 0 个单词'
    with repo.connection:
        repo.connection.execute(
            'UPDATE memorize_vocabulary_17day SET stage=15,last_completed_on=? WHERE word_id=?',
            ((DAY - timedelta(days=8)).isoformat(), entry.id))
    page.reload()
    backup = repo.study_backup()
    page.set_global_hidden(False)
    page.complete(entry.id, 'study')
    assert panel.total_count.accessibleName() == '合计 1 个单词，彻底完成 0 个单词'
    now[0] = PM
    page.reload()
    page.set_global_hidden(False)
    page.complete(entry.id, 'study')
    assert not page.tasks and panel.total_count.accessibleName() == '合计 1 个单词，彻底完成 1 个单词'
    window.clear_content('delete study record')
    assert panel.total_count.accessibleName() == '合计 0 个单词，彻底完成 0 个单词'
    repo.replace_study_progress(backup)
    page.load(PM)
    assert panel.total_count.accessibleName() == '合计 1 个单词，彻底完成 0 个单词'
    repo.delete(entry.id, PM)
    page.load(PM)
    assert panel.total_count.accessibleName() == '合计 0 个单词，彻底完成 0 个单词'
    window.set_filter('pending')
    window.set_filter('study17')
    assert panel.total_count.accessibleName() == '合计 0 个单词，彻底完成 0 个单词'


@pytest.mark.parametrize('has_tasks', [False, True])
def test_panel_defaults_on_entry_preserves_manual_state_within_page_and_keeps_form_independent(
        window, repo, monkeypatch, qtbot, has_tasks):
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: AM))
    if has_tasks:
        repo.save(WordEntry('word', [Sense('n.', '释义')]))
    panel = window.history_panel
    assert not window.form_collapsed
    window.set_filter('study17')
    assert panel.isVisible() and panel.collapsed == has_tasks
    assert panel.table.isVisible() != has_tasks
    qtbot.mouseClick(panel.collapse_button, Qt.MouseButton.LeftButton)
    assert panel.collapsed != has_tasks
    window.study_page.reload()
    assert panel.collapsed != has_tasks
    assert panel.height() <= window.centralWidget().height() // 2
    if has_tasks:
        assert status(panel.model, 0) == '完全没背单词'
    assert repo.study_task_histories() == []
    window.set_filter('pending')
    assert not panel.isVisible() and not window.form_collapsed and window.editor_body.isVisible()
    window.set_form_collapsed(True)
    window.set_filter('study17')
    assert panel.collapsed == has_tasks and panel.table.isVisible() != has_tasks
    window.set_filter('pending')
    assert window.form_collapsed


def test_panel_opens_on_reentry_after_completion_even_with_completed_words_visible(window, repo, monkeypatch):
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: AM))
    entry = repo.save(WordEntry('word', [Sense('n.', '释义')]))
    window.set_filter('study17')
    page, panel = window.study_page, window.history_panel
    assert panel.collapsed
    page.set_global_hidden(False)
    page.complete(entry.id, 'study')
    assert not page.tasks and panel.collapsed
    page.toggle_completed(True)
    assert page.model.rowCount() > 0
    window.set_filter('pending')
    window.set_filter('study17')
    assert not page.tasks and page.model.rowCount() > 0
    assert not panel.collapsed and panel.table.isVisible()


def test_history_live_timer_and_completion_refresh(window, repo, monkeypatch, qtbot, tmp_path):
    from vocabulary.domain import Sense, WordEntry
    word = repo.save(WordEntry('example', [Sense('n.', '例子')]))
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: AM))
    window.set_filter('study17')
    page, panel = window.study_page, window.history_panel
    panel.set_collapsed(False)
    ticks = [0]
    page.timer.clock = lambda: ticks[0]
    page.toggle_timer()
    assert status(panel.model, 0) == '当前任务未完成'
    ticks[0] = 1234_000_000
    panel.update_live()
    assert text(panel.model, 0, DURATION_COLUMN) == '0 m'
    page.update_elapsed()
    assert page.elapsed_label.text() == '1 s'
    assert repo.study_task_history(AM).duration_seconds == 0  # Displaying history does not write time.
    page.set_global_hidden(False)
    page.complete(word.id, 'study')
    assert status(panel.model, 0) == '已完成'
    assert text(panel.model, 0, NEW_COLUMN) == '1 / 1'
    assert text(panel.model, 0, DURATION_COLUMN) == '0 m'
    qtbot.wait(20)
    window.grab().save(str(tmp_path / 'study-history.png'))


def test_history_opens_at_bottom_and_preserves_manual_scrolling(window, monkeypatch, qtbot):
    now = [AM]
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: now[0]))
    monkeypatch.setattr(window.repository, 'study_task_histories', lambda: [record(DAY - timedelta(days=10))])
    panel = window.history_panel
    bar = panel.table.verticalScrollBar()

    def latest_visible():
        last = panel.model.index(panel.model.rowCount() - 1, 1)
        return (bar.value() == bar.maximum() > 0
                and panel.table.viewport().rect().contains(panel.table.visualRect(last)))

    window.set_filter('study17')
    qtbot.waitUntil(latest_visible)
    now[0] = PM
    panel.update_live()
    qtbot.waitUntil(latest_visible)
    bar.setValue(2)
    panel.refresh()
    qtbot.wait(20)
    assert bar.value() == 2
    panel.set_collapsed(True)
    panel.set_collapsed(False)
    qtbot.waitUntil(latest_visible)
    bar.setValue(0)
    window.set_filter('pending')
    window.set_filter('study17')
    qtbot.waitUntil(latest_visible)


def test_live_clock_adds_afternoon_at_boundary(window, monkeypatch):
    now = [AM]
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: now[0]))
    window.set_filter('study17')
    panel = window.history_panel
    panel.set_collapsed(False)
    assert panel.model.rowCount() == 1
    now[0] = PM
    panel.update_live()
    assert panel.model.rowCount() == 2
    assert [period_label(panel.model, row) for row in range(2)] == ['上午', '下午']
    assert panel.table.rowSpan(0, 0) == 2
    assert window.study_page.context == AM  # History does not change the task's frozen context.


@pytest.mark.parametrize('context', [AM, PM])
def test_dates_merge_only_same_day_and_center_across_periods(window, context, tmp_path):
    window.set_filter('study17')
    panel = window.history_panel
    panel.set_collapsed(False)
    model, table = panel.model, panel.table
    model.load([record(DAY - timedelta(days=2))], context)
    panel.update_height()
    row = 0
    while row < model.rowCount():
        day, _ = model.period(row)
        span = 1 if day == DAY and not context.afternoon else 2
        assert table.rowSpan(row, 0) == span
        assert table.columnSpan(row, 0) == 1
        index = model.index(row, 0)
        assert index.data() == day.isoformat()
        assert index.data(Qt.ItemDataRole.TextAlignmentRole) == Qt.AlignmentFlag.AlignCenter
        rect = table.visualRect(index)
        assert rect.height() == sum(table.rowHeight(r) for r in range(row, row + span))
        if span == 2:
            assert rect == table.visualRect(model.index(row + 1, 0))
        for column in range(1, model.columnCount()):
            assert table.rowSpan(row, column) == 1
        row += span
    table.grab().save(str(tmp_path / 'merged-history-dates.png'))


def test_date_spans_rebuild_after_refresh_and_day_changes(window, monkeypatch):
    now = [PM]
    records = [record(DAY - timedelta(days=1))]
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: now[0]))
    monkeypatch.setattr(window.repository, 'study_task_histories', lambda: records)
    window.set_filter('study17')
    panel = window.history_panel
    panel.set_collapsed(False)
    assert panel.table.rowSpan(0, 0) == panel.table.rowSpan(2, 0) == 2
    now[0] = StudyContext(DAY + timedelta(days=1), False)
    panel.update_live()
    assert panel.table.rowSpan(0, 0) == panel.table.rowSpan(2, 0) == 2
    assert panel.table.rowSpan(4, 0) == 1
    records.clear()
    panel.refresh()
    assert panel.model.rowCount() == 1
    assert panel.table.rowSpan(0, 0) == 1


@pytest.mark.parametrize('kind,tooltip,label', [
    ('missing', '未完成', '完全没背单词'), ('completed', '已完成', '已完成'),
    ('unfinished', '未完成', '历史任务未完成'), ('current', '进行中', '当前任务未完成'),
])
def test_status_last_column_uses_icons_and_preserves_accessible_meaning(qapp, kind, tooltip, label):
    model = HistoryModel()
    records = [] if kind == 'missing' else [record()]
    if kind == 'completed':
        records = [record(status=1, ended_at=f'{DAY.isoformat()}T09:12:34+08:00')]
    context = PM if kind == 'unfinished' else AM
    model.load(records, AM, context)
    index = model.index(0, STATUS_COLUMN)
    assert index.data() == ''
    assert not index.data(Qt.ItemDataRole.DecorationRole).isNull()
    assert index.data(Qt.ItemDataRole.ToolTipRole) == tooltip
    assert index.data(Qt.ItemDataRole.AccessibleTextRole) == label


def test_date_tooltip_shows_weekday_for_both_periods(qapp):
    model = HistoryModel()
    model.load([record(date(2026, 11, 2))], StudyContext(date(2026, 11, 8), True))
    assert model.rowCount() == 14
    for row, weekday in enumerate(('周一', '周二', '周三', '周四', '周五', '周六', '周日')):
        for period in (0, 1):
            assert model.index(row * 2 + period, 0).data(Qt.ItemDataRole.ToolTipRole) == weekday


def test_history_columns_scale_from_default_proportions_and_keep_three_fixed_columns(window, qtbot):
    window.set_filter('study17')
    panel = window.history_panel
    panel.set_collapsed(False)
    table = panel.table
    qtbot.wait(20)
    baseline = [table.columnWidth(column) for column in range(panel.model.columnCount())]

    for width in (1400, 860, 1200, 1040):
        window.resize(width, 820)
        qtbot.wait(20)
        viewport_width = table.viewport().width()
        actual = [table.columnWidth(column) for column in range(panel.model.columnCount())]
        assert sum(actual) == viewport_width
        assert table.horizontalScrollBar().maximum() == 0
        for column in (0, 1, STATUS_COLUMN):
            assert actual[column] == baseline[column]
        columns = [column for column in range(panel.model.columnCount()) if column not in (0, 1, STATUS_COLUMN)]
        available = sum(actual[column] for column in columns)
        original = sum(baseline[column] for column in columns)
        for column in columns:
            assert actual[column] == pytest.approx(baseline[column] * available / original, abs=2)

    panel.set_collapsed(True)
    window.resize(860, 640)
    panel.set_collapsed(False)
    panel.model.load([record(DAY - timedelta(days=i)) for i in range(20)], PM)
    panel.update_height()
    qtbot.wait(20)
    assert table.verticalScrollBar().isVisible()
    assert sum(table.columnWidth(column) for column in range(panel.model.columnCount())) == table.viewport().width()
    assert table.horizontalScrollBar().maximum() == 0
    panel.model.load([], PM)
    panel.update_height()
    qtbot.wait(20)
    assert not table.verticalScrollBar().isVisible()
    assert sum(table.columnWidth(column) for column in range(panel.model.columnCount())) == table.viewport().width()


def test_history_duration_centers_groups_and_aligns_minute_units(window, qtbot):
    durations = (1, 10, 60, 600, 3600, 6000, 61, 601, 3660, 36600)
    window.resize(window.minimumSize())
    window.set_filter('study17')
    panel = window.history_panel
    panel.set_collapsed(False)
    model, table = panel.model, panel.table
    model.load([record(DAY - timedelta(days=len(durations) - 1 - i), duration_seconds=value)
                for i, value in enumerate(durations)], PM)
    qtbot.wait(20)
    option = QStyleOptionViewItem()
    table.initViewItemOption(option)
    option.rect = QRect(0, 0, table.columnWidth(DURATION_COLUMN), table.rowHeight(0))

    def ink_bounds(row):
        image = QImage(option.rect.size(), QImage.Format.Format_RGB32)
        painter = QPainter(image)
        table.itemDelegate().paint(painter, option, model.index(row, DURATION_COLUMN))
        painter.end()
        columns = [x for x in range(image.width())
                   if any(image.pixelColor(x, y).red() > 100 for y in range(image.height()))]
        return min(columns), max(columns)

    bounds = [ink_bounds(2 * i) for i in range(len(durations))]
    for first, second in zip(bounds[::2], bounds[1::2]):
        assert first[1] == second[1]  # Adding a digit keeps the unit in place.
    assert len({right for _, right in bounds}) == 1  # Minute units stay aligned, including blank hours.
    assert bounds[0][0] > bounds[5][0]  # The number grows into its reserved slot.
    assert text(model, 10, DURATION_COLUMN) == '100 m'
    assert table.columnWidth(DURATION_COLUMN) >= table.horizontalHeader().minimumSectionSize()


def test_history_duration_paints_all_digits_at_minimum_window_width(window, qtbot, monkeypatch):
    window.resize(window.minimumSize())
    window.set_filter('study17')
    panel = window.history_panel
    panel.set_collapsed(False)
    model, table = panel.model, panel.table
    model.load([record(duration_seconds=7140, status=1, ended_at=f'{DAY}T19:42:00+08:00'),
                record(afternoon=1, duration_seconds=1368)], PM)
    qtbot.wait(20)
    option = QStyleOptionViewItem()
    table.initViewItemOption(option)
    option.rect = QRect(0, 0, table.columnWidth(DURATION_COLUMN), table.rowHeight(0))

    drawn = []
    draw_text = QPainter.drawText

    def capture(painter, *args):
        drawn.append(args[-1])
        return draw_text(painter, *args)

    monkeypatch.setattr(QPainter, 'drawText', capture)
    image = QImage(option.rect.size(), QImage.Format.Format_RGB32)
    painter = QPainter(image)
    try:
        for row, column in ((0, DURATION_COLUMN), (1, DURATION_COLUMN),
                            (0, TOTAL_COLUMN), (0, EFFICIENCY_COLUMN)):
            option.rect.setWidth(table.columnWidth(column))
            table.itemDelegate().paint(painter, option, model.index(row, column))
    finally:
        painter.end()
    assert drawn == ['119', 'm', '22', 'm', '702', 'm', '17', '%']
    assert table.columnWidth(TOTAL_COLUMN) == pytest.approx(table.columnWidth(DURATION_COLUMN), abs=1)
    assert table.columnWidth(2) == pytest.approx(table.columnWidth(3), abs=1)
    assert table.horizontalHeader().sectionResizeMode(2) == QHeaderView.ResizeMode.Fixed


def test_history_count_slash_stays_centered_for_different_digit_counts(window, qtbot):
    window.resize(window.minimumSize())
    window.set_filter('study17')
    panel = window.history_panel
    panel.set_collapsed(False)
    model, table = panel.model, panel.table
    assert table.columnWidth(REVIEW_COLUMN) == pytest.approx(table.columnWidth(NEW_COLUMN), abs=1)
    assert table.horizontalHeader().sectionResizeMode(REVIEW_COLUMN) == QHeaderView.ResizeMode.Fixed
    counts = ((2, 7), (22, 230), (230, 230), (1234, 12000))
    model.load([record(DAY - timedelta(days=i), review_done=done, review_total=total,
                       new_done=done, new_total=total)
                for i, (done, total) in enumerate(counts)], PM)
    qtbot.wait(20)
    option = QStyleOptionViewItem()
    table.initViewItemOption(option)

    def slash_pixels(row, column):
        option.rect = QRect(0, 0, table.columnWidth(column), table.rowHeight(row))
        image = QImage(option.rect.size(), QImage.Format.Format_RGB32)
        painter = QPainter(image)
        table.itemDelegate().paint(painter, option, model.index(row, column))
        painter.end()
        center = option.rect.center().x()
        half_width = option.fontMetrics.horizontalAdvance('/') // 2 + 1
        return {(x - center, y) for x in range(center - half_width, center + half_width + 1)
                for y in range(image.height()) if image.pixelColor(x, y).red() > 100}

    for column in (REVIEW_COLUMN, NEW_COLUMN):
        reference = slash_pixels(0, column)
        assert reference
        for i in range(1, len(counts)):
            assert slash_pixels(2 * i, column) == reference


@pytest.mark.parametrize('afternoon,end,tooltip', [
    (0, None, None),
    (0, f'{DAY}T14:59:59+08:00', None),
    (0, f'{DAY}T15:00:00+08:00', '上午任务跨时段完成'),
    (0, f'{DAY}T15:18:00+08:00', '上午任务跨时段完成'),
    (0, f'{DAY + timedelta(days=1)}T05:00:00+08:00', '上午任务跨时段完成'),
    (1, f'{DAY}T15:18:00+08:00', None),
    (1, f'{DAY + timedelta(days=1)}T00:18:00+08:00', '次日凌晨'),
])
def test_morning_completion_after_1500_uses_existing_white_star(qapp, afternoon, end, tooltip):
    from vocabulary.theme import icon

    model = HistoryModel()
    model.load([record(afternoon=afternoon, ended_at=end, status=int(end is not None))], PM)
    index = model.index(afternoon, 3)
    assert index.data(Qt.ItemDataRole.ToolTipRole) == tooltip
    marker = index.data(Qt.ItemDataRole.DecorationRole)
    if tooltip:
        assert marker.pixmap(14, 14).toImage() == icon('sparkle', '#e8edf4').pixmap(14, 14).toImage()
    else:
        assert marker is None
    expected = end[11:16].replace(':', '：') if end else '—'
    assert index.data() == expected
    assert model.index(afternoon, 2).data(Qt.ItemDataRole.DecorationRole) is None


def test_morning_start_after_1500_does_not_show_completion_star(qapp):
    model = HistoryModel()
    model.load([record(started_at=f'{DAY}T15:05:00+08:00',
                       ended_at=f'{DAY}T15:18:00+08:00', status=1)], PM)
    assert model.index(0, 2).data(Qt.ItemDataRole.DecorationRole) is None
    assert model.index(0, 2).data(Qt.ItemDataRole.ToolTipRole) is None
    assert model.index(0, 3).data(Qt.ItemDataRole.ToolTipRole) == '上午任务跨时段完成'


def test_times_hide_seconds_and_long_durations_have_hour_minute_tooltips(qapp):
    model = HistoryModel()
    start = f'{DAY.isoformat()}T08:12:59+08:00'
    end = f'{(DAY + timedelta(days=1)).isoformat()}T00:03:41+08:00'
    model.load([record(started_at=start, ended_at=end, status=1)], AM)
    assert text(model, 0, 2) == '08：12'
    assert text(model, 0, 3) == '00：03'
    assert model.index(0, 3).data(Qt.ItemDataRole.ToolTipRole) == '次日凌晨'
    assert model.index(0, TOTAL_COLUMN).data(Qt.ItemDataRole.ToolTipRole) == '15 h 51 m'
    for column in range(2, STATUS_COLUMN):
        if column not in (3, TOTAL_COLUMN):
            assert model.index(0, column).data(Qt.ItemDataRole.ToolTipRole) is None
    model.load([record()], AM)
    assert text(model, 0, 3) == '—'
    for column in (TOTAL_COLUMN, DURATION_COLUMN):
        assert model.index(0, column).data(Qt.ItemDataRole.ToolTipRole) is None
    for minutes, expected in ((59, None), (60, '1 h 0 m'), (100, '1 h 40 m'), (120, '2 h 0 m')):
        model.load([record(ended_at=f'{DAY}T{8 + minutes // 60:02d}:{minutes % 60:02d}:00+08:00',
                           duration_seconds=minutes * 60, status=1)], PM)
        for column in (TOTAL_COLUMN, DURATION_COLUMN):
            assert model.index(0, column).data(Qt.ItemDataRole.ToolTipRole) == expected
            assert model.index(1, column).data(Qt.ItemDataRole.ToolTipRole) is None
        assert model.index(0, EFFICIENCY_COLUMN).data(Qt.ItemDataRole.ToolTipRole) is None


def test_current_status_follows_frozen_task_even_when_paused_or_clock_passes_1500(window, repo, monkeypatch):
    from vocabulary.domain import Sense, WordEntry
    repo.save(WordEntry('word', [Sense('n.', '释义')]))
    now = [AM]
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: now[0]))
    window.set_filter('study17')
    page, panel = window.study_page, window.history_panel
    page.toggle_timer()
    page.toggle_timer()
    panel.set_collapsed(False)
    assert not page.timer.running and status(panel.model, 0) == '当前任务未完成'
    now[0] = PM
    panel.update_live()
    assert status(panel.model, 0) == '当前任务未完成'
    assert status(panel.model, 1) == '完全没背单词'
    page.reload()
    assert status(panel.model, 0) == '历史任务未完成'
