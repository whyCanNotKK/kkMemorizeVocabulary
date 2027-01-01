from dataclasses import dataclass
from contextlib import contextmanager
from copy import deepcopy
from collections import OrderedDict
import math
import time
from html import escape

import shiboken6
from PySide6.QtCore import QAbstractTableModel, QEasingCurve, QEvent, QItemSelection, QItemSelectionModel, QModelIndex, QPoint, QPointF, QPersistentModelIndex, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QTextCharFormat, QTextDocument, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSlider, QApplication, QHeaderView, QLineEdit, QPlainTextEdit,
    QPushButton, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView, QToolTip,
)

from .shortcut_keys import CTRL_KEY, CTRL_LABEL, DELETE_LABEL, function_hint, key_modifiers
from .domain import POS_OPTIONS, RelatedWord, WordEntry
from .drag_reorder import ANIMATION_MS, drag_target, drag_scroll_delta, group_positions, projected_drag_point
from .review_navigation import navigation_step
from .learning import SpellingHideSettings
from .study_input import STUDY_TRANSLATION_HEADER, StudyInput, matches_pos
from .table_style import WordGroupStyle
from .table_header import WordTableHeader
from .word_name_editor import WordNameEditor
from .theme import (ACCENT, GOLD, MUTED, TEXT, copy_word_tooltip, draw_related_arrow,
                    draw_symbol, mouse_action_hint, related_drag_tooltip, reveal_tooltip,
                    speech_tooltip, study_mark_tooltip, tooltip_lines)
from .widgets import ExpandingTextEdit
from .pos_picker import PosPicker
from .word_paste import handle_word_paste, set_word_field
from .word_batch import merge_words


STUDY_STAGE_COLUMN = 4
STUDY_STAGE_HEADER = "周期"
EDIT_WORD_LABEL = "编辑单词"
CELL_REMOVED = object()


def learned_action_label(learned):
    label = '标记为"待记"' if learned else '标记为"记下"'
    return f"{label} · {function_hint('F4')}"


@dataclass
class TableRow:
    entry: WordEntry
    owner: int = -1  # -1: main word; otherwise related word index
    sense: int = 0
    hidden: bool = False

    @property
    def word(self):
        return self.entry if self.owner == -1 else self.entry.related[self.owner]

    @property
    def first(self):
        return self.owner == -1 and self.sense == 0

    @property
    def top_padding(self):
        return 7 if self.first else (11 if self.sense == 0 else 0)

    @property
    def bottom_padding(self):
        last = (self.owner == len(self.entry.related) - 1
                and self.sense == len(self.word.senses) - 1)
        return 9 if last and not self.hidden else 1

    @property
    def minimum_height(self):
        # Extra bottom space belongs only to the complete entry group's last row.
        return 36 if self.hidden else self.top_padding + 20 + self.bottom_padding


class WordTableModel(QAbstractTableModel):
    def __init__(self, edit_callback, parent=None, *, study=False):
        super().__init__(parent)
        self.rows = []
        self.edit_callback = edit_callback
        study_headers = (STUDY_STAGE_HEADER,) if study else ()
        self.headers = ("组" if study else "", "单词", "词性",
                        STUDY_TRANSLATION_HEADER if study else "翻译", *study_headers, "操作")
        self.action_column = len(self.headers) - 1
        self.study_tasks = {} if study else None
        self.study_completed_ids = set()
        self.preview_origin = None
        self.preview = None

    @staticmethod
    def _project_entry(entry, hidden):
        if hidden:
            return [TableRow(entry, hidden=True)]
        return [TableRow(entry, owner, sense)
                for owner, word in [(-1, entry), *enumerate(entry.related)]
                for sense in range(len(word.senses))]

    def populate(self, entries, revealed):
        self.beginResetModel()
        self.preview_origin = None
        self.preview = None
        self.rows = [row for entry in entries
                     for row in self._project_entry(entry, entry.id not in revealed)]
        self.endResetModel()

    def replace_entry(self, entry, revealed=None):
        """Replace one loaded aggregate without resetting unrelated table rows."""
        group = [i for i, row in enumerate(self.rows) if row.entry.id == entry.id]
        if not group:
            return range(0)
        first, last = group[0], group[-1]
        hidden = self.rows[first].hidden if revealed is None else not revealed
        projected = self._project_entry(entry, hidden)
        delta = len(projected) - len(group)
        if delta > 0:
            self.beginInsertRows(QModelIndex(), last + 1, last + delta)
        elif delta < 0:
            self.beginRemoveRows(QModelIndex(), first + len(projected), last)
        self.rows[first:last + 1] = projected
        if delta > 0:
            self.endInsertRows()
        elif delta < 0:
            self.endRemoveRows()
        end = first + len(projected) - 1
        self.dataChanged.emit(self.index(first, 0), self.index(end, self.columnCount() - 1))
        return range(first, end + 1)

    def preview_words(self, row, column, paste):
        if self.preview_origin is None:
            self.preview_origin = row, column
        self.preview = paste.after(self.preview) if self.preview else paste
        return self.replace_entry(paste.entry)

    def restore_word_preview(self):
        row, column = self.preview_origin
        self.preview_origin = None
        self.preview = None
        rows = self.replace_entry(row.entry)
        return row, column, rows

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.headers[section]
            if self.study_tasks is not None and section == 3 and role == Qt.ItemDataRole.ToolTipRole:
                return self.headers[section]
            if (self.study_tasks is not None and section in (0, STUDY_STAGE_COLUMN)
                    and role == Qt.ItemDataRole.TextAlignmentRole):
                return Qt.AlignmentFlag.AlignCenter
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        row, column = self.rows[index.row()], index.column()
        if self.study_tasks is not None and row.first:
            if column in (0, STUDY_STAGE_COLUMN) and role in (Qt.ItemDataRole.DisplayRole,
                                                              Qt.ItemDataRole.AccessibleTextRole):
                task = self.study_tasks[row.entry.id]
                return str(task.group_number if column == 0 else task.stage)
            if column == STUDY_STAGE_COLUMN and role == Qt.ItemDataRole.TextAlignmentRole:
                return Qt.AlignmentFlag.AlignCenter
            if column == 0 and role == Qt.ItemDataRole.ToolTipRole:
                return None
            if column == self.action_column and role == Qt.ItemDataRole.AccessibleTextRole:
                return ("朗读主词；复制单词完整内容" if row.entry.id in self.study_completed_ids
                        else "朗读主词；复制单词完整内容；记下")
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.ToolTipRole and column in (1, 2, 3):
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole, Qt.ItemDataRole.ToolTipRole):
            if column == 1:
                return row.word.text if row.sense == 0 else ""
            if column in (2, 3) and not row.hidden:
                sense = row.word.senses[row.sense]
                return sense.pos if column == 2 else sense.translation
        if role == Qt.ItemDataRole.AccessibleTextRole:
            if column == 0 and row.first:
                return "重点" if row.entry.important else "非重点"
            if row.hidden and column == 2:
                return "答案已隐藏，点击灰色遮罩查看词性、翻译和关联词"
            if column == self.action_column and row.sense == 0:
                if not row.first:
                    return "朗读关联词"
                learned = learned_action_label(row.entry.learned)
                return f"朗读主词；复制单词完整内容；{EDIT_WORD_LABEL}；{learned}；删除单词"
        return None

    def flags(self, index):
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.isValid():
            row, column = self.rows[index.row()], index.column()
            if (column == 1 and row.sense == 0) or (column in (2, 3) and not row.hidden):
                flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        return role == Qt.ItemDataRole.EditRole and bool(self.commit_edit(index, value))

    def commit_edit(self, index, value):
        if not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        row = self.rows[index.row()]
        if isinstance(value, RelatedWord) and self.preview_origin is not None:
            row, _ = self.preview_origin
            value = self.preview.edited(value)
        return self.edit_callback(row, index.column(), value)


def text_document(text, font, width):
    document = QTextDocument()
    document.setDocumentMargin(0)
    document.setDefaultFont(font)
    option = document.defaultTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    document.setDefaultTextOption(option)
    document.setPlainText(text)
    document.setTextWidth(max(20, width))
    return document


def word_tooltip_markup(text, font, maximum_width):
    """Preserve spacing and explicitly wrap even a word wider than the screen."""
    metrics = QFontMetricsF(font)
    lines = []
    for paragraph in text.split('\n'):
        line = ''
        for character in paragraph:
            if line and metrics.horizontalAdvance(line + character) > maximum_width:
                lines.append(line)
                line = ''
            line += character
        lines.append(line)
    content = '<br>'.join(escape(line).replace(' ', '&nbsp;') for line in lines)
    return '<p style="white-space:pre; margin:0">' + content + '</p>'


