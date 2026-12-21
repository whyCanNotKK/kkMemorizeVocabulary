import sys
from dataclasses import replace

from PySide6.QtCore import QEvent, QObject, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QScrollArea, QSpinBox, QVBoxLayout, QWidget

from .domain import CLEANUP_COMMANDS, DEFAULT_SHORTCUTS, SHORTCUT_LABELS, ValidationError, shortcut_candidates
from .cleanup_input import CleanupInput
from .draft_reset_dialog import DraftResetDialog
from .learning import STAGES, SpellingHideSettings, StudyContext, StudyDrawSettings
from .native_shortcuts import WindowHotkeys
from .settings_number import SettingsNumber
from .list_query import MIN_PAGE_SIZE, MAX_PAGE_SIZE
from .widgets import FloatingNotice, button
from .theme import GOLD, icon


RESERVED_DIGITS = {f"{modifier}+{keypad}{number}"
                   for modifier in ("Alt", "Ctrl") for keypad in ("", "Num+")
                   for number in range(1, 10)}
RESERVED_ARROWS = ({f'Alt+{direction}' for direction in ('Left', 'Right', 'Up', 'Down')}
                   | {'Ctrl+Left', 'Ctrl+Right'})


def repair_reserved_shortcuts(values):
    resets = {action: DEFAULT_SHORTCUTS[action] for action, value in values.items()
              if QKeySequence(value).toString(QKeySequence.SequenceFormat.PortableText)
              in RESERVED_DIGITS | RESERVED_ARROWS}
    if not resets:
        return {}
    occupied = set(resets.values())
    displaced = [action for action in DEFAULT_SHORTCUTS
                 if action not in resets and values.get(action) in occupied]
    occupied.update(value for action, value in values.items() if action not in resets and action not in displaced)
    for action in displaced:
        value = next(candidate for candidate in shortcut_candidates(DEFAULT_SHORTCUTS[action])
                     if candidate not in occupied)
        resets[action] = value
        occupied.add(value)
    return resets


def normalize_shortcut(value: str) -> str:
    sequence = QKeySequence.fromString(value, QKeySequence.SequenceFormat.PortableText)
    if sequence.isEmpty() or sequence.count() != 1:
        raise ValidationError("请使用一个包含 Ctrl 或 Alt 的单段快捷键。")
    combination = sequence[0]
    key, modifiers = combination.key(), combination.keyboardModifiers()
    if key == Qt.Key.Key_Backtab:
        key = Qt.Key.Key_Tab
        modifiers |= Qt.KeyboardModifier.ShiftModifier
        sequence = QKeySequence(modifiers | key)
    if key == Qt.Key.Key_Enter:
        key = Qt.Key.Key_Return
        sequence = QKeySequence(modifiers | key)
    allowed_modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
    if sys.platform == "darwin":
        allowed_modifiers |= Qt.KeyboardModifier.MetaModifier
    if not modifiers & allowed_modifiers:
        raise ValidationError("快捷键必须包含 Command、Ctrl 或 Alt。" if sys.platform == "darwin"
                              else "快捷键必须包含 Ctrl 或 Alt。")
    if key in (Qt.Key.Key_unknown, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift,
               Qt.Key.Key_Meta, Qt.Key.Key_Escape, Qt.Key.Key_Space):
        raise ValidationError("这个按键用于固定导航，请选择其他组合。")
    normalized = sequence.toString(QKeySequence.SequenceFormat.PortableText)
    if normalized in RESERVED_DIGITS:
        raise ValidationError("Alt+1～9 和 Ctrl+1～9（含数字键盘）为保留快捷键。")
    if normalized in RESERVED_ARROWS:
        raise ValidationError('Alt+方向键及Ctrl+左右键已保留给固定导航。')
    reserved = {"Ctrl+A", "Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+Z", "Ctrl+Y", "Alt+F4"}
    if sys.platform == "darwin":
        reserved.update({"Meta+A", "Meta+C", "Meta+V", "Meta+X", "Meta+Z"})
    if normalized in reserved:
        raise ValidationError("这个快捷键已保留给文字编辑或系统操作。")
    return normalized


def display_shortcut(value):
    return QKeySequence(value).toString(QKeySequence.SequenceFormat.NativeText).replace("Return", "Enter")


