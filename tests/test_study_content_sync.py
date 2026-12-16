"""Ordinary-list writes must reach an already loaded study page."""
from datetime import date
from copy import deepcopy

import pytest

from vocabulary.domain import RelatedWord, Sense, WordEntry
from vocabulary.learning import StudyContext


@pytest.mark.parametrize('operation', ['main', 'name', 'translation', 'phonetic', 'delete',
                                       'form_edit', 'form_add', 'form_delete'])
def test_normal_edit_updates_warm_study_cache(window, repo, qtbot, monkeypatch, operation):
    context = StudyContext(date(2026, 11, 2), False)
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: context))
    entry = repo.save(WordEntry('main', [Sense('n.', 'main meaning')],
                               [RelatedWord('child', [Sense('n.', 'child meaning')])]))
    window.set_filter('study17')
    page = window.study_page
    page.reveal(entry.id, True)
    page.timer.pause()
    before = [tuple(row) for row in repo.connection.execute('SELECT * FROM memorize_vocabulary_17day')]
    histories = repo.study_task_histories()
    window.set_filter('pending')
    window.reveal(entry.id, True)
    if operation.startswith('form_'):
        window.reset_form(repo.get(entry.id))
        if operation == 'form_edit':
            window.blocks[1].rows[0].translation.setPlainText('changed')
        elif operation == 'form_add':
            window.add_block('new child', [Sense('v.', 'added')], related=True)
        else:
            block = window.blocks.pop()
            block.hide()
        assert window._save_form()
    else:
        table = window.table
        owner = -1 if operation == 'main' else 0
        column = 3 if operation == 'translation' else 1
        table.edit(table._entry_index(entry.id, owner, 0, column))
        editor = table.delegate.editor
        assert editor is not None
        if operation == 'translation':
            editor.setPlainText('changed')
        elif operation == 'phonetic':
            editor.phonetic.setText('changed')
        else:
            editor.setText('' if operation == 'delete' else 'renamed')
        assert table.delegate.submit()
    expected = repo.get(entry.id)
    window.set_filter('study17')  # Also flush queued changes on immediate tab return.
    qtbot.wait(10)
    assert page._entry_cache[entry.id] == expected
    assert next(task.entry for task in page.tasks if task.entry.id == entry.id) == expected
    assert all(row.entry == expected for row in page.model.rows if row.entry.id == entry.id)
    assert [tuple(row) for row in repo.connection.execute('SELECT * FROM memorize_vocabulary_17day')] == before
    assert repo.study_task_histories() == histories


@pytest.mark.parametrize('page_name', ['all', 'search', 'study17'])
@pytest.mark.parametrize('source_kind', ['main', 'related'])
def test_linked_sense_reorder_maps_study_selection_without_matching_duplicate_text(
        window, repo, monkeypatch, page_name, source_kind):
    context = StudyContext(date(2026, 11, 2), False)
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: context))
    senses = [Sense('n.', ''), Sense('n.', ''), Sense('v.', 'last')]
    a = repo.save(WordEntry('A', [Sense('n.', 'A')], [RelatedWord('B', deepcopy(senses))]))
    b = repo.save(WordEntry('B', deepcopy(senses)))
    c = repo.save(WordEntry('C', [Sense('n.', 'C')], [RelatedWord('B', deepcopy(senses))]))
    window.set_filter('study17')
    page = window.study_page
    page.set_global_hidden(False)
    source, owner = (b, -1) if source_kind == 'main' else (a, 0)
    dependent, dependent_owner = (a, 0) if source_kind == 'main' else (b, -1)
    page.table.setCurrentIndex(page.table._entry_index(dependent.id, dependent_owner, 0, 3))
    if page_name != 'study17':
        window.set_filter('all')
        if page_name == 'search':
            window.search_box.setText('B')
    monkeypatch.setattr(window.list_jobs, 'request', lambda *args, **kw: pytest.fail('pure sort must not requery'))
    window.move_word_sense(source.id, owner, 0, 2)
    assert page.table.view_state()[0] == (dependent.id, dependent_owner, 2, 3)
    expected = [senses[1], senses[2], senses[0]]
    for entry in (a, b, c):
        actual = repo.get(entry.id)
        target = actual if entry.id == b.id else actual.related[0]
        assert target.senses == expected
        assert page._entry_cache[entry.id] == actual


@pytest.mark.parametrize('operation', ['rename', 'add', 'delete'])
def test_linked_changes_update_every_loaded_study_group(window, repo, qtbot, monkeypatch, operation):
    context = StudyContext(date(2026, 11, 2), False)
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: context))
    a = repo.save(WordEntry('A', [Sense('n.', 'meaning')],
                           [RelatedWord('B', [Sense('n.', 'meaning')])]))
    b = repo.save(WordEntry('B', [Sense('n.', 'meaning')],
                           [RelatedWord('A', [Sense('n.', 'meaning')])]))
    c = repo.save(WordEntry('C', [Sense('n.', 'meaning')]))
    window.set_filter('study17')
    page = window.study_page
    page.set_global_hidden(False)
    window.set_filter('pending')
    window.reveal(a.id, True)
    if operation == 'add':
        window.reset_form(repo.get(a.id))
        window.add_block('C', [Sense('n.', 'meaning')], related=True)
        assert window._save_form()
    else:
        table = window.table
        table.edit(table._entry_index(a.id, 0, 0, 1))
        table.delegate.editor.setText('C' if operation == 'rename' else '')
        assert table.delegate.submit()
    window.set_filter('study17')
    qtbot.wait(10)
    for entry in (a, b, c):
        expected = repo.get(entry.id)
        assert page._entry_cache[entry.id] == expected
        assert next(task.entry for task in page.tasks if task.entry.id == entry.id) == expected
        assert all(row.entry == expected for row in page.model.rows if row.entry.id == entry.id)


