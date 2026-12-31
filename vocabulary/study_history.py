"""Read-only history projection; missing periods are UI rows, never database rows."""
from datetime import date, datetime, timedelta
from math import ceil

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPen
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHeaderView,
                              QLabel, QStyledItemDelegate, QTableView, QVBoxLayout, QWidget)

from .learning import StudyContext, format_study_duration_parts
from .theme import ACCENT, GOLD, MUTED, icon
from .widgets import button
from .shortcut_keys import section_hint


TIMING_PARTS_ROLE = Qt.ItemDataRole.UserRole
TIMING_DIGITS_ROLE = Qt.ItemDataRole.UserRole + 1
INTERVAL_COLUMN, TOTAL_COLUMN, DURATION_COLUMN, EFFICIENCY_COLUMN, REVIEW_COLUMN, NEW_COLUMN, STATUS_COLUMN = range(4, 11)
TIMING_COLUMNS = (TOTAL_COLUMN, DURATION_COLUMN, EFFICIENCY_COLUMN)


def _memory_intervals(records):
    intervals = {}
    previous_end = None
    for period, record in sorted(records.items()):
        if previous_end is not None:
            gap = datetime.fromisoformat(record.started_at) - previous_end
            if gap >= timedelta(0):
                intervals[period] = (gap + timedelta(minutes=30)) // timedelta(hours=1)
        if record.status and record.ended_at is not None:
            previous_end = datetime.fromisoformat(record.ended_at)
    return intervals


