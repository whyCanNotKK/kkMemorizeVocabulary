"""Translate application key roles and Qt PortableText into keyboard labels."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

from .domain import MACOS


CTRL_KEY = Qt.KeyboardModifier.ControlModifier
CTRL_LABEL = "⌘" if MACOS else "Ctrl"
NAV_LABEL = "⌥" if MACOS else "Alt"
DELETE_LABEL = "⌦（Fn+Delete）" if MACOS else "Del"
ARROWS = (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down)


def key_modifiers(key, modifiers):
    # Cocoa marks even the dedicated arrows as keypad keys. Keep Num+digits distinct.
    if key in ARROWS or key in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
        modifiers &= ~Qt.KeyboardModifier.KeypadModifier
    return modifiers


def display_shortcut(value):
    sequence = QKeySequence.fromString(value, QKeySequence.SequenceFormat.PortableText)
    return sequence.toString(QKeySequence.SequenceFormat.NativeText).replace("Return", "Enter")


def section_hint(collapsed):
    return f"{NAV_LABEL}+{'↑' if collapsed else '↓'}"


def function_hint(key):
    return f"{key}（可能需按住 Fn）" if MACOS else key