class WordDelegate(QStyledItemDelegate):
    editingChanged = Signal(bool)
    contentRemoved = Signal()

    def __init__(self, view, before_edit):
        super().__init__(view)
        self.view = view
        self.word_style = WordGroupStyle(view)
        self.before_edit = before_edit
        self.editor = None
        self.edit_index = None
        self.last_editor_field = None
        self._committing = False
        self.removed_field = None
        # Layout documents are expensive; paint, hit testing and measurement share
        # the same bounded cache. Keys include content, font and live column width.
        self._documents = OrderedDict()
        self._heights = OrderedDict()
        self._measure_document = None
        self._measure_font = None

    def translation_document(self, text, font, width):
        key = (text, font.key(), max(20, width))
        document = self._documents.get(key)
        if document is None:
            document = text_document(text, font, width)
            self._documents[key] = document
            if len(self._documents) > 1024:
                self._documents.popitem(last=False)
        else:
            self._documents.move_to_end(key)
        return document

    def translation_height(self, text, font, width):
        # Measuring every row must not allocate a QObject tree for every text.
        # One scratch document gives identical Qt wrapping; only visible cells
        # need retained documents for painting and hit testing.
        width = max(20, width)
        font_key = font.key()
        key = (text, font_key, width)
        if key in self._heights:
            self._heights.move_to_end(key)
            return self._heights[key]
        if self._measure_document is None:
            self._measure_document = text_document('', font, width)
            self._measure_font = font_key
        document = self._measure_document
        if self._measure_font != font_key:
            document.setDefaultFont(font)
            self._measure_font = font_key
        if document.textWidth() != width:
            document.setTextWidth(width)
        document.setPlainText(text)
        height = math.ceil(document.size().height())
        self._heights[key] = height
        if len(self._heights) > 2048:
            self._heights.popitem(last=False)
        return height

    @staticmethod
    def mask_rect(rect):
        rect = QRectF(rect)
        return QRectF(rect.left() + 12, rect.top() + 11, min(360, rect.width() - 28), 14)

    @classmethod
    def mask_path(cls, rect):
        path = QPainterPath()
        path.addRoundedRect(cls.mask_rect(rect), 7, 7)
        return path

    def mask_hit(self, index, point):
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None or not row.hidden or index.column() not in (2, 3):
            return False
        cell = QRectF(self.view.visualRect(index))
        mask = self.mask_rect(cell)
        return QRectF(mask.left(), cell.top(), mask.width(), cell.height()).contains(point)

    def word_layout(self, index, rect, base_font):
        """Use the same word geometry for painting and pointer hit testing."""
        return self.name_layout(index, rect, base_font)[0]

    def name_layout(self, index, rect, base_font):
        """Measure the current cell once, giving the word priority over phonetics."""
        row = index.data(Qt.ItemDataRole.UserRole)
        font = QFont(base_font)
        font.setPixelSize(15 if row.owner == -1 else 13)
        font.setWeight(QFont.Weight.DemiBold if row.owner == -1 else QFont.Weight.Normal)
        left = 26 if row.owner >= 0 else 10
        area = QRectF(rect).adjusted(left, row.top_padding, -10, -row.bottom_padding)
        metrics = QFontMetricsF(font)
        original = index.data() or ''
        width = metrics.horizontalAdvance(original)
        if row.sense != 0:
            return (font, '', area), None, ''
        if row.owner >= 0 and self.view.spelling_hides_entry(row.entry.id):
            return (font, '', area), None, ''
        if width > area.width():
            text = metrics.elidedText(original, Qt.TextElideMode.ElideRight, max(0, area.width()))
            tip = original + ('    ' + row.word.phonetic if row.word.phonetic else '')
            return (font, text, area), None, tip
        phonetic = row.word.phonetic
        if not phonetic:
            return (font, original, area), None, ''
        phonetic_font = QFont(base_font)
        phonetic_font.setPixelSize(12)
        phonetic_font.setWeight(QFont.Weight.Normal)
        phonetic_metrics = QFontMetricsF(phonetic_font)
        available = max(0, area.width() - width - 8)
        phonetic_width = phonetic_metrics.horizontalAdvance(phonetic)
        tip = phonetic if phonetic_width > available else ''
        visible = self.view.phonetic_visible(index)
        layout = None
        if visible and (phonetic_width <= available or available >= phonetic_metrics.horizontalAdvance('…')):
            phonetic_width = min(phonetic_width, available)
            phonetic_area = QRectF(rect.right() - 10 - phonetic_width,
                                   rect.top() + row.top_padding + 2,
                                   phonetic_width, phonetic_metrics.height())
            text = phonetic_metrics.elidedText(phonetic, Qt.TextElideMode.ElideRight, phonetic_width)
            layout = phonetic_font, text, phonetic_area
            area.setRight(phonetic_area.left() - 8)
        return (font, original, area), layout, tip

    def phonetic_layout(self, index, rect, base_font):
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None:
            return None
        return self.name_layout(index, rect, base_font)[1]

    def word_tooltip(self, index):
        if index.column() != 1 or index.data(Qt.ItemDataRole.UserRole) is None:
            return ''
        row = index.data(Qt.ItemDataRole.UserRole)
        if self.view.spelling_hides_entry(row.entry.id):
            return ''
        return self.name_layout(index, self.view.visualRect(index), self.view.font())[2]

    def word_hit(self, index, point):
        row = index.data(Qt.ItemDataRole.UserRole)
        if index.column() != 1 or row is None or row.sense != 0:
            return False
        return QRectF(self.view.visualRect(index)).contains(point)

    def pos_rect(self, index, rect):
        row = index.data(Qt.ItemDataRole.UserRole)
        return QRectF(rect.left() + self.word_style.POS_MARGIN,
                      rect.top() + row.top_padding, self.view.pos_badge_width, 20)

    def copy_hit(self, index, point):
        if self.word_hit(index, point):
            return True
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None or row.hidden or index.column() != 3 or not index.data():
            return False
        rect = self.view.visualRect(index)
        if not rect.contains(point.toPoint() if isinstance(point, QPointF) else point):
            return False
        document = self.translation_document(index.data(), self.view.font(), rect.width() - 24)
        local = QPointF(point) - QPointF(rect.left() + 12, rect.top() + row.top_padding)
        return document.documentLayout().hitTest(local, Qt.HitTestAccuracy.ExactHit) >= 0

    def pos_hit(self, index, point):
        row = index.data(Qt.ItemDataRole.UserRole)
        return (row is not None and not row.hidden and index.column() == 2
                and self.pos_rect(index, self.view.visualRect(index)).contains(point))

    def paint(self, painter, option, index):
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect)
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        top = row.top_padding
        self.word_style.paint(painter, option, index)
        column = index.column()
        if self.view.study_mode and column in (0, STUDY_STAGE_COLUMN) and row.first:
            painter.setFont(option.font)
            painter.setPen(QColor(MUTED))
            label_rect = QRectF(rect)
            if column == 0:
                # Keep the group number at its collapsed-row position as answers grow.
                label_rect.setHeight(36)
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, index.data())
        elif column == 0 and row.first:
            draw_symbol(painter, "star", QRectF(rect.center().x() - 8, rect.top() + 10, 16, 16),
                        GOLD if row.entry.important else "#596371")
        elif column == self.view.action_column and row.sense == 0:
            for action, target in self.view.action_rects(option.rect, row):
                if action == "drag" and not self.view.reorder_enabled:
                    color = "#46505c"
                else:
                    color = "#ef929a" if action == "learned" and row.entry.learned else (
                        ACCENT if action == "learned" else MUTED)
                name = ("minus" if row.entry.learned else "circle") if action == "learned" else action
                if action == "study":
                    name, color = "circle", ACCENT
                center = QRectF(target).center()
                draw_symbol(painter, name, QRectF(center.x() - 9, center.y() - 9, 18, 18), color)
        elif column == 2 and row.hidden:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#788493"))
            painter.drawPath(self.mask_path(rect))
        elif column in (1, 2, 3):
            text = index.data() or ""
            font = QFont(option.font)
            if column == 1:
                font, text, area = self.word_layout(index, rect, option.font)
                painter.setFont(font)
                painter.setPen(QColor(TEXT if row.owner == -1 else "#bdc8d5"))
                if row.owner >= 0 and row.sense == 0:
                    x, y = int(rect.left()) + 12, int(rect.top()) + top + 3
                    draw_related_arrow(painter, x, y)
                    painter.setPen(QColor("#bdc8d5"))
                matched = self.view.study_input.position if (
                    self.view.study_mode and row.first and not row.hidden
                    and self.view.study_input.entry_id == row.entry.id) else 0
                if self.view.study_mode and row.first:
                    if matched and self.view.spelling_hides_entry(row.entry.id):
                        text = QFontMetricsF(font).elidedText(
                            row.entry.text[:matched], Qt.TextElideMode.ElideRight, max(0, area.width()))
                    layout = QTextLayout(text, font)
                    text_option = QTextOption()
                    text_option.setWrapMode(QTextOption.WrapMode.NoWrap)
                    layout.setTextOption(text_option)
                    color = QTextCharFormat()
                    color.setForeground(QColor(GOLD))
                    span = QTextLayout.FormatRange()
                    span.start = 0
                    visible = text[:-1] if text != row.entry.text and text.endswith("…") else text
                    # QTextLayout offsets use UTF-16, whereas matching uses Python characters.
                    span.length = len(visible[:matched].encode("utf-16-le")) // 2
                    span.format = color
                    layout.setFormats([span])
                    layout.beginLayout()
                    layout.createLine().setLineWidth(area.width())
                    layout.endLayout()
                    painter.save()
                    painter.setClipRect(area, Qt.ClipOperation.IntersectClip)
                    layout.draw(painter, area.topLeft())
                    painter.restore()
                else:
                    painter.drawText(area, Qt.AlignmentFlag.AlignTop, text)
                phonetic = self.phonetic_layout(index, rect, option.font)
                if phonetic is not None:
                    font, text, area = phonetic
                    painter.setFont(font)
                    painter.setPen(QColor("#788493"))
                    painter.drawText(area, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, text)
            elif column == 2:
                badge = self.pos_rect(index, rect)
                painter.setPen(QPen(QColor("#465463"), 1))
                painter.setBrush(QColor("#293440"))
                painter.drawRoundedRect(badge.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
                painter.setFont(font)
                painter.setPen(QColor("#bdc8d5"))
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
            elif not row.hidden:
                document = self.translation_document(text, font, rect.width() - 24)
                painter.translate(rect.left() + 12, rect.top() + top)
                context = document.documentLayout().PaintContext()
                context.palette.setColor(context.palette.ColorRole.Text, QColor(TEXT))
                document.documentLayout().draw(painter, context)
        painter.restore()

    def sizeHint(self, option, index):
        row = index.data(Qt.ItemDataRole.UserRole)
        if (index.column() == 3 and isinstance(self.editor, ExpandingTextEdit)
                and self.edit_index == index):
            return QSize(100, min(self.editor.content_height, max(36, self.view.viewport().height())))
        if row and not row.hidden and index.column() == 3:
            height = self.translation_height(index.data() or "", option.font,
                                             self.view.columnWidth(3) - 24)
            return QSize(100, max(row.minimum_height,
                                  height + row.top_padding + row.bottom_padding))
        return QSize(50, row.minimum_height if row else 36)

    def createEditor(self, parent, option, index):
        if not self.view.isEnabled() or not self.before_edit():
            return None
        if not self.view.isEnabled():
            row = index.data(Qt.ItemDataRole.UserRole)
            if row is not None:
                self.view.editDeferred.emit((row.entry.id, row.owner, row.sense, index.column()))
            return None
        if index.column() == 2:
            editor = PosPicker(parent)
            editor.view().installEventFilter(self)
            editor.chosen.connect(lambda: self._choose_pos(editor))
            editor.cancelled.connect(lambda: self._cancel_pos(editor))
        elif index.column() == 3:
            editor = ExpandingTextEdit(parent)
            editor.contentHeightChanged.connect(lambda height: self._resize_text_editor(editor))
        else:
            editor = WordNameEditor(parent)
            editor.phonetic.installEventFilter(self)
        editor.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        if isinstance(editor, QPlainTextEdit):
            editor.viewport().setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.editor = editor
        self.last_editor_field = editor
        self.edit_index = QPersistentModelIndex(index)
        self.editingChanged.emit(True)
        for field in self.editor_widgets():
            field.setMouseTracking(True)
            field.installEventFilter(self)
        editor.destroyed.connect(lambda: self._destroyed(editor))
        return editor

    def editor_widgets(self):
        editor = self.editor
        if editor is None:
            return ()
        if isinstance(editor, WordNameEditor):
            return editor, editor.phonetic, editor.panel
        if isinstance(editor, PosPicker):
            return editor, editor.view(), editor.view().viewport(), editor.popup
        if isinstance(editor, QPlainTextEdit):
            return editor, editor.viewport()
        return (editor,)

    def _destroyed(self, editor):
        if self.editor is editor:
            self.editor = None
            self.edit_index = None
            self.last_editor_field = None
            self.editingChanged.emit(False)

    def _show_pos(self, editor):
        if self.editor is editor and shiboken6.isValid(editor):
            editor.showPopup()

    def _choose_pos(self, editor):
        if self.editor is editor and self.submit():
            self.view.setFocus()

    def _cancel_pos(self, editor):
        if self.editor is editor:
            self.cancel()
            self.view.setFocus()

    def setEditorData(self, editor, index):
        value = index.data(Qt.ItemDataRole.EditRole) or ""
        if isinstance(editor, WordNameEditor):
            set_word_field(editor, value)
            set_word_field(editor.phonetic, index.data(Qt.ItemDataRole.UserRole).word.phonetic)
        elif isinstance(editor, PosPicker):
            editor.set_pos(value)
            QTimer.singleShot(0, lambda: self._show_pos(editor))
        elif isinstance(editor, QPlainTextEdit):
            editor.setPlainText(value)
            if self.view.model().preview_origin is not None:
                self._preview_translation_display = editor.toPlainText()
        else:
            editor.setText(value)

    def updateEditorGeometry(self, editor, option, index):
        if isinstance(editor, WordNameEditor):
            row = index.data(Qt.ItemDataRole.UserRole)
            rect = option.rect.adjusted(3, max(0, row.top_padding - 2), -3, 0)
            rect.setHeight(36)
            if rect.bottom() > self.view.viewport().height():
                rect.moveBottom(self.view.viewport().height())
            editor.setGeometry(rect)
            editor.place_phonetic()
            return
        if isinstance(editor, PosPicker):
            rect = self.pos_rect(index, option.rect).toRect()
            editor.setGeometry(rect)
            editor.set_anchor(QRect(self.view.viewport().mapToGlobal(rect.topLeft()), rect.size()))
            return
        rect = option.rect.adjusted(3, 0, -3, 0)
        rect.setHeight(max(36, rect.height()))
        if rect.bottom() > self.view.viewport().height():
            rect.moveBottom(self.view.viewport().height())
        editor.setGeometry(rect)

    def _resize_text_editor(self, editor):
        if editor is not self.editor or self.edit_index is None or not self.edit_index.isValid():
            return
        index = QModelIndex(self.edit_index)
        self.view.resizeRowToContents(index.row())
        self.view.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)
        option = QStyleOptionViewItem()
        option.rect = self.view.visualRect(index)
        self.updateEditorGeometry(editor, option, index)
        editor.ensureCursorVisible()

    def setModelData(self, editor, model, index):
        # Our event filter controls commit/close so validation failures retain the editor.
        pass

    def _value(self, editor):
        if self.view.model().preview_origin is not None:
            return self.word_snapshot(self.edit_index.data(Qt.ItemDataRole.UserRole))
        if isinstance(editor, WordNameEditor):
            return editor.text(), editor.phonetic.text()
        if isinstance(editor, PosPicker):
            return editor.currentData() or ""
        if isinstance(editor, QPlainTextEdit):
            return editor.toPlainText()
        return editor.text()

    def word_snapshot(self, row):
        word = row.word
        if self.editor is None or not self.edit_index.isValid():
            return RelatedWord(word.text, word.senses, word.phonetic)
        edited = self.edit_index.data(Qt.ItemDataRole.UserRole)
        if (row.entry.id, row.owner) != (edited.entry.id, edited.owner):
            return RelatedWord(word.text, word.senses, word.phonetic)
        editor = self.editor
        word = RelatedWord(word.text, deepcopy(word.senses), word.phonetic)
        if isinstance(editor, WordNameEditor):
            word.text, word.phonetic = editor.text(), editor.phonetic.text()
        elif isinstance(editor, PosPicker):
            word.senses[edited.sense].pos = editor.currentData() or ""
        elif isinstance(editor, QPlainTextEdit):
            translation = editor.toPlainText()
            if self.view.model().preview_origin is None or translation != self._preview_translation_display:
                word.senses[edited.sense].translation = translation
        return word

    def _paste_word(self, word):
        self._paste_words([word])

    def _paste_words(self, words):
        view = self.view
        model = view.model()
        editor = self.editor
        row = self.edit_index.data(Qt.ItemDataRole.UserRole)
        column = self.edit_index.column()
        paste = merge_words(row.entry, row.owner, words)
        if row.owner not in paste.replaced:
            paste = paste.edited(self.word_snapshot(row))
        target = TableRow(paste.entry, paste.focus)
        moved = (row.sense >= len(target.word.senses) or row.owner != paste.focus
                 or row.owner >= 0 and len(row.entry.senses) != len(paste.entry.senses))
        phonetic = isinstance(editor, WordNameEditor) and editor.phonetic.hasFocus()
        selected = view.selectionModel().isSelected(QModelIndex(self.edit_index))
        if moved:
            # Detach the editor before Qt removes its row. This is a move
            # within one edit session, so do not signal the window to refresh.
            self.editor, self.edit_index, self.last_editor_field = None, None, None
            if isinstance(editor, WordNameEditor):
                editor.panel.hide()
            self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.NoHint)
        rows = model.preview_words(row, column, paste)
        index = view._entry_index(row.entry.id, paste.focus, row.sense, column)
        if moved:
            view.setCurrentIndex(index)
            view.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)
            view.edit(index)
            if phonetic and isinstance(self.editor, WordNameEditor):
                self.editor.phonetic.setFocus()
        if selected:
            view._select_group(rows)
        view._resize_projection(rows)

    def submit(self):
        editor = self.editor
        if self._committing:
            return editor is None
        self.removed_field = None
        if editor is None or not shiboken6.isValid(editor):
            return True
        self._committing = True
        try:
            index = QModelIndex(self.edit_index)
            model = self.view.model()
            row = index.data(Qt.ItemDataRole.UserRole)
            value = self._value(editor) if row is not None else None
            # A whole-word paste can contain intentional blank translations.
            # Apply row deletion when the translation field was then edited.
            removed_from_preview = (isinstance(editor, QPlainTextEdit) and isinstance(value, RelatedWord)
                                    and len(value.senses) > 1
                                    and editor.toPlainText() != self._preview_translation_display
                                    and not value.senses[row.sense].translation.strip())
            if removed_from_preview:
                del value.senses[row.sense]
            result = model.commit_edit(index, value) if index.isValid() else True
            if not result:
                if isinstance(editor, PosPicker):
                    QTimer.singleShot(0, lambda: self._show_pos(editor))
                else:
                    focus = QApplication.focusWidget()
                    field = focus if isinstance(editor, WordNameEditor) and editor.owns_focus(focus) else self.last_editor_field
                    QTimer.singleShot(0, lambda: self._restore_editor_focus(editor, field))
                return False
            if isinstance(editor, PosPicker):
                editor.hidePopup()
            if isinstance(editor, WordNameEditor):
                editor.panel.hide()
            self.editor, self.edit_index = None, None
            model.preview_origin = None
            model.preview = None
            self.last_editor_field = None
            if index.isValid():
                self.view.resizeRowToContents(index.row())
            self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.NoHint)
            if result is CELL_REMOVED or removed_from_preview:
                self.removed_field = (row.entry.id, row.owner, row.sense, index.column())
                self.contentRemoved.emit()
            else:
                self.editingChanged.emit(False)
            return True
        finally:
            self._committing = False

    def target_after_removal(self, target):
        """Map a field captured before submit to its position after a deletion."""
        if self.removed_field is None or target[0] != self.removed_field[0]:
            return target
        entry_id, owner, sense, column = target
        _, removed_owner, removed_sense, removed_column = self.removed_field
        if removed_column == 1:
            if removed_owner == -1 or owner == removed_owner:
                return None
            if owner > removed_owner:
                owner -= 1
        elif owner == removed_owner and column in (2, 3):
            if sense == removed_sense:
                return None
            if sense > removed_sense:
                sense -= 1
        return entry_id, owner, sense, column

    def _restore_editor_focus(self, editor, field):
        if self.editor is editor and shiboken6.isValid(editor):
            (field if field is not None and shiboken6.isValid(field) else editor).setFocus()

    def cancel(self):
        editor = self.editor
        if editor and shiboken6.isValid(editor):
            if isinstance(editor, PosPicker):
                editor.hidePopup()
            if isinstance(editor, WordNameEditor):
                editor.panel.hide()
            index = QModelIndex(self.edit_index)
            self.editor, self.edit_index = None, None
            self.last_editor_field = None
            self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.RevertModelCache)
            view = self.view
            if view.model().preview_origin is not None:
                row, column, rows = view.model().restore_word_preview()
                original = view._entry_index(row.entry.id, row.owner, row.sense, column)
                view.setCurrentIndex(original)
                view._select_group(rows)
                view._resize_projection(rows)
                view.scrollTo(original, QAbstractItemView.ScrollHint.EnsureVisible)
            elif index.isValid():
                view.resizeRowToContents(index.row())
            self.editingChanged.emit(False)

    def _focus_out(self, editor):
        if self.editor is not editor or not shiboken6.isValid(editor) or self._committing:
            return
        # Qt remembers this window's focused child while another app is active.
        # Only leaving the editor within this window should commit the draft.
        focus = self.view.window().focusWidget()
        if isinstance(editor, WordNameEditor) and editor.owns_focus(focus):
            return
        if focus is editor or (focus and editor.isAncestorOf(focus)):
            return
        if QApplication.activePopupWidget() or QApplication.activeModalWidget():
            return
        self.submit()

    def eventFilter(self, editor, event):
        if editor in self.editor_widgets():
            if event.type() == QEvent.Type.MouseMove:
                self.view.note_mouse_position(event.globalPosition().toPoint())
            if (event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_F2
                    and event.modifiers() == Qt.KeyboardModifier.NoModifier):
                if not event.isAutoRepeat():
                    self.view.edit_from_f2()
                event.accept()
                return True
        if (isinstance(self.editor, PosPicker) and editor is self.editor.view()
                and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab)):
            backwards = event.key() == Qt.Key.Key_Backtab or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.editor.hidePopup()
            self.view.move_editor(-1 if backwards else 1)
            return True
        if (editor is self.editor or
                isinstance(self.editor, WordNameEditor) and editor is self.editor.phonetic):
            field, editor = editor, self.editor
            if event.type() == QEvent.Type.KeyPress:
                if isinstance(field, (QLineEdit, QPlainTextEdit)) and handle_word_paste(
                        event, self.view.word_clipboard, self._paste_words, self.view.pasteRejected.emit):
                    return True
                key = event.key()
                if key == Qt.Key.Key_Escape:
                    if isinstance(editor, PosPicker) and editor.view().isVisible():
                        return False
                    self.cancel()
                    return True
                if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                    backwards = key == Qt.Key.Key_Backtab or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                    if isinstance(editor, WordNameEditor):
                        if not backwards and field is editor:
                            editor.phonetic.setFocus(Qt.FocusReason.TabFocusReason)
                            return True
                        if backwards and field is editor.phonetic:
                            editor.setFocus(Qt.FocusReason.BacktabFocusReason)
                            return True
                    self.view.move_editor(-1 if backwards else 1)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
                    if modifiers == Qt.KeyboardModifier.NoModifier:
                        if not event.isAutoRepeat() and self.submit():
                            self.view.setFocus()
                        return True
                    if modifiers == Qt.KeyboardModifier.ShiftModifier and isinstance(editor, QPlainTextEdit):
                        editor.insertPlainText("\n")
                        return True
                # Keep configured shortcuts and the combo's digit/popup handling.
                return False
            if event.type() == QEvent.Type.FocusOut:
                self.last_editor_field = field
                QTimer.singleShot(0, lambda: self._focus_out(editor))
                return False
        return False


