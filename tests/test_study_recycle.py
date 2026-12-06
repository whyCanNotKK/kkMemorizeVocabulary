from datetime import date, datetime, timedelta
import sqlite3

import pytest

from vocabulary.domain import Sense, WordEntry
from vocabulary.learning import BEIJING, StudyContext, StudyDrawSettings
from vocabulary.storage import Repository
from vocabulary.study_transfer import parse_study_backup, serialize_study_backup


DAY = date(2026, 12, 6)
AM, PM = StudyContext(DAY, False), StudyContext(DAY, True)


def seed_batch(repo, day, count=4):
    """Seed coexisting untouched dates, which normal preparation now recycles."""
    maximum = repo.study_backup().group_counter
    words = [repo.save(WordEntry(f'{day}-{maximum}-{i}', [Sense('n.', 'test')]))
             for i in range(count)]
    with repo.connection:
        repo.connection.executemany('''INSERT INTO memorize_vocabulary_17day
            (word_id,group_number,create_day) VALUES (?,?,?)''',
            [(word.id, maximum + i // 2 + 1, day.isoformat()) for i, word in enumerate(words)])
        repo.connection.execute("INSERT OR REPLACE INTO settings VALUES ('study17.group_counter',?)",
                                (str(maximum + (count + 1) // 2),))
        repo.connection.execute("INSERT OR REPLACE INTO settings VALUES ('study_last_add_new_vocabulary',?)",
                                (day.isoformat(),))
    repo.write_study_draw_settings(StudyDrawSettings(2, 2))
    return words


def test_morning_only_recycles_old_dates_and_refresh_keeps_today_fixed(repo):
    yesterday = DAY - timedelta(days=1)
    old = seed_batch(repo, yesterday)
    old_context = StudyContext(yesterday, False)
    old_history = repo.start_study_task(old_context)
    today = seed_batch(repo, DAY)
    history = repo.start_study_task(AM)
    repo.save_study_duration(AM, 23)
    before = repo.study_backup()
    tasks = repo.prepare_study(AM)
    assert {task.entry.id for task in tasks} == {word.id for word in today}
    assert repo.study_backup().group_counter == before.group_counter
    assert len(repo.list_entries()) == 8
    assert repo.study_task_history(old_context) == old_history
    current = repo.study_task_history(AM)
    assert current.new_total == 4 and current.new_done == 0 and current.duration_seconds == 23
    assert current.started_at == history.started_at and not current.status
    assert all(repo.get(word.id) for word in old)
    snapshot = repo.study_backup()
    repo.write_study_draw_settings(StudyDrawSettings(1, 1))
    assert repo.prepare_study(AM) == tasks
    reopened = Repository(repo.path)
    try:
        assert reopened.prepare_study(AM) == tasks
        assert reopened.study_backup().records == snapshot.records
    finally:
        reopened.close()


@pytest.mark.parametrize('progress', ['morning', 'afternoon', 'stage2', 'stage0'])
def test_any_mark_in_any_group_protects_entire_date_including_advanced_words(repo, progress):
    old = seed_batch(repo, DAY - timedelta(days=1))
    with repo.connection:
        if progress in ('morning', 'afternoon'):
            repo.connection.execute(f'UPDATE memorize_vocabulary_17day SET {progress}_done=1 WHERE word_id=?',
                                    (old[0].id,))
        else:
            repo.connection.execute('''UPDATE memorize_vocabulary_17day
                SET stage=?,last_completed_on=? WHERE word_id=?''',
                (2 if progress == 'stage2' else 0, (DAY - timedelta(days=1)).isoformat(), old[0].id))
    before = repo.study_backup().records
    for include_today in (False, True):
        if include_today:
            repo.set_study_new_words_enabled(False, AM)
        else:
            repo.prepare_study(AM)
        assert repo.study_backup().records == before


@pytest.mark.parametrize('marked_today', [False, True])
def test_disable_cleans_old_and_today_unless_whole_date_is_protected(repo, marked_today):
    seed_batch(repo, DAY - timedelta(days=1))
    today = seed_batch(repo, DAY)
    if marked_today:
        repo.complete_study(today[0].id, AM)
    counter = repo.study_backup().group_counter
    repo.set_study_new_words_enabled(False, PM)
    records = repo.study_backup().records
    assert set(records) == ({word.text.casefold() for word in today} if marked_today else set())
    assert len(repo.list_entries()) == 8
    assert repo.study_backup().group_counter == counter
    assert not repo.study_new_words_enabled()
    repo.set_study_new_words_enabled(True, PM)
    assert repo.study_backup().records == records
    assert repo.study_new_words_enabled()
    tasks = repo.prepare_study(AM)
    if marked_today:
        assert {task.entry.id for task in tasks} == {word.id for word in today[1:]}
        assert repo.study_backup().group_counter == counter
    else:
        assert len(tasks) == 4
        assert all(task.group_number > counter for task in tasks)
        assert all(record['create_day'] == DAY.isoformat() for record in repo.study_backup().records.values())


def test_enable_does_not_delete_today_even_when_no_last_draw_marker(repo):
    repo.set_study_new_words_enabled(False, AM)
    today = seed_batch(repo, DAY)
    with repo.connection:
        repo.connection.execute("DELETE FROM settings WHERE key='study_last_add_new_vocabulary'")
    before = repo.study_backup().records
    repo.set_study_new_words_enabled(True, AM)
    assert repo.study_backup().records == before
    assert {task.entry.id for task in repo.prepare_study(AM)} == {word.id for word in today}


def test_disabled_morning_cleans_today_but_afternoon_refresh_never_cleans(repo):
    repo.set_study_new_words_enabled(False, AM)
    seed_batch(repo, DAY - timedelta(days=1))
    seed_batch(repo, DAY)
    before = repo.study_backup()
    assert len(repo.prepare_study(PM)) == 8
    assert repo.study_backup() == before
    assert repo.prepare_study(AM) == []
    assert repo.study_backup().group_counter == before.group_counter
    assert repo.study_backup().study_last_add_new_vocabulary is None


def test_startup_and_enable_accept_recyclable_candidates_without_drawing(repo, monkeypatch):
    seed_batch(repo, DAY - timedelta(days=1))
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: AM))
    assert not repo.has_new_study_words()
    before = repo.study_backup().records
    repo.initialize_study_new_words()
    assert repo.study_new_words_enabled() and repo.study_backup().records == before
    with repo.connection:
        repo._write_study_new_words_enabled(False)
    repo.set_study_new_words_enabled(True, AM)
    assert len(repo.study_backup().records) == 4
    assert all(record['create_day'] == DAY.isoformat() for record in repo.study_backup().records.values())


def test_recycling_preserves_future_dates_and_excludes_ordinary_learned_words(repo):
    old = seed_batch(repo, DAY - timedelta(days=1))
    for word in old:
        repo.set_flag(word.id, 'learned', True)
    future = seed_batch(repo, DAY + timedelta(days=1))
    repo.prepare_study(AM)
    assert set(repo.study_backup().records) == {word.text.casefold() for word in future}
    assert all(repo.get(word.id).learned for word in old)
    repo.set_study_new_words_enabled(False, PM)
    assert set(repo.study_backup().records) == {word.text.casefold() for word in future}


@pytest.mark.parametrize('failure', ['delete', 'draw', 'date', 'history'])
def test_cleanup_and_draw_rollback_together(repo, failure):
    seed_batch(repo, DAY - timedelta(days=1))
    repo.start_study_task(AM)
    before = repo.study_backup()
    target, event, when = {
        'delete': ('memorize_vocabulary_17day', 'DELETE', ''),
        'draw': ('memorize_vocabulary_17day', 'INSERT', ''),
        'date': ('settings', 'INSERT', "WHEN NEW.key='study_last_add_new_vocabulary'"),
        'history': ('study_task_history', 'UPDATE', ''),
    }[failure]
    repo.connection.execute(f'''CREATE TRIGGER fail_recycle BEFORE {event} ON {target} {when}
        BEGIN SELECT RAISE(ABORT,'recycle failed'); END''')
    with pytest.raises(sqlite3.IntegrityError, match='recycle failed'):
        repo.prepare_study(AM)
    assert repo.study_backup() == before


def test_disabling_failure_rolls_back_setting_and_progress(repo):
    seed_batch(repo, DAY)
    before = repo.study_backup()
    repo.connection.execute('''CREATE TRIGGER fail_close BEFORE DELETE ON memorize_vocabulary_17day
        BEGIN SELECT RAISE(ABORT,'close failed'); END''')
    with pytest.raises(sqlite3.IntegrityError, match='close failed'):
        repo.set_study_new_words_enabled(False, PM)
    assert repo.study_backup() == before


def test_cleanup_waits_until_five_am_and_reuses_current_priority_settings(repo, monkeypatch):
    old = seed_batch(repo, DAY - timedelta(days=1), count=10)
    for word in old:
        repo.set_flag(word.id, 'important', False)
    for i in range(10):
        repo.save(WordEntry(f'important-{i}', [Sense('n.', 'priority')], important=True))
    repo.write_study_draw_settings(StudyDrawSettings(5, 1))
    before = repo.study_backup()
    early = StudyContext.at(datetime(2026, 12, 6, 4, 59, 59, tzinfo=BEIJING))
    repo.prepare_study(early)
    assert repo.study_backup() == before
    monkeypatch.setattr('vocabulary.storage.random.sample',
                        lambda population, count: sorted(population, reverse=True)[:count])
    morning = StudyContext.at(datetime(2026, 12, 6, 5, tzinfo=BEIJING))
    tasks = repo.prepare_study(morning)
    assert len(tasks) == 5 and sum(task.entry.important for task in tasks) >= 4
    assert all(record['create_day'] == DAY.isoformat() for record in repo.study_backup().records.values())


def test_close_and_reopen_keep_history_time_and_do_not_double_count(repo):
    words = seed_batch(repo, DAY)
    repo.start_study_task(AM)
    repo.save_study_duration(AM, 12)
    repo.start_study_task(PM)
    repo.save_study_duration(PM, 19)
    repo.set_study_new_words_enabled(False, AM)
    for context, duration in ((AM, 12), (PM, 19)):
        history = repo.study_task_history(context)
        assert history.new_total == history.new_done == 0
        assert history.duration_seconds == duration and not history.status and history.ended_at is None
    repo.set_study_new_words_enabled(True, AM)
    for context, duration in ((AM, 12), (PM, 19)):
        history = repo.study_task_history(context)
        assert history.new_total == 4 and history.new_done == 0 and history.duration_seconds == duration
    for word in words:
        repo.complete_study(word.id, AM)
    history = repo.study_task_history(AM)
    assert history.status and history.new_total == history.new_done == 4


def test_removing_today_releases_lock_and_preserves_export_with_older_progress(repo):
    yesterday = DAY - timedelta(days=1)
    old = seed_batch(repo, yesterday)
    repo.complete_study(old[0].id, StudyContext(yesterday, True))
    seed_batch(repo, DAY)
    repo.set_study_new_words_enabled(False, AM)
    snapshot = repo.study_backup()
    assert snapshot.study_last_add_new_vocabulary == yesterday.isoformat()
    assert parse_study_backup(serialize_study_backup(snapshot)).records == snapshot.records
    repo.set_study_new_words_enabled(True, AM)
    assert len(repo.study_backup().records) == 8
    assert repo.study_backup().study_last_add_new_vocabulary == DAY.isoformat()


def test_ui_close_refreshes_tasks_pauses_and_reopen_resets_reveals(window, repo, monkeypatch):
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: AM))
    words = seed_batch(repo, DAY)
    window.set_filter('study17')
    page = window.study_page
    page.reveal(words[0].id, True)
    assert page.timer.running and words[0].id in page.revealed
    window.set_study_new_words(False, AM)
    assert page.tasks == [] and not page.timer.running
    assert page.new_count.accessibleName() == '新词：剩余0/0'
    assert not page.revealed and not page._known_ids
    window.set_study_new_words(True, AM)
    assert len(page.tasks) == 4 and not page.revealed
    assert page.new_count.accessibleName() == '新词：剩余4/4'
