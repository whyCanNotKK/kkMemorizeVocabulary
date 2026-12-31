"""Consume Option speech keys before Cocoa starts text or accent composition."""
import logging

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from .domain import RELATED_SPEECH_KEYS


OPTION_KEY_CODES = {12: "Q", 13: "W", 14: "E", 15: "R", 17: "T", 16: "Y",
                    32: "U", 34: "I", 31: "O", 35: "P", 38: "J"}


class MacSpeechMonitor(QObject):
    """AppKit local monitors run synchronously on this application's UI thread."""

    def __init__(self, manager, appkit=None):
        super().__init__(manager)
        if appkit is None:
            import AppKit as appkit
        self.manager = manager
        self.events = appkit.NSEvent
        self.option = appkit.NSEventModifierFlagOption
        self.mask = (appkit.NSEventModifierFlagDeviceIndependentFlagsMask
                     & ~appkit.NSEventModifierFlagCapsLock)
        self.handle = self.events.addLocalMonitorForEventsMatchingMask_handler_(
            appkit.NSEventMaskKeyDown, self._key_down)
        QApplication.instance().aboutToQuit.connect(self.close)
        manager.window.destroyed.connect(self.close)

    def _key_down(self, event):
        manager = self.manager
        if (self.handle is None or manager.suspended
                or event.modifierFlags() & self.mask != self.option
                or QApplication.activeWindow() is not manager.window
                or QApplication.activeModalWidget() or QApplication.activePopupWidget()):
            return event
        # For dead keys (e.g. Option+E), characters() can be empty. Prefer the
        # unmodified letter on the current layout, then the physical key code.
        letter = event.charactersIgnoringModifiers() or ""
        if not (len(letter) == 1 and letter.isascii() and letter.isalpha()):
            letter = OPTION_KEY_CODES.get(event.keyCode())
            if not letter:
                return event
        chord = "Alt+" + letter.upper()
        if chord not in RELATED_SPEECH_KEYS and chord != manager.values["speak"]:
            return event

        # Returning None stops both Qt's duplicate dispatch and AppKit text
        # insertion, even for auto-repeat, a missing word or a disabled action.
        try:
            action = manager.active_bindings[chord]
            if not event.isARepeat() and manager.action_enabled(action, QApplication.focusWidget()):
                manager.callbacks[action]()
        except Exception:
            logging.exception("Cannot dispatch macOS speech shortcut")
        return None

    def close(self, *args):
        if self.handle is not None:
            self.events.removeMonitor_(self.handle)
            self.handle = None
