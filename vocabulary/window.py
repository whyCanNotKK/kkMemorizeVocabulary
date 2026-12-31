from copy import deepcopy
from dataclasses import dataclass
import logging
from pathlib import Path

import shiboken6
from PySide6.QtCore import QPoint, QRect, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget,
)

from .shortcut_keys import NAV_LABEL, display_shortcut, function_hint, section_hint
from .domain import (RELATED_SPEECH_KEYS, SHORTCUT_LABELS, DuplicateWord, RelatedWord,
                     ValidationError, WordContentValidationError, WordEntry)
from .busy_overlay import BusyOverlay
from .list_controller import ListControllerMixin
from .list_sync import CommittedChange, LocationMap
from .pagination import PaginationBar
from .draft_reset_dialog import DraftResetDialog
from .unsaved_input_dialog import UnsavedInputDialog
from .import_dialog import ImportConflictDialog
from .related_dialog import LinkQuestion, RelatedConflictDialog
from .related_links import name as related_name, snapshot as link_snapshot
from .input_focus import InputFocusPolicy, preserve_focus
from .input_language import InputLanguagePolicy
from .pos_picker import PosPicker
from .form_reorder import FormReorderDrag
from .drag_reorder import move_layout_item
from .form_focus import FormFocusContext
from .shortcuts import SettingsDialog, ShortcutManager
from .speech import EnglishSpeech
from .table import CELL_REMOVED, WordTable, WordTableModel
from .review_navigation import ReviewKeyRouter
from .study_page import StudyPage
from .study_history import StudyHistoryPanel
from .learning import StudyContext
from .study_transfer import StudyBackup, parse_study_backup, parse_word_or_study_file, write_study_backup
from .theme import ACCENT, GOLD, MUTED, icon
from .transfer import ImportSource, write_entries
from .transfer_jobs import run_repository_task
from .widgets import FloatingNotice, PosCombo, SearchBox, WordBlock, button, confirm_remove
from .word_batch import WordPaste, merge_words
from .word_paste import WordClipboard


@dataclass
class FormPasteUndo:
    target: WordBlock
    replaced: dict[WordBlock, RelatedWord]
    removed: list[tuple[int, RelatedWord]]
    inserted: list[WordBlock]

    def detach(self):
        for block in (self.target, *self.replaced, *self.inserted):
            if block.paste_undo is self:
                block.paste_undo = None


