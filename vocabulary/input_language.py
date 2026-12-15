"""Windows input defaults, applied after Qt settles activation and focus."""
import ctypes
from ctypes import wintypes

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtWidgets import QApplication, QWidget


class WindowsInputLanguage:
    def __init__(self):
        self.user = ctypes.WinDLL('user32')
        self.imm = ctypes.WinDLL('imm32')
        for dll, name, args, result in (
                (self.user, 'GetKeyboardLayout', [wintypes.DWORD], wintypes.HANDLE),
                (self.user, 'GetKeyboardLayoutList', [ctypes.c_int, ctypes.POINTER(wintypes.HANDLE)], ctypes.c_int),
                (self.user, 'ActivateKeyboardLayout', [wintypes.HANDLE, wintypes.UINT], wintypes.HANDLE),
                (self.imm, 'ImmGetContext', [wintypes.HWND], wintypes.HANDLE),
                (self.imm, 'ImmReleaseContext', [wintypes.HWND, wintypes.HANDLE], wintypes.BOOL),
                (self.imm, 'ImmGetConversionStatus', [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
                                                     ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
                (self.imm, 'ImmSetConversionStatus', [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD], wintypes.BOOL),
                (self.imm, 'ImmSetOpenStatus', [wintypes.HANDLE, wintypes.BOOL], wintypes.BOOL)):
            function = getattr(dll, name)
            function.argtypes, function.restype = args, result

    def set_mode(self, hwnd, chinese):
        current = self.user.GetKeyboardLayout(0)
        # PRIMARYLANGID: Chinese=4, English=9. Use installed layouts only.
        wanted = 4 if chinese else 9
        if current and current & 0x3ff != wanted:
            count = self.user.GetKeyboardLayoutList(0, None)
            layouts = (wintypes.HANDLE * count)()
            self.user.GetKeyboardLayoutList(count, layouts)
            target = next((layout for layout in layouts if layout & 0x3ff == wanted), None)
            if target:
                self.user.ActivateKeyboardLayout(target, 0)
        context = self.imm.ImmGetContext(hwnd)
        if not context:
            # Lists intentionally detach IME: they already receive direct keys.
            return
        try:
            conversion, sentence = wintypes.DWORD(), wintypes.DWORD()
            self.imm.ImmSetOpenStatus(context, chinese)
            if self.imm.ImmGetConversionStatus(context, ctypes.byref(conversion), ctypes.byref(sentence)):
                # IME_CMODE_NATIVE=1, IME_CMODE_FULLSHAPE=8. Keep direct English
                # input half-width, and preserve the IME's sentence preferences.
                mode = (conversion.value & ~9) | int(chinese)
                self.imm.ImmSetConversionStatus(context, mode, sentence.value)
        finally:
            self.imm.ImmReleaseContext(hwnd, context)


class InputLanguagePolicy(QObject):
    def __init__(self, window, *, backend=None):
        super().__init__(window)
        self.window = window
        app = QApplication.instance()
        self.backend = backend
        if self.backend is None and app.platformName() == 'windows':
            self.backend = WindowsInputLanguage()
        self._active = app.applicationState() == Qt.ApplicationState.ApplicationActive
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.apply_current)
        if self.backend is not None:
            app.applicationStateChanged.connect(self.application_state_changed)
            app.focusChanged.connect(self.focus_changed)

    def belongs(self, widget):
        while isinstance(widget, QWidget) and shiboken6.isValid(widget):
            if widget is self.window:
                return True
            widget = widget.parentWidget()
        return False

    @Slot(Qt.ApplicationState)
    def application_state_changed(self, state):
        self._active = state == Qt.ApplicationState.ApplicationActive
        if self._active:
            self._timer.start(0)
        else:
            self._timer.stop()

    @Slot(QWidget, QWidget)
    def focus_changed(self, old, new):
        if self._active and self.belongs(new):
            self._timer.start(0)

    @Slot()
    def apply_current(self):
        app = QApplication.instance()
        if (self.backend is None or not shiboken6.isValid(self.window) or self.window._closing
                or not self._active or app.applicationState() != Qt.ApplicationState.ApplicationActive
                or not self.belongs(app.activeWindow())):
            return
        focus = app.focusWidget()
        chinese = False
        if self.belongs(focus):
            widget = focus
            while widget is not None:
                if widget.property('inputLanguage') == 'chinese':
                    chinese = True
                    break
                widget = widget.parentWidget()
        native = app.focusWindow()
        if native is not None:
            self.backend.set_mode(int(native.winId()), chinese)
