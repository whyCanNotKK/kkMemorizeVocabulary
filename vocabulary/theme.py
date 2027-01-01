from functools import lru_cache
from html import escape
import math
import sys

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

from .domain import RELATED_SPEECH_KEYS
from .shortcut_keys import CTRL_LABEL, display_shortcut


BG = "#171b22"
PANEL = "#1e242d"
TEXT = "#e8edf4"
MUTED = "#96a1b1"
ACCENT = "#a4ddc5"
GOLD = "#efc578"

STYLESHEET = """
QWidget { color: #e8edf4; font-family: 'Microsoft YaHei UI', 'PingFang SC', 'Noto Sans CJK SC', sans-serif; font-size: 13px; qproperty-toolTipDuration: 5000; }
QMainWindow, QDialog { background: #171b22; }
QWidget#workspace { background: #171b22; }
QFrame#panel { background: #1e242d; border: none; border-radius: 0; }
QFrame#panel[section="bottom"] { border-top: 1px solid #36404e; }
QFrame#conflictCard { background: #1e242d; border: 1px solid #384352; border-radius: 12px; }
QFrame#conflictCard:hover, QFrame#conflictCard:focus { background: #25342f; border-color: #a4ddc5; }
QLabel#title { font-size: 24px; font-weight: 600; }
QLabel#muted { color: #96a1b1; font-size: 12px; }
QLabel#section { font-size: 14px; font-weight: 600; }
QLabel#notice { color: #a4ddc5; }
QLabel#posBadge { color: #bdc8d5; background: #293440; border: 1px solid #465463; border-radius: 5px; padding: 0; }
QFrame#floatingNotice { background: #2c3542; border: none; border-radius: 4px; }
QFrame#floatingNotice QLabel { color: #c9a4a7; background: transparent; border: none; }
QPushButton { background: #2a323f; border: 1px solid #384352; border-radius: 7px; padding: 7px 12px; }
QPushButton:hover { background: #364150; border-color: #738798; }
QPushButton:pressed { background: #202832; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus, QKeySequenceEdit:focus, QSpinBox:focus {
    border: 1px solid #a4ddc5;
}
QPushButton:disabled { color: #626d7c; border-color: #2d3540; background: #222933; }
QPushButton#primary { background: #a4ddc5; color: #152a23; border-color: #a4ddc5; font-weight: 600; }
QPushButton#primary:hover { background: #bcebd6; }
QPushButton#quiet { background: transparent; border-color: transparent; color: #aab7c5; padding: 5px 8px; }
QPushButton#quiet:hover { background: #303a47; }
QPushButton#quiet:focus { border-color: #a4ddc5; }
QRadioButton#speechTrigger { spacing: 0; padding-left: 5px; border: 1px solid transparent; border-radius: 7px; }
QRadioButton#speechTrigger:hover { background: #303a47; }
QRadioButton#speechTrigger:focus { border-color: #a4ddc5; }
QRadioButton#speechTrigger::indicator { width: 12px; height: 12px; border-radius: 8px; border: 2px solid #96a1b1; }
QRadioButton#speechTrigger::indicator:checked {
    border-color: #63dc91;
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0.55 #63dc91, stop:0.65 transparent);
}
QRadioButton#speechTrigger::indicator:disabled { border-color: #596576; }
QRadioButton#speechTrigger::indicator:checked:disabled {
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0.55 #748190, stop:0.65 transparent);
}
QPushButton[active="true"] { color: #a4ddc5; background: #2b3b39; border-color: #52796b; }
QPushButton#pageNumber { padding: 4px; }
QPushButton#pageNumber[active="false"] { background: transparent; border-color: transparent; }
QPushButton#pageNumber[active="true"], QPushButton#pageNumber[active="true"]:disabled {
    background: #a4ddc5; color: #152a23; border-color: #a4ddc5; font-weight: 600;
}
QLineEdit, QPlainTextEdit, QComboBox, QKeySequenceEdit, QSpinBox {
    background: #171d26; border: 1px solid #3c4654; border-radius: 7px; padding: 7px 9px;
    selection-background-color: #3b625b; selection-color: #ffffff;
}
QComboBox { padding-right: 20px; min-height: 20px; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { image: none; width: 0; }
QComboBox QAbstractItemView { background: #252e39; border: 1px solid #536476; selection-background-color: #3b625b; padding: 5px; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QTableView { background: #1e242d; alternate-background-color: #1e242d; border: none;
    gridline-color: #303945; selection-background-color: #2a3542; outline: none; }
QHeaderView::section { background: #1e242d; color: #96a1b1; border: none; border-bottom: 1px solid #36404e;
    padding: 11px 10px; font-size: 12px; text-align: left; }
QTableCornerButton::section { background: #1e242d; border: none; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #485362; border-radius: 4px; min-height: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: #485362; border-radius: 4px; min-width: 28px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
QToolTip { background: #303a47; color: #e8edf4; border: 1px solid #566779; padding: 7px; }
QLabel#autoMergeToolTip { background: #303a47; color: #e8edf4; border: 1px solid #566779; }
QFrame#wordBlock { border: none; background: transparent; }
QFrame#wordSeparator { border: none; background: #343e4a; }
QMessageBox { background: #1e242d; }
"""


