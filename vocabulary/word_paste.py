"""Share Ctrl+V recognition between the form and inline text editors."""
from copy import deepcopy
import sys

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QApplication

from .domain import ValidationError
from .related_links import name
from .word_clipboard import decode, encode


class WordClipboard(QObject):
    """Keep a local batch only while the clipboard carries our latest write."""

    changed = Signal(str)

    def __init__(self, parent, *, continuous=True):
        super().__init__(parent)
        self.clipboard = QApplication.clipboard()
        self._continuous = continuous
        self._source = None
        self._content = None
        self._writing = False
        self._words = {}
        self.clipboard.dataChanged.connect(self._source_changed)

    def _source_changed(self):
        if not self._writing:
            self._check_source()

    def _check_source(self):
        if self._source is not None and (self.clipboard.mimeData() is not self._source
                                         or self.clipboard.text() != self._content):
            self._clear_batch()

    def _clear_batch(self):
        self._source = None
        self._content = None
        self._words.clear()
        self.changed.emit('')

    @property
    def has_batch(self):
        return bool(self._words)

    def clear_copied_words(self):
        # A queued shortcut must never erase a newer copy from another source.
        self._check_source()
        if self._words:
            self.clipboard.clear()
            self._check_source()

    def set_continuous(self, enabled):
        self._continuous = enabled
        if not enabled:
            self._clear_batch()

    def copy(self, word):
        content = encode(word)
        self._check_source()
        # Let Qt own the MIME object. A new copy creates a new object even
        # when its text equals the previous one.
        self._writing = True
        try:
            self.clipboard.setText(content)
        finally:
            self._writing = False
        if self.clipboard.text() != content:
            self._check_source()
            return False
        if not self._continuous:
            return True
        snapshot = decode(content)
        self._source = self.clipboard.mimeData()
        self._content = content
        key = name(snapshot.text)
        self._words.pop(key, None)
        self._words[key] = snapshot
        self.changed.emit(' · '.join(item.text for item in self._words.values()))
        return True

    def paste(self, apply):
        self._check_source()
        if self._words:
            # Editors can change senses in place. Keep the batch reusable.
            apply(deepcopy(list(self._words.values())))
        else:
            # Single-word mode and copies from other instances use the v1 text.
            word = decode(self.clipboard.text())
            if word is None:
                return False
            apply([word])
        return True


def handle_word_paste(event, clipboard, apply, reject):
    paste_modifier = (Qt.KeyboardModifier.MetaModifier if sys.platform == "darwin"
                      else Qt.KeyboardModifier.ControlModifier)
    if (event.type() != QEvent.Type.KeyPress or event.key() != Qt.Key.Key_V
            or event.modifiers() != paste_modifier):
        return False
    try:
        if event.isAutoRepeat():
            return decode(QApplication.clipboard().text()) is not None
        return clipboard.paste(apply)
    except ValidationError as error:
        if not event.isAutoRepeat():
            reject(str(error))
        return True


def set_word_field(field, text):
    # A previously imported word can be longer than QLineEdit's default limit.
    length = len(text.encode("utf-16-le", errors="surrogatepass")) // 2
    if length > field.maxLength():
        field.setMaxLength(length)
    field.setText(text)