@pytest.mark.parametrize('operation', ['edit', 'add', 'delete'])
def test_form_save_wins_over_queued_inline_change(window, repo, qtbot, monkeypatch, operation):
    context = StudyContext(date(2026, 11, 2), False)
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: context))
    entry = repo.save(WordEntry('main', [Sense('n.', 'meaning')],
                               [RelatedWord('child', [Sense('n.', 'original')])]))
    window.set_filter('study17')
    window.set_filter('pending')
    window.reveal(entry.id, True)
    table = window.table
    table.edit(table._entry_index(entry.id, 0, 0, 3))
    table.delegate.editor.setPlainText('earlier inline edit')
    assert table.delegate.submit()
    window.reset_form(repo.get(entry.id))
    if operation == 'edit':
        window.blocks[1].rows[0].translation.setPlainText('latest form edit')
    elif operation == 'add':
        window.add_block('another', [Sense('v.', 'added')], related=True)
    else:
        window.blocks.pop().hide()
    assert window._save_form()
    expected = repo.get(entry.id)
    window.set_filter('study17')
    qtbot.wait(10)
    assert window.study_page._entry_cache[entry.id] == expected
    assert next(task.entry for task in window.study_page.tasks if task.entry.id == entry.id) == expected


@pytest.mark.parametrize('source_kind', ['main', 'related'])
@pytest.mark.parametrize('field', ['translation', 'pos', 'phonetic', 'add_sense', 'remove_sense',
                                 'reorder_senses', 'form_reorder_senses'])
def test_same_named_content_reaches_main_related_and_completed_study_words(
        window, repo, qtbot, monkeypatch, source_kind, field):
    context = StudyContext(date(2026, 11, 2), False)
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: context))
    def child():
        return RelatedWord('b', [Sense('n.', 'first'), Sense('v.', 'second')], 'old')
    a = repo.save(WordEntry('A', [Sense('n.', 'A')], [child()]))
    b = repo.save(WordEntry('B', child().senses, phonetic='old', important=False))
    c = repo.save(WordEntry('C', [Sense('n.', 'C')], [child()]))
    repo.prepare_study(context)
    repo.set_flag(b.id, 'learned', True)
    b = repo.get(b.id)
    repo.complete_study(b.id, context)
    window.set_filter('study17')
    page = window.study_page
    page.toggle_completed(True)
    page.set_global_hidden(False)
    progress = [tuple(row) for row in repo.connection.execute('SELECT * FROM memorize_vocabulary_17day')]
    histories = repo.study_task_histories()
    window.set_filter('all')
    source, owner = (b, -1) if source_kind == 'main' else (a, 0)
    window.reveal(source.id, True)
    if field == 'reorder_senses':
        window.move_word_sense(source.id, owner, 0, 1)
    elif field == 'form_reorder_senses':
        window.reset_form(repo.get(source.id))
        window.blocks[owner + 1].move_sense(0, 1)
        assert window._save_form()
    elif field == 'add_sense':
        window.reset_form(repo.get(source.id))
        block = window.blocks[owner + 1]
        block.add_sense()
        block.rows[-1].pos.set_pos('adj.')
        block.rows[-1].translation.setPlainText('added')
        assert window._save_form()
    else:
        column = 2 if field == 'pos' else 1 if field == 'phonetic' else 3
        table = window.table
        table.edit(table._entry_index(source.id, owner, 0, column))
        editor = table.delegate.editor
        assert editor is not None
        if field == 'pos':
            editor.set_pos('adj.')
        elif field == 'phonetic':
            editor.phonetic.setText('new')
        else:
            editor.setPlainText('' if field == 'remove_sense' else 'changed')
        assert table.delegate.submit()
    window.set_filter('study17')
    qtbot.wait(10)
    expected = repo.get(b.id)
    assert repo.get(a.id).related[0].senses == expected.senses
    assert repo.get(c.id).related[0].senses == expected.senses
    assert repo.get(a.id).related[0].phonetic == expected.phonetic
    assert repo.get(c.id).related[0].phonetic == expected.phonetic
    assert expected.learned and not expected.important
    assert expected.sort_order == b.sort_order
    for original in (a, b, c):
        current = repo.get(original.id)
        assert page._entry_cache[original.id] == current
        assert next(task.entry for task in page.tasks + page.completed_tasks
                    if task.entry.id == original.id) == current
        assert all(row.entry == current for row in page.model.rows if row.entry.id == original.id)
    assert [tuple(row) for row in repo.connection.execute('SELECT * FROM memorize_vocabulary_17day')] == progress
    assert repo.study_task_histories() == histories
