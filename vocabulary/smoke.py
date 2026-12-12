"""Opt-in acceptance run for source and bundled builds with isolated data."""
import json
from pathlib import Path
import time
import traceback

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from .shortcuts import SettingsDialog
from .import_dialog import ImportConflictDialog
from .transfer import read_entries, serialize_entries, write_entries


def _auto_merge_and_confirm(comparison):
    """Acknowledge the real completion message during unattended smoke checks."""
    timer = QTimer(comparison)

    def confirm():
        popup = QApplication.activeModalWidget()
        if isinstance(popup, QMessageBox) and popup.windowTitle() == '自动合并完成':
            timer.stop()
            popup.accept()

    timer.timeout.connect(confirm)
    timer.start(10)
    try:
        comparison.auto_merge()
    finally:
        timer.stop()
        timer.deleteLater()


def _settle_lists(window, timeout=5):
    deadline = time.monotonic() + timeout
    while window._list_loading:
        if time.monotonic() >= deadline:
            raise TimeoutError("后台分页查询未完成")
        QTest.qWait(10)


def run_smoke(app, window, directory: Path):
    report = {"ok": False, "checks": [], "platform": app.platformName()}
    try:
        window.activateWindow()
        window.raise_()
        QTest.qWait(40)
        _settle_lists(window)
        assert window.windowTitle() == "kkMemorizeVocabulary"
        assert not any(label.text() == "单词本" for label in window.findChildren(QLabel))
        assert not window.global_hide_button.isChecked()
        assert all(row.hidden for row in window.model.rows)
        assert window.pagination.isVisible()
        assert len(window.list_state.normal['pending'].entries) <= window.list_state.page_size
        assert window.settings_button.text() == "设置"
        assert QApplication.focusWidget() is window
        window.blocks[0].word.setFocus()
        assert window.add_related_button.text().startswith("新增关联词 · ")
        assert window.remove_related_button.isHidden()
        footer = (window.add_related_button, window.remove_related_button,
                  window.star_button, window.save_button)
        centers = [control.mapTo(window, control.rect().center()).y()
                   for control in footer if control.isVisible()]
        assert max(centers) - min(centers) <= 2
        tabs = list(window.filter_buttons.values())
        assert abs(window.settings_button.mapTo(window, QPoint(0, 0)).y()
                   - tabs[0].mapTo(window, QPoint(0, 0)).y()) <= 4
        assert window.settings_button.mapTo(window, QPoint(0, 0)).x() > tabs[-1].mapTo(window, QPoint(0, 0)).x()
        report["checks"].append("compact_header_and_single_footer_row")
        block = window.blocks[0]
        row = block.rows[0]
        assert block.word.height() == row.pos.height() == row.translation.height()
        assert row.pos.width() < 120
        assert row.translation.verticalScrollBar().maximum() == 0
        assert row.add_button.icon().isNull() is False and not row.add_button.text()
        assert row.remove_button.isVisible() and not row.remove_button.isEnabled()
        assert not window.toast.isVisible()
        initial_editor_height = window.editor_panel.height()
        assert 140 <= initial_editor_height < 220
        assert window.form_scroll.verticalScrollBar().maximum() == 0
        report["checks"].append("compact_inputs_and_no_status_footer")
        repo = window.repository
        existing = repo.list_entries()
        if existing:
            saved = existing[0]
            assert saved.text == "serendipity"
            assert saved.senses[0].translation == "意外发现美好事物的能力\n机缘巧合"
            assert len(saved.related) == 2
            assert window.shortcuts.values["add_related"] == "Alt+N"
            report["checks"].append("restart_restored_data_and_custom_shortcuts")
        else:
            block = window.blocks[0]
            block.word.setText("serendipity")
            block.phonetic.setText("/ˌserənˈdɪpəti/")
            block.rows[0].pos.setFocus()
            QTest.keyClick(block.rows[0].pos, Qt.Key.Key_1)
            block.rows[0].translation.setPlainText("意外发现美好事物的能力\n机缘巧合")
            QTest.keyClick(block.rows[0].translation, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
            QTest.qWait(30)
            child = window.blocks[-1]
            assert window.remove_related_button.isVisible()
            child.word.setText("serendipitous")
            child.phonetic.setText("/ˌserənˈdɪpɪtəs/")
            child.rows[0].pos.setFocus()
            QTest.keyClick(child.rows[0].pos, Qt.Key.Key_3)
            child.rows[0].translation.setPlainText("偶然发现的；机缘巧合的")
            window.add_related()
            QTest.qWait(20)
            child = window.blocks[-1]
            child.word.setText("serenity")
            child.rows[0].pos.set_pos("n.")
            child.rows[0].translation.setPlainText("平静；安宁")
            QTest.keyClick(child.rows[0].translation, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
            QTest.qWait(30)
            _settle_lists(window)
            saved = repo.list_entries()[0]
            assert saved.text == "serendipity" and len(saved.related) == 2
            assert saved.phonetic == "/ˌserənˈdɪpəti/" and saved.related[0].phonetic == "/ˌserənˈdɪpɪtəs/"
            assert not any(row.hidden for row in window.model.rows)
            bar = window.table.verticalScrollBar()
            assert bar.value() == bar.maximum()
            report["checks"].append("new_word_expanded_at_bottom")
            report["checks"].append("keyboard_entry_and_transactional_save")
            window.shortcuts.update(dict(window.shortcuts.values, add_related="Alt+N"))
            assert repo.shortcuts()["add_related"] == "Alt+N"
            report["checks"].append("shortcut_database_and_runtime_match")
        window.set_global_hidden(True)
        QTest.mouseClick(window.global_hide_button, Qt.MouseButton.LeftButton)
        assert not any(row.hidden for row in window.model.rows)
        QTest.mouseClick(window.global_hide_button, Qt.MouseButton.LeftButton)
        assert window.model.rowCount() == 1 and window.model.rows[0].hidden
        QTest.mouseClick(window.global_hide_button, Qt.MouseButton.LeftButton)
        assert not any(row.hidden for row in window.model.rows)
        report["checks"].append("global_show_hide_toggle")
        QTest.qWait(60)
        index = window.model.index(1, 1)
        QTest.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton,
                         pos=window.table.visualRect(index).center())
        assert len(window.table.selectionModel().selectedRows()) == 3
        assert window.table.currentIndex() == index
        report["checks"].append("related_click_selects_entire_group")
        QTest.qWait(60)
        window.grab().save(str(directory / "main-expanded.png"))
        assert window.model.rowCount() == 3
        index = window.model.index(0, 2)
        QTest.mouseDClick(window.table.viewport(), Qt.MouseButton.LeftButton,
                         pos=window.table.visualRect(index).center())
        editor = window.table.delegate.editor
        QTest.qWait(20)
        editor.view().window().grab().save(str(directory / "pos-popup.png"))
        assert editor.view().verticalScrollBar().maximum() == 0
        for number in range(editor.count()):
            assert editor.view().viewport().rect().contains(editor.view().visualItemRect(editor.view().item(number)))
        center = window.table.viewport().mapToGlobal(window.table.visualRect(index).center()).x()
        assert abs(editor.popup.geometry().center().x() - center) <= 1
        assert window.table.columnWidth(2) == window.table.pos_badge_width + 10
        report["pos_editor_geometry"] = {"column_width": window.table.columnWidth(2),
                                         "original_badge_column_width": window.table.pos_badge_width + 10,
                                         "popup_width": editor.popup.width(), "popup_height": editor.popup.height()}
        window.grab().save(str(directory / "pos-popup-centered.png"))
        QTest.keyClick(editor.view(), Qt.Key.Key_N)
        assert window.table.delegate.editor is None
        QTest.qWait(20)
        report["checks"].append("centered_full_pos_popup_and_immediate_save")
        index = window.model.index(0, 3)
        QTest.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.ControlModifier, window.table.visualRect(index).center())
        assert window.model.rowCount() == 1 and window.model.rows[0].hidden
        report["checks"].append("single_mask_and_group_hide")
        QTest.qWait(30)
        window.grab().save(str(directory / "main-hidden.png"))
        window.list_action(saved.id, "edit")
        child = window.blocks[1]
        child.rows[0].translation.setFocus()
        QTest.qWait(80)
        target = child.rows[0].translation
        window.ensure_focus_visible(target)
        QTest.qWait(20)
        top = target.mapTo(window.form_scroll.viewport(), QPoint(0, 0)).y()
        report["editor_geometry"] = {"top": top, "height": target.height(),
                                     "viewport_height": window.form_scroll.viewport().height(),
                                     "focused": target.hasFocus()}
        assert top >= 0 and top + target.height() <= window.form_scroll.viewport().height()
        window.grab().save(str(directory / "form-editing.png"))
        assert "Ctrl+J" in child.rows[0].add_button.toolTip()
        assert not child.rows[0].add_button.text()
        report["checks"].append("definition_icon_hints")
        window.reset_form()
        window.shortcuts.set_suspended(True)
        dialog = SettingsDialog(window.shortcuts, window)
        dialog.show()
        QTest.qWait(40)
        dialog.grab().save(str(directory / "settings.png"))
        dialog.close()
        window.shortcuts.set_suspended(False)
        report["checks"].append("settings_window")
        window.activateWindow()
        QTest.qWait(20)
        field = window.blocks[0].word
        field.setFocus()
        QTest.qWait(20)
        assert not window._save_form()
        QTest.qWait(220)
        assert window.toast.isVisible() and field.hasFocus()
        window.grab().save(str(directory / "floating-notice.png"))
        QTest.qWait(2250)
        assert not window.toast.isVisible()
        report["checks"].append("floating_error_notice_and_auto_dismiss")
        expanded_height = window.editor_panel.height()
        QTest.mouseClick(window.collapse_button, Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        assert window.form_collapsed and window.editor_panel.height() <= 60
        assert not window.editor_body.isVisible()
        assert window.current_table().hasFocus()
        window.grab().save(str(directory / "form-collapsed.png"))
        QTest.mouseClick(window.collapse_button, Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        assert not window.form_collapsed and window.blocks[0].word.hasFocus()
        assert abs(window.editor_panel.height() - expanded_height) <= 2
        report["checks"].append("collapse_expand_and_restore_form")
        for _ in range(3):
            window.blocks[0].add_sense()
        QTest.qWait(40)
        assert initial_editor_height < window.editor_panel.height() <= window.centralWidget().height() // 2
        if window.editor_panel.height() < window.centralWidget().height() // 2:
            assert window.form_scroll.verticalScrollBar().maximum() == 0
        for _ in range(5):
            window.add_related()
        QTest.qWait(50)
        assert window.editor_panel.height() == window.centralWidget().height() // 2
        assert window.form_scroll.verticalScrollBar().maximum() > 0
        window.grab().save(str(directory / "form-automatic-scroll.png"))
        window.reset_form()
        QTest.qWait(40)
        assert window.editor_panel.height() == initial_editor_height
        assert window.form_scroll.verticalScrollBar().maximum() == 0
        report["checks"].append("automatic_form_height_and_scroll_limit")
        entries = repo.list_entries()
        write_entries(directory / "all-words.json", entries)
        imported = read_entries(directory / "all-words.json")
        assert serialize_entries(imported) == serialize_entries(entries)
        result = repo.import_entries(imported)
        assert result.inserted == 0
        # Import strips phonetic slashes; a roundtrip can therefore need comparison.
        # Automatic merging must keep the nonempty local pronunciation untouched.
        if result.conflicts:
            comparison = ImportConflictDialog(repo, result, window)
            count = len(result.conflicts)
            _auto_merge_and_confirm(comparison)
            assert not comparison.conflicts
            assert result.auto_merge_stats.changed == 0
            assert result.auto_merge_stats.unchanged == count
        assert repo.list_entries() == entries
        from dataclasses import replace
        result = repo.import_entries([replace(entry, important=not entry.important) for entry in imported])
        assert result.inserted == 0 and len(result.conflicts) == len(entries)
        comparison = ImportConflictDialog(repo, result, window)
        comparison.show()
        QTest.qWait(40)
        comparison.grab().save(str(directory / "import-comparison.png"))
        expected = comparison.conflicts[0].incoming
        QTest.mouseClick(comparison.cards[0][1].description, Qt.MouseButton.LeftButton)
        assert len(comparison.conflicts) == len(entries) - 1
        adopted = next(entry for entry in repo.list_entries()
                       if entry.text.casefold() == entries[0].text.casefold())
        assert adopted.id == entries[0].id and adopted.sort_order == entries[0].sort_order
        assert replace(adopted, id=None, sort_order=None) == replace(expected, id=None, sort_order=None)
        comparison.close()
        report["checks"].append("json_roundtrip_and_immediate_card_import")
        # Add a missing related-word pronunciation without replacing the main word.
        candidate = replace(adopted, text=adopted.text.upper(), related=[
            *adopted.related[:-1], replace(adopted.related[-1], phonetic='səˈrenəti')])
        result = repo.import_entries([candidate])
        comparison = ImportConflictDialog(repo, result, window)
        comparison.show()
        _auto_merge_and_confirm(comparison)
        merged = repo.get(adopted.id)
        assert not comparison.conflicts and merged.text == adopted.text
        assert merged.senses == adopted.senses and merged.important == adopted.important
        assert merged.learned == adopted.learned and merged.related[-1].phonetic == 'səˈrenəti'
        changed = int(adopted.related[-1].phonetic != 'səˈrenəti')
        assert result.auto_merge_stats.changed == changed
        assert result.auto_merge_stats.unchanged == 1 - changed
        report["checks"].append("automatic_merge_keeps_local_id_flags_and_fills_related_phonetic")
        report["ok"] = True
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        (directory / "smoke-result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        window.table.delegate.cancel()
        window._baseline = window.form_value()
        app.exit(0 if report["ok"] else 1)