def apply_theme(app):
    # The offscreen Windows plugin has no native font database.
    if app.platformName() == "offscreen":
        from pathlib import Path
        import os
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for filename in ("msyh.ttc", "segoeui.ttf"):
            if (fonts / filename).exists():
                QFontDatabase.addApplicationFont(str(fonts / filename))
    app.setStyle("Fusion")
    preferred_font = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"
    app.setFont(QFont(preferred_font, 10))
    app.setStyleSheet(STYLESHEET)


def draw_related_arrow(painter: QPainter, x, y):
    painter.save()
    painter.setPen(QPen(QColor("#7f8d9e"), 1.2))
    painter.drawLine(x, y, x, y + 7)
    painter.drawLine(x, y + 7, x + 7, y + 7)
    painter.drawLine(x + 4, y + 4, x + 7, y + 7)
    painter.restore()


def draw_symbol(p: QPainter, name: str, rect: QRectF, color: str):
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(rect.center())
    p.scale(rect.width() / 24, rect.height() / 24)
    p.setPen(QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    if name == "child_setting":
        p.drawPolyline(QPolygonF([QPointF(-7, -8), QPointF(-7, 4), QPointF(7, 4)]))
        p.drawPolyline(QPolygonF([QPointF(3, 0), QPointF(7, 4), QPointF(3, 8)]))
    elif name == "star":
        points = []
        for i in range(10):
            angle, radius = -math.pi / 2 + i * math.pi / 5, (9 if i % 2 == 0 else 4.1)
            points.append(QPointF(math.cos(angle) * radius, math.sin(angle) * radius))
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF(points))
    elif name in {"circle", "circle_check"}:
        p.drawEllipse(QRectF(-8, -8, 16, 16))
        if name == "circle_check":
            p.drawPolyline(QPolygonF([QPointF(-4, 0), QPointF(-1, 3), QPointF(4, -3)]))
    elif name in {"study_new_on", "study_new_off", "study_new_partial"}:
        p.setPen(QPen(QColor(MUTED), 1.5))
        p.drawRoundedRect(QRectF(-8, -6, 14, 14), 1, 1)
        if name == "study_new_partial":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(MUTED))
            p.drawRect(QRectF(-4, -2, 6, 6))
        if name == "study_new_on":
            p.setPen(QPen(QColor('#63dc91'), 3, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(QPolygonF([QPointF(-6, 0), QPointF(-1, 5), QPointF(10, -10)]))
    elif name == "plus_circle":
        p.drawEllipse(QRectF(-9, -9, 18, 18))
        p.drawLine(QPointF(-4, 0), QPointF(4, 0))
        p.drawLine(QPointF(0, -4), QPointF(0, 4))
    elif name == "minus":
        p.setPen(QPen(QColor(color), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(-7, 0), QPointF(7, 0))
    elif name == "trash":
        p.drawLine(QPointF(-8, -6), QPointF(8, -6))
        p.drawLine(QPointF(-3, -9), QPointF(3, -9))
        p.drawPolyline(QPolygonF([QPointF(-6, -6), QPointF(-5, 8), QPointF(5, 8), QPointF(6, -6)]))
        p.drawLine(QPointF(-2, -2), QPointF(-2, 5))
        p.drawLine(QPointF(2, -2), QPointF(2, 5))
    elif name == "speak":
        p.drawPolygon(QPolygonF([QPointF(-10, -3), QPointF(-6, -3), QPointF(-1, -8),
                                 QPointF(-1, 8), QPointF(-6, 3), QPointF(-10, 3)]))
        for radius in (5, 9):
            p.drawArc(QRectF(-radius, -radius, 2 * radius, 2 * radius), -50 * 16, 100 * 16)
    elif name == "copy":
        p.drawRoundedRect(QRectF(-3, -4, 11, 13), 1.5, 1.5)
        p.drawPolyline(QPolygonF([QPointF(-6, 5), QPointF(-8, 5), QPointF(-8, -9),
                                  QPointF(4, -9), QPointF(4, -7)]))
    elif name in {"mouse_left", "mouse_right"}:
        body = QPainterPath()
        body.addRoundedRect(QRectF(-8, -11, 16, 22), 6, 6)
        p.save()
        p.setClipPath(body, Qt.ClipOperation.IntersectClip)
        p.fillRect(QRectF(-8 if name == "mouse_left" else 0, -11, 8, 9), QColor(ACCENT))
        p.restore()
        p.drawPath(body)
        p.drawLine(QPointF(-8, -2), QPointF(8, -2))
        p.drawLine(QPointF(0, -11), QPointF(0, -2))
    elif name == "enter_key":
        p.drawRoundedRect(QRectF(-11, -9, 22, 18), 3, 3)
        p.drawPolyline(QPolygonF([QPointF(5, -4), QPointF(5, 2), QPointF(-5, 2)]))
        p.drawPolyline(QPolygonF([QPointF(-2, -1), QPointF(-5, 2), QPointF(-2, 5)]))
    elif name == "edit":
        p.drawPolygon(QPolygonF([QPointF(-7, 7), QPointF(-5, 1), QPointF(5, -9),
                                QPointF(9, -5), QPointF(-1, 5)]))
        p.drawLine(QPointF(3, -7), QPointF(7, -3))
    elif name == "search":
        p.drawEllipse(QRectF(-8, -8, 12, 12))
        p.drawLine(QPointF(2, 2), QPointF(8, 8))
    elif name == "drag":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        for x in (-3, 3):
            for y in (-6, 0, 6):
                p.drawEllipse(QPointF(x, y), 1.4, 1.4)
    elif name == "eye":
        p.drawPolygon(QPolygonF([QPointF(-10, 0), QPointF(-5, -6), QPointF(5, -6),
                                QPointF(10, 0), QPointF(5, 6), QPointF(-5, 6)]))
        p.drawEllipse(QRectF(-3, -3, 6, 6))
    elif name == "eye_closed":
        lid = QPainterPath(QPointF(-10, -2))
        lid.cubicTo(QPointF(-5, 5), QPointF(5, 5), QPointF(10, -2))
        p.drawPath(lid)
        for x, y, tip_x, tip_y in ((-7, 1, -9, 5), (0, 3, 0, 8), (7, 1, 9, 5)):
            p.drawLine(QPointF(x, y), QPointF(tip_x, tip_y))
    elif name == "sun":
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(-4, -4, 8, 8))
        for i in range(8):
            angle = i * math.pi / 4
            p.drawLine(QPointF(7 * math.cos(angle), 7 * math.sin(angle)),
                       QPointF(10 * math.cos(angle), 10 * math.sin(angle)))
    elif name == "moon":
        disk, cutout = QPainterPath(), QPainterPath()
        disk.addEllipse(QRectF(-8, -8, 16, 16))
        cutout.addEllipse(QRectF(-2, -10, 15, 15))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawPath(disk.subtracted(cutout))
    elif name == "sparkle":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(0, -10), QPointF(2, -2), QPointF(10, 0),
                                QPointF(2, 2), QPointF(0, 10), QPointF(-2, 2),
                                QPointF(-10, 0), QPointF(-2, -2)]))
    elif name == "task_cross":
        p.drawLine(QPointF(-6, -6), QPointF(6, 6))
        p.drawLine(QPointF(-6, 6), QPointF(6, -6))
    elif name == "task_check":
        p.drawPolyline(QPolygonF([QPointF(-8, 0), QPointF(-2, 6), QPointF(8, -6)]))
    elif name == "task_forward":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        for x in (-9, 0):
            p.drawPolygon(QPolygonF([QPointF(x, -7), QPointF(x + 9, 0), QPointF(x, 7)]))
    elif name == "stopwatch":
        p.drawEllipse(QRectF(-8, -6, 16, 16))
        p.drawLine(QPointF(-3, -10), QPointF(3, -10))
        p.drawLine(QPointF(0, -10), QPointF(0, -6))
        p.drawLine(QPointF(6, -4), QPointF(8, -6))
        p.drawLine(QPointF(7, -7), QPointF(9, -5))
        p.drawLine(QPointF(0, 2), QPointF(0, -3))
    elif name == "play":
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(-5, -8), QPointF(8, 0), QPointF(-5, 8)]))
    elif name == "pause":
        p.setPen(QPen(QColor(color), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(-4, -7), QPointF(-4, 7))
        p.drawLine(QPointF(4, -7), QPointF(4, 7))
    elif name == "refresh":
        p.drawArc(QRectF(-8, -8, 16, 16), 45 * 16, 285 * 16)
        p.drawPolyline(QPolygonF([QPointF(1, -7), QPointF(6, -7), QPointF(6, -12)]))
    elif name == "shuffle":
        for direction in (-1, 1):
            p.drawPolyline(QPolygonF([QPointF(-9, -6 * direction), QPointF(-5, -6 * direction),
                                      QPointF(5, 6 * direction), QPointF(10, 6 * direction)]))
            p.drawPolyline(QPolygonF([QPointF(7, 6 * direction - 3), QPointF(10, 6 * direction),
                                      QPointF(7, 6 * direction + 3)]))
    elif name in {"chevron_down", "chevron_up"}:
        direction = 1 if name == "chevron_down" else -1
        p.setPen(QPen(QColor(color), 2.5, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(-8, -4 * direction), QPointF(0, 4 * direction),
                                 QPointF(8, -4 * direction)]))
    elif name == "settings":
        p.drawEllipse(QRectF(-7, -7, 14, 14))
        p.drawEllipse(QRectF(-2.5, -2.5, 5, 5))
        for i in range(8):
            angle = i * math.pi / 4
            p.drawLine(QPointF(8 * math.cos(angle), 8 * math.sin(angle)),
                       QPointF(10 * math.cos(angle), 10 * math.sin(angle)))
    elif name == "book":
        p.drawRoundedRect(QRectF(-9, -9, 18, 18), 2, 2)
        p.drawLine(QPointF(-3, -9), QPointF(-3, 9))
        p.drawLine(QPointF(1, -3), QPointF(5, -3))
        p.drawLine(QPointF(1, 1), QPointF(5, 1))
    elif name in {"import", "export"}:
        p.drawPolyline(QPolygonF([QPointF(-8, 3), QPointF(-8, 8), QPointF(8, 8), QPointF(8, 3)]))
        if name == "import":
            p.drawLine(QPointF(0, -9), QPointF(0, 3))
            p.drawPolyline(QPolygonF([QPointF(-4, -1), QPointF(0, 3), QPointF(4, -1)]))
        else:
            p.drawLine(QPointF(0, 3), QPointF(0, -9))
            p.drawPolyline(QPolygonF([QPointF(-4, -5), QPointF(0, -9), QPointF(4, -5)]))
    p.restore()


