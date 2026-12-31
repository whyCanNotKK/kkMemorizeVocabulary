"""Offline fallback for Macs where Qt cannot use an English system voice."""
import re

from PySide6.QtCore import QObject, QProcess, QTimer, Signal


def english_voice(listing):
    fallback = None
    for line in listing.splitlines():
        match = re.fullmatch(r"(.+?)\s+en[_-]([A-Za-z]{2})", line.partition("#")[0].strip())
        if match:
            if match[2].upper() == "US":
                return match[1]
            fallback = fallback or match[1]
    return fallback


class MacSpeech(QObject):
    notice = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self._voice = None
        self._process = None
        self._pending = ""
        self._timeout = QTimer(self, singleShot=True, interval=3000)
        self._timeout.timeout.connect(self._failed)

    def speak(self, text):
        if self._process is not None and not self._voice:
            self._pending = text
            return
        self.stop()
        process = self._process = QProcess(self)
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._failed)
        if self._voice:
            process.start("/usr/bin/say", ["-v", self._voice])
            # Only the voice is an argument. Send arbitrary draft text via stdin.
            process.write(text.encode("utf-8"))
            process.closeWriteChannel()
        else:
            self._pending = text
            self._timeout.start()
            process.start("/usr/bin/say", ["-v", "?"])

    def _finished(self, code, status):
        process = self.sender()
        if process is not self._process:
            return
        if code or status != QProcess.ExitStatus.NormalExit:
            self._failed()
            return
        self._timeout.stop()
        self._process = None
        process.deleteLater()
        if not self._voice:
            self._voice = english_voice(bytes(process.readAllStandardOutput()).decode("utf-8", "replace"))
            if self._voice:
                self.speak(self._pending)
            else:
                self._pending = ""
                self.notice.emit("未找到可用的英语语音，请在系统设置中安装英语语音")

    def _failed(self):
        if self.sender() not in (self._process, self._timeout):
            return
        self.stop()
        self._voice = None
        self.notice.emit("朗读失败，请检查系统英语语音和音频输出")

    def stop(self):
        self._timeout.stop()
        self._pending = ""
        process, self._process = self._process, None
        if process is not None:
            process.kill()
            process.deleteLater()