class ShortcutManager(QObject):
    """Bind named callbacks to configurable chords and fixed chord aliases."""

    changed = Signal()

    def __init__(self, repository, window, callbacks, fixed=None, scoped=None, repeatable=()):
        super().__init__(window)
        self.repository, self.window, self.callbacks = repository, window, callbacks
        self.fixed_bindings = {sequence: action for action, sequences in (fixed or {}).items()
                               for sequence in sequences}
        self.scoped = scoped or {}
        self.repeatable = set(repeatable)
        self.bindings = []
        self.values = repository.shortcuts()
        repairs = repair_reserved_shortcuts(self.values)
        if repairs:
            repository.write_shortcuts(repairs)
            self.values = repository.shortcuts()
        self.suspended = False
        self.validate(self.values)
        self._apply(self.values)
        self.native = WindowHotkeys(self)
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, target, event):
        if target is self.window and event.type() in (QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate):
            self.native.context_changed()
        if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            app = QApplication.instance()
            if not self.suspended and not app.activeModalWidget() and isinstance(target, QWidget):
                popup = app.activePopupWidget()
                if popup is not None and (target is popup or popup.isAncestorOf(target)):
                    target = popup.parentWidget()
                active = app.activeWindow()
                if (target is None or (active is not self.window and (popup is None or active is not popup))
                        or not (target is self.window or self.window.isAncestorOf(target))):
                    return False
                sequence = QKeySequence(event.keyCombination()).toString(
                    QKeySequence.SequenceFormat.PortableText).replace("Enter", "Return")
                if event.key() == Qt.Key.Key_Backtab:
                    sequence = QKeySequence(event.modifiers() | Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_Tab).toString(
                        QKeySequence.SequenceFormat.PortableText)
                action = self.active_bindings.get(sequence)
                if (action is not None and (popup is None or action in self.scoped)
                        and self.action_enabled(action, target)):
                    event.accept()
                    if event.type() == QEvent.Type.KeyPress and (not event.isAutoRepeat() or action in self.repeatable):
                        self.callbacks[action]()
                    return True
        return False

    def action_enabled(self, action, focus):
        predicate = self.scoped.get(action)
        return predicate is None or predicate(focus)

    @staticmethod
    def validate(values):
        if set(values) != set(DEFAULT_SHORTCUTS):
            raise ValidationError("快捷键配置不完整。")
        normalized = {key: normalize_shortcut(value) for key, value in values.items()}
        if len(set(normalized.values())) != len(normalized):
            raise ValidationError("快捷键不能重复，请先为占用它的操作设置其他组合。")
        return normalized

    @property
    def active_bindings(self):
        """Portable chord → action mapping shared by Qt and native dispatch."""
        return self._combined_bindings(self.values)

    def _combined_bindings(self, values):
        # Fixed navigation wins over any conflicting configuration from an older version.
        return {value: action for action, value in values.items()} | self.fixed_bindings

    def _apply(self, values):
        new = []
        try:
            for value, action in self._combined_bindings(values).items():
                # Scoped bindings are handled before widget input, including in owned popups.
                if action in self.scoped:
                    continue
                shortcut = QShortcut(self.window)
                sequences = [QKeySequence(value)]
                if "Return" in value:
                    sequences.append(QKeySequence(value.replace("Return", "Enter")))
                shortcut.setKeys(sequences)
                shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
                shortcut.setAutoRepeat(False)
                shortcut.setEnabled(False)
                shortcut.activated.connect(self.callbacks[action])
                new.append(shortcut)
        except Exception:
            for shortcut in new:
                shortcut.deleteLater()
            raise
        for shortcut in self.bindings:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self.bindings = new
        self.values = dict(values)
        for shortcut in self.bindings:
            shortcut.setEnabled(not self.suspended)
        if hasattr(self, "native"):
            self.native.refresh()

    def set_suspended(self, value):
        self.suspended = value
        for shortcut in self.bindings:
            shortcut.setEnabled(not value)
        self.native.refresh()

    def update(self, values):
        validated = self.validate(values)
        if set(validated.values()) & self.fixed_bindings.keys():
            raise ValidationError("这个快捷键已保留给固定导航操作。")
        old = self.repository.shortcuts()
        self.repository.write_shortcuts(validated)  # Commit before binding or changing any labels.
        try:
            persisted = self.repository.shortcuts()
            self._apply(persisted)
        except Exception:
            self.repository.write_shortcuts(old)
            self._apply(self.repository.shortcuts())
            raise
        self.changed.emit()

    def labels(self):
        return {key: display_shortcut(value) for key, value in self.values.items()}


