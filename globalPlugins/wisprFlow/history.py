"""Optional account-scoped history of dictations recorded by this add-on."""

import hashlib
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from threading import RLock


MAX_RECORDINGS = 20
MAX_AUDIO_BYTES = 64 * 1024 * 1024
_lock = RLock()


class HistoryFullError(OSError):
    pass


class HistoryStore:
    def __init__(self, base: Path, account: str):
        account_directory = hashlib.sha256(account.encode("utf-8")).hexdigest()
        self.root = base / account_directory

    def _path(self, identifier, extension):
        if not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise ValueError("Invalid dictation identifier")
        return self.root / (identifier + extension)

    def list(self):
        entries = []
        with _lock:
            for path in self.root.glob("*.json"):
                try:
                    audio = self._path(path.stem, ".wav")
                    entry = json.loads(path.read_text(encoding="utf-8"))
                    if audio.is_file() and all(isinstance(entry[key], str) for key in ("recorded", "original", "edited")):
                        datetime.fromisoformat(entry["recorded"])
                        entries.append({**entry, "id": path.stem})
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        return sorted(entries, key=lambda entry: entry["recorded"], reverse=True)

    def audio(self, identifier):
        return self.audio_path(identifier).read_bytes()

    def audio_path(self, identifier):
        return self._path(identifier, ".wav")

    def add(self, audio, transcript, recorded=None):
        with _lock:
            existing = list(self.root.glob("*.wav"))
            if len(existing) >= MAX_RECORDINGS or sum(item.stat().st_size for item in existing) + len(audio) > MAX_AUDIO_BYTES:
                raise HistoryFullError("History limit reached")
            self.root.mkdir(parents=True, exist_ok=True)
            identifier = uuid.uuid4().hex
            waves = self._path(identifier, ".wav")
            try:
                waves.write_bytes(audio)
                self._save(identifier, {
                    "recorded": recorded or datetime.now().astimezone().isoformat(timespec="seconds"),
                    "original": transcript,
                    "edited": transcript,
                })
            except OSError:
                waves.unlink(missing_ok=True)
                raise
            return identifier

    def _save(self, identifier, entry):
        destination = self._path(identifier, ".json")
        temporary = self._path(identifier, ".tmp")
        try:
            temporary.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def update(self, identifier, text, *, retry=False):
        with _lock:
            main = self._path(identifier, ".json")
            entry = json.loads(main.read_text(encoding="utf-8"))
            entry["retry" if retry else "edited"] = text
            self._save(identifier, entry)

    def remove(self, identifier):
        with _lock:
            self._path(identifier, ".wav").unlink(missing_ok=True)
            self._path(identifier, ".json").unlink(missing_ok=True)