@lru_cache(maxsize=64)
def icon(name: str, color: str = MUTED, disabled_color: str | None = None) -> QIcon:
    wide = name in {"chevron_down", "chevron_up"}

    def render(ink):
        pixmap = QPixmap(80 if wide else 48, 48)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        draw_symbol(p, name, QRectF(4, -12, 72, 72) if wide else QRectF(4, 4, 40, 40), ink)
        p.end()
        pixmap.setDevicePixelRatio(2)
        return pixmap

    result = QIcon(render(color))
    if disabled_color is not None:
        result.addPixmap(render(disabled_color), QIcon.Mode.Disabled)
    return result


@lru_cache(maxsize=8)
def _tooltip_icon_url(name: str) -> str:
    image = QByteArray()
    buffer = QBuffer(image)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    icon(name, TEXT).pixmap(18, 18).save(buffer, "PNG")
    buffer.close()
    encoded = bytes(image.toBase64()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _tooltip_icon(icon_name: str, alt: str) -> str:
    # In Qt rich text, middle places these padded icons below the text's visible center.
    # Align the image box to the line top so the drawn icon centers on the glyphs.
    return (f'<img width="18" height="18" style="vertical-align:top" alt="{alt}" '
            f'src="{_tooltip_icon_url(icon_name)}"/>')


def _tooltip_with_icon(text: str, icon_name: str, *, alt: str, suffix: str = "") -> str:
    return (f'<p style="white-space:nowrap; margin:0">{text}'
            f'{_tooltip_icon(icon_name, alt)}{suffix}</p>')


def tooltip_lines(*lines: str) -> str:
    return ''.join(f'<p style="white-space:nowrap; margin:0">{line}</p>' for line in lines)


def mouse_action_hint(label: str, button: str, shortcut: str = "", *, modifier: str = "") -> str:
    prefix = f'{escape(modifier)} + ' if modifier else ''
    hint = f'{escape(label)} · {prefix}{_tooltip_icon("mouse_" + button, "鼠标左键" if button == "left" else "鼠标右键")}'
    return hint + (f' · {escape(shortcut)}' if shortcut else '')


def mouse_action_prefix(label: str, button: str) -> str:
    """Inline action with the existing mouse icon before escaped plain text."""
    return f'{_tooltip_icon("mouse_" + button, "鼠标左键" if button == "left" else "鼠标右键")} {escape(label)}'


def related_drag_tooltip() -> str:
    return tooltip_lines("按住拖动改变关联词排序", mouse_action_hint("整词复制", "right"))


def reveal_tooltip(study: bool = False) -> str:
    return tooltip_lines(f'查看释义和关联词 · {_tooltip_icon("mouse_left", "鼠标左键")} · '
                         f'{_tooltip_icon("mouse_right", "鼠标右键")} · '
                         f'{"输入词性" if study else "空格"}')


def speech_tooltip(owner, main_shortcut):
    if owner < 0:
        return "朗读主词" + (f" · {main_shortcut}" if main_shortcut else "")
    if owner >= len(RELATED_SPEECH_KEYS):
        return "朗读关联词"
    key = display_shortcut(RELATED_SPEECH_KEYS[owner])
    return f"朗读关联词 · {key}"


def copy_word_tooltip() -> str:
    return _tooltip_with_icon(f"整词复制 · {CTRL_LABEL}+1-9 · ", "mouse_right",
                              alt="鼠标右键", suffix="单词区域空白处")


def study_mark_tooltip(hidden=False) -> str:
    first = ('记下（需先展示释义）' if hidden else
             '记下 · [单词拼写]')
    skip = '查看释义并跳过' if hidden else '跳过'
    return (f'<p style="white-space:nowrap; margin:0">{first}</p>'
            f'<p style="white-space:nowrap; margin:0">{skip} · '
            f'{_tooltip_icon("mouse_right", "鼠标右键")} · {_tooltip_icon("enter_key", "回车")}</p>')

