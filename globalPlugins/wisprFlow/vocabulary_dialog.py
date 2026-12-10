"""Keyboard-accessible editing and transfer of the add-on dictionary."""

import csv

import ui
import wx

from .vocabulary import read_entries, valid_entry, write_entries


TITLE = "Wispr Flow add-on dictionary"


class VocabularyDialog(wx.Dialog):
    def __init__(self, parent, entries):
        super().__init__(parent, title=TITLE, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.entries = list(entries)
        layout = wx.BoxSizer(wx.VERTICAL)
        self.words = wx.ListBox(self, name="Add-on dictionary entries", size=(520, 200))
        layout.Add(self.words, 1, wx.EXPAND | wx.ALL, 10)
        commands = wx.WrapSizer(wx.HORIZONTAL)
        self.actions = (
            ("Add word", "Enter the spelling you want Flow to recognize.", self.add_word, lambda: True),
            ("Add correction", "Enter the incorrect and correct spellings.", self.add_correction, lambda: True),
            ("Edit", "Edit the selected entry.", self.edit, self.has_selection),
            ("Delete", "Delete the selected entry from the add-on dictionary.", self.remove, self.has_selection),
            ("Import CSV", "Load words and corrections from a CSV file.", self.import_csv, lambda: True),
            ("Export CSV", "Save a file you can import into Wispr Flow.", self.export_csv, lambda: bool(self.entries)),
        )
        self.buttons = []
        for label, _, action, _ in self.actions:
            button = wx.Button(self, label=label)
            button.Bind(wx.EVT_BUTTON, lambda event, handler=action: handler())
            self.buttons.append(button)
            commands.Add(button, flag=wx.ALL, border=4)
        layout.Add(commands, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=6)
        help_button = wx.Button(self, label="Help (F1)")
        help_button.Bind(wx.EVT_BUTTON, self.show_help)
        layout.Add(help_button, flag=wx.ALL, border=10)
        layout.Add(self.CreateSeparatedButtonSizer(wx.OK | wx.CANCEL), flag=wx.EXPAND | wx.ALL, border=10)
        self.SetSizerAndFit(layout)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        self.words.Bind(wx.EVT_LISTBOX, lambda event: self.update_buttons())
        self.words.Bind(wx.EVT_LISTBOX_DCLICK, lambda event: self.edit())
        self.refresh()

    def has_selection(self):
        return self.words.GetSelection() != wx.NOT_FOUND

    def update_buttons(self):
        for button, (_, _, _, available) in zip(self.buttons, self.actions):
            button.Enable(available())

    def refresh(self, position=0):
        self.words.Set([
            f"Correction. {phrase} to {correction}" if correction else f"Word. {phrase}"
            for phrase, correction in self.entries
        ])
        if self.entries:
            self.words.SetSelection(min(position, len(self.entries) - 1))
            self.words.SetFocus()
        else:
            self.buttons[0].SetFocus()
        self.update_buttons()

    def on_key(self, event):
        if event.GetKeyCode() == wx.WXK_F1:
            self.show_help()
        else:
            event.Skip()

    def show_help(self, event=None):
        guidance = (
            "This dictionary is used for dictation from NVDA. To transfer entries to the desktop app, "
            "export a CSV file and select Import in the Flow Dictionary. "
            "Select OK to apply your edits. If you opened the dictionary from NVDA Settings, confirm Settings to save them.\n\n"
        )
        commands = "\n".join(f"{name}. {description}" for name, description, _, available in self.actions if available())
        wx.MessageBox(guidance + commands, TITLE, wx.OK | wx.ICON_INFORMATION, self)

    def add_word(self):
        self.edit_entry(None, False)

    def add_correction(self):
        self.edit_entry(None, True)

    def edit(self):
        position = self.words.GetSelection()
        if position != wx.NOT_FOUND:
            self.edit_entry(position, bool(self.entries[position][1]))

    def edit_entry(self, position, correction_mode):
        phrase, correction = self.entries[position] if position is not None else ("", "")
        with wx.Dialog(self, title="Spelling correction" if correction_mode else "Dictionary word") as dialog:
            layout = wx.BoxSizer(wx.VERTICAL)
            first_label = "Incorrect spelling" if correction_mode else "Correct spelling"
            layout.Add(wx.StaticText(dialog, label=first_label), flag=wx.ALL, border=6)
            first = wx.TextCtrl(dialog, value=phrase, name=first_label, size=(380, -1))
            first.SetMaxLength(60)
            layout.Add(first, flag=wx.EXPAND | wx.ALL, border=6)
            second = None
            if correction_mode:
                layout.Add(wx.StaticText(dialog, label="Correct spelling"), flag=wx.ALL, border=6)
                second = wx.TextCtrl(dialog, value=correction, name="Correct spelling")
                second.SetMaxLength(60)
                layout.Add(second, flag=wx.EXPAND | wx.ALL, border=6)
            layout.Add(dialog.CreateSeparatedButtonSizer(wx.OK | wx.CANCEL), flag=wx.EXPAND | wx.ALL, border=6)
            dialog.SetSizerAndFit(layout)

            def validate(event):
                source = first.Value.strip()
                target = second.Value.strip() if second else ""
                if not valid_entry(source, target) or (correction_mode and not target):
                    wx.MessageBox("Enter a word or phrase in each field.", TITLE, wx.OK | wx.ICON_WARNING, dialog)
                    (second if second and source and not target else first).SetFocus()
                elif any(index != position and word.casefold() == source.casefold() for index, (word, _) in enumerate(self.entries)):
                    wx.MessageBox("An entry already exists with that spelling.", TITLE, wx.OK | wx.ICON_WARNING, dialog)
                    first.SetFocus()
                else:
                    dialog.EndModal(wx.ID_OK)

            dialog.Bind(wx.EVT_BUTTON, validate, id=wx.ID_OK)
            first.SetFocus()
            if dialog.ShowModal() != wx.ID_OK:
                return
            entry = (first.Value.strip(), second.Value.strip() if second else "")
        if position is None:
            self.entries.append(entry)
            position = len(self.entries) - 1
        else:
            self.entries[position] = entry
        self.refresh(position)

    def remove(self):
        index = self.words.GetSelection()
        if index != wx.NOT_FOUND and wx.MessageBox(
            f"Delete {self.entries[index][0]} from the add-on dictionary?", TITLE,
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) == wx.YES:
            self.entries.pop(index)
            self.refresh(index)

    def import_csv(self):
        with wx.FileDialog(self, "Import dictionary", wildcard="CSV files (*.csv)|*.csv", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()
        try:
            with open(path, encoding="utf-8-sig", newline="") as stream:
                incoming = read_entries(stream)
        except (OSError, UnicodeError, csv.Error, ValueError):
            wx.MessageBox("Could not read the file. Use a UTF-8 CSV with one or two columns.", TITLE, wx.OK | wx.ICON_ERROR, self)
            return
        known = {phrase.casefold() for phrase, _ in self.entries}
        new = [entry for entry in incoming if entry[0].casefold() not in known]
        self.entries.extend(new)
        self.refresh(len(self.entries) - len(new))
        ui.message(f"Entries added: {len(new)}. Existing entries skipped: {len(incoming) - len(new)}.")

    def export_csv(self):
        with wx.FileDialog(self, "Export dictionary for Wispr Flow", defaultFile="wispr-flow-dictionary.csv", wildcard="CSV files (*.csv)|*.csv", style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()
        try:
            with open(path, "w", encoding="utf-8", newline="") as stream:
                write_entries(stream, self.entries)
        except OSError:
            wx.MessageBox("Could not save the dictionary.", TITLE, wx.OK | wx.ICON_ERROR, self)
        else:
            ui.message("CSV saved. In the desktop app, open Dictionary and select Import.")