class WordTable(QTableView):
    DEFAULT_WORD_WIDTH = 206
    MIN_WORD_WIDTH = 34
    MIN_TRANSLATION_WIDTH = 80
    DEFAULT_ACTION_WIDTHS = {(False, True): 222, (True, False): 122}

    editPreparationRequested = Signal(int, int)
    editDeferred = Signal(object)
    copyRequested = Signal(str)
    wholeWordCopyRequested = Signal(object)
    speakRequested = Signal(str)
    pasteRejected = Signal(str)
    revealRequested = Signal(int, bool)
    actionRequested = Signal(int, str)
    moveRequested = Signal(int, int)
    relatedMoveRequested = Signal(int, int, int)
    senseMoveRequested = Signal(int, int, int, int)
    shuffleRequested = Signal()
    entryCycleRestartRequested = Signal()

    def __init__(self, model, before_edit, parent=None):
        super().__init__(parent)
        self._selecting_group = False
        self.restoring_view = False
        self._mouse_moved = False
        self._last_mouse_position = QCursor.pos()
        self._hovered_index = QPersistentModelIndex()
        self._backtab_edit_target = None
        self._action_widths = {}
        self._width_mode = None
        self._adjusting_columns = False
        self.show_drag_handle = True
        self.reorder_enabled = True
        self.search_active = False
        self.study_mode = False
        self.study_input = StudyInput()
        self.spelling_hide_settings = SpellingHideSettings()
        self.empty_text = None
        self._drag_candidate = None
        self._related_drag = None
        self._sense_drag = None
        self._drag_active = False
        self._copy_press = None
        self._pending_copy = QPersistentModelIndex()
        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._copy_timer.timeout.connect(self._emit_pending_copy)
        self.action_column = model.action_column
        self.setModel(model)
        self.delegate = WordDelegate(self, before_edit)
        model.modelAboutToBeReset.connect(self.delegate._documents.clear)
        model.modelAboutToBeReset.connect(self.delegate._heights.clear)
        model.modelAboutToBeReset.connect(self.reset_study_input)
        model.modelAboutToBeReset.connect(self.reset_mouse_target)
        self.delegate.editingChanged.connect(self.reset_study_input)
        self.delegate.editingChanged.connect(self.reset_mouse_target)
        self.setItemDelegate(self.delegate)
        self.setShowGrid(False)
        self.setWordWrap(True)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.viewport().setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)
        self.setTabKeyNavigation(False)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        # Hidden header section hints still constrain resizeRowsToContents().
        self.verticalHeader().setStyleSheet("QHeaderView::section { padding: 0; border: none; }")
        self.verticalHeader().setMinimumSectionSize(18)
        self.setHorizontalHeader(WordTableHeader(self))
        header = self.horizontalHeader()
        header.setTextElideMode(Qt.TextElideMode.ElideRight)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(self.MIN_WORD_WIDTH)
        self.pos_badge_width = max(self.fontMetrics().horizontalAdvance(pos) for pos, _ in POS_OPTIONS) + 12
        for column, width in ((0, 38), (1, self.DEFAULT_WORD_WIDTH),
                              (2, self.pos_badge_width + 2 * WordGroupStyle.POS_MARGIN),
                              (self.action_column, self.minimum_action_width())):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.setColumnWidth(column, width)
        self.minimum_stage_width = 0
        if model.study_tasks is not None:
            self.minimum_stage_width = max(
                self.MIN_WORD_WIDTH, header.fontMetrics().horizontalAdvance(STUDY_STAGE_HEADER) + 20)
            header.setSectionResizeMode(STUDY_STAGE_COLUMN, QHeaderView.ResizeMode.Fixed)
            self.setColumnWidth(STUDY_STAGE_COLUMN, self.minimum_stage_width + 4)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._row_resize_timer = QTimer(self)
        self._row_resize_timer.setSingleShot(True)
        self._row_resize_timer.timeout.connect(self._resize_column_rows)
        self._column_layout_timer = QTimer(self)
        self._column_layout_timer.setSingleShot(True)
        self._column_layout_timer.timeout.connect(self._fit_columns)
        header.sectionResized.connect(self._column_resized)
        self._just_revealed = (None, 0)
        self.shuffle_button = QPushButton(header)
        from .theme import icon
        self.shuffle_button.setIcon(icon("shuffle"))
        self.shuffle_button.setFixedSize(30, 30)
        self.shuffle_button.setObjectName("quiet")
        self.shuffle_button.setToolTip("随机排列全部待记单词")
        self.shuffle_button.setAccessibleName("随机排列全部待记单词")
        self.edit_word_shortcut = ""
        self.speak_shortcut = ""
        self.important_shortcut = ""
        self.shuffle_button.clicked.connect(self.shuffleRequested)
        self._layout_shuffle_button()
        header.geometriesChanged.connect(self._layout_shuffle_button)
        self._drag_animation = QVariantAnimation(self)
        self._drag_animation.setDuration(ANIMATION_MS)
        self._drag_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._drag_animation.setStartValue(0.0)
        self._drag_animation.setEndValue(1.0)
        self._drag_animation.valueChanged.connect(self._animate_drag)
        self._drag_scroll = QTimer(self)
        self._drag_scroll.setInterval(16)
        self._drag_scroll.timeout.connect(self._auto_scroll_drag)
        self.model().modelAboutToBeReset.connect(self.cancel_drag)
        self.model().modelAboutToBeReset.connect(self.cancel_pending_copy)
        self.model().modelAboutToBeReset.connect(QToolTip.hideText)
        self.verticalScrollBar().valueChanged.connect(self._update_hover)
        self.horizontalScrollBar().valueChanged.connect(self._update_hover)

    def _column_resized(self, column, old, new):
        if column == 1:
            QToolTip.hideText()
        if column == 3:
            self._row_resize_timer.start(0)
        if column == self.action_column and self._width_mode is not None:
            self._action_widths[self._width_mode] = new
        if column != 3 and not self._adjusting_columns:
            self._column_layout_timer.start(0)

    def minimum_action_width(self):
        return self.DEFAULT_ACTION_WIDTHS[self.study_mode, self.show_drag_handle]

    def study_stage_width(self):
        return self.columnWidth(STUDY_STAGE_COLUMN) if self.study_mode else 0

    def resizable_boundaries(self):
        return (1, 3, STUDY_STAGE_COLUMN) if self.study_mode else (1, 3)

    def _resize_column_rows(self):
        with self.preserve_view():
            self._resize_projection(range(self.model().rowCount()))
        self._update_hover()

    def _fit_columns(self):
        """Keep the translation usable by reclaiming spare width from other columns."""
        if self._adjusting_columns or not self.isVisible():
            return
        available = (self.viewport().width() - self.columnWidth(0) - self.columnWidth(2)
                     - self.minimum_stage_width - self.MIN_TRANSLATION_WIDTH)
        minimum_actions = self.minimum_action_width()
        if available < self.MIN_WORD_WIDTH + minimum_actions:
            # Initial/hidden geometry has not been assigned its real window size yet.
            return
        word = max(self.MIN_WORD_WIDTH, self.columnWidth(1))
        actions = max(minimum_actions, self.columnWidth(self.action_column))
        stage = self.study_stage_width()
        stage_extra = stage - self.minimum_stage_width
        excess = max(0, word + actions + stage_extra - available)
        action_reclaimed = min(excess, actions - minimum_actions)
        excess -= action_reclaimed
        stage_reclaimed = min(excess, stage_extra)
        self._adjusting_columns = True
        try:
            self.setColumnWidth(self.action_column, actions - action_reclaimed)
            if stage_reclaimed:
                self.setColumnWidth(STUDY_STAGE_COLUMN, stage - stage_reclaimed)
            self.setColumnWidth(1, word - (excess - stage_reclaimed))
        finally:
            self._adjusting_columns = False

    def resize_boundary(self, column, position, *, translation_edge=None):
        """Move a divider to the nearest legal position."""
        width = self.viewport().width()
        stage_divider = self.study_mode and column == STUDY_STAGE_COLUMN
        if not stage_divider:
            width -= self.study_stage_width()
        fixed = self.columnWidth(0)
        if column == 1:
            lower = fixed + self.MIN_WORD_WIDTH
            upper = width - self.columnWidth(self.action_column) - self.columnWidth(2) - self.MIN_TRANSLATION_WIDTH
            section = 1
        elif column == 3 or stage_divider:
            lower = fixed + self.columnWidth(1) + self.columnWidth(2) + self.MIN_TRANSLATION_WIDTH
            if stage_divider:
                lower += self.minimum_stage_width
            upper = width - self.minimum_action_width()
            section = self.action_column
        else:
            return
        if lower > upper:
            return
        target = max(lower, min(round(position), upper))
        self._adjusting_columns = True
        try:
            if stage_divider:
                if translation_edge is None:
                    translation_edge = self.columnViewportPosition(STUDY_STAGE_COLUMN)
                self.setColumnWidth(STUDY_STAGE_COLUMN, max(self.minimum_stage_width, target - translation_edge))
            self.setColumnWidth(section, target - fixed if section == 1 else width - target)
        finally:
            self._adjusting_columns = False

    def reset_boundary(self, column):
        if self.study_mode and column == STUDY_STAGE_COLUMN:
            default_width = self.minimum_stage_width + 4
            right = self.viewport().width() - self.minimum_action_width()
            left = self.columnViewportPosition(3) + self.MIN_TRANSLATION_WIDTH
            translation_edge = max(left, min(self.columnViewportPosition(STUDY_STAGE_COLUMN), right - default_width))
            self.resize_boundary(column, translation_edge + default_width, translation_edge=translation_edge)
            return
        target = (self.columnWidth(0) + self.DEFAULT_WORD_WIDTH if column == 1 else
                  self.viewport().width() - self.study_stage_width() - self.minimum_action_width())
        self.resize_boundary(column, target)

    def phonetic_visible(self, index):
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None:
            return False
        for candidate in (self.currentIndex(), self._hovered_index):
            item = candidate.data(Qt.ItemDataRole.UserRole) if candidate.isValid() else None
            if item is not None and item.entry.id == row.entry.id:
                return True
        return False

    def _update_hover(self, *args, point=None):
        point = self.viewport().mapFromGlobal(QCursor.pos()) if point is None else point
        index = self.indexAt(point) if self.viewport().rect().contains(point) else QModelIndex()
        self._hovered_index = QPersistentModelIndex(index)
        self.viewport().update()

    def _follow_definition_hover(self, point):
        if (not self._mouse_moved or not self.hasFocus() or not self.can_navigate_entries()
                or QApplication.activeWindow() is not self.window()
                or QApplication.activeModalWidget() or QApplication.activePopupWidget()
                or QApplication.mouseButtons() != Qt.MouseButton.NoButton):
            return
        current = self.currentIndex()
        selected = current.data(Qt.ItemDataRole.UserRole)
        index = self.indexAt(point)
        row = index.data(Qt.ItemDataRole.UserRole)
        if (index == current or index.column() != 3 or row is None or row.hidden
                or selected is None or selected.entry.id != row.entry.id
                or not self.selectionModel().isSelected(current)):
            return
        position = self.verticalScrollBar().value()
        auto_scroll = self.hasAutoScroll()
        self.setAutoScroll(False)
        try:
            self.setCurrentIndex(index)
            self.verticalScrollBar().setValue(position)
            # This location change was caused by mouse movement itself.
            self._mouse_moved = True
        finally:
            self.setAutoScroll(auto_scroll)

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        # QAbstractItemView enables IME whenever the current cell is editable.
        # Only our separate text editors accept compositions, never the list.
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
        if current != previous:
            self.reset_mouse_target()
        row = current.data(Qt.ItemDataRole.UserRole)
        if self.study_input.entry_id is not None and (
                row is None or row.entry.id != self.study_input.entry_id):
            self.reset_study_input()
        self.viewport().update()

    def cancel_pending_copy(self):
        self._copy_timer.stop()
        self._pending_copy = QPersistentModelIndex()
        self._copy_press = None

    def _emit_pending_copy(self):
        index = self._pending_copy
        self._pending_copy = QPersistentModelIndex()
        if index.isValid() and self.isVisible() and self.delegate.editor is None:
            self.copyRequested.emit(index.data())

    def hideEvent(self, event):
        self.reset_mouse_target()
        self.reset_study_input()
        self.cancel_pending_copy()
        self.cancel_drag()
        super().hideEvent(event)

    def _layout_shuffle_button(self):
        self.shuffle_button.move(4, max(0, (self.horizontalHeader().height() - 30) // 2))

    def set_page_state(self, page, searching, shuffle_count):
        self.study_mode = page == "study17"
        self.show_drag_handle = not self.study_mode
        self.reorder_enabled = self.show_drag_handle and not searching
        self.search_active = searching
        mode = (self.study_mode, self.show_drag_handle)
        if self._width_mode != mode:
            self._width_mode = mode
            self.setColumnWidth(self.action_column, self._action_widths.get(mode, self.minimum_action_width()))
            self._column_layout_timer.start(0)
        label = {"pending": "待记", "all": "全部", "learned": "已记"}.get(page, "")
        scope = label if page == "all" else "全部" + label
        self.shuffle_button.setToolTip(f"随机排列{scope}单词")
        self.shuffle_button.setAccessibleName(f"随机排列{scope}单词")
        self.shuffle_button.setVisible(not self.study_mode and not searching)
        self.shuffle_button.setEnabled(not self.study_mode and not searching and shuffle_count >= 2)
        self.viewport().update()

    def selectionChanged(self, selected, deselected):
        super().selectionChanged(selected, deselected)
        if self._selecting_group:
            return
        indexes = self.selectionModel().selectedIndexes()
        if not indexes:
            self.reset_mouse_target()
            self.reset_study_input()
            return
        row = indexes[0].data(Qt.ItemDataRole.UserRole)
        if row is None:
            return
        rows = [i for i, item in enumerate(self.model().rows) if item.entry.id == row.entry.id]
        self._select_group(rows)

    def _select_group(self, rows):
        selection = QItemSelection(self.model().index(rows[0], 0),
                                   self.model().index(rows[-1], self.model().columnCount() - 1))
        self._selecting_group = True
        try:
            self.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        finally:
            self._selecting_group = False

    def _resize_projection(self, rows):
        option = QStyleOptionViewItem()
        option.font = self.font()
        minimum = self.verticalHeader().minimumSectionSize()
        for row in rows:
            # All other columns use the same row minimum. Measuring only the
            # translation avoids Qt asking every cell for identical hints.
            height = self.delegate.sizeHint(option, self.model().index(row, 3)).height()
            self.setRowHeight(row, max(minimum, height))

    def _update_spans(self):
        self.clearSpans()
        for i, row in enumerate(self.model().rows):
            if row.hidden:
                self.setSpan(i, 2, 1, 2)

    def update_spans(self):
        self._update_spans()
        self._resize_projection(range(self.model().rowCount()))

    def replace_entries(self, entries, revealed, *, preserve=True):
        """Project a loaded page; this method never accesses persistence."""
        entries = list(entries)
        if self.search_active:
            revealed = {entry.id for entry in entries}

        def project():
            self.model().populate(entries, revealed)
            self.update_spans()

        if preserve:
            with self.preserve_view():
                project()
        else:
            project()

    def replace_entry(self, entry, revealed=None):
        """Update one loaded group and resize only its new projection."""
        if self.search_active:
            revealed = True
        # Partial projections need the same transient-state cleanup as a model
        # reset. A tooltip or spelling prefix belongs to the previous layout.
        QToolTip.hideText()
        self.reset_mouse_target()
        self.reset_study_input()
        self.cancel_pending_copy()
        self._hovered_index = QPersistentModelIndex()
        with self.preserve_view():
            rows = self.model().replace_entry(entry, revealed)
            if rows:
                self._update_spans()
                self._resize_projection(rows)
        self._update_hover()
        self.viewport().update()

    def _entry_index(self, entry_id, owner=-1, sense=0, column=1):
        matching = [i for i, row in enumerate(self.model().rows) if row.entry.id == entry_id]
        if not matching:
            return QModelIndex()
        owned = [i for i in matching if self.model().rows[i].owner == owner]
        number = owned[min(sense, len(owned) - 1)] if owned else matching[0]
        return self.model().index(number, column)

    def view_state(self):
        """Capture logical location without retaining indexes across model resets."""
        current = self.currentIndex()
        row = current.data(Qt.ItemDataRole.UserRole)
        part = (row.entry.id, row.owner, row.sense, current.column()) if row else None
        selected = self.selectionModel().isSelected(current)
        return part, selected, self.verticalScrollBar().value()

    @contextmanager
    def preserve_view(self, *, scroll_position=None, view_state=None):
        """Rebuild rows while retaining logical selection and pixel scroll position."""
        part, selected, position = self.view_state() if view_state is None else view_state
        if scroll_position is not None:
            position = scroll_position
        auto_scroll, updates = self.hasAutoScroll(), self.updatesEnabled()
        restoring = self.restoring_view
        self.restoring_view = True
        self.setAutoScroll(False)
        self.setUpdatesEnabled(False)
        try:
            yield
            self.setCurrentIndex(self._entry_index(*part) if part else QModelIndex())
            if not selected:
                self.clearSelection()
            elif part:
                # Inserting/removing rows can leave the same current index in
                # place, so Qt emits no selection change to expand the group.
                group = [i for i, row in enumerate(self.model().rows) if row.entry.id == part[0]]
                if group:
                    self._select_group(group)
            self.doItemsLayout()
            self.verticalScrollBar().setValue(position)
        finally:
            self.setAutoScroll(auto_scroll)
            self.setUpdatesEnabled(updates)
            self.restoring_view = restoring

    def select_entry(self, entry_id, *, scroll=False):
        """Select a whole entry via its main row, including after a model reset."""
        index = self._entry_index(entry_id)
        if not index.isValid():
            return
        position = self.verticalScrollBar().value()
        auto_scroll = self.hasAutoScroll()
        self.setAutoScroll(False)
        try:
            self.setCurrentIndex(index)
            self.verticalScrollBar().setValue(position)
        finally:
            self.setAutoScroll(auto_scroll)
        if scroll:
            self.ensure_entry_visible(entry_id)

    def set_entry_revealed(self, entry_id, expanded):
        """The page owns reveal state; restore selection after its projection resets."""
        if self.search_active and not expanded:
            return
        self.revealRequested.emit(entry_id, expanded)
        self.select_entry(entry_id)

    def ensure_entry_visible(self, entry_id):
        """Fit a revealed group with minimal scrolling, keeping oversized groups at their start."""
        rows = [i for i, row in enumerate(self.model().rows) if row.entry.id == entry_id]
        if not rows:
            return
        top = self.rowViewportPosition(rows[0])
        bottom = self.rowViewportPosition(rows[-1]) + self.rowHeight(rows[-1])
        height = self.viewport().height()
        if bottom - top > height or top < 0:
            delta = top
        else:
            delta = max(0, bottom - height)
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + delta)

    def edit_field(self, target):
        """Resolve a logical field again after draft handling or a saved-data refresh."""
        if not self.delegate.before_edit():
            return False
        self.editPreparationRequested.emit(target[0], target[3])
        if not self.isEnabled():
            self.editDeferred.emit(tuple(target))
            return False
        entry_id, owner, sense, column = target
        number = next((i for i, row in enumerate(self.model().rows)
                       if (row.entry.id, row.owner, row.sense) == target[:3]), None)
        if number is None:
            self.setFocus()
            self._backtab_edit_target = None
            return False
        index = self.model().index(number, column)
        if self.model().flags(index) & Qt.ItemFlag.ItemIsEditable:
            self.setCurrentIndex(index)
            self.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)
            self.edit(index)
            if self._backtab_edit_target == target and isinstance(self.delegate.editor, WordNameEditor):
                self.delegate.editor.phonetic.setFocus(Qt.FocusReason.BacktabFocusReason)
            self._backtab_edit_target = None
            return self.delegate.editor is not None
        self._backtab_edit_target = None
        return False

    def cancel_deferred_edit(self):
        """Drop the field-focus detail when a deferred edit intent is canceled."""
        self._backtab_edit_target = None

    def edit_from_f2(self):
        """Commit the active editor before opening the logical F2 target."""
        popup = QApplication.activePopupWidget()
        own_popup = self.delegate.editor.popup if isinstance(self.delegate.editor, PosPicker) else None
        if (not self.isVisible() or not self.isEnabled() or self.dragging
                or QApplication.activeModalWidget() or popup is not None and popup is not own_popup):
            return
        current = self.currentIndex()
        row = current.data(Qt.ItemDataRole.UserRole)
        target = None
        if self._mouse_moved:
            position = QCursor.pos()
            point = self.viewport().mapFromGlobal(position)
            index = self.indexAt(point) if self.viewport().rect().contains(point) else QModelIndex()
            if any(field.isVisible() and QRect(field.mapToGlobal(QPoint()), field.size()).contains(position)
                   for field in self.delegate.editor_widgets()):
                index = QModelIndex(self.delegate.edit_index)
            hovered = index.data(Qt.ItemDataRole.UserRole)
            if hovered is not None and self.model().flags(index) & Qt.ItemFlag.ItemIsEditable:
                target = hovered.entry.id, hovered.owner, hovered.sense, index.column()
        if target is None and row is not None and not row.hidden and self.selectionModel().isSelected(current):
            target = row.entry.id, -1, 0, 3
        if not self.delegate.submit():
            return
        target = self.delegate.target_after_removal(target) if target is not None else None
        if target is not None:
            self.cancel_pending_copy()
            self.edit_field(target)
        else:
            self.setFocus()

    def move_editor(self, step):
        index = QModelIndex(self.delegate.edit_index)
        if not index.isValid():
            return
        current = index.data(Qt.ItemDataRole.UserRole)
        target = (current.entry.id, current.owner, current.sense, index.column())
        fields = []
        for owner, word in [(-1, current.entry), *enumerate(current.entry.related)]:
            fields.append((current.entry.id, owner, 0, 1))
            for sense in range(len(word.senses)):
                fields.extend((current.entry.id, owner, sense, column) for column in (2, 3))
        position = fields.index(target)
        if not self.delegate.submit():
            return
        visible_ids = ({row.entry.id for row in self.model().rows}
                       if self.delegate.removed_field is not None else None)
        for offset in range(1, len(fields) + 1):
            number = (position + offset * step) % len(fields)
            destination = self.delegate.target_after_removal(fields[number])
            if destination is not None and (visible_ids is None or destination[0] in visible_ids):
                self._backtab_edit_target = destination if step < 0 and destination[3] == 1 else None
                self.edit_field(destination)
                return
        self.setFocus()

    def can_navigate_entries(self):
        return (self.isVisible() and self.isEnabled() and self.delegate.editor is None
                and self.state() != QAbstractItemView.State.EditingState and not self._drag_candidate)

    def can_use_selected_action(self):
        current = self.currentIndex()
        return (not self.study_mode and self.hasFocus() and self.can_navigate_entries()
                and not QApplication.activeModalWidget() and not QApplication.activePopupWidget()
                and current.data(Qt.ItemDataRole.UserRole) is not None
                and self.selectionModel().isSelected(current))

    def request_selected_action(self, action):
        if self.can_use_selected_action():
            self.cancel_pending_copy()
            row = self.currentIndex().data(Qt.ItemDataRole.UserRole)
            self.actionRequested.emit(row.entry.id, action)

    @property
    def dragging(self):
        return self._drag_candidate is not None

    def navigate_entries(self, step, *, first=False):
        """One navigation entry point for table keys and surrounding controls."""
        if not self.can_navigate_entries():
            return False
        self.reset_mouse_target()
        # Choose before focusing: Qt's default focus handling may create a current cell.
        if first:
            if not self.model().rows:
                return False
            self.select_entry(self.model().rows[0].entry.id, scroll=True)
        else:
            self._move_entry_selection(step)
        self.setFocus(Qt.FocusReason.ShortcutFocusReason)
        return True

    def _move_entry_selection(self, step):
        rows = self.model().rows
        if not rows:
            return
        current = self.currentIndex()
        row = current.data(Qt.ItemDataRole.UserRole)
        if row is None or not self.selectionModel().isSelected(current):
            viewport = self.viewport().rect()
            visible = next((item.entry.id for i, item in enumerate(rows)
                            if item.first and self.visualRect(self.model().index(i, 1)).intersects(viewport)), None)
            if visible is not None:
                self.select_entry(visible)
            else:
                top = self.rowAt(0)
                if top >= 0:
                    self.select_entry(rows[top].entry.id)
                else:
                    self.scrollToTop()
                    self.select_entry(rows[0].entry.id)
            selected = self.currentIndex().data(Qt.ItemDataRole.UserRole)
            if selected is not None and not selected.hidden:
                self.ensure_entry_visible(selected.entry.id)
            return
        entries = [item.entry.id for item in rows if item.first]
        target = max(0, min(len(entries) - 1, entries.index(row.entry.id) + step))
        self.select_entry(entries[target], scroll=True)

    def action_rects(self, rect, row=None):
        if row is None:
            row = self.indexAt(rect.center()).data(Qt.ItemDataRole.UserRole)
        if row is not None and row.sense != 0:
            return []
        first_slot = 0
        if row is not None and not row.first:
            names = ("speak",)
            first_slot = int(self.show_drag_handle)
        elif self.study_mode:
            completed = row is not None and row.entry.id in self.model().study_completed_ids
            names = ("speak", "copy") if completed else ("speak", "copy", "study")
        else:
            names = ("speak", "copy", "edit", "learned", "trash")
            if self.show_drag_handle:
                names = ("drag", *names)
        return [(name, QRect(rect.left() + 5 + i * 34, rect.top() + 2, 32, min(32, rect.height() - 4)))
                for i, name in enumerate(names, first_slot)]

    def speech_row(self):
        if self.delegate.editor is not None:
            return self.delegate.edit_index.data(Qt.ItemDataRole.UserRole)
        index = self.currentIndex()
        if self.selectionModel().isSelected(index):
            return index.data(Qt.ItemDataRole.UserRole)

    def speak_word(self, row):
        self.speakRequested.emit(self.delegate.word_snapshot(row).text)

    def speak_selected_word(self, owner):
        row = self.speech_row()
        if row is not None and -1 <= owner < len(row.entry.related):
            self.speak_word(TableRow(row.entry, owner))

    def copy_selected_word(self, number):
        index = self.currentIndex()
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None or not self.selectionModel().isSelected(index):
            return
        owner = number - 2
        if owner < len(row.entry.related):
            self._copy_word(TableRow(row.entry, owner))

    def _copy_word(self, row):
        self.wholeWordCopyRequested.emit(self.delegate.word_snapshot(row))

    def _copy_word_by_mouse(self, row):
        # Qt focuses the table before the press reaches this handler. Restore
        # the editor field before its queued focus-out commit runs.
        if self.hasFocus() and self.delegate.last_editor_field is not None:
            self.delegate.last_editor_field.setFocus(Qt.FocusReason.OtherFocusReason)
        self._copy_word(row)

    def _right_copy_hit(self, index, row, point):
        if self.related_handle_hit(index, point):
            return True
        column = index.column()
        if column == self.action_column:
            return self.action_at(point) is None
        return column == 0 or (column == 1 and row.sense > 0)

    def mousePressEvent(self, event):
        self._copy_press = None
        index = self.indexAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.RightButton:
            dragging = self.dragging
            self.cancel_pending_copy()
            self.cancel_drag()
            if dragging:
                event.accept()
                return
        if (event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton)
                and self._reveal_mask(index, event.position())):
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            if index.isValid():
                row = index.data(Qt.ItemDataRole.UserRole)
                if self.study_mode and index.column() == self.action_column and row.first:
                    actions = self.action_rects(self.visualRect(index), row)
                    if any(name == 'study' and rect.contains(event.position().toPoint())
                           for name, rect in actions):
                        self.skip_entry(row.entry.id)
                        event.accept()
                        return
                if self._right_copy_hit(index, row, event.position().toPoint()):
                    self._copy_word_by_mouse(row)
                else:
                    self._edit_pointer_field(index)
            event.accept()
            return
        if index.isValid() and event.button() == Qt.MouseButton.LeftButton:
            row = index.data(Qt.ItemDataRole.UserRole)
            column = index.column()
            action = self.action_at(event.position().toPoint())
            if action == "speak":
                self.speak_word(row)
                event.accept()
                return
            if action == "copy":
                self._copy_word_by_mouse(row)
                event.accept()
                return
            related_hit = self.related_handle_hit(index, event.position().toPoint())
            sense_hit = self.delegate.pos_hit(index, event.position())
            removed = False
            if self.delegate.editor:
                if not self.delegate.submit():
                    event.accept()
                    return
                if not self.isEnabled():
                    event.accept()
                    return
                removed = self.delegate.removed_field is not None
                if related_hit or sense_hit or removed:
                    target = self.delegate.target_after_removal((row.entry.id, row.owner, row.sense, column))
                    if target is None:
                        event.accept()
                        return
                    if not removed:
                        self.editPreparationRequested.emit(row.entry.id, column)
                    matching = next((i for i, item in enumerate(self.model().rows)
                                     if (item.entry.id, item.owner, item.sense) == target[:3]), None)
                    if matching is None:
                        event.accept()
                        return
                    index = self.model().index(matching, column)
                    row = index.data(Qt.ItemDataRole.UserRole)
            if related_hit or sense_hit:
                if related_hit:
                    self._copy_press = (QPersistentModelIndex(index), event.position().toPoint())
                event.accept()
                self.setCurrentIndex(index)
                self.setFocus()
                count = len(row.word.senses) if sense_hit else len(row.entry.related)
                if count < 2 or not self.delegate.before_edit():
                    return
                # Draft handling can replace the model; never drag a different child by accident.
                matching = next((i for i, item in enumerate(self.model().rows)
                                 if item.entry.id == row.entry.id and item.owner == row.owner
                                 and item.sense == row.sense and item.word == row.word), None)
                if matching is None:
                    return
                self.setCurrentIndex(self.model().index(matching, column))
                self.setFocus()
                if sense_hit:
                    self._sense_drag = (row.entry.id, row.owner, row.sense)
                else:
                    self._related_drag = (row.entry.id, row.owner)
                self._drag_candidate = (row.entry.id, event.position().toPoint())
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
                return
            if column == 0 and row.first and not self.study_mode:
                self.setCurrentIndex(index)
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                self.actionRequested.emit(row.entry.id, "important")
                event.accept()
                return
            if action:
                if action == "drag":
                    if self.reorder_enabled:
                        self.setCurrentIndex(index)
                        self.setFocus()
                        self._drag_candidate = (row.entry.id, event.position().toPoint())
                        self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
                else:
                    self.actionRequested.emit(row.entry.id, action)
                event.accept()
                return
            if not row.hidden and column == 3 and event.modifiers() & CTRL_KEY:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                self.set_entry_revealed(row.entry.id, False)
                event.accept()
                return
            if removed and index != self.indexAt(event.position().toPoint()):
                self.setCurrentIndex(index)
                event.accept()
                return
            if self.delegate.copy_hit(index, event.position()):
                self._copy_press = (QPersistentModelIndex(index), event.position().toPoint())
        super().mousePressEvent(event)

    def action_at(self, point):
        index = self.indexAt(point)
        if index.column() == self.action_column:
            row = index.data(Qt.ItemDataRole.UserRole)
            return next((action for action, rect in self.action_rects(self.visualRect(index), row)
                         if rect.contains(point)), None)

    def _reveal_mask(self, index, point):
        if not self.delegate.mask_hit(index, point):
            return False
        entry_id = index.data(Qt.ItemDataRole.UserRole).entry.id
        if (self.delegate.submit()
                and self.delegate.target_after_removal((entry_id, -1, 0, 1)) is not None):
            self._just_revealed = (entry_id, time.monotonic())
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.set_entry_revealed(entry_id, True)
        return True

    def related_handle_hit(self, index, point):
        row = index.data(Qt.ItemDataRole.UserRole)
        if row is None or row.hidden or row.owner < 0 or row.sense != 0 or index.column() != 1:
            return False
        rect = self.visualRect(index)
        # The related-word text starts at x + 26; its copy/edit area stays separate.
        return QRect(rect.left() + 6, rect.top() + row.top_padding, 20, 20).contains(point)

    def _begin_drag(self, point):
        self.reset_study_input()
        entry_id, origin = self._drag_candidate
        rows = self.model().rows
        entry = next((row.entry for row in rows if row.entry.id == entry_id), None)
        if entry is None:
            self.cancel_drag()
            return
        self._drag_groups = []
        self._drag_static = []
        for number, row in enumerate(rows):
            if (row.entry.learned != entry.learned
                    or (self._sense_drag and (row.entry.id != entry_id or row.owner != self._sense_drag[1]))
                    or (self._related_drag and (row.entry.id != entry_id or row.owner < 0))):
                self._drag_static.append([row.entry.id, number, number, self.rowHeight(number)])
                continue
            if self._sense_drag:
                self._drag_groups.append([row.sense, number, number, self.rowHeight(number)])
                continue
            if (row.sense == 0 if self._related_drag else row.first):
                self._drag_groups.append([row.owner if self._related_drag else row.entry.id, number, number, 0])
            self._drag_groups[-1][2] = number
            self._drag_groups[-1][3] += self.rowHeight(number)
        if len(self._drag_groups) < 2:
            self.cancel_drag()
            return
        source_key = (self._sense_drag[2] if self._sense_drag else
                      (self._related_drag[1] if self._related_drag else entry_id))
        self._drag_source = next(i for i, group in enumerate(self._drag_groups) if group[0] == source_key)
        self._drag_target = self._drag_source
        top = self.rowViewportPosition(self._drag_groups[self._drag_source][1])
        self._drag_grab_offset = origin.y() - top
        self._drag_point = point
        self._drag_base = self.rowViewportPosition(self._drag_groups[0][1]) + self.verticalScrollBar().value()
        self._drag_positions = group_positions(self._drag_groups, self._drag_base)
        self._drag_active = True
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        self._drag_scroll.start()
        self._update_drag_target()

    def mouseMoveEvent(self, event):
        if (self._copy_press and
                (event.position().toPoint() - self._copy_press[1]).manhattanLength() >= QApplication.startDragDistance()):
            self._copy_press = None
        if self._drag_candidate:
            point = event.position().toPoint()
            if not self._drag_active:
                if (point - self._drag_candidate[1]).manhattanLength() >= QApplication.startDragDistance():
                    self._begin_drag(point)
            if self._drag_active:
                self._drag_point = point
                self._update_drag_target()
                self.viewport().update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def _update_drag_target(self, point=None):
        # Compare the dragged group's top edge with the centres of the remaining groups.
        point = self._drag_point if point is None else point
        top = point.y() - self._drag_grab_offset + self.verticalScrollBar().value()
        others = [group for i, group in enumerate(self._drag_groups) if i != self._drag_source]
        target = drag_target(self._drag_groups, self._drag_source, self._drag_target, top,
                             self._drag_base, inside=self.viewport().rect().contains(point),
                             pointer_y=point.y() + self.verticalScrollBar().value())
        if target == self._drag_target:
            return
        self._drag_target = target
        reordered = list(others)
        reordered.insert(target, self._drag_groups[self._drag_source])
        self._drag_animation.stop()
        self._drag_starts = dict(self._drag_positions)
        self._drag_ends = group_positions(reordered, self._drag_base)
        self._drag_animation.start()

    def _animate_drag(self, progress):
        if not self._drag_active:
            return
        self._drag_positions = {key: start + (self._drag_ends[key] - start) * progress
                                for key, start in self._drag_starts.items()}
        self.viewport().update()

    def _auto_scroll_drag(self):
        if not self._drag_active:
            return
        viewport = self.viewport()
        bar = self.verticalScrollBar()
        delta = drag_scroll_delta(self._drag_point.y(), viewport.height(), bar.value(),
                                  bar.minimum(), bar.maximum(), self._drag_base,
                                  sum(group[3] for group in self._drag_groups))
        if delta:
            bar.setValue(bar.value() + delta)
            self._update_drag_target(QPoint(*projected_drag_point(
                self._drag_point.x(), self._drag_point.y(), viewport.width(), viewport.height())))
            self.viewport().update()

    def cancel_drag(self):
        self._drag_candidate = None
        self._related_drag = None
        self._sense_drag = None
        self._drag_active = False
        self._drag_scroll.stop()
        self._drag_animation.stop()
        self.viewport().unsetCursor()
        self.viewport().update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._copy_press:
            index, origin = self._copy_press
            self._copy_press = None
            point = event.position().toPoint()
            if (index.isValid() and (point - origin).manhattanLength() < QApplication.startDragDistance()
                    and self.delegate.copy_hit(QModelIndex(index), point)):
                if self._pending_copy.isValid() and self._pending_copy != index:
                    self._copy_timer.stop()
                    self._emit_pending_copy()
                self._pending_copy = index
                self._copy_timer.start(QApplication.doubleClickInterval())
        if self._drag_candidate and event.button() == Qt.MouseButton.LeftButton:
            accepted = self._drag_active
            entry_id = self._drag_candidate[0]
            related = self._related_drag
            sense = self._sense_drag
            if accepted:
                self._drag_point = event.position().toPoint()
                self._update_drag_target()
            target = self._drag_target if self._drag_active else None
            changed = accepted and target != self._drag_source
            self.cancel_drag()
            if changed:
                if sense:
                    self.senseMoveRequested.emit(entry_id, sense[1], sense[2], target)
                elif related:
                    self.relatedMoveRequested.emit(entry_id, related[1], target)
                else:
                    # The controller expects a page index, excluding extra definition and related rows.
                    first_row = self._drag_groups[0][1]
                    offset = sum(row.first for row in self.model().rows[:first_row])
                    self.moveRequested.emit(entry_id, offset + target)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyboardSearch(self, search):
        """Disable Qt's implicit prefix selection; study typing is handled explicitly."""
        return

    def keyPressEvent(self, event):
        if self._drag_candidate and event.key() == Qt.Key.Key_Escape:
            self.cancel_drag()
            event.accept()
            return
        if self._drag_active:
            event.accept()
            return
        if (self.hasFocus() and self.delegate.editor is None
                and self.state() != QAbstractItemView.State.EditingState):
            key = event.key()
            modifiers = key_modifiers(key, event.modifiers())
            if key == Qt.Key.Key_Delete:
                modifiers &= ~Qt.KeyboardModifier.KeypadModifier
            if (modifiers == CTRL_KEY
                    and key in (Qt.Key.Key_Up, Qt.Key.Key_Down)):
                action = (QAbstractSlider.SliderAction.SliderSingleStepSub if key == Qt.Key.Key_Up
                          else QAbstractSlider.SliderAction.SliderSingleStepAdd)
                self.verticalScrollBar().triggerAction(action)
                event.accept()
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                current = self.currentIndex()
                row = current.data(Qt.ItemDataRole.UserRole)
                if (modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)
                        and not event.isAutoRepeat()
                        and row is not None and self.selectionModel().isSelected(current)):
                    self.skip_entry(row.entry.id, -1 if modifiers == Qt.KeyboardModifier.ShiftModifier else 1)
                if modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
                    event.accept()
                    return
            if self.study_mode and self._study_key(event):
                event.accept()
                return
            if modifiers != Qt.KeyboardModifier.NoModifier:
                super().keyPressEvent(event)
                return
            # Suppress cell navigation; keyboardSearch disables implicit letter lookup.
            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_W,
                       Qt.Key.Key_A, Qt.Key.Key_S, Qt.Key.Key_D):
                event.accept()
                return
            if key in (Qt.Key.Key_F1, Qt.Key.Key_F4, Qt.Key.Key_Delete):
                if not event.isAutoRepeat():
                    action = {Qt.Key.Key_F1: "important", Qt.Key.Key_F4: "learned",
                              Qt.Key.Key_Delete: "trash"}[key]
                    self.request_selected_action(action)
                event.accept()
                return
            if key == Qt.Key.Key_F2:
                if not event.isAutoRepeat() and self.can_navigate_entries():
                    self.edit_from_f2()
                event.accept()
                return
            step = navigation_step(event)
            if step is not None:
                self.navigate_entries(step)
                event.accept()
                return
            if key == Qt.Key.Key_Space:
                current = self.currentIndex()
                row = current.data(Qt.ItemDataRole.UserRole)
                if (not event.isAutoRepeat() and row is not None
                        and self.selectionModel().isSelected(current)):
                    self.set_entry_revealed(row.entry.id, row.hidden)
                event.accept()
                return
        super().keyPressEvent(event)

    def reset_study_input(self):
        self.study_input.reset()
        self.viewport().update()

    def reset_mouse_target(self):
        self._mouse_moved = False
        self._last_mouse_position = QCursor.pos()

    def note_mouse_position(self, position):
        if position != self._last_mouse_position:
            self._last_mouse_position = position
            self._mouse_moved = True

    @property
    def hide_word_while_spelling(self):
        return self.spelling_hide_settings.mode == 'all'

    def set_hide_word_while_spelling(self, settings):
        if isinstance(settings, bool):
            settings = SpellingHideSettings.from_enabled(settings)
        if self.spelling_hide_settings != settings:
            self.spelling_hide_settings = settings
            self.reset_study_input()

    def spelling_hides_entry(self, entry_id):
        if (not self.study_mode or self.study_input.entry_id != entry_id
                or not self.study_input.position or entry_id in self.model().study_completed_ids):
            return False
        task = self.model().study_tasks.get(entry_id)
        return task is not None and self.spelling_hide_settings.hides(task.entry, task.stage)

    def skip_entry(self, entry_id, step=1):
        if not self.delegate.submit() or not self.can_navigate_entries():
            return
        self.reset_mouse_target()
        rows = self.model().rows
        pending = [row.entry.id for row in rows
                   if row.first and row.entry.id not in self.model().study_completed_ids]
        source = next((row for row in rows if row.first and row.entry.id == entry_id), None)
        if source is None or entry_id not in pending:
            return
        boundary = entry_id == pending[-1 if step > 0 else 0]
        if source.hidden:
            if self.study_mode and not boundary:
                # A right-click can skip a different word. Select only the
                # destination, so focus speech never plays a transient row.
                self.revealRequested.emit(entry_id, True)
            else:
                self.set_entry_revealed(entry_id, True)
            source = next((row for row in self.model().rows if row.first and row.entry.id == entry_id), None)
            if source is None or source.hidden:
                return
            if boundary:
                self.setFocus()
                return
        self.cancel_pending_copy()
        self.reset_study_input()
        if boundary and not self.search_active:
            self.entryCycleRestartRequested.emit()
        self.select_entry(pending[(pending.index(entry_id) + step) % len(pending)], scroll=True)
        self.setFocus()

    def _study_key(self, event):
        allowed = Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.KeypadModifier
        if event.modifiers() & ~allowed:
            return False
        key = event.key()
        text = event.text()
        controls = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space,
                    Qt.Key.Key_Backspace, Qt.Key.Key_Escape, Qt.Key.Key_Left, Qt.Key.Key_Right)
        if key not in controls and not text:
            return False
        # Function/navigation keys retain their existing handlers.
        if key not in controls and not all(character.isprintable() for character in text):
            return False
        if event.isAutoRepeat():
            return True
        current = self.currentIndex()
        row = current.data(Qt.ItemDataRole.UserRole)
        if (row is None or not self.selectionModel().isSelected(current)
                or not self.can_navigate_entries()):
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            return True
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            return True
        if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Escape):
            self.reset_study_input()
            return True
        completed = row.entry.id in self.model().study_completed_ids
        if row.hidden:
            if not completed and 0 <= key < 128 and matches_pos(chr(key), row.entry.senses):
                self.set_entry_revealed(row.entry.id, True)
        elif len(text) == 1:
            if completed:
                if text == " ":
                    self.set_entry_revealed(row.entry.id, False)
                return True
            result = self.study_input.feed(row.entry.id, row.entry.text, text)
            QToolTip.hideText()
            self.viewport().update()
            if result == "hide":
                self.set_entry_revealed(row.entry.id, False)
            elif result == "complete":
                self.actionRequested.emit(row.entry.id, "study")
        return True

    def inputMethodQuery(self, query):
        if query == Qt.InputMethodQuery.ImEnabled:
            # Also reject transient queries while the base focus/selection
            # handlers are updating WA_InputMethodEnabled.
            return False
        return super().inputMethodQuery(query)

    def inputMethodEvent(self, event):
        if self.study_mode and self.hasFocus() and self.delegate.editor is None:
            event.accept()
            return
        super().inputMethodEvent(event)

    def focusInEvent(self, event):
        self.reset_mouse_target()
        super().focusInEvent(event)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)

    def focusNextPrevChild(self, next):
        self.reset_mouse_target()
        return super().focusNextPrevChild(next)

    def focusOutEvent(self, event):
        self.reset_mouse_target()
        self.reset_study_input()
        self.cancel_drag()
        super().focusOutEvent(event)

    def _paint_drag_group(self, painter, group, top, columns):
        word_id, start, end, height = group
        selected = self.currentIndex().data(Qt.ItemDataRole.UserRole)
        for row in range(start, end + 1):
            row_height = self.rowHeight(row)
            if top + row_height >= 0 and top <= self.viewport().height():
                item = self.model().rows[row]
                for column in columns:
                    if item.hidden and column == 3:
                        continue
                    option = QStyleOptionViewItem()
                    self.initViewItemOption(option)
                    option.rect = QRect(self.columnViewportPosition(column), round(top),
                                        self.columnWidth(column) + (self.columnWidth(3) if item.hidden and column == 2 else 0),
                                        row_height)
                    if selected and selected.entry.id == item.entry.id:
                        option.state |= QStyle.StateFlag.State_Selected
                    self.delegate.paint(painter, option, self.model().index(row, column))
            top += row_height

    def _paint_drag(self):
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), QColor(WordGroupStyle.BACKGROUND))
        scroll = self.verticalScrollBar().value()
        all_columns = range(self.model().columnCount())
        for group in self._drag_static:
            self._paint_drag_group(painter, group, self.rowViewportPosition(group[1]), all_columns)
        columns = (2, 3) if self._sense_drag else all_columns
        if self._sense_drag:
            fixed_columns = (0, 1, *range(STUDY_STAGE_COLUMN, self.model().columnCount()))
            for group in self._drag_groups:
                self._paint_drag_group(painter, group, self.rowViewportPosition(group[1]), fixed_columns)
        for i, group in enumerate(self._drag_groups):
            if i != self._drag_source:
                self._paint_drag_group(painter, group, self._drag_positions[group[0]] - scroll, columns)
        source = self._drag_groups[self._drag_source]
        top = self._drag_point.y() - self._drag_grab_offset
        if self._drag_static or self._related_drag or self._sense_drag:
            base = self._drag_base - scroll
            top = max(base, min(top, base + sum(g[3] for g in self._drag_groups) - source[3]))
        self._paint_drag_group(painter, source, top, columns)

    def mouseDoubleClickEvent(self, event):
        self.cancel_pending_copy()
        self.cancel_drag()
        if event.button() != Qt.MouseButton.LeftButton:
            event.accept()
            return
        index = self.indexAt(event.position().toPoint())
        if index.isValid():
            row = index.data(Qt.ItemDataRole.UserRole)
            if row.entry.id == self._just_revealed[0] and time.monotonic() - self._just_revealed[1] < 0.5:
                event.accept()
                return
            if event.modifiers() & CTRL_KEY:
                event.accept()
                return
            if self.model().flags(index) & Qt.ItemFlag.ItemIsEditable:
                self._edit_pointer_field(index)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def _edit_pointer_field(self, index):
        """Right-click and double-click share validation and logical field lookup."""
        if not self.model().flags(index) & Qt.ItemFlag.ItemIsEditable:
            return
        row = index.data(Qt.ItemDataRole.UserRole)
        target = (row.entry.id, row.owner, row.sense, index.column())
        if self.delegate.editor is not None:
            if not self.delegate.submit():
                return
            target = self.delegate.target_after_removal(target)
            if target is None:
                return
        if self.edit_field(target) and isinstance(self.delegate.editor, PosPicker):
            self.delegate.editor.showPopup()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.MouseMove:
            self.note_mouse_position(event.globalPosition().toPoint())
            self._update_hover(point=event.position().toPoint())
            if event.buttons() == Qt.MouseButton.NoButton:
                self._follow_definition_hover(event.position().toPoint())
        elif event.type() == QEvent.Type.Leave:
            self._hovered_index = QPersistentModelIndex()
            self.viewport().update()
        if event.type() == QEvent.Type.ToolTip:
            self._follow_definition_hover(event.pos())
            index = self.indexAt(event.pos())
            if index.isValid():
                row = index.data(Qt.ItemDataRole.UserRole)
                text = ""
                if self.related_handle_hit(index, event.pos()):
                    text = related_drag_tooltip()
                elif index.column() == self.action_column and row.sense == 0:
                    labels = {"speak": speech_tooltip(row.owner, self.speak_shortcut),
                              "copy": copy_word_tooltip(),
                              "learned": learned_action_label(row.entry.learned),
                              "study": study_mark_tooltip(row.hidden),
                              "edit": EDIT_WORD_LABEL + (f" · {self.edit_word_shortcut}" if self.edit_word_shortcut else ""),
                              "trash": f"删除单词 · {DELETE_LABEL}",
                              "drag": "按住拖动改变单词排序" if self.reorder_enabled else "搜索时不可调整排序"}
                    for name, rect in self.action_rects(self.visualRect(index), row):
                        if rect.contains(event.pos()):
                            text = labels[name]
                elif index.column() == 0 and row.first:
                    important_label = ("取消重点" if row.entry.important else "设置为重点") + " · " + function_hint("F1")
                    if self.important_shortcut:
                        important_label += f" · {self.important_shortcut}"
                    text = ('' if self.study_mode else
                            tooltip_lines(important_label,
                                          mouse_action_hint("整词复制", "right")))
                elif row.hidden and index.column() in (2, 3):
                    if self.delegate.mask_hit(index, event.pos()):
                        text = reveal_tooltip(self.study_mode)
                elif index.column() == 1:
                    text = self.delegate.word_tooltip(index)
                    if text:
                        screen = QApplication.screenAt(event.globalPos()) or self.screen()
                        text = word_tooltip_markup(text, self.font(),
                                                   max(1, screen.availableGeometry().width() - 48))
                    if row.sense == 0:
                        text += tooltip_lines(mouse_action_hint("复制单词拼写", "left"),
                                              mouse_action_hint("编辑拼写和音标", "right"))
                elif self.delegate.pos_hit(index, event.pos()):
                    text = tooltip_lines("按住拖动改变释义排序", mouse_action_hint("编辑", "right"))
                elif index.column() == 3 and not row.hidden:
                    lines = ([mouse_action_hint("复制", "left")]
                             if self.delegate.copy_hit(index, event.pos()) else [])
                    lines.append(mouse_action_hint("编辑", "right", function_hint("F2")))
                    if not self.search_active:
                        lines.append(mouse_action_hint("隐藏释义", "left", "空格", modifier=CTRL_LABEL))
                    text = tooltip_lines(*lines)
                else:
                    text = index.data(Qt.ItemDataRole.ToolTipRole) or ""
                if text:
                    QToolTip.showText(event.globalPos(), text, self, QRect(), self.toolTipDuration())
                else:
                    QToolTip.hideText()
                return True
        return super().viewportEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_column_layout_timer"):
            self._column_layout_timer.start(0)
            self._row_resize_timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        self._column_layout_timer.start(0)
        self._row_resize_timer.start(0)

    def paintEvent(self, event):
        if self._drag_active:
            self._paint_drag()
            return
        super().paintEvent(event)
        if not self.model().rows:
            painter = QPainter(self.viewport())
            painter.setPen(QColor(MUTED))
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter,
                             self.empty_text if self.empty_text is not None else
                             "未找到匹配单词" if self.search_active else
                             "这里还没有单词\n在下方添加，开始积累你的单词本")
