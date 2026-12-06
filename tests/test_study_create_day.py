"""First study dates survive progress changes, migration and interchange."""
from datetime import date, timedelta
import json
import sqlite3

import pytest

from vocabulary import migration
from vocabulary.domain import Sense, ValidationError, WordEntry
from vocabulary.learning import StudyContext
from vocabulary.storage import Repository
from vocabulary.study_transfer import parse_study_backup, serialize_study_backup


DAY = date(2026, 12, 6)


def v10_database(path):
    connection = sqlite3.connect(path)
    for name in migration.MIGRATIONS[:10]:
        connection.executescript(migration.read_migration(name))
    for word_id, stage in enumerate((1, 2, 4, 7, 15, 0, 0), 1):
        connection.execute('INSERT INTO words(id,text,normalized_text) VALUES (?,?,?)',
                           (word_id, f'word{word_id}', f'word{word_id}'))
        last = None if stage == 1 else ('2026-11-14' if word_id == 7 else '2026-12-05')
        connection.execute('''INSERT INTO memorize_vocabulary_17day
            (word_id,group_number,stage,last_completed_on) VALUES (?,?,?,?)''',
                           (word_id, word_id, stage, last))
    connection.execute('PRAGMA user_version=10')
    connection.commit()
    return connection


@pytest.mark.parametrize('instant', ['2026-12-06T02:00:00Z', '2026-12-06T20:59:59Z'])
def test_v10_backfill_uses_learning_day_and_preserves_existing_data(tmp_path, monkeypatch, instant):
    path = tmp_path / 'v10.sqlite3'
    connection = v10_database(path)
    before = connection.execute('SELECT * FROM memorize_vocabulary_17day ORDER BY word_id').fetchall()
    read = migration.read_migration
    monkeypatch.setattr(migration, 'read_migration',
                        lambda name: read(name).replace("'now'", repr(instant)))
    migration.migrate_database(connection)
    after = connection.execute('SELECT * FROM memorize_vocabulary_17day ORDER BY word_id').fetchall()
    assert [row[:-1] for row in after] == before
    assert [row[-1] for row in after] == [
        '2026-12-05', '2026-12-04', '2026-12-02', '2026-11-29',
        '2026-11-21', '2026-11-20', '2026-10-31']
    assert connection.execute('PRAGMA user_version').fetchone()[0] == 11
    assert connection.execute('PRAGMA foreign_key_check').fetchall() == []
    connection.close()
    reopened = Repository(path)
    try:
        assert [tuple(row) for row in reopened.connection.execute(
            'SELECT * FROM memorize_vocabulary_17day ORDER BY word_id')] == after
        reopened.delete(1)
        assert reopened.connection.execute(
            'SELECT 1 FROM memorize_vocabulary_17day WHERE word_id=1').fetchone() is None
    finally:
        reopened.close()


def test_failed_v11_backfill_rolls_back_schema_and_rows(tmp_path, monkeypatch):
    connection = v10_database(tmp_path / 'rollback.sqlite3')
    before = connection.execute('SELECT * FROM memorize_vocabulary_17day').fetchall()
    read = migration.read_migration
    with monkeypatch.context() as patch:
        patch.setattr(migration, 'read_migration', lambda name: read(name) + '\nSELECT * FROM missing;')
        with pytest.raises(sqlite3.OperationalError):
            migration.migrate_database(connection)
    assert connection.execute('PRAGMA user_version').fetchone()[0] == 10
    assert connection.execute('SELECT * FROM memorize_vocabulary_17day').fetchall() == before
    assert connection.execute("SELECT name FROM sqlite_master WHERE name LIKE '%v11'").fetchall() == []
    migration.migrate_database(connection)
    connection.close()


def test_draw_date_survives_all_stages_refresh_and_backup_restore(repo, tmp_path):
    word = repo.save(WordEntry('creation', [Sense('n.', 'date')]))
    repo.prepare_study(StudyContext(DAY, False))
    for offset in (0, 1, 3, 6, 14):
        for afternoon in (False, True):
            repo.complete_study(word.id, StudyContext(DAY + timedelta(days=offset), afternoon))
            assert repo.study_backup().records['creation']['create_day'] == DAY.isoformat()
    repo.prepare_study(StudyContext(DAY + timedelta(days=20), False))
    document = json.loads(serialize_study_backup(repo.study_backup()))
    assert document['version'] == 9
    restored = Repository(tmp_path / 'restored.sqlite3')
    try:
        backup = parse_study_backup(json.dumps(document))
        restored.import_entries(backup.words)
        restored.replace_study_progress(backup)
        assert restored.study_backup().records == backup.records
        assert backup.records['creation']['create_day'] == DAY.isoformat()
    finally:
        restored.close()


@pytest.mark.parametrize('invalid', [None, '', 20261206, '2026-02-30', '20261206', '2026-12-6',
                                    '2026-12-06T00:00:00', '0000-01-01'])
def test_invalid_creation_dates_rejected_by_database_and_backup(repo, invalid):
    word = repo.save(WordEntry('invalid', [Sense('n.', 'date')]))
    repo.prepare_study(StudyContext(DAY, False))
    document = json.loads(serialize_study_backup(repo.study_backup()))
    document['study_records']['invalid']['create_day'] = invalid
    with pytest.raises(ValidationError, match='首次学习日期'):
        parse_study_backup(json.dumps(document))
    with pytest.raises(sqlite3.IntegrityError), repo.connection:
        repo.connection.execute('UPDATE memorize_vocabulary_17day SET create_day=? WHERE word_id=?',
                                (invalid, word.id))
