"""Compact decimal-only settings input with validation at the end of editing."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QSpinBox


class SettingsNumber(QSpinBox):
    def __init__(self, minimum, maximum, value, parent=None):
        super().__init__(parent)
        self.setRange(minimum, maximum)
        self.setValue(value)
        self.setKeyboardTracking(False)
        self.setFixedWidth(30)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "QSpinBox { padding: 7px 0px; font-size: 11px; }"
            "QSpinBox::up-button, QSpinBox::down-button { width: 0px; height: 0px; }")

    def validate(self, text, position):
        filtered = ''.join(char for char in text if '0' <= char <= '9')
        cursor = sum('0' <= char <= '9' for char in text[:position])
        valid = bool(filtered) and self.minimum() <= self._number(filtered) <= self.maximum()
        state = QValidator.State.Acceptable if valid else QValidator.State.Intermediate
        return state, filtered, cursor

    def _number(self, text):
        digits = text.lstrip('0') or '0'
        # Avoid converting arbitrarily long pasted decimal strings to int.
        return self.maximum() + 1 if len(digits) > len(str(self.maximum())) else int(digits)

    def valueFromText(self, text):
        if not text:
            return self.value()
        return max(self.minimum(), min(self.maximum(), self._number(text)))

    def fixup(self, text):
        return str(self.valueFromText(text))