class ShortcutRecorder(QLineEdit):
    captured = Signal(str)
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setPlaceholderText("按下组合键，Esc 取消")
        self.setAccessibleName("录制快捷键")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            return
        if event.key() in (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_Meta):
            return
        value = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
        self.captured.emit(value)


def add_settings_separator(layout):
    separator = QFrame()
    separator.setObjectName('settingsSeparator')
    separator.setFixedHeight(1)
    separator.setStyleSheet('QFrame#settingsSeparator { background: rgba(150, 161, 177, 70); border: none; }')
    layout.addWidget(separator)


def settings_toggle():
    toggle = button('', quiet=True)
    toggle.setAutoDefault(False)
    toggle.setCheckable(True)
    toggle.setFixedSize(28, 30)
    toggle.setIconSize(QSize(24, 24))
    toggle.setStyleSheet('padding: 0px;')
    return toggle


class StudyStageCombo(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        icon('chevron_down').paint(painter, QRect(self.width() - 19, self.height() // 2 - 4, 12, 8))
        painter.end()


class SettingsDialog(QDialog):
    spellingVisibilityChanged = Signal(object)
    continuousCopyChanged = Signal(bool)

    def __init__(self, manager, parent=None, *, clear_content=None, set_study_new_words=None):
        super().__init__(parent)
        self.manager = manager
        self.clear_content_callback = clear_content or manager.repository.clear_content
        self.set_study_new_words_callback = set_study_new_words or manager.repository.set_study_new_words_enabled
        self.setWindowTitle("设置")
        self.setMinimumWidth(407)
        self._recording = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)
        self.scroll = QScrollArea()
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 10, 0)
        layout.setSpacing(15)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
        list_title = QLabel('单词列表设置')
        list_title.setObjectName('title')
        layout.addWidget(list_title)
        self._saved_page_size = manager.repository.list_page_size()
        self.page_size = SettingsNumber(MIN_PAGE_SIZE, MAX_PAGE_SIZE, self._saved_page_size)
        self.page_size.setAccessibleName('每页最多单词数')
        list_row = QHBoxLayout()
        list_row.setSpacing(8)
        list_row.addWidget(QLabel('每页最多有'))
        list_row.addWidget(self.page_size)
        list_row.addWidget(QLabel('个单词'))
        list_row.addStretch()
        layout.addLayout(list_row)
        self.page_size.valueChanged.connect(self.save_page_size)
        add_settings_separator(layout)
        study_title = QLabel("十七天背单词设置")
        study_title.setObjectName("title")
        layout.addWidget(study_title)
        settings = manager.repository.study_draw_settings()
        self._saved_study_settings = settings
        self.words_per_group = SettingsNumber(1, 1000, settings.words_per_group)
        self.groups_per_day = SettingsNumber(1, 1000, settings.groups_per_day)
        row = QHBoxLayout()
        row.setSpacing(8)
        for label, editor, prefix in (
            ("每日新增组数", self.groups_per_day, "每日新背"),
            ("每组单词数", self.words_per_group, "组，每组"),
        ):
            name = QLabel(prefix)
            editor.setAccessibleName(label)
            name.setBuddy(editor)
            row.addWidget(name)
            row.addWidget(editor)
        row.addWidget(QLabel("个新单词"))
        row.addStretch()
        self.new_words_toggle = settings_toggle()
        self.update_new_words_toggle()
        self.new_words_toggle.clicked.connect(self.toggle_new_words)
        row.addWidget(self.new_words_toggle)
        layout.addLayout(row)
        spelling_options = QVBoxLayout()
        spelling_options.setSpacing(4)
        layout.addLayout(spelling_options)
        spelling_row = QHBoxLayout()
        spelling_row.addWidget(QLabel('拼写时隐藏单词：全部'))
        spelling_row.addStretch()
        self.hide_word_toggle = settings_toggle()
        self.hide_word_toggle.clicked.connect(self.toggle_hide_word)
        spelling_row.addWidget(self.hide_word_toggle)
        spelling_options.addLayout(spelling_row)
        self.hide_condition_toggles = {}
        self.hide_stage = StudyStageCombo()
        self.hide_stage.setStyleSheet('QComboBox { padding: 3px 8px; padding-right: 20px; }')
        for stage in STAGES:
            self.hide_stage.addItem(str(stage), stage)
        self.hide_stage.setAccessibleName('拼写隐藏的最低记忆周期')
        for key, label in (('by_stage', '记忆周期为'), ('by_important', '重点单词⭐'),
                           ('by_learned', '已记下单词')):
            child_row = QHBoxLayout()
            child_row.setContentsMargins(16, 0, 0, 0)
            arrow = QLabel()
            arrow.setPixmap(icon('child_setting').pixmap(QSize(18, 18)))
            child_row.addWidget(arrow)
            if key == 'by_important':
                name = QWidget()
                name_layout = QHBoxLayout(name)
                name_layout.setContentsMargins(0, 0, 0, 0)
                name_layout.setSpacing(0)
                name_layout.addWidget(QLabel('重点单词'))
                star = QLabel()
                star.setPixmap(icon('star', GOLD).pixmap(QSize(16, 16)))
                name_layout.addWidget(star)
                child_row.addWidget(name)
            else:
                child_row.addWidget(QLabel(label))
            if key == 'by_stage':
                child_row.addWidget(self.hide_stage)
                child_row.addWidget(QLabel('天后的单词'))
            child_row.addStretch()
            toggle = settings_toggle()
            toggle.setAccessibleName(label)
            toggle.clicked.connect(lambda enabled, key=key: self.toggle_hide_condition(key, enabled))
            self.hide_condition_toggles[key] = toggle
            child_row.addWidget(toggle)
            spelling_options.addLayout(child_row)
        self.update_hide_word_toggle()
        self.hide_stage.currentIndexChanged.connect(self.change_hide_stage)
        self.words_per_group.valueChanged.connect(self.save_study_settings)
        self.groups_per_day.valueChanged.connect(self.save_study_settings)
        add_settings_separator(layout)
        copy_title = QLabel('快捷复制设置')
        copy_title.setObjectName('title')
        layout.addWidget(copy_title)
        copy_options = QVBoxLayout()
        copy_options.setSpacing(4)
        copy_row = QHBoxLayout()
        copy_label = QLabel('开启连续整词复制(用于同时复制粘贴多个关联词)')
        copy_row.addWidget(copy_label)
        copy_row.addStretch()
        self.continuous_copy_toggle = settings_toggle()
        self.continuous_copy_toggle.setAccessibleName(copy_label.text())
        self.update_continuous_copy_toggle(manager.repository.continuous_copy_enabled())
        self.continuous_copy_toggle.clicked.connect(self.toggle_continuous_copy)
        copy_row.addWidget(self.continuous_copy_toggle)
        copy_options.addLayout(copy_row)
        self.copy_hint = QLabel()
        self.copy_hint.setObjectName('muted')
        self.copy_hint.setWordWrap(True)
        copy_options.addWidget(self.copy_hint)
        layout.addLayout(copy_options)
        add_settings_separator(layout)
        title = QLabel("快捷键设置")
        title.setObjectName("title")
        heading = QHBoxLayout()
        heading.addWidget(title, alignment=Qt.AlignmentFlag.AlignBottom)
        heading.addStretch()
        self.restore_button = button("恢复默认快捷键")
        self.restore_button.setAutoDefault(False)
        self.restore_button.setFixedSize(self.restore_button.sizeHint())
        self.restore_button.clicked.connect(self.restore)
        heading.addWidget(self.restore_button, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(heading)
        self.editors = {}
        self.buttons = {}
        for key, label in SHORTCUT_LABELS.items():
            row = QHBoxLayout()
            name = QLabel(label)
            name.setWordWrap(True)
            name.setFixedWidth(126)
            editor = ShortcutRecorder()
            editor.setMinimumWidth(80)
            editor.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            editor.captured.connect(lambda value, key=key: self.capture(key, value))
            editor.cancelled.connect(self.cancel_recording)
            modify = button("修改")
            modify.setAutoDefault(False)
            modify.clicked.connect(lambda checked=False, key=key: self.record(key))
            self.editors[key], self.buttons[key] = editor, modify
            row.addWidget(name)
            row.addWidget(editor, 1)
            row.addWidget(modify)
            layout.addLayout(row)
        add_settings_separator(layout)
        cleanup_title = QLabel('清空内容')
        cleanup_title.setObjectName('title')
        layout.addWidget(cleanup_title)
        notice = QLabel('输入对应的确认信息删除对应的内容\n\n' + '\n'.join(
            f'（{index}）{command}：{description}'
            for index, (command, description) in enumerate(CLEANUP_COMMANDS.items(), 1)))
        notice.setWordWrap(True)
        notice.setObjectName('muted')
        layout.addWidget(notice)
        cleanup_row = QHBoxLayout()
        self.cleanup_input = CleanupInput()
        self.cleanup_button = button('确认')
        self.cleanup_button.setAutoDefault(False)
        self.cleanup_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cleanup_button.setEnabled(False)
        self.cleanup_input.textChanged.connect(
            lambda text: self.cleanup_button.setEnabled(text in CLEANUP_COMMANDS))
        self.cleanup_button.clicked.connect(self.confirm_cleanup)
        self.cleanup_input.returnPressed.connect(self.cleanup_button.click)
        cleanup_row.addWidget(self.cleanup_input, 1)
        cleanup_row.addWidget(self.cleanup_button)
        layout.addLayout(cleanup_row)
        self.resize(407, min(480, self.screen().availableGeometry().height() - 80))
        manager.changed.connect(self.refresh)
        self.refresh()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocus()
        self.installEventFilter(self)
        for widget in self.findChildren(QWidget):
            widget.installEventFilter(self)
        self.toast = FloatingNotice(self)

    def update_continuous_copy_toggle(self, enabled):
        self.continuous_copy_toggle.setChecked(enabled)
        self.continuous_copy_toggle.setIcon(icon('study_new_on' if enabled else 'study_new_off'))

    def toggle_continuous_copy(self, enabled):
        self.toast.dismiss()
        try:
            self.manager.repository.set_continuous_copy_enabled(enabled)
        except Exception as error:
            self.update_continuous_copy_toggle(not enabled)
            self.toast.show_message(str(error), self.continuous_copy_toggle)
        else:
            self.update_continuous_copy_toggle(enabled)
            self.continuousCopyChanged.emit(enabled)

    def update_new_words_toggle(self):
        enabled = self.manager.repository.study_new_words_enabled()
        self.new_words_toggle.setChecked(enabled)
        self.new_words_toggle.setIcon(icon('study_new_on' if enabled else 'study_new_off'))
        text = '点击关闭每日新背单词' if enabled else '点击开启每日新背单词'
        self.new_words_toggle.setToolTip(text)
        self.new_words_toggle.setAccessibleName(text)

    def update_hide_word_toggle(self):
        settings = self.manager.repository.study_spelling_hide_settings()
        self.hide_word_toggle.setChecked(settings.mode == 'all')
        self.hide_word_toggle.setIcon(icon({'off': 'study_new_off', 'all': 'study_new_on',
                                          'conditional': 'study_new_partial'}[settings.mode]))
        text = {'off': '不隐藏', 'all': '全部隐藏', 'conditional': '按子设置条件隐藏'}[settings.mode]
        text = '拼写时隐藏单词：' + text + ('；点击关闭' if settings.mode == 'all' else '；点击全部开启')
        self.hide_word_toggle.setToolTip(text)
        self.hide_word_toggle.setAccessibleName(text)
        self.hide_word_toggle.setProperty('checkState', {'off': 0, 'conditional': 1, 'all': 2}[settings.mode])
        for key, toggle in self.hide_condition_toggles.items():
            enabled = getattr(settings, key)
            toggle.setChecked(enabled)
            toggle.setIcon(icon('study_new_on' if enabled else 'study_new_off'))
        blocker = QSignalBlocker(self.hide_stage)
        self.hide_stage.setCurrentIndex(self.hide_stage.findData(settings.minimum_stage))
        del blocker

    def toggle_hide_word(self, enabled):
        current = self.manager.repository.study_spelling_hide_settings()
        self.save_hide_settings(SpellingHideSettings.from_enabled(current.mode != 'all', current.minimum_stage),
                                self.hide_word_toggle)

    def toggle_hide_condition(self, key, enabled):
        current = self.manager.repository.study_spelling_hide_settings()
        flags = {name: getattr(current, name) for name in self.hide_condition_toggles}
        flags[key] = enabled
        settings = SpellingHideSettings('conditional' if any(flags.values()) else 'off',
                                        **flags, minimum_stage=current.minimum_stage)
        self.save_hide_settings(settings, self.hide_condition_toggles[key])

    def change_hide_stage(self):
        settings = replace(self.manager.repository.study_spelling_hide_settings(),
                           minimum_stage=self.hide_stage.currentData())
        self.save_hide_settings(settings, self.hide_stage)

    def save_hide_settings(self, settings, anchor):
        self.toast.dismiss()
        try:
            self.manager.repository.set_study_spelling_hide_settings(settings)
        except Exception as error:
            self.toast.show_message(str(error), anchor)
        else:
            self.spellingVisibilityChanged.emit(settings)
        finally:
            self.update_hide_word_toggle()

    def toggle_new_words(self, enabled):
        self.toast.dismiss()
        try:
            self.set_study_new_words_callback(enabled, StudyContext.now())
        except Exception as error:
            self.toast.show_message(str(error), self.new_words_toggle)
        finally:
            self.update_new_words_toggle()

    def showEvent(self, event):
        super().showEvent(event)
        self.setFocus()

    def confirm_cleanup(self):
        command = self.cleanup_input.text()
        if command not in CLEANUP_COMMANDS:
            return
        prompt = CLEANUP_COMMANDS[command] + '\n此操作不可恢复。'
        if command != 'delete study record':
            prompt += '\n被删除词条的编辑草稿也将丢弃。'
        dialog = DraftResetDialog(self.cleanup_button, prompt, self)
        for control in (dialog.confirm_button, dialog.cancel_button):
            control.setAutoDefault(True)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            try:
                self.clear_content_callback(command)
            except Exception as error:
                QMessageBox.critical(self, '清空失败', str(error))
                return
            self.cleanup_input.clear()
        finally:
            dialog.deleteLater()

    def eventFilter(self, target, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            if target is self:
                target = self.childAt(event.position().toPoint()) or self
            recording = self.editors.get(self._recording)
            if recording is not None and target is not recording:
                self.cancel_recording(restore_focus=False)
            widget = target
            while isinstance(widget, QWidget) and widget is not self:
                if (isinstance(widget, (QSpinBox, QLineEdit, QAbstractButton))
                        and widget.focusPolicy() != Qt.FocusPolicy.NoFocus):
                    widget.setFocus(Qt.FocusReason.MouseFocusReason)
                    break
                widget = widget.parentWidget()
            else:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
        return super().eventFilter(target, event)

    def save_page_size(self):
        value = self.page_size.value()
        if value == self._saved_page_size:
            return
        try:
            self.manager.repository.write_list_page_size(value)
        except Exception as error:
            with QSignalBlocker(self.page_size):
                self.page_size.setValue(self._saved_page_size)
            QMessageBox.critical(self, '保存失败', f'单词列表设置保存失败：{error}')
            return
        self._saved_page_size = value

    def done(self, result):
        # Esc and title-bar close commit even the focused input.
        for editor in (self.page_size, self.words_per_group, self.groups_per_day):
            editor.interpretText()
        super().done(result)

    def save_study_settings(self):
        settings = StudyDrawSettings(self.words_per_group.value(), self.groups_per_day.value())
        if settings == self._saved_study_settings:
            return
        try:
            self.manager.repository.write_study_draw_settings(settings)
        except Exception as error:
            with QSignalBlocker(self.words_per_group), QSignalBlocker(self.groups_per_day):
                self.words_per_group.setValue(self._saved_study_settings.words_per_group)
                self.groups_per_day.setValue(self._saved_study_settings.groups_per_day)
            QMessageBox.critical(self, "保存失败", f"学习设置保存失败：{error}")
            return
        self._saved_study_settings = settings

    def refresh(self):
        labels = self.manager.labels()
        self.copy_hint.setText(f"已复制单词会在页码右边看到。\n{labels['clear_copied_words']}或普通复制其他内容会清空当前复制。")
        for key, text in labels.items():
            self.editors[key].setText(text)

    def record(self, key):
        self.cancel_recording()
        self._recording = key
        self.editors[key].clear()
        self.editors[key].setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.editors[key].setFocus()

    def cancel_recording(self, *, restore_focus=True):
        if self._recording:
            key = self._recording
            self.editors[key].setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if restore_focus:
                self.buttons[key].setFocus()
            self._recording = None
        self.refresh()

    def capture(self, key, value):
        if self._recording != key:
            return
        values = dict(self.manager.values)
        values[key] = value
        try:
            self.manager.update(values)
        except Exception as error:
            self.cancel_recording()
            QMessageBox.critical(self, "快捷键修改失败", str(error))
            return
        self.cancel_recording()

    def restore(self):
        try:
            self.manager.update(DEFAULT_SHORTCUTS)
        except Exception as error:
            QMessageBox.critical(self, "恢复默认失败", str(error))
            return
        self.cancel_recording()
