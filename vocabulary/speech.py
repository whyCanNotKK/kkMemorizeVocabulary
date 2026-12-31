"""One on-demand, local English voice for the whole window."""
import logging
import sys

from PySide6.QtCore import QLocale, QObject, Signal

from .macos_speech import MacSpeech

try:
    from PySide6.QtTextToSpeech import QTextToSpeech
except ImportError:
    QTextToSpeech = None


def _select_voice(engine, locale):
    engine.setLocale(locale)
    for voice in engine.availableVoices():
        if voice.locale().name() != locale.name():
            continue
        engine.setVoice(voice)
        if (engine.state() == QTextToSpeech.State.Ready
                and engine.voice().locale().name() == locale.name()):
            return True
    return False


def _english_engine():
    # Qt lists voices for the current locale only. A different backend may
    # offer US English even when the default one has no English at all.
    fallback = None
    for name in QTextToSpeech.availableEngines():
        if name == "mock":
            continue
        try:
            engine = QTextToSpeech(name)
            if engine.state() == QTextToSpeech.State.Error:
                continue
            locales = [locale for locale in engine.availableLocales()
                       if locale.language() == QLocale.Language.English]
            for locale in sorted(locales, key=lambda loc: loc.name() != "en_US"):
                if fallback is not None and locale.name() != "en_US":
                    break
                if _select_voice(engine, locale):
                    if locale.name() == "en_US":
                        return engine
                    fallback = engine
                    break
        except RuntimeError:
            logging.exception("Cannot initialize speech engine %s", name)
    return fallback


class EnglishSpeech(QObject):
    notice = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._engine = None
        self._mac = None
        self._text = ""

    def speak(self, text):
        text = text.strip()
        if not text:
            self.notice.emit("请先输入单词拼写")
            return
        self._text = text
        if self._mac is not None:
            self._mac.speak(text)
            return
        try:
            if self._engine is None:
                self._engine = _english_engine() if QTextToSpeech is not None else None
                if self._engine is None:
                    if sys.platform == "darwin":
                        self._use_mac_speech()
                    elif QTextToSpeech is None:
                        self.notice.emit("系统朗读组件不可用，请检查程序安装")
                    else:
                        self.notice.emit("未找到可用的英语语音，请在系统设置中安装英语语音")
                    return
                self._engine.setParent(self)
                self._engine.errorOccurred.connect(self._failed)
            else:
                self._engine.stop()
            if self._engine is not None:
                self._engine.say(text)
        except RuntimeError:
            logging.exception("Cannot play local speech")
            self._failed()

    def _failed(self):
        if self._engine is not None:
            self._engine.deleteLater()
            self._engine = None
        if sys.platform == "darwin" and self._text:
            self._use_mac_speech()
        else:
            self.notice.emit("朗读失败，请检查系统英语语音和音频输出")

    def _use_mac_speech(self):
        if self._mac is None:
            self._mac = MacSpeech(self)
            self._mac.notice.connect(self.notice)
        self._mac.speak(self._text)

    def stop(self):
        self._text = ""
        if self._mac is not None:
            self._mac.stop()
        if self._engine is not None:
            self._engine.stop()
