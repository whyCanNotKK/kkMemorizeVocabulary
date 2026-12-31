from datetime import date
import json

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QHelpEvent, QKeyEvent, QTextDocument
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QToolTip

from vocabulary.domain import DEFAULT_SHORTCUTS, RelatedWord, Sense, ValidationError, WordEntry
from vocabulary.learning import StudyContext
from vocabulary.shortcuts import RESERVED_DIGITS, SettingsDialog
from vocabulary.storage import Repository
from vocabulary.study_transfer import parse_study_backup, serialize_study_backup
from vocabulary.theme import copy_word_tooltip
from vocabulary.transfer import parse_entries, serialize_entries
from vocabulary.word_clipboard import FORMAT, decode, encode


CTRL = Qt.KeyboardModifier.ControlModifier
LEFT = Qt.MouseButton.LeftButton
RIGHT = Qt.MouseButton.RightButton
REPLACEMENT = RelatedWord("新词", [Sense("v.", "第一行\n第二行"), Sense("n.", ""), Sense("else", "其他")], "/ʌ/")


def clip(text=None):
    clipboard = QApplication.clipboard()
    if text is not None:
        clipboard.setText(text)
    return clipboard.text()


def numeric(qtbot, number, modifier=CTRL):
    qtbot.keyClick(QApplication.focusWidget(), getattr(Qt.Key, f"Key_{number}"), modifier)


def paste(qtbot, field, word=REPLACEMENT):
    field.setFocus()
    clip(encode(word))
    qtbot.keyClick(field, Qt.Key.Key_V, CTRL)


def entry_with_children(repo, *, learned=False):
    return repo.save(WordEntry("main", [Sense("n.", "main"), Sense("v.", "more")],
                               [RelatedWord(name, [Sense("n.", name), Sense("v.", "")])
                                for name in ("first", "second")], learned=learned))


def press_paste(qtbot, field):
    """Use the existing clipboard without writing a new single-word payload."""
    field.setFocus()
    qtbot.keyClick(field, Qt.Key.Key_V, CTRL)


def copied(text, translation="new"):
    return RelatedWord(text, [Sense("n.", translation)], "/new/")