class HistoryModel(QAbstractTableModel):
    HEADERS = ('日期', '时段', '开始时间', '结束时间', '记忆间隔',
               '总时长', '有效用时', '效率', '复习词', '新词', '状态')
    PERIODS = (('sun', GOLD, '上午'), ('moon', '#a5baf3', '下午'))
    STATUS = {
        'missing': ('task_cross', MUTED, '未完成', '完全没背单词'),
        'completed': ('task_check', ACCENT, '已完成', '已完成'),
        'unfinished': ('task_cross', '#ef929a', '未完成', '历史任务未完成'),
        'current': ('task_forward', GOLD, '进行中', '当前任务未完成'),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.records = {}
        self.intervals = {}
        self.timing_digits = {column: 3 for column in TIMING_COLUMNS}
        self.today = StudyContext.now()
        self.current_context = self.today
        self.first = self.last = self.today.day

    def load(self, records, today, current_context=None):
        by_period = {}
        for record in records:
            period = (record.task_date, record.afternoon)
            previous = self.records.get(period)
            # Reuse unchanged records and their cached time calculations.
            by_period[period] = previous if previous == record else record
        intervals = _memory_intervals(by_period) if by_period != self.records else self.intervals
        timing_digits = {column: 3 for column in TIMING_COLUMNS}
        for record in by_period.values():
            total, _ = record.timing
            timing_digits[TOTAL_COLUMN] = max(timing_digits[TOTAL_COLUMN], len(str(total or 0)))
            timing_digits[DURATION_COLUMN] = max(timing_digits[DURATION_COLUMN],
                                                len(str(record.duration_seconds // 60)))
        dates = [date.fromisoformat(day) for day, _ in by_period]
        self.beginResetModel()
        self.records = by_period
        self.intervals = intervals
        self.timing_digits = timing_digits
        self.today = today
        self.current_context = current_context or today
        self.first = min([today.day, *dates])
        self.last = today.day
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else ((self.last - self.first).days + 1) * 2 - int(not self.today.afternoon)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def period(self, row):
        return self.first + timedelta(days=row // 2), row % 2

    def task_status(self, day, afternoon, record):
        if record is None:
            return 'missing'
        if record.status:
            return 'completed'
        if day == self.current_context.day and afternoon == self.current_context.afternoon:
            return 'current'
        return 'unfinished'

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        day, afternoon = self.period(index.row())
        period = (day.isoformat(), afternoon)
        record = self.records.get(period)
        if index.column() in (1, STATUS_COLUMN):
            if index.column() == 1:
                name, color, tooltip = self.PERIODS[afternoon]
                accessible_text = tooltip
            else:
                name, color, tooltip, accessible_text = self.STATUS[self.task_status(day, afternoon, record)]
            if role == Qt.ItemDataRole.DecorationRole:
                return icon(name, color)
            if role == Qt.ItemDataRole.ToolTipRole:
                return tooltip
            if role == Qt.ItemDataRole.AccessibleTextRole:
                return accessible_text
        if role == Qt.ItemDataRole.BackgroundRole:
            return QColor('#1e242d' if (self.last - day).days % 2 == 0 else '#222b35')
        if role == Qt.ItemDataRole.ForegroundRole:
            return QColor(MUTED)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        if role == Qt.ItemDataRole.ToolTipRole and index.column() == 0:
            return '周' + '一二三四五六日'[day.weekday()]
        if index.column() in (2, 3) and record:
            value = record.started_at if index.column() == 2 else record.ended_at
            if value is not None:
                instant = datetime.fromisoformat(value)
                marker = None
                if instant.date() == day + timedelta(days=1) and instant.hour < 5:
                    marker = '次日凌晨'
                elif (index.column() == 3 and not afternoon
                      and (instant.date() > day or (instant.date() == day and instant.hour >= 15))):
                    marker = '上午任务跨时段完成'
                if marker:
                    if role == Qt.ItemDataRole.DecorationRole:
                        return icon('sparkle', '#e8edf4')
                    if role == Qt.ItemDataRole.ToolTipRole:
                        return marker
        if role == TIMING_DIGITS_ROLE and index.column() in TIMING_COLUMNS:
            return self.timing_digits[index.column()]
        if (record is not None and index.column() in TIMING_COLUMNS
                and role in (TIMING_PARTS_ROLE, Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole)):
            return self.timing_data(record, index.column(), role)
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if index.column() == 0:
            return day.isoformat() if not afternoon else ''
        if index.column() in (1, STATUS_COLUMN):
            return ''
        if record is None:
            return '—'
        if index.column() in (2, 3):
            value = record.started_at if index.column() == 2 else record.ended_at
            if value is None:
                return '—'
            instant = datetime.fromisoformat(value)
            return f'{instant.hour:02d}：{instant.minute:02d}'
        if index.column() == INTERVAL_COLUMN:
            hours = self.intervals.get(period)
            return f'{hours} h' if hours is not None else '—'
        if index.column() == REVIEW_COLUMN:
            return f'{record.review_done} / {record.review_total}'
        return f'{record.new_done} / {record.new_total}'

    @staticmethod
    def timing_data(record, column, role):
        if column == DURATION_COLUMN:
            parts = (('m', record.duration_seconds // 60),)
        else:
            total, efficiency = record.timing
            if column == TOTAL_COLUMN:
                parts = (('m', total),) if total is not None else ()
            else:
                parts = (('%', efficiency),) if efficiency is not None else ()
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == EFFICIENCY_COLUMN or not parts or parts[0][1] < 60:
                return None
            hours, minutes = divmod(parts[0][1], 60)
            return f'{hours} h {minutes} m'
        if role == TIMING_PARTS_ROLE:
            return parts or None
        if not parts:
            return '—'
        if column == EFFICIENCY_COLUMN:
            return f'{efficiency}%'
        return format_study_duration_parts(parts)


class HistoryDelegate(QStyledItemDelegate):
    def _paint_timing(self, painter, option, index, parts):
        metrics = QFontMetricsF(option.font, painter.device())
        number_font = QFont(option.font)
        number_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.5)
        number_metrics = QFontMetricsF(number_font, painter.device())
        percent = index.column() == EFFICIENCY_COLUMN
        digits = index.data(TIMING_DIGITS_ROLE)
        minimum = ceil(max(number_metrics.horizontalAdvance(char * digits) for char in '0123456789'))
        gap = 0 if percent else ceil(metrics.horizontalAdvance(' '))
        units = ('%',) if percent else ('m',)
        unit_width = ceil(max(metrics.horizontalAdvance(unit) for unit in units))
        fixed_width = len(parts) * (unit_width + gap) + (len(parts) - 1) * (minimum + gap)
        area = option.rect.adjusted(4, 0, -4, 0)
        first_width = max(minimum, ceil(number_metrics.horizontalAdvance(str(parts[0][1]))))
        first_width = min(first_width, area.width() - fixed_width)
        if first_width < minimum:
            super().paint(painter, option, index)
            return

        x = area.x() + (area.width() - fixed_width - first_width) // 2
        for i, (unit, number) in enumerate(parts):
            number_width = first_width if i == 0 else minimum
            unit_x = x + number_width + gap
            value = str(number)
            if number_metrics.horizontalAdvance(value) > number_width:
                value = number_metrics.elidedText(value, Qt.TextElideMode.ElideRight, number_width)
            painter.setFont(number_font)
            painter.drawText(QRect(x, area.y(), number_width, area.height()),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, value)
            painter.setFont(option.font)
            painter.drawText(QRect(unit_x, area.y(), unit_width, area.height()),
                             Qt.AlignmentFlag.AlignCenter, unit)
            x = unit_x + unit_width + gap

    def _paint_number_pair(self, painter, option, index, text):
        clock = index.column() in (2, 3)
        separator = '：' if clock else ' / '
        left, _, right = text.partition(separator)
        prefix, space, left = left.rpartition(' ')
        prefix += space
        metrics = QFontMetricsF(option.font, painter.device())
        separator_font = option.font
        separator_metrics = metrics
        if clock:
            separator_font = QFont(option.font)
            if separator_font.pixelSize() > 0:
                separator_font.setPixelSize(separator_font.pixelSize() + 2)
            else:
                separator_font.setPointSizeF(separator_font.pointSizeF() + 1.5)
            separator_metrics = QFontMetricsF(separator_font, painter.device())
        digits = 2 if clock else 3
        minimum = ceil(max(metrics.horizontalAdvance(char * digits) for char in '0123456789'))
        prefix_width = ceil(metrics.horizontalAdvance(prefix))
        separator_width = ceil(separator_metrics.horizontalAdvance(separator))
        area = option.rect.adjusted(4, 0, -4, 0)
        number_width = max(minimum, ceil(metrics.horizontalAdvance(left)), ceil(metrics.horizontalAdvance(right)))
        number_width = min(number_width, (area.width() - prefix_width - separator_width) // 2)
        if number_width < minimum:
            super().paint(painter, option, index)
            return

        width = prefix_width + 2 * number_width + separator_width
        x = area.x() + (area.width() - width) // 2
        y, height = area.y(), area.height()
        if prefix:
            painter.drawText(QRect(x, y, prefix_width, height),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, prefix)
        x += prefix_width
        painter.drawText(QRect(x, y, number_width, height),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(left, Qt.TextElideMode.ElideRight, number_width))
        x += number_width
        marker_rect = QRect(x, y, separator_width, height)
        if clock:
            # YaHei's full-width colon has most of its blank space on the right.
            ink = separator_metrics.tightBoundingRect(separator)
            marker_rect.translate(round((separator_width - ink.width()) / 2 - ink.x()), 0)
        painter.setFont(separator_font)
        painter.drawText(marker_rect, Qt.AlignmentFlag.AlignCenter, separator.strip())
        painter.setFont(option.font)
        x += separator_width
        painter.drawText(QRect(x, y, number_width, height),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(right, Qt.TextElideMode.ElideRight, number_width))

    def paint(self, painter, option, index):
        column = index.column()
        parts = index.data(TIMING_PARTS_ROLE) if column in TIMING_COLUMNS else None
        pair = index.data() if column in (2, 3, REVIEW_COLUMN, NEW_COLUMN) else None
        if column in (1, STATUS_COLUMN):
            painter.fillRect(option.rect, index.data(Qt.ItemDataRole.BackgroundRole))
            target = QRect(0, 0, 20, 20)
            target.moveCenter(option.rect.center())
            index.data(Qt.ItemDataRole.DecorationRole).paint(painter, target)
        elif parts or (pair and pair != '—'):
            painter.save()
            painter.fillRect(option.rect, index.data(Qt.ItemDataRole.BackgroundRole))
            painter.setClipRect(option.rect, Qt.ClipOperation.IntersectClip)
            painter.setFont(option.font)
            painter.setPen(index.data(Qt.ItemDataRole.ForegroundRole))
            if parts:
                self._paint_timing(painter, option, index, parts)
            else:
                self._paint_number_pair(painter, option, index, pair)
                if column in (2, 3) and index.data(Qt.ItemDataRole.DecorationRole):
                    marker = QRect(0, 0, 14, 14)
                    marker.moveCenter(option.rect.center())
                    marker.moveRight(option.rect.right() - 8)
                    index.data(Qt.ItemDataRole.DecorationRole).paint(painter, marker)
            painter.restore()
        else:
            super().paint(painter, option, index)
        # The merged date cell and the last period share a day-bottom separator.
        model, row = index.model(), index.row()
        if (index.column() == 0 or row + 1 == model.rowCount()
                or model.period(row)[0] != model.period(row + 1)[0]):
            painter.save()
            painter.setPen(QPen(QColor('#36404e')))
            painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
            painter.restore()


class StudyHistoryPanel(QFrame):
    def __init__(self, repository, timer, parent=None):
        super().__init__(parent)
        self.repository = repository
        self.timer = timer
        self.collapsed = True
        self.setObjectName('panel')
        self.setProperty('section', 'bottom')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 12)
        layout.setSpacing(8)
        header = QWidget()
        header.setFixedHeight(32)
        header_layout = QGridLayout(header)
        header_layout.setContentsMargins(12, 0, 12, 0)
        self.title = QLabel('背单词记录')
        self.title.setObjectName('section')
        header_layout.addWidget(self.title, 0, 0, Qt.AlignmentFlag.AlignLeft)
        self.collapse_button = button('', quiet=True)
        self.collapse_button.setFixedSize(72, 32)
        self.collapse_button.setIconSize(QSize(40, 26))
        self.collapse_button.setCheckable(True)
        self.collapse_button.clicked.connect(self.set_collapsed)
        header_layout.addWidget(self.collapse_button, 0, 1, Qt.AlignmentFlag.AlignCenter)
        header_layout.setColumnStretch(0, 1)
        header_layout.setColumnStretch(2, 1)
        header_layout.setColumnMinimumWidth(2, self.title.sizeHint().width())
        self.total_count = QLabel()
        self.total_count.setTextFormat(Qt.TextFormat.RichText)
        self.total_count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.total_count.setToolTip('合计包括已经背完的和正在背的；彻底完成指第15阶段上下午均已完成')
        header_layout.addWidget(self.total_count, 0, 2, Qt.AlignmentFlag.AlignRight)
        self.update_total_count(0, 0)
        layout.addWidget(header)
        self.model = HistoryModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.model.modelReset.connect(self.update_date_spans)
        self.table.setIconSize(QSize(20, 20))
        self.table.setItemDelegate(HistoryDelegate(self.table))
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setSortingEnabled(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionsClickable(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.ensurePolished()
        metrics = QFontMetricsF(self.table.font(), self.table)
        timing_width = ceil(max(metrics.horizontalAdvance(char * 3 + ' m')
                                for char in '0123456789')) + 8
        timing_width = max(timing_width, ceil(metrics.horizontalAdvance('有效用时')) + 16)
        # Include room for the larger colon and the cell's side padding.
        time_width = ceil(metrics.horizontalAdvance('88-88 88：88')) + 20
        interval_width = ceil(metrics.horizontalAdvance(HistoryModel.HEADERS[INTERVAL_COLUMN])) + 25
        efficiency_width = ceil(max(metrics.horizontalAdvance(label) for label in ('效率', '100%'))) + 55
        count_width = ceil(max(metrics.horizontalAdvance(char * 3 + ' / ' + char * 3)
                               for char in '0123456789')) + 40
        self._fixed_column_widths = {
            column: max(timing_width, width) for column, width in ((0, 105), (1, 53), (STATUS_COLUMN, 60))
        }
        self._column_weights = {
            2: max(timing_width, time_width), 3: max(timing_width, time_width),
            INTERVAL_COLUMN: max(timing_width, interval_width),
            EFFICIENCY_COLUMN: max(timing_width, efficiency_width),
            REVIEW_COLUMN: max(timing_width, count_width), NEW_COLUMN: max(timing_width, count_width),
        }
        # Capture the current default-window layout before making every data column proportional.
        baseline_width = self.window().width() - 2 * self.table.frameWidth()
        duration_width = max(timing_width, (baseline_width - sum(self._fixed_column_widths.values())
                                           - sum(self._column_weights.values())) / 2)
        self._column_weights[TOTAL_COLUMN] = duration_width
        self._column_weights[DURATION_COLUMN] = duration_width
        self.table.horizontalHeader().setMinimumSectionSize(1)
        for column, width in self._fixed_column_widths.items():
            self.table.setColumnWidth(column, width)
        self._column_resize_timer = QTimer(self)
        self._column_resize_timer.setSingleShot(True)
        self._column_resize_timer.timeout.connect(self.resize_columns)
        self.table.viewport().installEventFilter(self)
        layout.addWidget(self.table)
        self.timer.changed.connect(self.refresh)
        self._live = QTimer(self)
        self._live.setInterval(1000)
        self._live.timeout.connect(self.update_live)
        self.set_collapsed(True)

    def eventFilter(self, source, event):
        if source is self.table.viewport() and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._column_resize_timer.start(0)
        return super().eventFilter(source, event)

    def resize_columns(self):
        available = max(len(self._column_weights),
                        self.table.viewport().width() - sum(self._fixed_column_widths.values()))
        total_weight = sum(self._column_weights.values())
        cumulative = 0
        previous_edge = 0
        for column, weight in sorted(self._column_weights.items()):
            cumulative += weight
            edge = round(available * cumulative / total_weight)
            self.table.setColumnWidth(column, max(1, edge - previous_edge))
            previous_edge = edge

    def update_date_spans(self):
        self.table.clearSpans()
        row = 0
        while row < self.model.rowCount():
            day, _ = self.model.period(row)
            end = row + 1
            while end < self.model.rowCount() and self.model.period(end)[0] == day:
                end += 1
            if end - row > 1:
                self.table.setSpan(row, 0, end - row, 1)
            row = end

    def set_collapsed(self, collapsed):
        self.collapsed = collapsed
        self.table.setVisible(not collapsed)
        self.collapse_button.setChecked(collapsed)
        self.collapse_button.setIcon(icon('chevron_up' if collapsed else 'chevron_down'))
        label = f'{"展开" if collapsed else "收起"}背单词记录区域'
        self.collapse_button.setToolTip(f'{label} · {section_hint(collapsed)}')
        self.collapse_button.setAccessibleName(label)
        self.refresh(scroll_to_latest=not collapsed)
        if not collapsed:
            if self.isVisible():
                self._live.start()
        else:
            self._live.stop()
        self.update_height()

    def update_height(self):
        height = 56
        if not self.collapsed:
            height += 8 + self.table.horizontalHeader().sizeHint().height() + min(6, self.model.rowCount()) * 34
            parent = self.parentWidget()
            if parent is not None:
                height = min(height, parent.height() // 2)
        self.setFixedHeight(height)

    def update_total_count(self, count, completed):
        self.total_count.setText(f'<span style="color:{MUTED}">合计 </span>'
                                 f'<span style="color:{ACCENT};font-size:22px;font-weight:700">{count}</span>'
                                 f'<span style="color:{MUTED}"> 个单词，彻底完成 </span>'
                                 f'<span style="color:#4BEDFC;font-size:22px;font-weight:700">{completed}</span>'
                                 f'<span style="color:{MUTED}"> 个单词</span>')
        self.total_count.setAccessibleName(f'合计 {count} 个单词，彻底完成 {completed} 个单词')

    def refresh(self, *, scroll_to_latest=False):
        if not self.isVisible():
            return
        bar = self.table.verticalScrollBar()
        position = bar.value()
        at_bottom = position == bar.maximum()
        previous_rows = self.model.rowCount()
        try:
            self.update_total_count(self.repository.study_participant_count(),
                                    self.repository.study_completed_count())
            if self.collapsed:
                return
            self.model.load(self.repository.study_task_histories(), StudyContext.now(), self.timer.context)
        except Exception as error:
            self.timer.error.emit(str(error))
            return
        self.update_height()
        if scroll_to_latest or (at_bottom and self.model.rowCount() > previous_rows):
            # Wait for Qt to lay out the expanded table and update the scroll range.
            QTimer.singleShot(0, self.table.scrollToBottom)
        else:
            bar.setValue(position)

    def update_live(self):
        if self.model.today != StudyContext.now():
            self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh(scroll_to_latest=True)
        if not self.collapsed:
            self._live.start()

    def hideEvent(self, event):
        self._live.stop()
        super().hideEvent(event)
