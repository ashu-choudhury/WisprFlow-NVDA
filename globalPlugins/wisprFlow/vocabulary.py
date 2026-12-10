"""Vocabulary stored by NVDA and an optional read-only view of Flow's dictionary."""

import csv
import json
import re

from .wisprflow.desktop_preferences import DesktopPreferencesStore
from wisprflow.errors import DesktopPreferencesError
from .wisprflow.models import Language


LANGUAGES = (
    ("en", "English"), ("hi", "Hindi"), ("hi_en", "Hinglish (Hindi + English)"),
    ("bn", "Bengali"), ("ur", "Urdu"), ("auto", "Auto-detect"),
    ("es", "Spanish"), ("fr", "French"), ("de", "German"), ("ar", "Arabic"),
    ("ta", "Tamil"), ("te", "Telugu"), ("mr", "Marathi"), ("gu", "Gujarati"),
    ("ja", "Japanese"), ("zh", "Chinese"), ("pt", "Portuguese"),
    ("ru", "Russian"), ("it", "Italian"), ("pl", "Polish"),
)


def get_language(code):
    code = code.upper()
    return Language.UNSPECIFIED if code == "AUTO" else Language.__members__.get(code, Language.EN)


def legacy_words(value):
    return [word.strip() for word in value.split(",") if word.strip()]


def read_entries(stream):
    entries = {}
    for row in csv.reader(stream, strict=True):
        parts = [part.strip() for part in row]
        if not parts or not any(parts):
            continue
        if not (1 <= len(parts) <= 2) or not valid_entry(*parts):
            raise ValueError("Invalid dictionary row.")
        entries[parts[0].casefold()] = (parts[0], parts[1] if len(parts) == 2 else "")
    return list(entries.values())


def valid_entry(phrase, correction=""):
    return (
        bool(phrase) and len(phrase) <= 60 and any(char.isalnum() for char in phrase)
        and len(correction) <= 60 and (not correction or any(char.isalnum() for char in correction))
        and not any(char in phrase or char in correction for char in "\r\n\x00")
    )


def write_entries(stream, entries):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerows((phrase, correction) if correction else (phrase,) for phrase, correction in entries)


def saved_entries(settings):
    entries = {word.casefold(): (word, "") for word in legacy_words(settings.get("customVocabulary", ""))}
    try:
        structured = json.loads(settings.get("vocabularyEntries", "") or "[]")
    except ValueError:
        return list(entries.values())
    if isinstance(structured, list):
        for item in structured:
            if isinstance(item, list) and len(item) == 2 and all(isinstance(part, str) for part in item):
                phrase, correction = item
                if phrase:
                    entries[phrase.casefold()] = (phrase, correction)
    return list(entries.values())


def save_entries(settings, entries):
    settings["vocabularyEntries"] = json.dumps(entries)
    settings["customVocabulary"] = ""


def configured_dictionary(settings, account_email, notify):
    if settings.get("readFlowDictionary", False):
        try:
            store = DesktopPreferencesStore()
            from_app = store.account_email().strip().casefold()
            if not from_app or from_app != (account_email or "").strip().casefold():
                notify("Check that the NVDA add-on and Wispr Flow desktop use the same account. Using the add-on dictionary.")
            else:
                return store.read_dictionary()
        except (DesktopPreferencesError, OSError):
            notify("Could not read the Wispr Flow desktop dictionary. Using the add-on dictionary.")
    return None


def transcription_vocabulary(local_entries, shared=None):
    local_keys = {phrase.casefold() for phrase, _ in local_entries}
    words = [phrase for phrase, correction in local_entries if not correction]
    corrections = {}
    starred = []
    if shared is not None:
        words.extend(word for word in shared.words if word.casefold() not in local_keys)
        starred = [word for word in shared.starred_words if word.casefold() not in local_keys]
        corrections.update((phrase, correction) for phrase, correction in shared.replacements.items() if phrase.casefold() not in local_keys)
    corrections.update((phrase, correction) for phrase, correction in local_entries if correction)
    return words, starred, corrections


def apply_corrections(text, corrections):
    if not corrections:
        return text
    pairs = sorted(corrections.items(), key=lambda pair: -len(pair[0]))
    alternatives = "|".join(f"({re.escape(source)})" for source, _ in pairs)
    pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w|[’']t\b)", re.IGNORECASE)
    return pattern.sub(lambda match: pairs[match.lastindex - 1][1], text)