class MainWindow(ListControllerMixin, QMainWindow):
    def __init__(self, repository):
        super().__init__()
        self.repository = repository
        self.init_lists()
        self.filter_name = "pending"
        self._view_filter = "pending"
        self._filter_scroll = {"pending": 0, "all": 0, "learned": 0}
        self._filter_view = {key: (None, False, 0) for key in self._filter_scroll}
        self.edit_id = None
        self.active_block = None
        self.blocks = []
        self.duplicate_id = None
        self._closing = False
        self.form_collapsed = False
        self._reorder_scroll = None
        self.setWindowTitle("kkMemorizeVocabulary")
        self.setWindowIcon(icon("book", ACCENT))
        self.resize(1040, 820)
        self.setMinimumSize(860, 640)
        self.input_focus = InputFocusPolicy(self)
        self.input_focus.backgroundPressed.connect(self.finish_inline_on_background)
        root = QWidget()
        root.setObjectName("workspace")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        list_panel = QFrame()
        self.list_panel = list_panel
        list_panel.setObjectName("panel")
        list_panel.setMinimumHeight(180)
        list_layout = QVBoxLayout(list_panel)
        list_layout.setContentsMargins(0, 12, 0, 0)
        list_layout.setSpacing(10)
        filters = QHBoxLayout()
        filters.setContentsMargins(12, 0, 12, 0)
        filters.setSpacing(6)
        self.filter_buttons = {}
        for key, label in (("pending", "待记"), ("all", "全部"), ("learned", "已记"),
                           ("study17", "十七天背单词")):
            control = button(label)
            control.clicked.connect(lambda checked=False, key=key: self.activate_filter(key))
            self.filter_buttons[key] = control
            filters.addWidget(control)
        self.settings_button = button("设置", quiet=True)
        self.settings_button.setIcon(icon("settings"))
        self.settings_button.setToolTip("设置 · Esc")
        self.settings_button.clicked.connect(self.open_settings)
        filters.addWidget(self.settings_button)
        filters.addStretch()
        self.search_box = SearchBox()
        self.search_box.textChanged.connect(self.search_changed)
        filters.addWidget(self.search_box, 1)
        self.global_hide_button = button("")
        self.global_hide_button.setIcon(icon("eye"))
        self.global_hide_button.setFixedSize(38, 36)
        self.global_hide_button.setAccessibleName("全局隐藏：开")
        self.global_hide_button.setCheckable(True)
        self.global_hide_button.setChecked(True)
        self.global_hide_button.clicked.connect(lambda: self.set_global_hidden())
        filters.addWidget(self.global_hide_button)
        self.import_button = button("")
        self.export_button = button("")
        for control, name, label, callback in (
                (self.import_button, "import", "导入单词", self.import_words),
                (self.export_button, "export", "导出当前页面所有单词", self.export_words)):
            control.setIcon(icon(name))
            control.setFixedSize(38, 36)
            control.setToolTip(label)
            control.setAccessibleName(label)
            control.clicked.connect(callback)
            filters.addWidget(control)
        list_layout.addLayout(filters)

        self.model = WordTableModel(self.commit_cell, self)
        self.table = WordTable(self.model, self.before_inline)
        self.table.copyRequested.connect(self.copy_text)
        self.table.revealRequested.connect(self.reveal)
        self.table.actionRequested.connect(self.list_action)
        self.table.moveRequested.connect(self.move_word)
        self.table.relatedMoveRequested.connect(self.move_related_word)
        self.table.senseMoveRequested.connect(self.move_word_sense)
        self.table.shuffleRequested.connect(self.shuffle_words)
        self.table.delegate.editingChanged.connect(self.inline_changed)
        self.table.delegate.contentRemoved.connect(self.inline_content_removed)
        self.table.editPreparationRequested.connect(self.prepare_list_edit)
        self.table.editDeferred.connect(self.defer_list_edit)
        list_layout.addWidget(self.table, 1)
        self.pagination = PaginationBar()
        self.word_clipboard = WordClipboard(self, continuous=repository.continuous_copy_enabled())
        self.word_clipboard.changed.connect(self.pagination.copied_words.set_spellings)
        self.pagination.copied_words.removeRequested.connect(self.word_clipboard.remove_word)
        self.list_loading_label = self.pagination.loading_label
        self.pagination.pageRequested.connect(self.change_page)
        list_layout.addWidget(self.pagination)
        self.study_page = StudyPage(repository, self.commit_cell)
        self.destroyed.connect(self.study_page.timer.dispose)
        self.study_page.table.delegate.editingChanged.connect(self.inline_changed)
        self.study_page.table.delegate.contentRemoved.connect(self.inline_content_removed)
        self.study_page.table.editPreparationRequested.connect(self.prepare_list_edit)
        self.study_page.table.copyRequested.connect(self.copy_text)
        self.speech = EnglishSpeech(self)
        for table in (self.table, self.study_page.table):
            table.speakRequested.connect(self.speech.speak)
            table.word_clipboard = self.word_clipboard
            table.entryCycleRestartRequested.connect(lambda: self.set_global_hidden(True))
            table.wholeWordCopyRequested.connect(self.copy_whole_word)
            table.pasteRejected.connect(self.toast_paste_error)
        self.study_page.table.relatedMoveRequested.connect(self.move_related_word)
        self.study_page.table.senseMoveRequested.connect(self.move_word_sense)
        self.study_page.visibilityChanged.connect(self.study_visibility_changed)
        self.study_page.error.connect(lambda text: self.show_notice(text, True))
        self.study_page.hide()
        list_layout.addWidget(self.study_page, 1)
        layout.addWidget(list_panel, 1)
        self.review_keys = ReviewKeyRouter(
            list_panel, lambda: self.study_page.table if self.filter_name == "study17" else self.table,
            self.search_box, self.enter_search_results, self.open_settings_from_list)

        editor_panel = QFrame()
        self.editor_panel = editor_panel
        editor_panel.setObjectName("panel")
        editor_panel.setProperty("section", "bottom")
        panel_layout = QVBoxLayout(editor_panel)
        panel_layout.setContentsMargins(12, 10, 12, 12)
        panel_layout.setSpacing(8)
        self.editor_header = QWidget()
        self.editor_header.setFixedHeight(32)
        header = QGridLayout(self.editor_header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setHorizontalSpacing(0)
        self.form_title = QLabel("添加单词")
        self.form_title.setObjectName("section")
        header.addWidget(self.form_title, 0, 0, Qt.AlignmentFlag.AlignLeft)
        self.collapse_button = button("", quiet=True)
        self.collapse_button.setFixedSize(72, 32)
        self.collapse_button.setIconSize(QSize(40, 26))
        self.collapse_button.setIcon(icon("chevron_down"))
        self.collapse_button.setCheckable(True)
        self.collapse_button.setToolTip(f"收起添加单词区域 · {section_hint(False)}")
        self.collapse_button.setAccessibleName("收起添加单词区域")
        self.collapse_button.clicked.connect(self.set_form_collapsed)
        header.addWidget(self.collapse_button, 0, 1, Qt.AlignmentFlag.AlignCenter)
        header.setColumnStretch(0, 1)
        header.setColumnStretch(2, 1)
        header.setColumnMinimumWidth(2, self.form_title.sizeHint().width())
        panel_layout.addWidget(self.editor_header)
        self.editor_body = QWidget()
        editor_layout = QVBoxLayout(self.editor_body)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(10)
        panel_layout.addWidget(self.editor_body, 1)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.form_content = QWidget()
        self.form_layout = QVBoxLayout(self.form_content)
        self.form_layout.setContentsMargins(0, 0, 6, 0)
        self.form_layout.setSpacing(10)
        self.form_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.form_scroll.setWidget(self.form_content)
        self.form_scroll.verticalScrollBar().rangeChanged.connect(
            lambda low, high: QTimer.singleShot(0, self.ensure_current_input_visible))
        editor_layout.addWidget(self.form_scroll, 1)

        self.add_related_button = button("新增关联词", quiet=True)
        self.add_related_button.clicked.connect(self.add_related)
        self.remove_related_button = button("删除关联词", quiet=True)
        self.remove_related_button.clicked.connect(self.remove_focused_related)
        footer = QHBoxLayout()
        footer.addWidget(self.add_related_button)
        footer.addWidget(self.remove_related_button)
        footer.addStretch()
        self.cancel_button = button("取消")
        self.cancel_button.clicked.connect(self.cancel_form)
        self.cancel_button.hide()
        self.star_button = button("")
        self.star_button.setCheckable(True)
        self.star_button.setChecked(True)
        self.star_button.setFixedSize(38, 36)
        self.star_button.setAccessibleName(SHORTCUT_LABELS["important"])
        self.star_button.toggled.connect(self.star_changed)
        self.save_button = button("保存")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self.save_current)
        self.toast = FloatingNotice(root)
        self.speech.notice.connect(self.toast.show_message)
        self.toast.actionTriggered.connect(self.locate_duplicate)
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.star_button)
        footer.addWidget(self.save_button)
        editor_layout.addLayout(footer)
        layout.addWidget(editor_panel)
        self.history_panel = StudyHistoryPanel(repository, self.study_page.timer, root)
        layout.addWidget(self.history_panel)
        self._editor_resize_timer = QTimer(self)
        self._editor_resize_timer.setSingleShot(True)
        self._editor_resize_timer.timeout.connect(self.update_editor_height)

        form_actions = {
            "add_related": self.add_related,
            "remove_related": self.remove_focused_related,
            "add_sense": self.add_sense,
            "remove_sense": self.remove_sense,
            "save": self.save_current,
            "important": self.toggle_important,
            "edit_selected": self.edit_selected,
        }
        callbacks = {
            name: lambda action=action: self.run_form_action(action) for name, action in form_actions.items()
        }
        callbacks["toggle_visibility"] = self.set_global_hidden
        callbacks["focus_search"] = self.focus_search
        callbacks["speak"] = self.speak_current
        callbacks['switch_focus_region'] = self.switch_focus_region
        callbacks['toggle_study_timer'] = self.study_page.timer_button.click
        callbacks['clear_copied_words'] = self.word_clipboard.clear_copied_words
        fixed = {"important": ("F1",)}
        for number, key in enumerate(self.filter_buttons, 1):
            action = f"tab_{key}"
            fixed[action] = (f"Alt+{number}",)
            callbacks[action] = lambda key=key: self.activate_filter(key)
            self.filter_buttons[key].setToolTip(display_shortcut(fixed[action][0]))
        for action, chord, callback in (
            ('tab_previous', 'Alt+Left', lambda: self.activate_adjacent_filter(-1)),
            ('tab_next', 'Alt+Right', lambda: self.activate_adjacent_filter(1)),
            ('section_expand', 'Alt+Up', lambda: self.set_current_section_collapsed(False)),
            ('section_collapse', 'Alt+Down', lambda: self.set_current_section_collapsed(True)),
        ):
            fixed[action] = (chord,)
            callbacks[action] = callback
        scoped = {"focus_search": self.can_focus_search}
        scoped["speak"] = self.can_speak
        for owner, chord in enumerate(RELATED_SPEECH_KEYS):
            action = f"speak_related_{owner}"
            fixed[action] = (chord,)
            callbacks[action] = lambda owner=owner: self.speak_current(owner)
            scoped[action] = self.can_speak
        scoped['switch_focus_region'] = self.can_switch_focus_region
        scoped['toggle_study_timer'] = self.can_toggle_study_timer
        scoped['clear_copied_words'] = lambda focus: (
            self.word_clipboard.has_batch and self.can_use_region_shortcuts(focus))
        scoped['save'] = self.can_save_from_focus
        for action, step in (('navigate_up', -1), ('navigate_down', 1)):
            callbacks[action] = lambda step=step: self.navigate_vertical(step)
            scoped[action] = lambda focus, step=step: self.can_navigate_vertical(focus, step)
        for action, chord, step in (('page_previous', 'Ctrl+Left', -1), ('page_next', 'Ctrl+Right', 1)):
            fixed[action] = (chord,)
            callbacks[action] = lambda step=step: self.change_page_by(step)
            scoped[action] = self.can_page_from_list
        for action in ("add_related", "remove_related", "add_sense", "remove_sense"):
            scoped[action] = self.can_use_form_shortcuts
        scoped['important'] = self.can_toggle_important
        for number in range(1, 10):
            action = f"copy_word_{number}"
            fixed[action] = (f"Ctrl+{number}", f"Ctrl+Num+{number}")
            callbacks[action] = lambda number=number: self.copy_numbered_word(number)
            scoped[action] = self.can_copy_in_scope
        callbacks = {name: lambda callback=callback: self.run_keyboard_action(callback)
                     for name, callback in callbacks.items()}
        self.shortcuts = ShortcutManager(repository, self, callbacks, fixed=fixed, scoped=scoped,
                                         repeatable=('navigate_up', 'navigate_down'))
        self.shortcuts.changed.connect(self.refresh_shortcut_labels)
        self.form_drag = FormReorderDrag(self.form_scroll, lambda: self.blocks, self._can_change_form)
        self.form_drag.relatedMoved.connect(self.move_form_related)
        self.form_drag.senseMoved.connect(lambda block, source, target: block.move_sense(source, target))
        self.form_drag.activeChanged.connect(self.form_drag_changed)
        self.form_focus = FormFocusContext(self.editor_panel, self, self.copy_form_blank)
        self.form_focus.changed.connect(self.related_context_changed)
        self.form_focus.backgroundPressed.connect(self.finish_inline_on_background)
        self.reset_form()
        self.refresh()
        QApplication.instance().focusChanged.connect(self.focus_changed)
        QTimer.singleShot(0, self.setFocus)
        self.busy_overlay = BusyOverlay(self)
        self.input_language = InputLanguagePolicy(self)

    def copy_text(self, text):
        QApplication.clipboard().setText(text)
        self.toast.show_message(f"已复制：{text}")

    def _copy_scope(self, focus):
        if (not self.form_collapsed and self.editor_panel.isVisible()
                and (focus is self.editor_panel or self.editor_panel.isAncestorOf(focus))):
            return "form"
        if (self.current_table().dragging or focus is self.search_box
                or self.search_box.isAncestorOf(focus)):
            return None
        if focus is self.list_panel or self.list_panel.isAncestorOf(focus):
            return "list"
        return None

    def can_copy_in_scope(self, focus):
        popup = QApplication.activePopupWidget()
        return (focus is not None and (popup is None or isinstance(popup.parentWidget(), (PosCombo, PosPicker)))
                and self._copy_scope(focus) is not None)

    def copy_numbered_word(self, number):
        popup = QApplication.activePopupWidget()
        focus = popup.parentWidget() if popup is not None else QApplication.focusWidget()
        scope = self._copy_scope(focus) if focus is not None else None
        if scope == "form" and number <= len(self.blocks):
            self.copy_whole_word(self.blocks[number - 1].value())
        elif scope == "list":
            self.current_table().copy_selected_word(number)

    def copy_form_word(self, block):
        if block in self.blocks:
            self.copy_whole_word(block.value())

    def copy_form_blank(self, point):
        if self.form_collapsed or self.form_drag.active:
            return False
        block = next((block for block in self.blocks if block.copy_blank_hit(point)), None)
        if block is None:
            return False
        self.copy_form_word(block)
        return True

    def copy_whole_word(self, word):
        self.current_table().cancel_pending_copy()
        try:
            copied = self.word_clipboard.copy(word)
        except WordContentValidationError as error:
            self.toast.show_message(f"整词复制失败：{error.field}不能为空")
            return
        if not copied:
            self.toast.show_message("无法写入剪贴板，请重试")
            return
        self.toast.show_message(f"已复制：{word.text.strip()}的拼写、音标和所有释义")

    def toast_paste_error(self, message):
        self.show_notice(message, True)

    def show_notice(self, text, error=False, duplicate=False):
        if error:
            anchor = (self.study_page.refresh_button if self.filter_name == 'study17' else
                      (self.collapse_button if self.form_collapsed else self.save_button))
            self.toast.show_message(text, anchor, with_action=duplicate)
        else:
            self.toast.dismiss()

    def set_form_collapsed(self, collapsed):
        if self.filter_name == 'study17':
            return
        if collapsed == self.form_collapsed:
            return
        if not self.table.delegate.submit():
            self.collapse_button.setChecked(self.form_collapsed)
            return
        self.toast.dismiss()
        if collapsed:
            self.restore_list_focus()
            self.editor_body.hide()
        else:
            self.editor_body.show()
        self.form_collapsed = collapsed
        self.update_editor_height()
        self.collapse_button.setChecked(collapsed)
        self.collapse_button.setIcon(icon("chevron_up" if collapsed else "chevron_down"))
        label = f"{'展开' if collapsed else '收起'}{self.form_title.text()}区域"
        self.collapse_button.setToolTip(f'{label} · {section_hint(collapsed)}')
        self.collapse_button.setAccessibleName(label)
        if not collapsed:
            self.restore_input_focus(self.blocks[0].word)

    def set_current_section_collapsed(self, collapsed):
        studying = self.filter_name == 'study17'
        current = self.history_panel.collapsed if studying else self.form_collapsed
        if current == collapsed or self.current_table().dragging or self.form_drag.active:
            return
        if not studying:
            self.set_form_collapsed(collapsed)
            return
        focus = QApplication.focusWidget()
        hidden = self.history_panel.table
        if collapsed and focus and (focus is hidden or hidden.isAncestorOf(focus)):
            focus = self.current_table()
            self.restore_list_focus()
        self.history_panel.set_collapsed(collapsed)
        if focus and shiboken6.isValid(focus) and focus.isVisible():
            focus.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def schedule_editor_resize(self):
        if not self._closing:
            self._editor_resize_timer.start(0)

    def update_editor_height(self):
        if self._closing:
            return
        panel = self.editor_panel.layout()
        margins = panel.contentsMargins()
        header_height = (self.editor_header.height() + margins.top() + margins.bottom()
                         + 2 * self.editor_panel.frameWidth())
        if self.form_collapsed:
            height = header_height
        else:
            body = self.editor_body.layout()
            body_margins = body.contentsMargins()
            body_height = body_margins.top() + body_margins.bottom()
            body_height += body.spacing() * (body.count() - 1)
            body_height += sum(body.itemAt(i).sizeHint().height() for i in range(body.count())
                               if body.itemAt(i).widget() is not self.form_scroll)
            body_height += self.form_layout.sizeHint().height() + 2 * self.form_scroll.frameWidth()
            required = header_height + panel.spacing() + body_height
            height = min(required, self.centralWidget().height() // 2)
        self.editor_panel.setFixedHeight(height)
        self.centralWidget().layout().activate()
        preserved = self._reorder_scroll
        if preserved is not None:
            self.form_layout.activate()
            self.form_scroll.verticalScrollBar().setValue(preserved)
            QTimer.singleShot(0, self.finish_form_reorder_layout)
        else:
            QTimer.singleShot(0, self.ensure_current_input_visible)

    def finish_form_reorder_layout(self):
        position = self._reorder_scroll
        if position is not None:
            self.form_scroll.verticalScrollBar().setValue(position)
            self._reorder_scroll = None


    def move_form_related(self, source, target):
        move_layout_item(self.form_layout, self.blocks, source + 1, target + 1)
        self.update_tab_order(preserve_view=True)
        self.form_changed()


    def form_drag_changed(self, active):
        if active:
            self._shortcuts_before_form_drag = self.shortcuts.suspended
            self.shortcuts.set_suspended(True)
        else:
            self.shortcuts.set_suspended(self._shortcuts_before_form_drag)


    def update_tab_tooltips(self):
        for number, (key, button) in enumerate(self.filter_buttons.items(), 1):
            button.setToolTip(f'{NAV_LABEL}+{number}' + (f' · {NAV_LABEL}+←/→' if key != self.filter_name else ''))

    def activate_adjacent_filter(self, step):
        pages = list(self.filter_buttons)
        target = pages.index(self.filter_name) + step
        if 0 <= target < len(pages):
            self.activate_filter(pages[target])


    def can_focus_search(self, _focus):
        popup = QApplication.activePopupWidget()
        return (not self.current_table().dragging
                and (popup is None or isinstance(popup.parentWidget(), (PosCombo, PosPicker))))

    def can_use_region_shortcuts(self, focus):
        table = self.current_table()
        return (focus is not None and (focus is self or self.isAncestorOf(focus))
                and self.isActiveWindow() and not QApplication.activeModalWidget()
                and not QApplication.activePopupWidget() and not self.shortcuts.suspended
                and not self._list_loading and not self.busy_overlay.active
                and not self.form_drag.active and not table.dragging
                and table.horizontalHeader()._resize_drag is None)

    def can_switch_focus_region(self, focus):
        return self.filter_name != 'study17' and self.can_use_region_shortcuts(focus)

    def can_speak(self, focus):
        if not self.can_use_region_shortcuts(focus):
            return False
        table = self.current_table()
        if focus is table or focus in table.delegate.editor_widgets():
            return table.speech_row() is not None
        return (self.can_use_form_shortcuts(focus)
                and any(focus in block.input_order() for block in self.blocks))

    def speak_current(self, owner=-1):
        if not -1 <= owner < len(RELATED_SPEECH_KEYS):
            return
        if self.focused_block() is not None:
            if owner + 1 < len(self.blocks):
                self.speech.speak(self.blocks[owner + 1].word.text())
        else:
            self.current_table().speak_selected_word(owner)

    def can_toggle_study_timer(self, focus):
        button = self.study_page.timer_button
        return (self.filter_name == 'study17' and self.can_use_region_shortcuts(focus)
                and button.isVisible() and button.isEnabled())

    def switch_focus_region(self):
        focus = QApplication.focusWidget()
        if not self.can_switch_focus_region(focus):
            return
        if self.can_use_form_shortcuts(focus) or focus is self:
            self.input_focus.generation += 1
            self.focus_list_result()
            return
        if not self.table.delegate.submit():
            return
        self.input_focus.generation += 1
        inputs = [field for block in self.blocks for field in block.input_order()]
        previous = getattr(self, '_region_form_input', None)
        target = previous if previous in inputs else self.blocks[0].word
        self.set_form_collapsed(False)
        target.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.ensure_focus_visible(target)

    def focus_search(self):
        if self.search_box.isHidden():
            if not self.set_filter("all"):
                return
            if self._list_request is not None:
                self._list_request.intent['kind'] = 'focus_search'
                return
        elif not self.current_table().delegate.submit():
            return
        popup = QApplication.activePopupWidget()
        if popup is not None and isinstance(combo := popup.parentWidget(), PosCombo):
            combo.hidePopup()
        self.search_box.setFocus(Qt.FocusReason.ShortcutFocusReason)


    def add_block(self, text="", senses=None, related=False, *, position=None, phonetic=""):
        block = WordBlock(text, senses, related, phonetic=phonetic, clipboard=self.word_clipboard)
        block.speakRequested.connect(lambda: self.speech.speak(block.word.text()))
        block.copyRequested.connect(lambda: self.copy_form_word(block))
        block.pasteRequested.connect(lambda words, field: self.paste_form_words(block, words, field))
        block.undoPasteRequested.connect(lambda field: self.undo_form_paste(block.paste_undo, field))
        block.pasteRejected.connect(self.toast_paste_error)
        block.spellingMoveRequested.connect(lambda step: self.move_form_spelling(block, step))
        block.changed.connect(self.form_changed)
        block.structureChanged.connect(self.update_tab_order)
        block.orderChanged.connect(lambda: self.update_tab_order(preserve_view=True))
        block.heightChanged.connect(self.schedule_editor_resize)
        block.cursorMoved.connect(self.ensure_current_input_visible)
        position = len(self.blocks) if position is None else position
        self.form_layout.insertWidget(position, block)
        self.blocks.insert(position, block)
        self.update_related_actions()
        return block

    def paste_form_words(self, target, words, field):
        before = self.form_value()
        result = merge_words(before, self.blocks.index(target) - 1, words)
        positions = result.owners(len(before.related))
        replaced = {self.blocks[i + 1]: self.blocks[i + 1].value() for i in result.replaced}
        removed = [(i + 1, before.related[i]) for i, new in positions.items() if new is None]
        undo = FormPasteUndo(target, replaced, removed, [])
        for position, _ in reversed(removed):
            self._discard_block(self.blocks[position])
        if -1 in result.replaced:
            self.blocks[0].replace_content(result.entry, field)
        for index, (source, word) in enumerate(zip(result.sources, result.entry.related), 1):
            if source is None:
                undo.inserted.append(self.add_block(word.text, word.senses, True, position=index,
                                                    phonetic=word.phonetic))
            elif source in result.replaced:
                target.replace_content(word, field)
        for block in {target, *replaced, *undo.inserted}:
            if block.paste_undo:
                block.paste_undo.detach()
            block.paste_undo = undo
        self._finish_form_paste()

    def undo_form_paste(self, undo, field):
        undo.detach()
        move_focus = self.focused_block() in undo.inserted
        for block in undo.inserted:
            self._discard_block(block)
        for position, word in undo.removed:
            self.add_block(word.text, word.senses, True, position=position, phonetic=word.phonetic)
        for block, word in undo.replaced.items():
            block.replace_content(word, field)
        if move_focus:
            self.restore_input_focus(undo.target.word)
        self._finish_form_paste()

    def _finish_form_paste(self):
        self.update_related_actions()
        self.form_changed()
        self.update_tab_order()
        self.ensure_current_input_visible()

    def move_form_spelling(self, block, step):
        if (block not in self.blocks or not block.word.hasFocus()
                or not self.can_use_form_shortcuts(block.word) or self.form_drag.active
                or QApplication.activeModalWidget() or QApplication.activePopupWidget()):
            return
        position = self.blocks.index(block) + step
        if 0 <= position < len(self.blocks):
            self.blocks[position].word.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def reset_form(self, entry=None):
        self.form_drag.cancel()
        if entry is not None:
            self.set_form_collapsed(False)
        self.active_block = None
        for block in self.blocks:
            if block.paste_undo:
                block.paste_undo.detach()
            self.form_layout.removeWidget(block)
            block.hide()
            block.deleteLater()
        self.blocks = []
        self.edit_id = entry.id if entry else None
        self.form_title.setText("编辑单词" if self.edit_id is not None else "添加单词")
        label = f"{'展开' if self.form_collapsed else '收起'}{self.form_title.text()}区域"
        self.collapse_button.setToolTip(f'{label} · {section_hint(self.form_collapsed)}')
        self.collapse_button.setAccessibleName(label)
        entry = entry or WordEntry()
        self.add_block(entry.text, entry.senses, phonetic=entry.phonetic)
        for child in entry.related:
            self.add_block(child.text, child.senses, True, phonetic=child.phonetic)
        self.star_button.setChecked(entry.important)
        self.star_changed()
        self._form_source = deepcopy(entry)
        self._form_origins = {block: (owner, tuple(block.rows))
                              for owner, block in enumerate(self.blocks, -1)}
        self._baseline = deepcopy(self.form_value())
        self.form_changed()
        self.refresh_shortcut_labels()
        self.update_tab_order()

    def update_related_actions(self):
        form_focused = (self.form_focus.active
                        and self.can_use_form_shortcuts(QApplication.focusWidget()))
        self.add_related_button.setVisible(True)
        target = self.related_action_block()
        can_remove = len(self.blocks) > 1
        self.remove_related_button.setEnabled(can_remove)
        self.remove_related_button.setVisible(can_remove)
        keys = self.shortcuts.labels()
        remove_label = ('删除关联词' if target in self.blocks[1:] or not can_remove else '删除末尾关联词')
        for control, key, label in ((self.add_related_button, 'add_related', '新增关联词'),
                                    (self.remove_related_button, 'remove_related', remove_label)):
            text = f'{label} · {keys[key]}' if form_focused else label
            control.setText(text)
            control.setToolTip(text)
            control.setAccessibleName(label)

    def related_context_changed(self):
        if self._closing:
            return
        self.update_related_actions()
        self.update_save_button()

    def update_save_button(self):
        label = '保存修改' if self.edit_id else '保存'
        full_text = f"{label}  {self.shortcuts.labels()['save']}"
        self.save_button.setText(full_text)
        self.save_button.setFixedSize(self.save_button.sizeHint())
        if not (self.form_focus.active and self.can_use_form_shortcuts(QApplication.focusWidget())):
            self.save_button.setText('保存')

    def form_value(self):
        if not self.blocks:
            return WordEntry()
        main = self.blocks[0].value()
        return WordEntry(main.text, main.senses, [block.value() for block in self.blocks[1:]],
                         self.star_button.isChecked(), id=self.edit_id, phonetic=main.phonetic)

    def is_dirty(self):
        return hasattr(self, "_baseline") and self.form_value() != self._baseline

    def form_changed(self):
        if not self.blocks:
            return
        dirty = self.is_dirty()
        self.cancel_button.setText("取消" if self.edit_id is not None else "清空")
        self.cancel_button.setAccessibleName("取消当前编辑" if self.edit_id is not None else "清空当前输入")
        self.cancel_button.setVisible(bool(self.edit_id or dirty))

    def star_changed(self):
        self.star_button.setIcon(icon("star", GOLD if self.star_button.isChecked() else "#596371"))
        if hasattr(self, "shortcuts"):
            key = self.shortcuts.labels()["important"]
            self.star_button.setToolTip(f"重点 · {function_hint('F1')} · {key}")
        self.form_changed()

    def toggle_form_star(self):
        if self.filter_name != 'study17' and not self.table.delegate.editor:
            self.star_button.toggle()

    def can_toggle_important(self, focus):
        return (self.can_use_form_shortcuts(focus)
                or (self.filter_name != 'study17' and focus is self.table
                    and self.table.can_use_selected_action()))

    def toggle_important(self):
        if self.can_use_form_shortcuts(QApplication.focusWidget()):
            self.toggle_form_star()
        elif self.filter_name != 'study17':
            self.table.request_selected_action('important')

    def run_form_action(self, action):
        if self.filter_name != 'study17' or action in (self.save_current, self.edit_selected):
            return action()

    def run_keyboard_action(self, callback):
        # Native IME-compatible shortcuts can consume the key before Qt sees it.
        self.study_page.timer.note_activity()
        return callback()

    def current_table(self):
        return self.study_page.table if self.filter_name == 'study17' else self.table

    def update_tab_order(self, *, preserve_view=False):
        for owner, block in enumerate(self.blocks, -1):
            block.set_speech_owner(owner)
        if preserve_view and self._reorder_scroll is None:
            self._reorder_scroll = self.form_scroll.verticalScrollBar().value()
        self.schedule_editor_resize()
        chain = [field for block in self.blocks for field in block.input_order()]
        for first, second in zip(chain, chain[1:]):
            QWidget.setTabOrder(first, second)

    def form_input_columns(self):
        return ([block.word for block in self.blocks],
                [block.phonetic for block in self.blocks],
                [row.pos for block in self.blocks for row in block.rows],
                [row.translation for block in self.blocks for row in block.rows])

    def can_navigate_vertical(self, focus, step):
        if (QApplication.activeModalWidget() or QApplication.activePopupWidget()
                or self.form_drag.active or self.busy_overlay.isVisible()):
            return False
        if focus is self.search_box:
            return step == 1 and self.search_box.isVisible()
        table = self.current_table()
        if focus is table:
            return table.can_navigate_entries()
        return (self.can_use_form_shortcuts(focus)
                and any(focus in column for column in self.form_input_columns()))

    def navigate_vertical(self, step):
        focus = QApplication.focusWidget()
        if not self.can_navigate_vertical(focus, step):
            return
        if focus is self.search_box:
            self.enter_search_results()
        elif focus is self.current_table():
            self.current_table().navigate_entries(step)
        else:
            for column in self.form_input_columns():
                fields = [field for field in column if field.isVisible() and field.isEnabled()]
                if focus in fields:
                    position = fields.index(focus) + step
                    if 0 <= position < len(fields):
                        fields[position].setFocus(Qt.FocusReason.ShortcutFocusReason)
                    break

    def focusNextPrevChild(self, next):
        focus = QApplication.focusWidget()
        if (self.editor_panel.isVisible() and not QApplication.activeModalWidget()
                and not QApplication.activePopupWidget()):
            inputs = [field for block in self.blocks for field in block.input_order()
                      if field.isVisible() and field.isEnabled()]
            if focus in inputs:
                target = inputs[(inputs.index(focus) + (1 if next else -1)) % len(inputs)]
                target.setFocus(Qt.FocusReason.TabFocusReason if next else Qt.FocusReason.BacktabFocusReason)
                return True
        # Qt must not use Tab to enter word editing from a non-editing area.
        # Inline editors handle their own traversal in the table delegate.
        return True

    def focus_changed(self, old, new):
        if self._closing:
            return
        if self._enter_search_intent and old is self.search_box and new is not self.search_box:
            if self._list_request is not None and isinstance(self._list_request.intent, dict):
                self._list_request.intent['kind'] = 'restore'
            self._enter_search_intent = False
        if self._pending_edit_target is not None and new is not self.table and (new is None or not self.table.isAncestorOf(new)):
            self._pending_edit_target = None
            self.table.cancel_deferred_edit()
        target = next((block for block in self.blocks if new is block or
                       (new is not None and block.isAncestorOf(new))), None)
        self.active_block = target
        if target is not None and new in target.input_order():
            self._region_form_input = new
        keys = self.shortcuts.labels()
        self.update_related_actions()
        for block in self.blocks:
            block.set_shortcuts(keys)
        if target:
            self.form_scroll.ensureWidgetVisible(new, 10, 12)
            # Newly added blocks may not have their final layout until the next event.
            QTimer.singleShot(0, lambda: self.ensure_focus_visible(new))

    def ensure_focus_visible(self, widget):
        if self._reorder_scroll is not None or self.form_drag.candidate is not None:
            return
        if (not self._closing and not self.form_collapsed and shiboken6.isValid(widget)
                and widget is QApplication.focusWidget()):
            self.form_layout.activate()
            top = widget.mapTo(self.form_content, QPoint(0, 0)).y()
            bottom = top + widget.height()
            bar = self.form_scroll.verticalScrollBar()
            height = self.form_scroll.viewport().height()
            block = next((item for item in self.blocks if item.isAncestorOf(widget)), None)
            if isinstance(widget, QPlainTextEdit) and widget.height() > height:
                cursor = widget.cursorRect()
                top = widget.viewport().mapTo(self.form_content, cursor.topLeft()).y()
                bottom = top + cursor.height()
            elif block and block.height() + 12 <= height:
                top = block.mapTo(self.form_content, QPoint(0, 0)).y()
                bottom = top + block.height()
            if bottom + 12 > bar.value() + height:
                bar.setValue(bottom + 12 - height)
            elif top - 12 < bar.value():
                bar.setValue(max(0, top - 12))

    def ensure_current_input_visible(self):
        widget = QApplication.focusWidget()
        if widget and self.form_content.isAncestorOf(widget):
            self.ensure_focus_visible(widget)

    def refresh_shortcut_labels(self):
        keys = self.shortcuts.labels()
        self.table.edit_word_shortcut = keys['edit_selected']
        self.table.important_shortcut = keys['important']
        for table in (self.table, self.study_page.table):
            table.speak_shortcut = keys['speak']
        self.update_visibility_button()
        self.update_related_actions()
        self.update_save_button()
        for block in self.blocks:
            block.set_shortcuts(keys)
        self.star_changed()

    def can_use_form_shortcuts(self, focus):
        """Form mutation keys require a live control target in the expanded form."""
        popup = QApplication.activePopupWidget()
        if popup is not None:
            owner = popup.parentWidget()
            if not isinstance(owner, PosCombo):
                return False
            if focus is popup or (focus is not None and popup.isAncestorOf(focus)):
                focus = owner
        return (self.filter_name != 'study17' and not self.form_collapsed
                and self.editor_panel.isVisible() and focus is not None and focus is not self.editor_panel
                and self.editor_panel.isAncestorOf(focus))

    def can_save_from_focus(self, focus):
        if self.can_use_form_shortcuts(focus):
            return True
        table = self.current_table()
        if table.delegate.editor is None:
            return False
        popup = QApplication.activePopupWidget()
        if popup is not None:
            focus = popup.parentWidget()
        return focus in table.delegate.editor_widgets()

    def _can_change_form(self):
        if self.filter_name == 'study17':
            return False
        if self.table.delegate.editor:
            if not self.table.delegate.submit():
                return False
        self.set_form_collapsed(False)
        return True

    def add_related(self):
        target = self.related_action_block()
        if not self._can_change_form():
            return
        position = self.blocks.index(target) + 1 if target in self.blocks else len(self.blocks)
        block = self.add_block(related=True, position=position)
        self.form_changed()
        self.update_tab_order()
        self.input_focus.defer_focus(block.word)

    def related_action_block(self):
        if not self.form_focus.active:
            return None
        target = self.focused_block()
        if target is not None:
            return target
        return None

    def remove_focused_related(self):
        target = self.related_action_block()
        if target not in self.blocks[1:]:
            target = self.blocks[-1] if len(self.blocks) > 1 else None
        if target in self.blocks[1:] and self._can_change_form():
            self.remove_related(target)

    def remove_related(self, block):
        if block not in self.blocks[1:]:
            return
        snapshot = self.input_focus.capture()
        focused = QApplication.focusWidget()
        removing_focus = focused is not None and block.isAncestorOf(focused)
        if block.has_content() and not confirm_remove(self.remove_related_button, "确认删除关联词"):
            self.input_focus.restore(snapshot)
            return
        position = self.blocks.index(block)
        self._discard_block(block)
        self.update_related_actions()
        self.form_changed()
        self.update_tab_order()
        if removing_focus:
            self.restore_input_focus(self.blocks[min(position, len(self.blocks) - 1)].word)
        else:
            self.input_focus.restore(snapshot)

    def _discard_block(self, block):
        if block.paste_undo:
            block.paste_undo.detach()
        self.blocks.remove(block)
        if self.active_block is block:
            self.active_block = None
        self.form_layout.removeWidget(block)
        block.hide()
        block.deleteLater()

    def add_sense(self):
        block = self.focused_block()
        if block and self._can_change_form():
            block.add_sense(after=block.focused_row())

    def remove_sense(self):
        block = self.focused_block()
        row = block.focused_row() if block else None
        if row is not None and self._can_change_form():
            block.remove_sense(row)

    def focused_block(self):
        focus = QApplication.focusWidget()
        # Combo popups are separate windows but retain their owning input as a parent.
        while focus is not None:
            if focus in self.blocks:
                return focus
            focus = focus.parentWidget()
        return None

    def form_location_map(self, before=None):
        if before is not None and (before.related != self._form_source.related or
                                   before.senses != self._form_source.senses):
            return LocationMap(reset=True)
        owners, senses = {}, {}
        for block, (old_owner, rows) in self._form_origins.items():
            new_owner = self.blocks.index(block) - 1 if block in self.blocks else None
            owners[old_owner] = new_owner
            if new_owner is not None:
                senses[old_owner] = {old: block.rows.index(row) if row in block.rows else None
                                     for old, row in enumerate(rows)}
        return LocationMap(owners=owners, senses=senses)

    def _save_form(self):
        if not self.current_table().delegate.submit():
            return False
        self.refresh_after_inline(requery=False)
        is_new = self.edit_id is None
        try:
            draft = self.form_value()
            before = self.repository.get(self.edit_id) if not is_new else None
            locations = self.form_location_map(before)
            result = self.save_with_links(draft, self._form_source if not is_new else None)
            if result is None:
                return False
            saved = result.saved
        except DuplicateWord as error:
            self.duplicate_id = error.entry_id
            self.show_notice(str(error), True, duplicate=True)
            return False
        except WordContentValidationError as error:
            self.toast.show_message(str(error), self.save_button)
            return False
        except Exception as error:
            logging.exception("Could not save entry")
            self.show_notice(str(error), True)
            return False
        self.duplicate_id = None
        self.toast.dismiss()
        self.reset_form()
        if not is_new:
            # Keep a stable focus target while the list refreshes asynchronously.
            self.restore_input_focus(self)
        self.form_saved(saved, is_new, before=before, locations=locations,
                        related_changes=self.link_committed_changes(result)[1:])
        if is_new:
            self.blocks[0].word.setFocus()
        elif not self._list_loading:
            self.restore_list_focus()
        return True

    @preserve_focus
    def save_with_links(self, draft, baseline, *, inline=False):
        plan = self.repository.prepare_links(draft, baseline, inline=inline)
        if plan.conflicts:
            question = LinkQuestion(self)
            question.exec()
            question.deleteLater()
            if question.choice is None:
                return None
            if question.choice:
                dialog = RelatedConflictDialog(plan, self.repository.save_links, self)
                dialog.exec()
                dialog.deleteLater()
                return dialog.result_value
        return self.repository.save_links(plan)

    @staticmethod
    def link_committed_changes(result, locations=None):
        changes = []
        for index, (before, after) in enumerate(result.changes):
            mapping = (locations or LocationMap()) if index == 0 else LocationMap()
            if index and before is not None:
                owners = {}
                if len(after.related) < len(before.related):
                    position = 0
                    for old, child in enumerate(before.related):
                        removed = related_name(child.text) == related_name(result.saved.text)
                        owners[old] = None if removed else position
                        if not removed:
                            position += 1
                replaced = {-1} if before.senses != after.senses else set()
                for old, child in enumerate(before.related):
                    new = owners.get(old, old)
                    if new is not None and child.senses != after.related[new].senses:
                        replaced.add(old)
                mapping = LocationMap(owners=owners, replaced=frozenset(replaced))
            changes.append(CommittedChange(before=before, after=after, locations=mapping))
        return changes

    def queue_link_result(self, result, locations=None):
        self.begin_content_sync()
        for change in self.link_committed_changes(result, locations):
            self._pending_entries[change.entry_id] = change
        if self.current_table().delegate.editor is None:
            self.refresh_after_inline()

    def commit_linked_word(self, row, value, *, locations=None):
        """Name edits and whole-word pastes share the same atomic link workflow."""
        entry = self.repository.get(row.entry.id)
        if (row.owner == -1 and (entry.text, entry.phonetic, entry.senses) !=
                (row.entry.text, row.entry.phonetic, row.entry.senses)
                or row.owner != -1 and entry.related != row.entry.related):
            raise ValueError('单词内容已变化，当前输入已保留。')
        before = deepcopy(entry)
        target = entry if row.owner == -1 else entry.related[row.owner]
        pasted = isinstance(value, RelatedWord)
        if pasted:
            target.text, target.phonetic, target.senses = value.text, value.phonetic, deepcopy(value.senses)
        elif isinstance(value, tuple):
            target.text, target.phonetic = value
        else:
            target.text = value
        removed = not target.text.strip() and row.owner != -1
        if removed:
            del entry.related[row.owner]
            locations = LocationMap(owners={i: None if i == row.owner else i - (i > row.owner)
                                             for i in range(len(before.related))})
        else:
            locations = locations or LocationMap(replaced=frozenset({row.owner}) if pasted else frozenset())
        result = self.save_with_links(entry, before, inline=True)
        if result is None:
            return False
        self.queue_link_result(result, locations)
        self.show_notice(f'已删除 {row.word.text}' if removed else '修改已保存')
        return CELL_REMOVED if removed else True

    def commit_word_paste(self, row, paste):
        before = self.repository.get(row.entry.id)
        if link_snapshot(before) != link_snapshot(row.entry):
            raise ValueError('单词内容已变化，当前输入已保留。')
        draft = deepcopy(before)
        draft.text, draft.phonetic = paste.entry.text, paste.entry.phonetic
        draft.senses, draft.related = paste.entry.senses, list(paste.entry.related)
        removed = paste.focus >= 0 and not draft.related[paste.focus].text.strip()
        owners = paste.owners(len(before.related))
        if removed:
            del draft.related[paste.focus]
            for old, new in owners.items():
                if new is not None:
                    owners[old] = None if new == paste.focus else new - (new > paste.focus)
        result = self.save_with_links(draft, before, inline=True)
        if result is None:
            return False
        self.queue_link_result(result, LocationMap(owners=owners, replaced=paste.replaced))
        self.show_notice('修改已保存')
        return CELL_REMOVED if removed else True

    def scroll_to_new_word(self, entry_id):
        if self._closing or self.table.delegate.editor:
            return
        for number, row in enumerate(self.model.rows):
            if row.entry.id == entry_id and row.first:
                self.table.setCurrentIndex(self.model.index(number, 1))
                self.table.scrollToBottom()
                break

    def save_current(self):
        if self.filter_name == 'study17':
            return self.study_page.table.delegate.submit()
        if self.table.delegate.editor:
            return self.current_table().delegate.submit()
        self.set_form_collapsed(False)
        return self._save_form()

    @preserve_focus
    def resolve_dirty(self):
        if not self.is_dirty():
            return True
        dialog = UnsavedInputDialog(self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            if dialog.choice == 'save':
                return self._save_form()
            if dialog.choice == 'discard':
                self.reset_form()
                return True
            return False
        finally:
            dialog.deleteLater()

    def cancel_form(self):
        if self.edit_id is None and not self.is_dirty():
            return
        prompt = "取消当前编辑？" if self.edit_id is not None else "清空当前输入？"
        snapshot = self.input_focus.capture()
        dialog = DraftResetDialog(self.cancel_button, prompt, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.input_focus.can_restore()
            self.reset_form()
            self.input_focus.defer_focus(self.blocks[0].word)
        else:
            self.input_focus.restore(snapshot)
            QTimer.singleShot(0, lambda: self.input_focus.restore(snapshot, deferred=False))
        dialog.deleteLater()

    def before_inline(self):
        return True

    def finish_inline_on_background(self):
        table = self.current_table()
        if (table.delegate.editor is not None and not isinstance(table.delegate.editor, PosPicker)
                and table.delegate.submit()):
            table.setFocus(Qt.FocusReason.MouseFocusReason)

    def inline_changed(self, editing):
        if not editing and not self._closing:
            QTimer.singleShot(0, self.refresh_after_inline)

    def inline_content_removed(self):
        entry_id, owner, _, column = self.current_table().delegate.removed_field
        if owner == -1 and column == 1:
            self.revealed.discard(entry_id)
            self.study_page.revealed.discard(entry_id)
            self.study_page._known_ids.discard(entry_id)
            if self.duplicate_id == entry_id:
                self.duplicate_id = None
            if self.edit_id == entry_id:
                if self.is_dirty():
                    self.edit_id = None
                    self.form_title.setText("添加单词")
                    self.form_changed()
                else:
                    self.reset_form()
            if self.filter_name != 'study17' and self.study_page.context is not None:
                self.study_page.invalidate_contents()
            self.history_panel.refresh()
        self.refresh_after_inline()


    def commit_cell(self, row, column, value):
        try:
            if isinstance(value, WordPaste):
                if value.focus != -1 or value.entry.text.strip():
                    return self.commit_word_paste(row, value)
                value = value.entry.text  # Existing empty main word deletion.
            if column == 1 or isinstance(value, RelatedWord):
                spelling = (value.text if isinstance(value, RelatedWord) else
                            value[0] if isinstance(value, tuple) else value)
                # Empty main names retain the existing whole-entry deletion rules.
                if spelling.strip() or row.owner != -1:
                    return self.commit_linked_word(row, value)
            if column == 1:
                spelling = value
                if isinstance(value, RelatedWord):
                    spelling = value.text
                elif isinstance(value, tuple):
                    spelling = value[0]
                if not spelling.strip():
                    self.repository.remove_inline_content(row.entry, row.owner, None, self.study_page.context)
                    self.show_notice(f"已删除 {row.word.text}")
                    locations = (LocationMap() if row.owner == -1 else LocationMap(
                        owners={i: None if i == row.owner else i - (i > row.owner)
                                for i in range(len(row.entry.related))}))
                    self.queue_saved_entry(row.entry.id, before=row.entry, locations=locations)
                    return CELL_REMOVED
            if isinstance(value, RelatedWord):
                self.repository.replace_word_content(row.entry, row.owner, value)
            elif column == 3 and not value.strip() and len(row.word.senses) > 1:
                locations = LocationMap(senses={row.owner: {
                    i: None if i == row.sense else i - (i > row.sense)
                    for i in range(len(row.word.senses))}})
                word = RelatedWord(row.word.text, deepcopy(row.word.senses), row.word.phonetic)
                del word.senses[row.sense]
                if not self.commit_linked_word(row, word, locations=locations):
                    return False
                self.show_notice("已删除释义")
                return CELL_REMOVED
            else:
                entry = self.repository.get(row.entry.id)
                snapshot_invalid = (
                    self.repository.content_revision != self._known_content_revision or
                    (row.entry.id not in self.study_page._entry_cache if self.filter_name == 'study17'
                     else self._display_cache is not None and not self._display_cache.valid))
                if snapshot_invalid and (
                        row.owner == -1 and (entry.text, entry.phonetic, entry.senses) !=
                        (row.entry.text, row.entry.phonetic, row.entry.senses)
                        or row.owner != -1 and entry.related != row.entry.related):
                    raise ValueError("单词内容已变化，当前输入已保留。")
                before = deepcopy(entry)
                target = entry if row.owner == -1 else entry.related[row.owner]
                if column == 1:
                    target.text = spelling
                    if isinstance(value, tuple):
                        target.phonetic = value[1]
                elif column == 2:
                    target.senses[row.sense].pos = value
                elif column == 3:
                    target.senses[row.sense].translation = value
                result = self.save_with_links(entry, before, inline=True)
                if result is None:
                    return False
                self.queue_link_result(result)
                self.show_notice("修改已保存")
                return True
            locations = (LocationMap(replaced=frozenset({row.owner}))
                         if isinstance(value, RelatedWord) else LocationMap())
            self.queue_saved_entry(row.entry.id, before=row.entry, locations=locations)
        except DuplicateWord as error:
            self.duplicate_id = error.entry_id
            self.show_notice(str(error), True, duplicate=True)
            return False
        except WordContentValidationError as error:
            self.toast.show_message(str(error), self.current_table().delegate.editor)
            return False
        except Exception as error:
            self.show_notice(str(error), True)
            return False
        self.show_notice("修改已保存")
        return True

    def edit_selected(self):
        table = self.current_table()
        index = table.currentIndex()
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None or not table.selectionModel().isSelected(index):
            return
        entry_id = row.entry.id
        if self.filter_name != 'study17':
            self.list_action(entry_id, 'edit')
            return
        if self._list_loading or not table.delegate.submit():
            return
        self.refresh_after_inline(requery=False)
        if table.delegate.target_after_removal((entry_id, -1, 0, 1)) is None:
            return
        self._search_timer.stop()
        self.cancel_list_intents()
        self.search_box.blockSignals(True)
        self.search_box.clear()
        self.search_box.blockSignals(False)
        self._applied_search = ''
        self.request_list('all', '', 1, (entry_id, -1, 0, 1), intent='locate_edit')

    def confirm_word_removal(self, entry_id):
        snapshot = self.input_focus.capture_action()
        table = self.current_table()
        index = table._entry_index(entry_id, column=table.action_column)
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None:
            return False
        rect = dict(table.action_rects(table.visualRect(index), row)).get('trash')
        if rect is None:
            return False
        viewport = table.viewport()
        rect.moveTop(max(0, min(rect.top(), viewport.height() - rect.height())))
        anchor = QRect(viewport.mapToGlobal(rect.topLeft()), rect.size())
        dialog = DraftResetDialog(anchor, '同时还会从十七天背单词记录中删除(若存在)，确认移除吗？', self)
        for control in (dialog.confirm_button, dialog.cancel_button):
            control.setAutoDefault(True)
        try:
            confirmed = dialog.exec() == QDialog.DialogCode.Accepted
            if confirmed:
                self.restore_list_focus()
            else:
                self.input_focus.restore(snapshot)
            return confirmed
        finally:
            dialog.deleteLater()



    def open_settings_from_list(self):
        if (self._list_loading or self.busy_overlay.active or self.form_drag.active
                or self.shortcuts.suspended or self.current_table().horizontalHeader()._resize_drag is not None):
            return
        self.open_settings()

    @preserve_focus
    def open_settings(self):
        if not self.current_table().delegate.submit():
            return
        self.shortcuts.set_suspended(True)
        try:
            dialog = SettingsDialog(self.shortcuts, self, clear_content=self.clear_content,
                                    set_study_new_words=self.set_study_new_words)
            dialog.spellingVisibilityChanged.connect(self.study_page.set_spelling_settings)
            dialog.continuousCopyChanged.connect(self.word_clipboard.set_continuous)
            dialog.exec()
            self.apply_list_page_size(dialog._saved_page_size)
            dialog.deleteLater()
        finally:
            self.shortcuts.set_suspended(False)


    def set_study_new_words(self, enabled, context):
        # Save the live clock before a draw can reopen a completed task or change its totals.
        self.study_page.timer.checkpoint()
        self.repository.set_study_new_words_enabled(enabled, context)
        if self.study_page.context is not None:
            self.study_page.load(context)
        self.history_panel.refresh()

    def clear_content(self, command):
        revision = self.repository.content_revision
        self.repository.clear_content(command)
        if self.repository.content_revision != revision:
            self.apply_committed_change(CommittedChange(bulk=True))
        if command != 'clean vocabulary only':
            # Reset only after commit, so a failed deletion retains the active clock.
            self.study_page.timer.reset()
            self.study_page.revealed.clear()
            self.study_page._known_ids.clear()
        if self.edit_id is not None:
            try:
                self.repository.get(self.edit_id)
            except ValueError:
                self.reset_form()
        self.study_page.invalidate_contents()
        self.study_page.load(self.study_page.context or StudyContext.now())
        self.history_panel.refresh()
        if self.filter_name != 'study17' and self._display_cache is not None and not self._display_cache.valid:
            cache = self._display_cache
            self.request_list(cache.category, cache.keyword, cache.page_number or 1,
                              self.current_anchor(), force=True)

    @preserve_focus
    def export_words(self):
        if self.busy_overlay.active or self._list_loading:
            return
        if self.filter_name == 'study17':
            return self.export_study_progress()
        if not self.current_table().delegate.submit():
            return
        self.shortcuts.set_suspended(True)
        try:
            path, _ = QFileDialog.getSaveFileName(
                self, self.export_button.toolTip(),
                str(Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation))
                    / "kkMemorizeVocabulary.json"), "JSON 文件 (*.json)")
            if not path:
                return
            if not Path(path).suffix:
                path += ".json"
            cache = self._display_cache
            if cache is None:
                return
            entries = run_repository_task(self.repository, self.busy_overlay,
                                          '正在导出单词…', 'export_entries', cache.category, cache.keyword)
            self.busy_overlay.run('正在导出单词…', lambda: write_entries(path, entries))
            page = {"pending": "待记", "learned": "已记", "all": "全部"}[self.filter_name]
            QMessageBox.information(self, "导出完成", f"已导出“{page}”全部筛选结果，共 {len(entries)} 个主词。")
        except Exception as error:
            logging.exception("Could not export words")
            QMessageBox.critical(self, "导出失败", str(error))
        finally:
            self.shortcuts.set_suspended(False)

    @preserve_focus
    def import_words(self):
        if self.busy_overlay.active:
            return
        if self.filter_name == 'study17':
            return self.import_study_progress()
        self.shortcuts.set_suspended(True)
        try:
            path, _ = QFileDialog.getOpenFileName(
                self, "导入单词", QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation),
                "JSON 文件 (*.json)")
            if not path:
                return
            try:
                source, entries = self.busy_overlay.run(
                    '正在读取导入文件…', lambda: ImportSource.read(path, parse_word_or_study_file))
            except (ValidationError, UnicodeError):
                QMessageBox.critical(self, '导入失败', '数据结构不合法，导入失败')
                return
            if isinstance(entries, StudyBackup):
                return self.import_study_progress(entries, require_choice=True, source=source)
            if not self.current_table().delegate.submit() or not self.resolve_dirty():
                return
            result = run_repository_task(self.repository, self.busy_overlay,
                                         '正在导入单词…', 'import_entries', entries)
            if self.edit_id is not None:
                self.reset_form()
            replaced_ids = self.resolve_word_conflicts(result, source=source)
            self.refresh_after_transfer()
            self.show_import_result(result.inserted, len(replaced_ids))
        except Exception as error:
            logging.exception("Could not import words")
            if self._display_cache is not None and not self._display_cache.valid:
                self.refresh_after_transfer()
            QMessageBox.critical(self, "导入失败", str(error))
        finally:
            self.shortcuts.set_suspended(False)

    def show_import_result(self, inserted, replaced):
        message = (f'新增 <span style="color:{ACCENT}">{inserted}</span> 个主词，'
                   f'覆盖 <span style="color:{ACCENT}">{replaced}</span> 个主词。')
        QMessageBox.information(self, '导入完成', message)

    def refresh_after_transfer(self, overlay=None):
        if self.repository.content_revision != self._known_content_revision:
            self.apply_committed_change(CommittedChange(bulk=True))
        if self.filter_name == 'study17':
            self.study_page.load(self.study_page.context or StudyContext.now())
        self.refresh(invalidate=False)

    def resolve_word_conflicts(self, result, *, source=None):
        if not result.conflicts:
            return set()
        dialog = ImportConflictDialog(self.repository, result, self, source=source)
        try:
            dialog.exec()
            return dialog.replaced_names
        finally:
            dialog.deleteLater()

    @preserve_focus
    def export_study_progress(self):
        if self.busy_overlay.active:
            return
        if not self.current_table().delegate.submit():
            return
        self.shortcuts.set_suspended(True)
        try:
            path, _ = QFileDialog.getSaveFileName(
                self, '导出学习进度',
                str(Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation))
                    / 'kkMemorizeVocabulary-study17.json'), 'JSON 文件 (*.json)')
            if not path:
                return
            if not Path(path).suffix:
                path += '.json'
            backup = run_repository_task(self.repository, self.busy_overlay,
                                         '正在导出学习进度…', 'study_backup')
            self.busy_overlay.run('正在导出学习进度…', lambda: write_study_backup(path, backup))
            QMessageBox.information(self, '导出完成', f'已导出 {len(backup.words)} 个主词及全部学习进度。')
        except Exception as error:
            logging.exception('Could not export study progress')
            QMessageBox.critical(self, '导出失败', str(error))
        finally:
            self.shortcuts.set_suspended(False)

    def choose_study_import_mode(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle('导入学习进度')
        dialog.setText('导入学习进度将覆盖本机全部学习进度及任务历史，请选择导入方式。'
                       if self.repository.has_study_progress() else '文件包含学习进度，请选择导入方式。')
        full = dialog.addButton('导入单词和进度', QMessageBox.ButtonRole.AcceptRole)
        words = dialog.addButton('仅导入单词', QMessageBox.ButtonRole.ActionRole)
        cancel = dialog.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        dialog.findChild(QDialogButtonBox).setCenterButtons(True)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        if dialog.clickedButton() is full:
            return 'full'
        if dialog.clickedButton() is words:
            return 'words'
        return 'cancel'

    @preserve_focus
    def import_study_progress(self, backup=None, *, require_choice=False, source=None):
        if self.busy_overlay.active:
            return
        self.shortcuts.set_suspended(True)
        result = None
        try:
            if backup is None:
                path, _ = QFileDialog.getOpenFileName(
                    self, '导入学习进度',
                    QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation),
                    'JSON 文件 (*.json)')
                if not path:
                    return
                source, backup = self.busy_overlay.run(
                    '正在读取学习进度…', lambda: ImportSource.read(path, parse_study_backup))
            mode = (self.choose_study_import_mode()
                    if require_choice or self.repository.has_study_progress() else 'full')
            if mode == 'cancel':
                return
            if not self.current_table().delegate.submit() or not self.resolve_dirty():
                return
            if mode == 'full':
                self.study_page.timer.pause()
            result = run_repository_task(self.repository, self.busy_overlay,
                                         '正在导入单词…', 'import_entries', backup.words)
            if self.edit_id is not None:
                self.reset_form()
            replaced = self.resolve_word_conflicts(result, source=source)
            if mode == 'full':
                run_repository_task(self.repository, self.busy_overlay,
                                    '正在恢复学习进度…', 'replace_study_progress', backup)
                self.study_page.timer.reset()
                self.study_page.invalidate_contents()
                self.study_page.revealed.clear()
                self.study_page.load(StudyContext.now())
            else:
                self.study_page.load(self.study_page.context or StudyContext.now())
            self.refresh_after_transfer()
            self.show_import_result(result.inserted, len(replaced))
        except Exception as error:
            logging.exception('Could not import study progress')
            detail = str(error)
            if result is not None:
                self.study_page.load(self.study_page.context or StudyContext.now())
                self.refresh_after_transfer()
                detail += '\n已导入或确认的词条已保留，本机学习进度未被整体替换，可重新导入。'
            QMessageBox.critical(self, '导入失败', detail)
        finally:
            self.shortcuts.set_suspended(False)

    def restore_list_focus(self):
        if not self._closing:
            table = self.current_table()
            with table.preserve_view():
                self.restore_input_focus(table)

    def restore_input_focus(self, widget):
        if not self._closing and shiboken6.isValid(widget) and widget.isVisible() and self.input_focus.can_restore():
            widget.setFocus(Qt.FocusReason.OtherFocusReason)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "toast"):
            self.toast.dismiss()
        if hasattr(self, "_editor_resize_timer"):
            self.schedule_editor_resize()
        if hasattr(self, 'history_panel'):
            self.history_panel.update_height()

    def closeEvent(self, event):
        if not self.current_table().delegate.submit() or not self.resolve_dirty():
            event.ignore()
            return
        try:
            self.study_page.timer.pause()
        except Exception as error:
            self.show_notice(str(error), True)
            event.ignore()
            return
        self.study_page.timer.dispose()
        self.speech.stop()
        self._search_timer.stop()
        self.list_jobs.shutdown()
        self._closing = True
        if self.repository.content_committed == self.external_content_committed:
            self.repository.content_committed = None
        event.accept()

