"""
Wispr Flow NVDA Global Plugin.
Integrates Wispr Flow AI Voice Dictation seamlessly into NVDA.
Toggle Mode: Press once to start recording, press again to stop, transcribe, and paste.
Includes resilient audio backup and instant retry/cancel fail-safe.
"""

import os
import shutil
import sys
import threading
import time

# Ensure plugin directory is in sys.path
_plugin_dir = os.path.dirname(os.path.abspath(__file__))
if _plugin_dir not in sys.path:
    sys.path.insert(0, _plugin_dir)

import globalPluginHandler
import gui
import config
import ui
import core
import scriptHandler

from .settings import WisprFlowSettingsPanel, confspec
from .sound import play_sound
from .keyboard import paste_text, type_text, set_clipboard_text
from .recognizer import AudioRecorder
from .flow_client import FlowClient
from .history import HistoryFullError
from .history_dialog import HISTORY_COMMAND, open_history
from .session_store import SessionStore
from .auth import AuthManager
from .updater import check_for_updates
from .vocabulary import save_entries, saved_entries

if hasattr(config.conf, "spec"):
    config.conf.spec["wisprFlow"] = confspec


def notify(msg: str):
    if config.conf.get("wisprFlow", {}).get("voiceFeedback", True):
        core.callLater(0, ui.message, msg)


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    scriptCategory = "Wispr Flow"

    def __init__(self):
        super(GlobalPlugin, self).__init__()
        try:
            gui.settingsDialogs.NVDASettingsDialog.categoryClasses.append(WisprFlowSettingsPanel)
        except (AttributeError, ValueError):
            pass

        self.store = SessionStore()
        self.auth = AuthManager(self.store)
        self.client = FlowClient(self.store, self.auth)
        self.recognizer = AudioRecorder()

        self.lock = threading.Lock()
        self._last_toggle_time = 0.0

        # Permanent fail-safe backup audio location
        self._backup_wav_path = os.path.join(
            os.environ.get("APPDATA", os.path.expanduser("~")),
            "nvda",
            "last_dictation.wav"
        )
        self._pending_retry = False
        self._is_retrying = False
        self._last_fail_time = 0.0
        self._history_open = False

        if config.conf.get("wisprFlow", {}).get("autoCheckUpdates", True):
            core.callLater(4000, check_for_updates, False)

    def terminate(self):
        try:
            gui.settingsDialogs.NVDASettingsDialog.categoryClasses.remove(WisprFlowSettingsPanel)
        except (AttributeError, ValueError):
            pass

        if self.recognizer.is_recording:
            try:
                self.recognizer.stop()
            except Exception:
                pass
        super(GlobalPlugin, self).terminate()

    @scriptHandler.script(
        description="Toggle Wispr Flow voice dictation (Press once to start, press again to stop & paste).",
        category="Wispr Flow",
        gestures=[
            "kb:windows+space",
            "kb:leftWindows+space",
            "kb:rightWindows+space",
            "kb:control+leftWindows",
            "kb:control+rightWindows",
            "kb:windows+control",
            "kb:leftWindows+control",
            "kb:rightWindows+control",
        ]
    )
    def script_dictate(self, gesture):
        now = time.time()
        # Suppress rapid repeat events from keyboard auto-repeat (500ms debounce)
        if now - self._last_toggle_time < 0.50:
            return

        with self.lock:
            # Check if there is a failed dictation awaiting retry (within 90s)
            if self._pending_retry and os.path.isfile(self._backup_wav_path):
                if now - self._last_fail_time < 90.0:
                    if self._is_retrying:
                        # User tapped shortcut while already retrying -> CANCEL SPEECH!
                        self._is_retrying = False
                        self._pending_retry = False
                        self._last_toggle_time = now
                        if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
                            play_sound("error")
                        notify("Speech cancelled.")
                        return
                    else:
                        # User pressed shortcut to RESEND:
                        self._is_retrying = True
                        self._last_toggle_time = now
                        if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
                            play_sound("transcribing")
                        notify("Resending audio...")
                        threading.Thread(
                            target=self._process_transcription,
                            args=(self._backup_wav_path,),
                            daemon=True
                        ).start()
                        return
                else:
                    self._pending_retry = False
                    self._is_retrying = False

            # Normal dictation toggle:
            if not self.recognizer.is_recording:
                self._last_toggle_time = now
                self.start_dictation()
            else:
                self._last_toggle_time = now
                self.stop_dictation()

    @scriptHandler.script(
        description="Cancels active Wispr Flow recording or retry without transcribing or pasting.",
        category="Wispr Flow",
        gesture="kb:windows+escape",
    )
    def script_cancelDictation(self, gesture):
        with self.lock:
            if self.recognizer.is_recording:
                try:
                    self.recognizer.stop()
                except Exception:
                    pass
                self._pending_retry = False
                self._is_retrying = False
                if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
                    play_sound("error")
                notify("Dictation cancelled.")
            elif self._pending_retry:
                self._pending_retry = False
                self._is_retrying = False
                notify("Dictation retry cancelled.")
            else:
                gesture.send()

    @scriptHandler.script(
        description="Opens Wispr Flow settings dialog in NVDA.",
        category="Wispr Flow",
    )
    def script_settings(self, gesture):
        def _open():
            try:
                gui.mainFrame.onSettingsCommand(None)
            except Exception:
                pass
        core.callLater(0, _open)

    if sys.platform == "win32":
        @scriptHandler.script(description=HISTORY_COMMAND, category=scriptCategory)
        def script_history(self, gesture):
            def show():
                if self._history_open:
                    return
                self._history_open = True
                settings = config.conf["wisprFlow"]
                gui.mainFrame.prePopup()
                try:
                    open_history(gui.mainFrame, self.client, settings, saved_entries(settings),
                                 lambda entries: save_entries(settings, entries))
                finally:
                    gui.mainFrame.postPopup()
                    self._history_open = False
            core.callLater(0, show)

    def start_dictation(self):
        session = self.store.get_session()
        if not session or not session.get("access_token"):
            play_sound("error")
            notify("Wispr Flow is not signed in. Open NVDA Settings -> Wispr Flow to sign in.")
            return

        try:
            self._pending_retry = False
            self._is_retrying = False
            self.recognizer.start()
            if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
                play_sound("start")
            notify("Listening...")
        except Exception as e:
            if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
                play_sound("error")
            notify(f"Microphone error: {e}")

    def stop_dictation(self):
        if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
            play_sound("transcribing")
        notify("Transcribing...")

        wav_path = self.recognizer.stop()
        backup_made = False
        if wav_path and os.path.isfile(wav_path):
            try:
                shutil.copy2(wav_path, self._backup_wav_path)
                backup_made = True
            except Exception:
                pass

        threading.Thread(
            target=self._process_transcription,
            args=(wav_path,),
            kwargs={"new_recording": True, "remove_temporary": backup_made},
            daemon=True
        ).start()

    def _process_transcription(self, wav_path: str, *, new_recording=False, remove_temporary=False):
        if not wav_path or not os.path.isfile(wav_path):
            if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
                play_sound("error")
            notify("No audio captured.")
            return

        settings = config.conf.get("wisprFlow", {})
        input_method = settings.get("inputMethod", "paste")
        history = self.client.history() if new_recording and settings.get("recordHistory", False) else None
        text = None

        try:
            text = self.client.transcribe_with_settings(wav_path, settings, notify)
            if text:
                # SUCCESS! Clear retry state
                self._pending_retry = False
                self._is_retrying = False

                # Record usage statistics
                try:
                    import wave
                    duration_sec = 0.0
                    with wave.open(wav_path, "rb") as wf:
                        duration_sec = wf.getnframes() / float(wf.getframerate())
                    words = len(text.strip().split())
                    self.store.record_usage(word_count=words, audio_seconds=duration_sec)
                except Exception:
                    pass

                # Linux's clipboard is owned by NVDA's GTK main thread. Queue all
                # insertion there (it is also safe for the Windows implementation).
                core.callLater(0, self._deliver_text, text, input_method)
            else:
                # Actual empty speech (server succeeded but no words found)
                self._pending_retry = False
                self._is_retrying = False
                if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
                    play_sound("error")
                notify("No speech detected.")
        except Exception as e:
            # FAILURE! Keep audio intact so user never loses their speech!
            import traceback
            traceback.print_exc()
            self._pending_retry = True
            self._is_retrying = False
            self._last_fail_time = time.time()
            if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
                play_sound("error")
            notify("Sorry, your request failed. Press shortcut again to resend.")
        finally:
            if history is not None:
                try:
                    with open(wav_path, "rb") as audio:
                        history.add(audio.read(), text or "")
                except HistoryFullError:
                    notify("Dictation history is full. Delete an entry to save more recordings.")
                except OSError:
                    notify("Could not save the recording to history.")
            if remove_temporary:
                try:
                    os.remove(wav_path)
                except OSError:
                    pass

    def _deliver_text(self, text: str, input_method: str) -> None:
        if input_method == "clipboard_only":
            set_clipboard_text(text)
            message = f"Copied to clipboard: {text}"
        elif input_method == "paste":
            paste_text(text)
            message = text
        else:
            type_text(text)
            message = text
        if config.conf.get("wisprFlow", {}).get("soundFeedback", True):
            play_sound("done")
        ui.message(message)
