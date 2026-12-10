"""Review the add-on's local recordings and corrected transcriptions."""

import threading
from datetime import datetime

import ui
import wx

from .vocabulary_dialog import VocabularyDialog


HISTORY_TITLE = "Wispr Flow dictation history"
HISTORY_COMMAND = "Open Wispr Flow dictation history"


def open_history(parent, client, settings, entries, save_vocabulary):
    history = client.history()
    if history is None:
        wx.MessageBox("Sign in to Wispr Flow in NVDA Settings to open your history.", HISTORY_TITLE, wx.OK | wx.ICON_INFORMATION, parent)
        return
    with HistoryDialog(parent, client, history, settings, entries, save_vocabulary) as dialog:
        dialog.ShowModal()


class HistoryDialog(wx.Dialog):
    def __init__(self, parent, client, history, settings, entries, save_vocabulary):
        super().__init__(parent, title=HISTORY_TITLE, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.client = client
        self.history = history
        self.settings = settings
        self.entries = list(entries)
        self.save_vocabulary = save_vocabulary
        self.retrying = False
        self.closed = False
        layout = wx.BoxSizer(wx.VERTICAL)
        self.recordings = wx.ListBox(self, name="Add-on recordings", size=(530, 180))
        layout.Add(self.recordings, 1, wx.EXPAND | wx.ALL, 8)
        self.texts = {}
        for field, label in (("original", "Original transcript"), ("retry", "Retry result"), ("edited", "Edited transcript")):
            layout.Add(wx.StaticText(self, label=label), flag=wx.LEFT | wx.TOP, border=8)
            box = wx.TextCtrl(self, name=label, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 60))
            self.texts[field] = box
            layout.Add(box, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)
        self.actions = (
            ("Play recording", "Play the saved audio.", self.play, self.has_selection),
            ("Stop playback", "Stop playing the recording.", self.stop_audio, self.has_selection),
            ("Retry transcription", "Resubmit this recording with the current dictionary.", self.retry, self.can_retry),
            ("Edit transcript", "Edit the transcript or start from the retry result.", self.edit, self.has_selection),
            ("Open dictionary", "Add a recurring correction to the add-on dictionary.", self.dictionary, lambda: True),
            ("Delete entry", "Delete this transcript and recording from the add-on history.", self.remove, self.can_retry),
        )
        commands = wx.WrapSizer(wx.HORIZONTAL)
        self.buttons = []
        for name, _, action, _ in self.actions:
            button = wx.Button(self, label=name)
            button.Bind(wx.EVT_BUTTON, lambda event, handler=action: handler())
            commands.Add(button, flag=wx.ALL, border=4)
            self.buttons.append(button)
        layout.Add(commands, flag=wx.EXPAND | wx.ALL, border=4)
        help_button = wx.Button(self, label="Help (F1)")
        help_button.Bind(wx.EVT_BUTTON, self.help)
        layout.Add(help_button, flag=wx.ALL, border=8)
        layout.Add(self.CreateSeparatedButtonSizer(wx.CLOSE), flag=wx.EXPAND | wx.ALL, border=8)
        self.SetEscapeId(wx.ID_CLOSE)
        self.SetSizerAndFit(layout)
        self.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_CLOSE), id=wx.ID_CLOSE)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        self.recordings.Bind(wx.EVT_LISTBOX, self.refresh_fields)
        self.refresh()
        (self.recordings if self.records else self.FindWindowById(wx.ID_CLOSE, self)).SetFocus()

    def Destroy(self):
        self.closed = True
        self.stop_audio()
        return super().Destroy()

    def on_key(self, event):
        if event.GetKeyCode() == wx.WXK_F1:
            self.help()
        else:
            event.Skip()

    def help(self, event=None):
        lines = ["History contains recordings made with the NVDA add-on. In any transcript field, press Ctrl+A and Ctrl+C to copy its contents."]
        lines.extend(f"{name}. {description}" for name, description, _, available in self.actions if available())
        wx.MessageBox("\n\n".join(lines), HISTORY_TITLE, wx.OK | wx.ICON_INFORMATION, self)

    def has_selection(self):
        return self.recordings.GetSelection() != wx.NOT_FOUND

    def can_retry(self):
        return self.has_selection() and not self.retrying

    def selected(self):
        return self.records[self.recordings.GetSelection()]

    def refresh(self, position=0):
        self.records = self.history.list()
        labels = []
        for entry in self.records:
            timestamp = datetime.fromisoformat(entry["recorded"]).astimezone().strftime("%x %H:%M")
            snippet = " ".join((entry["edited"] or entry.get("retry") or "No transcript").split())[:100]
            labels.append(f"{timestamp}. {snippet}")
        self.recordings.Set(labels)
        if labels:
            self.recordings.SetSelection(min(position, len(labels) - 1))
        self.refresh_fields()

    def refresh_fields(self, event=None):
        entry = self.selected() if self.has_selection() else {}
        for field, control in self.texts.items():
            control.ChangeValue(entry.get(field) or ("No result." if entry else "No recordings in history."))
        for button, (_, _, _, available) in zip(self.buttons, self.actions):
            button.Enable(available())

    def play(self):
        import winsound
        path = self.history.audio_path(self.selected()["id"])
        try:
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError:
            ui.message("Could not play the recording.")

    def stop_audio(self):
        import winsound
        try:
            winsound.PlaySound(None, 0)
        except RuntimeError:
            pass

    def retry(self):
        identifier = self.selected()["id"]
        self.retrying = True
        self.recordings.SetFocus()
        self.refresh_fields()
        ui.message("Retrying transcription.")

        def finish(message):
            if not self.closed:
                self.retrying = False
                self.refresh(max(0, self.recordings.GetSelection()))
                ui.message(message)

        def run():
            try:
                audio = self.history.audio(identifier)
                result = self.client.transcribe_with_settings(audio, self.settings, lambda text: wx.CallAfter(ui.message, text))
                self.history.update(identifier, result or "", retry=True)
                message = "Retry result saved to history." if result else "No speech was recognized in the recording."
            except Exception:
                message = "The retry failed. The recording is still in history."
            wx.CallAfter(finish, message)

        threading.Thread(target=run, daemon=True).start()

    def edit(self):
        entry = self.selected()
        base = entry["edited"]
        if entry.get("retry") and wx.MessageBox("Use the retry result as the text to edit?", HISTORY_TITLE, wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
            base = entry["retry"]
        with wx.TextEntryDialog(self, "Edited transcript", "Edit dictation", base, style=wx.OK | wx.CANCEL | wx.TE_MULTILINE) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                try:
                    self.history.update(entry["id"], dialog.GetValue())
                except (OSError, ValueError):
                    ui.message("Could not save the edited transcript.")
                else:
                    self.refresh(self.recordings.GetSelection())
                    ui.message("Edited transcript saved.")

    def dictionary(self):
        with VocabularyDialog(self, self.entries) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.entries = dialog.entries
                self.save_vocabulary(self.entries)

    def remove(self):
        if wx.MessageBox("Delete this entry and its audio from the add-on history?", HISTORY_TITLE, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) == wx.YES:
            self.stop_audio()
            position = self.recordings.GetSelection()
            try:
                self.history.remove(self.selected()["id"])
            except OSError:
                ui.message("Could not fully delete the entry.")
            else:
                ui.message("Entry deleted from the add-on history.")
            self.refresh(position)
            (self.recordings if self.records else self.buttons[4]).SetFocus()
