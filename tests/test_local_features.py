import io
import sqlite3
import sys
import types
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest


SOURCE = Path(__file__).resolve().parents[1] / "globalPlugins" / "wisprFlow"
sys.path.insert(0, str(SOURCE))
package = types.ModuleType("local_test_addon")
package.__path__ = [str(SOURCE)]
sys.modules[package.__name__] = package

from local_test_addon import flow_client, history, vocabulary
from local_test_addon.wisprflow import desktop_preferences


def test_language_options_are_all_supported_by_transcription():
    codes = {label: vocabulary.get_language(code).name for code, label in vocabulary.LANGUAGES}
    assert codes["Auto-detect"] == "UNSPECIFIED"
    assert codes["Polish"] == "PL"
    assert codes["Italian"] == "IT"
    assert len(set(codes.values())) == len(codes)


def test_previous_vocabulary_survives_migration_and_csv_matches_flow_format():
    old = "X" * 80
    settings = {"customVocabulary": f"{old}, EdSharp, NVDA"}
    entries = vocabulary.saved_entries(settings)
    vocabulary.save_entries(settings, entries + [("Flow, UI", "Wispr Flow")])
    assert vocabulary.saved_entries(settings) == entries + [("Flow, UI", "Wispr Flow")]
    stream = io.StringIO()
    vocabulary.write_entries(stream, [("EdSharp", ""), ("Flow, UI", "Wispr Flow")])
    assert stream.getvalue() == 'EdSharp\n"Flow, UI",Wispr Flow\n'
    assert vocabulary.read_entries(io.StringIO(stream.getvalue())) == [("EdSharp", ""), ("Flow, UI", "Wispr Flow")]


def test_literal_whole_phrase_corrections_with_one_pass():
    corrections = {"ed szarp": "EdSharp", "ed": "omit", "EdSharp": "do not cascade", "raw": r"\1"}
    assert vocabulary.apply_corrections("ED SZARP, edytor, raw", corrections) == "EdSharp, edytor, \\1"


def test_desktop_vocabulary_available_only_under_same_account(monkeypatch):
    desktop = SimpleNamespace(account_email=lambda: "account@example.test", read_dictionary=lambda: "reference")
    monkeypatch.setattr(vocabulary, "DesktopPreferencesStore", lambda: desktop)
    messages = []
    assert vocabulary.configured_dictionary({}, "account@example.test", messages.append) is None
    assert vocabulary.configured_dictionary({"readFlowDictionary": True}, "other@example.test", messages.append) is None
    assert len(messages) == 1 and "other@example.test" not in messages[0]
    assert vocabulary.configured_dictionary({"readFlowDictionary": True}, "ACCOUNT@example.test", messages.append) == "reference"


@pytest.mark.parametrize("fallback", [False, pytest.param(True, marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows system library"))])
def test_read_only_desktop_dictionary_and_native_windows_fallback(tmp_path, monkeypatch, fallback):
    database = tmp_path / "słownik.sqlite"
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("CREATE TABLE Dictionary(phrase,replacement,isSnippet,isStarred,isDeleted,teamDictionaryId,modifiedAt,id)")
        conn.executemany("INSERT INTO Dictionary VALUES (?,?,?,?,?,?,?,?)", [
            ("ed szarp", "team", 0, 0, 0, "team", 2, 1),
            ("Ed Szarp", "EdSharp", 0, 0, 0, "00000000-0000-0000-0000-000000000000", 1, 2),
            ("wxPython", None, 0, 1, 0, "team", 1, 3),
            ("zniknij", None, 0, 0, 1, "team", 3, 4),
        ])
    if fallback:
        monkeypatch.setattr(desktop_preferences, "sqlite3", None)
    before = database.read_bytes()
    result = desktop_preferences.DesktopPreferencesStore(database_path=database).read_dictionary()
    assert result.replacements == {"Ed Szarp": "EdSharp"}
    assert result.starred_words == ["wxPython"]
    assert not result.words
    assert database.read_bytes() == before


def test_normal_transcription_uses_polish_dictionary_and_local_override(monkeypatch):
    settings = {"language": "pl", "readFlowDictionary": True}
    vocabulary.save_entries(settings, [("NVDA", ""), ("ed szarp", "EdSharp")])
    shared = SimpleNamespace(words=["wxPython"], starred_words=[], replacements={"Ed Szarp": "Wrong"})
    monkeypatch.setattr(flow_client, "configured_dictionary", lambda settings, email, notify: shared)
    client = flow_client.FlowClient(SimpleNamespace(get_session=lambda: {"email": "account@example.test"}), object())
    captured = []

    def transcribe(audio, *, options):
        captured.append(options)
        return SimpleNamespace(final="NVDA i ed szarp")

    client._wispr_client = SimpleNamespace(transcribe=transcribe)
    assert client.transcribe_with_settings(b"test", settings, lambda text: None) == "NVDA i EdSharp"
    assert captured[0].languages[0].name == "PL"
    assert captured[0].dictionary == ["NVDA", "wxPython"]


def test_local_history_keeps_original_and_retry_separate_and_is_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "MAX_RECORDINGS", 1)
    store = history.HistoryStore(tmp_path, "user-1")
    identifier = store.add(b"recording", "pierwotny")
    with pytest.raises(history.HistoryFullError):
        store.add(b"next", "drugi")
    store.update(identifier, "ponowiony", retry=True)
    store.update(identifier, "ręcznie poprawiony")
    row, = store.list()
    assert (row["original"], row["retry"], row["edited"]) == ("pierwotny", "ponowiony", "ręcznie poprawiony")
    assert store.audio(identifier) == b"recording"
    assert not history.HistoryStore(tmp_path, "user-2").list()
    store.remove(identifier)
    assert not store.list()
    assert not store.audio_path(identifier).exists()