def spelling_point(label, part):
    text = label.text()
    metrics = label.fontMetrics()
    left = (label.width() - metrics.horizontalAdvance(text)) // 2
    x = left + metrics.horizontalAdvance(text[:text.index(part)]) + metrics.horizontalAdvance(part) // 2
    return QPoint(x, label.height() // 2)


def test_copied_word_hover_highlights_only_the_deletion_target(window, qtbot):
    window.resize(860, 640)
    label = window.pagination.copied_words
    for spelling in ("first", "tea cup", "last"):
        window.copy_whole_word(copied(spelling))
    QApplication.processEvents()  # Let the empty label resize to the text height.

    def snapshot():
        return label.grab().toImage().scaled(label.size())

    def sample(image, part):
        center = spelling_point(label, part)
        return image.copy(center.x() - 5, center.y() - 8, 10, 16)

    qtbot.mouseMove(label, pos=spelling_point(label, "已复制整词："))
    plain = snapshot()
    qtbot.mouseMove(label, pos=spelling_point(label, "cup"))
    hovered = snapshot()
    for part in ("tea", "cup"):
        background = sample(hovered, part).pixelColor(5, 1)
        assert background.red() > 2 * max(background.green(), background.blue())
    word_rect, _ = label.target_at(spelling_point(label, "cup"))
    for x in (word_rect.left() - 2, word_rect.right() + 2):
        padding = QPoint(x, word_rect.center().y())
        assert hovered.pixelColor(padding).name() == label.HOVER_COLOR
        assert label.target_at(padding) is None
    separator = spelling_point(label, " · ")
    assert hovered.pixelColor(separator) == plain.pixelColor(separator)
    for part in ("first", "last"):
        assert sample(hovered, part) == sample(plain, part)
    qtbot.mouseMove(label, pos=separator)
    assert snapshot() == plain
    point = spelling_point(label, "last")
    qtbot.mouseMove(label, pos=point)
    assert sample(snapshot(), "last") != sample(plain, "last")
    qtbot.mouseMove(window.pagination, pos=QPoint(label.x() + point.x(), 1))
    assert snapshot() == plain
    qtbot.mouseMove(label, pos=point)
    qtbot.mouseClick(label, LEFT, pos=point)
    after_delete = snapshot()
    qtbot.mouseMove(label, pos=spelling_point(label, "已复制整词："))
    assert snapshot() == after_delete


def test_remove_copied_word_updates_paste_and_preserves_draft(window, qtbot):
    window.resize(860, 640)
    label = window.pagination.copied_words
    field = window.blocks[0].word
    field.setFocus()
    words = [copied("pot"), copied("tea · cup"), copied("can")]
    for word in words:
        window.copy_whole_word(word)
    point = spelling_point(label, "cup")
    qtbot.mouseMove(label, pos=point)
    assert label.cursor().shape() == Qt.CursorShape.PointingHandCursor
    QApplication.sendEvent(label, QHelpEvent(QEvent.Type.ToolTip, point, label.mapToGlobal(point)))
    assert QToolTip.text() == "删除"
    for part in ("已复制整词：", " · "):
        qtbot.mouseClick(label, LEFT, pos=spelling_point(label, part))
    qtbot.mouseClick(label, RIGHT, pos=point)
    qtbot.mousePress(label, LEFT, pos=point)
    qtbot.mouseRelease(label, LEFT, pos=spelling_point(label, "pot"))
    assert label.text() == "已复制整词：pot · tea · cup · can"
    qtbot.mouseClick(label, LEFT, pos=point)
    assert field.hasFocus() and label.text() == "已复制整词：pot · can"
    assert decode(clip()) == words[-1]
    press_paste(qtbot, field)
    draft = window.form_value()
    assert draft.text == "pot" and draft.related == [words[-1]]
    qtbot.mouseClick(label, LEFT, pos=spelling_point(label, "can"))
    assert label.text() == "已复制整词：pot" and decode(clip()) == words[0]
    qtbot.mouseClick(label, LEFT, pos=spelling_point(label, "pot"))
    assert not label.text() and not clip() and not window.word_clipboard.has_batch
    assert window.form_value() == draft


def test_remove_copied_word_during_inline_edit_and_external_copy(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    table = window.table
    table.edit(table._entry_index(entry.id, 0))
    editor = table.delegate.editor
    editor.setText("draft")
    label = window.pagination.copied_words
    for spelling in ("pot", "can"):
        window.copy_whole_word(copied(spelling))
    qtbot.mouseClick(label, LEFT, pos=spelling_point(label, "pot"))
    assert label.text() == "已复制整词：can"
    assert editor.hasFocus() and editor.text() == "draft" and repo.get(entry.id) == entry
    point = spelling_point(label, "can")
    qtbot.mousePress(label, LEFT, pos=point)
    clip("newer copy")
    qtbot.mouseRelease(label, LEFT, pos=point)
    assert clip() == "newer copy" and not label.text()


def test_remove_hidden_copied_word_from_ellipsis(window, qtbot):
    window.resize(860, 640)
    label = window.pagination.copied_words
    label.setFixedWidth(240)
    for spelling in ("first", "long" * 60, "last"):
        window.copy_whole_word(copied(spelling))
    assert label.text().endswith("…") and "last" not in label.text()
    qtbot.mouseClick(label, LEFT, pos=spelling_point(label, "…"))
    menu = QApplication.activePopupWidget()
    assert isinstance(menu, QMenu) and menu.toolTipsVisible()
    action = menu.actions()[-1]
    assert action.text() == "last" and action.toolTip() == "删除"
    point = menu.actionGeometry(action).intersected(menu.rect()).center()
    qtbot.mouseMove(menu, pos=point)
    qtbot.mouseClick(menu, LEFT, pos=point)
    assert "last" not in label.toolTip()
    assert decode(clip()) == copied("long" * 60)


def test_continuous_copy_preference_is_local(repo):
    entry_with_children(repo)
    assert repo.continuous_copy_enabled()
    words = serialize_entries(repo.list_entries())
    study = serialize_study_backup(repo.study_backup())
    revision = repo.content_revision
    repo.set_continuous_copy_enabled(False)
    assert repo.content_revision == revision
    assert serialize_entries(repo.list_entries()) == words
    assert serialize_study_backup(repo.study_backup()) == study
    repo.import_entries(parse_entries(words))
    repo.replace_study_progress(parse_study_backup(study))
    reopened = Repository(repo.path)
    try:
        assert not reopened.continuous_copy_enabled()
    finally:
        reopened.close()


def test_continuous_copy_switch_clears_batch_and_keeps_single_paste(window, repo, qtbot, monkeypatch):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    label = window.pagination.copied_words
    window.copy_whole_word(copied("pot"))
    window.copy_whole_word(copied("can"))
    assert label.text() == "已复制整词：pot · can"

    def toggle(dialog):
        assert dialog.continuous_copy_toggle.isChecked() == repo.continuous_copy_enabled()
        dialog.continuous_copy_toggle.click()
        return 0

    monkeypatch.setattr(SettingsDialog, "exec", toggle)
    window.open_settings()
    assert not repo.continuous_copy_enabled()
    assert not label.text()
    press_paste(qtbot, window.blocks[0].word)
    assert window.form_value().text == "can" and not window.form_value().related
    window.copy_whole_word(copied("pan"))
    window.copy_whole_word(copied("lid"))
    qtbot.keyClick(window.blocks[0].word, Qt.Key.Key_Q, CTRL)
    assert not label.text()
    table = window.table
    index = table._entry_index(entry.id, 0, 0, 3)
    table.setCurrentIndex(index)
    table.edit(index)
    press_paste(qtbot, table.delegate.editor)
    assert window.model.rows[0].entry.related == [copied("lid"), entry.related[1]]
    table.delegate.cancel()
    window.open_settings()
    assert repo.continuous_copy_enabled()
    window.copy_whole_word(copied("cup"))
    window.copy_whole_word(copied("pot"))
    assert label.text() == "已复制整词：cup · pot"


def test_clear_copied_words_removes_last_payload_but_preserves_other_copies(window, qtbot):
    field = window.blocks[0].word
    field.setText("draft")
    field.setFocus()
    window.copy_whole_word(copied("pot"))
    window.copy_whole_word(copied("can"))
    qtbot.keyClick(field, Qt.Key.Key_Q, CTRL)
    assert field.hasFocus() and not window.pagination.copied_words.text()
    assert not clip()
    press_paste(qtbot, field)
    assert field.text() == "draft" and len(window.blocks) == 1
    window.copy_whole_word(copied("cup"))
    assert window.pagination.copied_words.text() == "已复制整词：cup"
    for content in (encode(copied("cup")), "ordinary"):
        clip(content)
        qtbot.keyClick(field, Qt.Key.Key_Q, CTRL)
        assert clip() == content


def test_clear_copied_words_remap_updates_hint_and_binding(window, repo, qtbot):
    dialog = SettingsDialog(window.shortcuts, window)
    qtbot.addWidget(dialog)
    dialog.show()
    action = "clear_copied_words"
    assert list(dialog.editors)[-1] == action
    assert any(label.text() == "清空已复制整词" for label in dialog.findChildren(QLabel))
    hint = "已复制单词会在页码右边看到。\n{}或普通复制其他内容会清空当前复制。"
    assert dialog.copy_hint.text() == hint.format("Ctrl+Q")
    dialog.buttons[action].click()
    qtbot.keyClick(dialog.editors[action], Qt.Key.Key_G, Qt.KeyboardModifier.AltModifier)
    assert dialog.copy_hint.text() == hint.format("Alt+G")
    assert repo.shortcuts()[action] == "Alt+G"
    dialog.close()
    window.activateWindow()
    window.table.setFocus()
    qtbot.waitUntil(window.table.hasFocus)
    window.copy_whole_word(copied("pot"))
    qtbot.keyClick(window.table, Qt.Key.Key_Q, CTRL)
    assert window.pagination.copied_words.text() == "已复制整词：pot"
    qtbot.keyClick(window.table, Qt.Key.Key_G, Qt.KeyboardModifier.AltModifier)
    assert not window.pagination.copied_words.text()
    dialog.restore_button.click()
    assert dialog.copy_hint.text() == hint.format("Ctrl+Q")
    assert dialog.editors[action].text() == "Ctrl+Q"


def test_clear_copied_words_upgrade_preserves_existing_ctrl_q(repo):
    with repo.connection:
        repo.connection.execute("DELETE FROM settings WHERE key='clear_copied_words'")
    repo.write_shortcuts({"save": "Ctrl+Q"})
    reopened = Repository(repo.path)
    try:
        assert reopened.shortcuts()["save"] == "Ctrl+Q"
        assert reopened.shortcuts()["clear_copied_words"] == "Ctrl+Shift+Q"
    finally:
        reopened.close()


def test_continuous_copy_save_failure_keeps_batch(window, repo, monkeypatch):
    window.copy_whole_word(copied("pot"))
    window.copy_whole_word(copied("can"))
    repo.connection.execute("""CREATE TRIGGER reject_copy BEFORE INSERT ON settings
        WHEN NEW.key='copy.continuous' BEGIN SELECT RAISE(ABORT, 'failed'); END""")

    def interact(dialog):
        dialog.continuous_copy_toggle.click()
        assert dialog.continuous_copy_toggle.isChecked()
        return 0

    monkeypatch.setattr(SettingsDialog, "exec", interact)
    window.open_settings()
    assert repo.continuous_copy_enabled()
    assert window.pagination.copied_words.text() == "已复制整词：pot · can"


def test_batch_mixed_sources_repeat_paste_and_ordinary_copy(window, repo, qtbot):
    source = entry_with_children(repo)
    window.refresh()
    window.table.select_entry(source.id)
    window.table.setFocus()
    numeric(qtbot, 2)
    window.reset_form(source)
    qtbot.mouseClick(window.blocks[0].rows[0].copy_button, LEFT)
    label = window.pagination.copied_words
    assert label.text() == "已复制整词：first · main"
    window.blocks[1].word.setText(" FIRST ")
    window.blocks[1].phonetic.setText("/changed/")
    window.blocks[1].indicator.copyRequested.emit()
    assert label.text() == "已复制整词：main · FIRST"
    window.copy_whole_word(RelatedWord())
    assert label.text() == "已复制整词：main · FIRST"
    window.reset_form()
    press_paste(qtbot, window.blocks[0].word)
    draft = window.form_value()
    assert draft.text == source.text and draft.senses == source.senses
    assert draft.related == [RelatedWord("FIRST", source.related[0].senses, "/changed/")]
    assert label.text() == "已复制整词：main · FIRST"
    qtbot.keyClick(window.blocks[0].word, Qt.Key.Key_Escape)
    assert not window.form_value().text and len(window.blocks) == 1
    press_paste(qtbot, window.blocks[0].word)
    assert window.form_value() == draft
    window.blocks[1].phonetic.setText("edited")
    press_paste(qtbot, window.blocks[0].word)
    assert window.form_value() == draft
    window.copy_whole_word(copied("can"))
    assert label.text() == "已复制整词：main · FIRST · can"
    clip("ordinary")
    assert not label.text()
    window.blocks[0].word.selectAll()
    press_paste(qtbot, window.blocks[0].word)
    assert window.blocks[0].word.text() == "ordinary"
    window.copy_whole_word(copied("pot"))
    assert label.text() == "已复制整词：pot"
    window.copy_text("pot")
    assert not label.text()


def test_batch_elision_and_rejected_paste_preserve_queue(window, qtbot):
    window.resize(860, 640)
    bar = window.pagination
    bar.set_page(6, 1700)
    label = bar.copied_words
    words = [copied("extraordinarily-long-word-" + str(i)) for i in range(4)]
    for word in words:
        window.copy_whole_word(word)
    qtbot.waitUntil(lambda: bool(label.toolTip()))
    expected = "已复制整词：" + " · ".join(word.text for word in words)
    assert label.toolTip() == expected
    assert label.text().endswith("…")
    assert label.geometry().left() > bar._slots[-1][0].geometry().right()
    assert label.geometry().right() < bar.summary_label.geometry().left()
    assert window.word_clipboard.paste(lambda batch: False)
    bar.set_page(7, 1700)
    assert label.toolTip() == expected
    press_paste(qtbot, window.blocks[0].word)
    assert window.form_value().related == words[1:]
    assert label.toolTip() == expected
    clip("ordinary")
    assert not label.text() and not label.toolTip()


def test_batch_same_as_main_preserves_target_and_newer_copy_on_undo(window, qtbot):
    original = WordEntry("cup", [Sense("v.", "old")], [copied("lid")])
    window.reset_form(original)
    window.copy_whole_word(copied("CUP"))
    field = window.blocks[1].word
    press_paste(qtbot, field)
    assert window.form_value().senses == copied("cup").senses
    assert window.form_value().related == original.related
    window.copy_whole_word(copied("pot"))
    qtbot.keyClick(field, Qt.Key.Key_Escape)
    assert window.form_value() == original
    assert window.pagination.copied_words.text() == "已复制整词：CUP · pot"
    press_paste(qtbot, field)
    assert window.form_value().senses == copied("cup").senses
    assert window.form_value().related == [copied("pot")]


@pytest.mark.parametrize("empty", [False, True])
def test_form_batch_replaces_duplicates_and_undo_from_inserted_word(window, qtbot, empty):
    original = WordEntry("cup", [Sense("n.", "old")],
                         [copied("can", "old"), copied("lid"), RelatedWord() if empty else copied("pan"),
                          copied("jar")])
    window.reset_form(original)
    target = window.blocks[3]
    for word in [copied("CUP"), copied("pot"), copied("CAN")]:
        window.copy_whole_word(word)
    press_paste(qtbot, target.phonetic)
    result = window.form_value()
    assert result.text == "cup" and result.senses == copied("CUP").senses
    assert result.phonetic == "/new/"
    assert result.related == [copied("lid"), copied("pot"), copied("CAN"), copied("jar")]
    assert window.blocks[2] is target
    window.blocks[-1].word.setText("unrelated edit")
    inserted = window.blocks[3].word
    inserted.setFocus()
    qtbot.keyClick(inserted, Qt.Key.Key_Escape)
    original.related[-1].text = "unrelated edit"
    assert window.form_value() == original
    assert window.blocks[3] is target
    assert window.pagination.copied_words.text() == "已复制整词：CUP · pot · CAN"


@pytest.mark.parametrize("owner", [-1, 1])
def test_inline_batch_preview_cancel_and_save(window, repo, qtbot, owner):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    table = window.table
    original = table._entry_index(entry.id, owner, 1, 3)
    words = [copied("pot"), copied("FIRST")]
    if owner >= 0:
        words.insert(0, copied("MAIN"))
    for word in words:
        window.copy_whole_word(word)
    for cancel in [True, False]:
        table.setCurrentIndex(original)
        table.edit(original)
        press_paste(qtbot, table.delegate.editor)
        preview = window.model.rows[0].entry
        assert preview.text == ("pot" if owner == -1 else "main")
        assert preview.senses == copied("pot").senses
        assert preview.related == ([copied("FIRST"), entry.related[1]] if owner == -1
                                   else [copied("pot"), copied("FIRST")])
        assert window.pagination.copied_words.text() == "已复制整词：" + " · ".join(word.text for word in words)
        assert repo.get(entry.id) == entry
        editor = table.delegate.editor
        assert editor.toPlainText() == "new"
        if cancel:
            qtbot.keyClick(editor, Qt.Key.Key_Escape)
            assert window.model.rows[0].entry == entry
            assert table.currentIndex() == original
        else:
            editor.setPlainText("revised")
            assert table.delegate.submit()
            saved = repo.get(entry.id)
            assert [word.text for word in saved.related] == [word.text for word in preview.related]
            assert (saved if owner == -1 else saved.related[0]).senses == [Sense("n.", "revised")]
            assert saved.text == preview.text
            assert saved.id == entry.id and saved.important == entry.important
    # The same batch is still available in the other editor after commit.
    window.reset_form()
    press_paste(qtbot, window.blocks[0].word)
    assert window.form_value().text == words[0].text
    assert window.form_value().senses == words[0].senses
    assert window.form_value().related == words[1:]


def test_inline_batch_rollback_and_retry_keep_full_preview(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    table = window.table
    table.edit(table._entry_index(entry.id, 0))
    for text in ("pot", "can"):
        window.copy_whole_word(copied(text))
    press_paste(qtbot, table.delegate.editor)
    expected = [copied("pot"), copied("can"), entry.related[1]]
    with repo.connection:
        repo.connection.execute("""CREATE TRIGGER reject_batch BEFORE INSERT ON related_words
            WHEN NEW.text = 'can' BEGIN SELECT RAISE(ABORT, 'reject can'); END""")
    assert not table.delegate.submit()
    assert repo.get(entry.id) == entry and table.delegate.editor is not None
    assert window.model.rows[0].entry.related == expected
    assert window.pagination.copied_words.text() == "已复制整词：pot · can"
    with repo.connection:
        repo.connection.execute("DROP TRIGGER reject_batch")
    assert table.delegate.submit()
    assert repo.get(entry.id).related == expected


def action_point(table, index, action):
    return dict(table.action_rects(table.visualRect(index), index.data(Qt.ItemDataRole.UserRole)))[action].center()


@pytest.mark.parametrize('page', ['pending', 'all', 'learned', 'study17', 'form', 'form_new'])
def test_related_arrow_right_click_copies_that_words_complete_content(window, repo, qtbot, monkeypatch, page):
    entry = entry_with_children(repo, learned=page == 'learned')
    monkeypatch.setattr(StudyContext, 'now', classmethod(lambda cls: StudyContext(date(2026, 11, 6), False)))
    clip('sentinel')
    if page.startswith('form'):
        window.reset_form(WordEntry('draft', entry.senses, entry.related) if page == 'form_new' else entry)
        child = window.blocks[2]
        child.word.setText('draft second')
        child.phonetic.setText('/draft/')
        expected = child.value()
        document = QTextDocument()
        document.setHtml(child.indicator.toolTip())
        assert document.toPlainText().splitlines() == ['按住拖动改变关联词排序', '整词复制 · \ufffc']
        assert child.rows[0].drag_handle.toolTip() == '按住拖动改变释义排序'
        qtbot.wait(20)
        qtbot.mouseClick(child.indicator, RIGHT)
        assert not window.form_drag.active and window.form_drag.candidate is None
        assert repo.get(entry.id) == entry
    else:
        window.set_filter(page)
        table = window.current_table()
        table.set_entry_revealed(entry.id, True)
        table.select_entry(entry.id)
        index = table._entry_index(entry.id, owner=1)
        table.scrollTo(index)
        point = table.visualRect(index).topLeft() + QPoint(10, 15)
        qtbot.mouseClick(table.viewport(), RIGHT, pos=point)
        expected = entry.related[1]
        assert table.delegate.editor is None
        assert not table.dragging
    assert decode(clip()) == expected


def test_word_clipboard_protocol():
    payload = encode(RelatedWord(" 新词 ", [Sense("v.", "第一行\n第二行"), Sense("n.", ""),
                                       Sense("其他", "其他"), Sense()], " /ʌ/ "))
    assert decode(payload) == REPLACEMENT
    document = json.loads(payload)
    assert set(document) == {"format", "version", "text", "phonetic", "senses"}
    assert document["format"] == FORMAT and document["version"] == 1
    assert decode('{"format":"kkMemorizeVocabulary","words":[]}') is None
    assert decode("ordinary text") is None
    for changes in ({"version": True}, {"version": 2}, {"related": []}, {"text": " "},
                    {"phonetic": None}, {"senses": []}, {"senses": [{"pos": "x", "translation": ""}]}):
        with pytest.raises(ValidationError):
            decode(json.dumps(document | changes))


@pytest.mark.parametrize("page", ["pending", "all", "learned", "study17"])
def test_list_copy_hidden_then_related_right_click(window, repo, qtbot, monkeypatch, page):
    entry = entry_with_children(repo, learned=page == "learned")
    context = StudyContext(date(2026, 11, 6), False)
    monkeypatch.setattr(StudyContext, "now", classmethod(lambda cls: context))
    window.set_filter(page)
    window.refresh()
    table = window.current_table()
    table.select_entry(entry.id)
    table.setFocus()
    action_index = table.model().index(0, table.action_column)
    assert table.model().rows[0].hidden
    expected_actions = {
        "pending": ["drag", "speak", "copy", "edit", "learned", "trash"],
        "all": ["drag", "speak", "copy", "edit", "learned", "trash"],
        "learned": ["drag", "speak", "copy", "edit", "learned", "trash"],
        "study17": ["speak", "copy", "study"],
    }
    assert list(dict(table.action_rects(table.visualRect(action_index)))) == expected_actions[page]
    if page != "study17":
        mark = '标记为"待记" · F4' if page == "learned" else '标记为"记下" · F4'
        for action, tooltip in [("edit", "编辑单词 · " + window.shortcuts.labels()['edit_selected']), ("learned", mark)]:
            point = action_point(table, action_index, action)
            event = QHelpEvent(QEvent.Type.ToolTip, point, table.viewport().mapToGlobal(point))
            QApplication.sendEvent(table.viewport(), event)
            assert QToolTip.text() == tooltip
    point = action_point(table, action_index, "copy")
    help_event = QHelpEvent(QEvent.Type.ToolTip, point, table.viewport().mapToGlobal(point))
    QApplication.sendEvent(table.viewport(), help_event)
    assert QToolTip.text() == copy_word_tooltip()
    document = QTextDocument()
    document.setDefaultFont(table.font())
    document.setHtml(QToolTip.text())
    document.adjustSize()
    assert document.begin().layout().lineCount() == 1
    qtbot.mouseClick(table.viewport(), LEFT, pos=point)
    assert decode(clip()) == RelatedWord(entry.text, entry.senses, "")
    assert window.toast.label.text() == "已复制：main的拼写、音标和所有释义"
    numeric(qtbot, 3)
    assert decode(clip()) == entry.related[1]
    assert table.model().rows[0].hidden
    table.revealRequested.emit(entry.id, True)
    window.move_related_word(entry.id, 1, 0)
    child = next(i for i, row in enumerate(table.model().rows) if row.owner == 0 and row.sense == 1)
    point = table.visualRect(table.model().index(child, table.action_column)).center()
    qtbot.mouseClick(table.viewport(), RIGHT, pos=point)
    assert decode(clip()) == entry.related[1]
    table.select_entry(entry.id)
    numeric(qtbot, 2)
    assert decode(clip()) == entry.related[1]
    before_notice = window.toast.label.text()
    numeric(qtbot, 9)
    assert decode(clip()) == entry.related[1]
    assert window.toast.label.text() == before_notice

    for row_number, column, expected in [
            (0, 0, entry.text), (1, 1, entry.text), (child, 0, entry.related[1].text),
            (child, 1, entry.related[1].text), (child, table.action_column, entry.related[1].text)]:
        index = table.model().index(row_number, column)
        table.scrollTo(index)
        clip("sentinel")
        qtbot.mouseClick(table.viewport(), RIGHT, pos=table.visualRect(index).center())
        assert decode(clip()).text == expected

    table.scrollTo(action_index)
    point = action_point(table, action_index, "copy")
    clip("sentinel")
    qtbot.mouseClick(table.viewport(), RIGHT, pos=point)
    assert clip() == "sentinel"
    rect = table.visualRect(action_index)
    qtbot.mouseClick(table.viewport(), RIGHT, pos=QPoint(rect.right() - 2, rect.center().y()))
    assert decode(clip()).text == entry.text


def test_focus_routes_form_and_list_and_keeps_search_inert(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.refresh()
    window.table.select_entry(entry.id)
    form = WordEntry("draft", [Sense("n.", ""), Sense("v.", "verb")],
                     [RelatedWord("draft child", [Sense("n.", "")])])
    window.reset_form(form)
    main, child = window.blocks
    child.phonetic.setFocus()
    numeric(qtbot, 2, CTRL | Qt.KeyboardModifier.KeypadModifier)
    assert decode(clip()) == form.related[0]
    assert not main.rows[0].copy_button.isHidden() and main.rows[1].copy_button.isHidden()
    qtbot.mouseClick(main.rows[0].copy_button, LEFT)
    assert decode(clip()) == RelatedWord(form.text, form.senses)
    main.move_sense(0, 1)
    assert not main.rows[0].copy_button.isHidden() and main.rows[1].copy_button.isHidden()
    child.rows[0].pos.setCurrentIndex(-1)
    numeric(qtbot, 2)
    assert window.toast.label.text() == "整词复制失败：释义词性不能为空"
    assert decode(clip()).text == form.text
    numeric(qtbot, 9)
    assert window.toast.label.text() == "整词复制失败：释义词性不能为空"
    assert decode(clip()).text == form.text
    window.search_box.setFocus()
    numeric(qtbot, 1)
    assert decode(clip()).text == form.text
    window.global_hide_button.setFocus()
    assert window.search_box.hasFocus()
    numeric(qtbot, 1)
    assert decode(clip()).text == form.text
    window.table.setFocus()
    numeric(qtbot, 1)
    assert decode(clip()).text == entry.text
    assert window.filter_name == "pending" and repo.get(entry.id) == entry
    window.table.clearSelection()
    numeric(qtbot, 1)
    assert window.toast.label.text() == "已复制：main的拼写、音标和所有释义"
    assert decode(clip()).text == entry.text


def test_form_right_click_hits_only_blank_word_columns(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.reset_form(entry)
    qtbot.wait(20)
    for block in window.blocks[:2]:
        window.form_scroll.ensureWidgetVisible(block)
        for widget in (block.word, block.phonetic, block.rows[0].copy_button):
            assert block.rows[0].copy_button.toolTip() == copy_word_tooltip()
            x = widget.mapTo(block, widget.rect().center()).x()
            last = block.rows[-1]
            y = last.mapTo(block, last.rect().center()).y()
            clip("sentinel")
            qtbot.mouseClick(block, RIGHT, pos=QPoint(x, y))
            assert decode(clip()) == block.value()

    block = window.blocks[0]
    window.form_scroll.ensureWidgetVisible(block)
    clip("sentinel")
    for widget in (block.word, block.phonetic, block.rows[0].copy_button, block.rows[1].translation):
        point = widget.mapTo(block, widget.rect().center())
        qtbot.mouseClick(block, RIGHT, pos=point)
        assert clip() == "sentinel"


def test_form_copy_from_open_pos_dropdown(window, qtbot):
    window.reset_form(WordEntry("draft", [Sense("n.", "")]))
    pos = window.blocks[0].rows[0].pos
    pos.setFocus()
    pos.showPopup()
    qtbot.waitUntil(lambda: QApplication.activePopupWidget() is not None)
    numeric(qtbot, 1)
    assert decode(clip()) == RelatedWord("draft", [Sense("n.", "")])
    assert QApplication.activePopupWidget() is not None
    qtbot.keyClick(pos.view(), Qt.Key.Key_2)
    assert pos.currentData() == "v."


def test_list_copy_from_open_pos_picker(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    table = window.table
    index = window.model.index(0, 2)
    table.setCurrentIndex(index)
    table.edit(index)
    editor = table.delegate.editor
    qtbot.waitUntil(lambda: QApplication.activePopupWidget() is editor.popup)
    editor.view().setCurrentRow(2)
    numeric(qtbot, 1)
    assert decode(clip()).senses[0].pos == "adj."
    assert repo.get(entry.id) == entry and QApplication.activePopupWidget() is editor.popup
    qtbot.keyClick(editor.view(), Qt.Key.Key_2)
    assert repo.get(entry.id).senses[0].pos == "v."


def test_completed_study_copy_and_paste_preserve_progress(window, repo, qtbot, monkeypatch):
    entry = entry_with_children(repo)
    context = StudyContext(date(2026, 11, 6), False)
    monkeypatch.setattr(StudyContext, "now", classmethod(lambda cls: context))
    window.set_filter("study17")
    page = window.study_page
    page.set_global_hidden(False)
    page.complete(entry.id, "study")
    page.toggle_completed(True)
    before = repo.study_backup()
    table = page.table
    action = page.model.index(0, page.model.action_column)
    assert [name for name, _ in table.action_rects(table.visualRect(action))] == ["speak", "copy"]
    qtbot.mouseClick(table.viewport(), LEFT, pos=action_point(table, action, "copy"))
    assert decode(clip()) == RelatedWord(entry.text, entry.senses)
    index = page.model.index(0, 1)
    table.setCurrentIndex(index)
    table.edit(index)
    editor = table.delegate.editor
    paste(qtbot, editor)
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: page.model.rows[0].word.text == REPLACEMENT.text)
    after = repo.study_backup()
    assert repo.get(entry.id).related == entry.related
    assert before.task_history == after.task_history
    assert list(before.records.values()) == list(after.records.values())
    assert entry.id in page.model.study_completed_ids


@pytest.mark.parametrize("field_name,owner", [("word", 0), ("phonetic", 1), ("translation", 1)])
def test_form_paste_replaces_only_target_and_restores_focus(window, repo, qtbot, field_name, owner):
    entry = entry_with_children(repo)
    window.reset_form(entry)
    block = window.blocks[owner]
    field = block.rows[1].translation if field_name == "translation" else getattr(block, field_name)
    paste(qtbot, field)
    assert block.value() == REPLACEMENT
    shorter = RelatedWord("short", [Sense("adj.", "")])
    paste(qtbot, block.rows[-1].translation, shorter)
    assert block.value() == shorter
    assert block.rows[-1].translation.hasFocus()
    assert window.edit_id == entry.id and window.star_button.isChecked() and window.is_dirty()
    assert window.blocks[2].value() == entry.related[1]
    assert repo.get(entry.id) == entry
    field = block.word
    field.setFocus()
    field.selectAll()
    clip(json.dumps({"format": FORMAT, "version": 2}))
    qtbot.keyClick(field, Qt.Key.Key_V, CTRL)
    assert field.text() == "short"
    assert window.toast.label.text() == "整词剪贴板内容无效，无法粘贴"
    clip("ordinary")
    qtbot.keyClick(field, Qt.Key.Key_V, CTRL)
    assert field.text() == "ordinary"


def test_form_escape_restores_only_the_last_paste_per_word(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.reset_form(entry)
    main, child, other = window.blocks
    main.word.setText("unsaved")
    original_main, original_child = main.value(), child.value()
    paste(qtbot, main.word)
    main.phonetic.setText("between pastes")
    before_latest = main.value()
    shorter = RelatedWord("shorter", [Sense("n.", "one")])
    paste(qtbot, main.rows[-1].translation, shorter)
    assert main.rows[0].translation.hasFocus()
    independent = RelatedWord("independent", [Sense("n.", "one")])
    paste(qtbot, child.word, independent)
    other.word.setText("other edit")
    pos = main.rows[0].pos
    pos.setFocus()
    qtbot.keyClick(pos, Qt.Key.Key_Escape)
    assert len(main.rows) == 1 and not pos.currentData()
    main.word.setFocus()
    qtbot.keyClick(main.word, Qt.Key.Key_Escape)
    assert main.value() == before_latest and main.value() != original_main
    assert child.value() == independent and other.word.text() == "other edit"
    qtbot.keyClick(main.word, Qt.Key.Key_Escape)
    assert main.value() == before_latest
    child.word.setFocus()
    qtbot.keyClick(child.word, Qt.Key.Key_Escape)
    assert child.value() == original_child and other.word.text() == "other edit"
    assert repo.get(entry.id) == entry


@pytest.mark.parametrize("field_name,owner", [("word", -1), ("phonetic", 0), ("translation", 0)])
def test_inline_copy_staged_edit_cancel_and_atomic_save(window, repo, qtbot, field_name, owner):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    table = window.table
    column = 3 if field_name == "translation" else 1
    row = next(i for i, row in enumerate(window.model.rows) if row.owner == owner)
    index = window.model.index(row, column)
    table.setCurrentIndex(index)
    table.edit(index)
    editor = table.delegate.editor
    field = editor.phonetic if field_name == "phonetic" else editor
    paste(qtbot, field)
    assert repo.get(entry.id) == entry
    projected = [item for item in window.model.rows if item.owner == owner]
    assert len(projected) == len(REPLACEMENT.senses)
    assert projected[0].word.text == REPLACEMENT.text
    assert projected[0].word.phonetic == REPLACEMENT.phonetic
    assert [item.word.senses[item.sense] for item in projected] == REPLACEMENT.senses
    if column == 1:
        field.setText("revised")
    else:
        field.setPlainText("revised")
    numeric(qtbot, owner + 2)
    staged = decode(clip())
    assert staged == (RelatedWord("revised", REPLACEMENT.senses, REPLACEMENT.phonetic)
                      if field_name == "word" else RelatedWord(REPLACEMENT.text, REPLACEMENT.senses, "revised")
                      if field_name == "phonetic" else
                      RelatedWord(REPLACEMENT.text, [Sense("v.", "revised"), *REPLACEMENT.senses[1:]],
                                  REPLACEMENT.phonetic))
    assert repo.get(entry.id) == entry and table.delegate.editor is editor
    qtbot.keyClick(field, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: table.delegate.editor is None)
    assert repo.get(entry.id) == entry
    qtbot.wait(1)
    index = window.model.index(row, column)
    table.setCurrentIndex(index)
    table.edit(index)
    editor = table.delegate.editor
    field = editor.phonetic if field_name == "phonetic" else editor
    paste(qtbot, field)
    if field_name == "translation":
        window.search_box.setFocus()
    else:
        modifier = CTRL if field_name == "phonetic" else Qt.KeyboardModifier.NoModifier
        qtbot.keyClick(field, Qt.Key.Key_Return, modifier)
    qtbot.waitUntil(lambda: table.delegate.editor is None)
    saved = repo.get(entry.id)
    assert saved.id == entry.id and saved.sort_order == entry.sort_order and saved.important == entry.important
    if owner == -1:
        assert RelatedWord(saved.text, saved.senses, saved.phonetic) == REPLACEMENT
        assert saved.related == entry.related
    else:
        assert saved.text == entry.text and saved.senses == entry.senses
        assert saved.related == [REPLACEMENT, entry.related[1]]


def test_inline_smaller_payload_tab_and_failed_save(window, repo, qtbot):
    entry = entry_with_children(repo)
    repo.save(WordEntry("duplicate", [Sense("n.", "")]))
    window.reveal(entry.id, True)
    table = window.table
    index = window.model.index(1, 3)
    table.setCurrentIndex(index)
    table.edit(index)
    editor = table.delegate.editor
    duplicate = RelatedWord("Duplicate", [Sense("n.", "duplicate text")])
    paste(qtbot, editor, duplicate)
    editor = table.delegate.editor
    qtbot.keyClick(editor, Qt.Key.Key_Tab)
    assert table.delegate.editor is editor and editor.toPlainText() == "duplicate text"
    assert window.model.rows[0].word.text == "Duplicate"
    assert repo.get(entry.id) == entry
    shorter = RelatedWord("shorter", [Sense("v.", "final")])
    paste(qtbot, editor, shorter)
    editor = table.delegate.editor
    qtbot.keyClick(editor, Qt.Key.Key_Tab)
    row = table.delegate.edit_index.data(Qt.ItemDataRole.UserRole)
    assert (row.owner, row.sense, table.delegate.edit_index.column()) == (0, 0, 1)
    assert repo.get(entry.id).senses == shorter.senses
    table.delegate.cancel()


def test_clearing_translation_after_whole_word_paste_removes_only_that_sense(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    table = window.table
    table.edit(table._entry_index(entry.id, 0, 0, 3))
    editor = table.delegate.editor
    paste(qtbot, editor)
    editor.setPlainText(" \n ")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    assert table.delegate.editor is None
    saved = repo.get(entry.id)
    assert saved.related == [RelatedWord(REPLACEMENT.text, REPLACEMENT.senses[1:], REPLACEMENT.phonetic),
                             entry.related[1]]


@pytest.mark.parametrize("owner", [-1, 0], ids=["main", "related"])
def test_inline_preview_moves_deleted_editor_and_esc_restores_original_row(window, repo, qtbot, owner):
    definitions = [Sense("n.", f"saved {i}") for i in range(4)]
    entry = repo.save(WordEntry("main", definitions,
                                [RelatedWord("child", definitions), RelatedWord("sibling", [Sense("n.", "")])]))
    other = repo.save(WordEntry("other", [Sense("n.", "hidden")]))
    window.reveal(entry.id, True)
    table = window.table
    original = table._entry_index(entry.id, owner, 3, 3)
    table.setCurrentIndex(original)
    table.edit(original)
    old_editor = table.delegate.editor
    paste(qtbot, old_editor)
    editor = table.delegate.editor
    current = table.currentIndex().data(Qt.ItemDataRole.UserRole)
    assert editor is not old_editor and editor.hasFocus()
    assert (current.owner, current.sense, table.currentIndex().column()) == (owner, 2, 3)
    assert table.delegate.edit_index.row() == table.currentIndex().row()
    assert editor.toPlainText() == REPLACEMENT.senses[-1].translation
    assert len([row for row in window.model.rows if row.entry.id == entry.id and row.owner == owner]) == 3
    hidden = table._entry_index(other.id).row()
    assert table.columnSpan(hidden, 2) == 2
    editor.setPlainText("current final translation")
    numeric(qtbot, owner + 2)
    assert decode(clip()).senses[-1].translation == "current final translation"
    qtbot.keyClick(editor, Qt.Key.Key_Escape)
    assert table.delegate.editor is None and table.hasFocus()
    assert table.currentIndex().data(Qt.ItemDataRole.UserRole).sense == 3
    assert table.currentIndex().data() == definitions[-1].translation
    assert len([row for row in window.model.rows if row.entry.id == entry.id and row.owner == owner]) == 4
    assert table.columnSpan(table._entry_index(other.id).row(), 2) == 2
    assert repo.get(entry.id) == entry


def test_inline_preview_preserves_hidden_mask(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.refresh()
    table = window.table
    index = window.model.index(0, 1)
    table.setCurrentIndex(index)
    table.edit(index)
    editor = table.delegate.editor
    paste(qtbot, editor.phonetic)
    assert window.model.rowCount() == 1 and window.model.rows[0].hidden
    assert window.model.index(0, 1).data() == REPLACEMENT.text
    assert window.model.rows[0].word.phonetic == REPLACEMENT.phonetic
    assert window.model.index(0, 3).data() is None and table.columnSpan(0, 2) == 2
    assert editor.phonetic.hasFocus()
    qtbot.keyClick(editor.phonetic, Qt.Key.Key_Escape)
    assert window.model.rows[0].hidden and window.model.index(0, 1).data() == entry.text


def test_mouse_copy_during_inline_edit_keeps_draft_open(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    table = window.table
    index = window.model.index(0, 1)
    table.setCurrentIndex(index)
    table.edit(index)
    editor = table.delegate.editor
    editor.phonetic.setFocus()
    editor.setText("pending")
    action_index = window.model.index(0, 4)
    qtbot.mouseClick(table.viewport(), LEFT, pos=action_point(table, action_index, "copy"))
    assert decode(clip()).text == "pending"
    qtbot.wait(20)
    assert table.delegate.editor is editor and repo.get(entry.id) == entry
    editor.setText("")
    numeric(qtbot, 1)
    assert window.toast.label.text() == "整词复制失败：单词拼写不能为空"
    assert decode(clip()).text == "pending"


def test_whole_word_copy_cancels_delayed_name_copy(window, repo, qtbot):
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    table = window.table
    index = window.model.index(0, 1)
    qtbot.mouseClick(table.viewport(), LEFT, pos=table.visualRect(index).center())
    assert table._copy_timer.isActive()
    numeric(qtbot, 1)
    assert decode(clip()).text == entry.text
    assert not table._copy_timer.isActive()


@pytest.mark.parametrize("minimum", [False, True], ids=["default", "minimum"])
def test_copy_layout_at_window_widths(window, repo, qtbot, monkeypatch, minimum):
    if minimum:
        window.resize(window.minimumSize())
    entry = entry_with_children(repo)
    window.reveal(entry.id, True)
    window.reset_form(entry)
    qtbot.wait(30)
    table = window.table
    index = window.model.index(0, 4)
    action_cell = table.visualRect(index)
    assert action_cell.right() < table.viewport().width()
    targets = dict(table.action_rects(action_cell, index.data(Qt.ItemDataRole.UserRole)))
    assert all(action_cell.contains(target) for target in targets.values())
    assert all(not targets["copy"].intersects(rect) for name, rect in targets.items() if name != "copy")
    assert targets["drag"].right() < targets["copy"].left() < targets["edit"].left()
    translations = [row.translation.width() for block in window.blocks for row in block.rows]
    assert len(set(translations)) == 1 and translations[0] > 0
    for block in window.blocks:
        row = block.rows[0]
        assert row.translation.geometry().right() < row.drag_handle.geometry().left()
        assert row.drag_handle.geometry().right() < row.speak_button.geometry().left()
        assert row.speak_button.geometry().right() < row.copy_button.geometry().left()
    # Geometry and hit-testing also run on the Windows Qt backend without
    # accessing the system clipboard. Clipboard round trips are tested above.
    table.wholeWordCopyRequested.disconnect(window.copy_whole_word)
    with qtbot.waitSignal(table.wholeWordCopyRequested) as request:
        qtbot.mouseClick(table.viewport(), LEFT, pos=targets["copy"].center())
    assert request.args == [RelatedWord(entry.text, entry.senses)]
    with qtbot.waitSignal(table.wholeWordCopyRequested) as request:
        qtbot.mouseClick(table.viewport(), RIGHT, pos=QPoint(action_cell.right() - 2, action_cell.center().y()))
    assert request.args == [RelatedWord(entry.text, entry.senses)]
    copied = []
    monkeypatch.setattr(window, "copy_whole_word", copied.append)
    main = window.blocks[0]
    window.form_scroll.ensureWidgetVisible(main)
    icon = main.rows[0].copy_button
    x = icon.mapTo(main, icon.rect().center()).x()
    y = main.rows[1].mapTo(main, main.rows[1].rect().center()).y()
    qtbot.mouseClick(main, RIGHT, pos=QPoint(x, y))
    assert copied == [main.value()]


def test_targeted_storage_replacement_rolls_back_and_rejects_stale_order(repo):
    entry = entry_with_children(repo)
    context = StudyContext(date(2026, 11, 6), False)
    repo.prepare_study(context)
    backup = repo.study_backup()
    with repo.connection:
        repo.connection.execute("""CREATE TRIGGER reject_paste BEFORE INSERT ON senses
            WHEN NEW.translation = 'reject' BEGIN SELECT RAISE(ABORT, 'no paste'); END""")
    with pytest.raises(Exception, match="no paste"):
        repo.replace_word_content(entry, 0, RelatedWord("changed", [Sense("n.", "reject")]))
    assert repo.get(entry.id) == entry and repo.study_backup() == backup
    repo.move_related(entry.id, 0, 1)
    with pytest.raises(ValueError, match="单词内容已变化"):
        repo.replace_word_content(entry, 0, REPLACEMENT)
    assert repo.get(entry.id).related == list(reversed(entry.related))


def test_reserved_chords_startup_repair_and_recorder_rollback(window, repo, qtbot, monkeypatch):
    from vocabulary.window import MainWindow

    repo.write_shortcuts({"add_sense": "Ctrl+9", "remove_sense": "Alt+Num+7",
                          "save": "Ctrl+J", "important": "Ctrl+Return", "add_related": "Alt+N"})
    upgraded = MainWindow(repo)
    qtbot.addWidget(upgraded)
    values = upgraded.shortcuts.values
    assert values["add_sense"] == "Ctrl+J" and values["remove_sense"] == "Ctrl+K"
    assert values["save"] == "Ctrl+Shift+Return"
    assert values["important"] == "Ctrl+Return" and values["add_related"] == "Alt+N"
    reopened = Repository(repo.path)
    try:
        assert reopened.shortcuts() == values
    finally:
        reopened.close()
    for chord in RESERVED_DIGITS:
        with pytest.raises(ValidationError, match="保留"):
            upgraded.shortcuts.update(dict(values, add_sense=chord))
    messages = []
    monkeypatch.setattr("vocabulary.shortcuts.QMessageBox.critical", lambda *args: messages.append(args[-1]))
    dialog = SettingsDialog(upgraded.shortcuts, upgraded)
    qtbot.addWidget(dialog)
    for chord in ("Alt+9", DEFAULT_SHORTCUTS["remove_sense"]):
        dialog.record("add_sense")
        dialog.capture("add_sense", chord)
        assert dialog.editors["add_sense"].text() == "Ctrl+J"
        assert dialog._recording is None and repo.shortcuts() == values
    assert "保留" in messages[0] and "重复" in messages[1]
