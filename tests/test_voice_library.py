"""shared/voice_library.py: folder głosów rozpoznawany sam (user 2026-10-23) + zgodność
ze starym voice_library.json."""
from __future__ import annotations

import json
from pathlib import Path

from shared.voice_library import add_voice, load_voice_library, scan_voices, voice_name


def test_folder_voices_named_from_files_and_rename_follows(tmp_path: Path):
    folder = tmp_path / "glosy"
    folder.mkdir()
    (folder / "lektor_film.wav").write_bytes(b"RIFF")
    (folder / "Lektor-ElevenLabs 2.mp3").write_bytes(b"ID3")
    (folder / "notatki.txt").write_text("nie głos")
    (folder / ".synthesis_cache").mkdir()  # cache przygotowanych próbek - nie głos
    (folder / ".synthesis_cache" / "x.wav").write_bytes(b"RIFF")
    voices = scan_voices(folder)
    assert set(voices) == {"Lektor film", "Lektor ElevenLabs 2"}
    (folder / "lektor_film.wav").rename(folder / "stary_lektor.wav")
    assert "Stary lektor" in scan_voices(folder) and "Lektor film" not in scan_voices(folder)


def test_same_name_different_formats_get_numbered(tmp_path: Path):
    (tmp_path / "lektor.wav").write_bytes(b"RIFF")
    (tmp_path / "lektor.mp3").write_bytes(b"ID3")
    assert set(scan_voices(tmp_path)) == {"Lektor", "Lektor (2)"}
    assert voice_name(Path("a_b-c  d.wav")) == "A b c d"


def test_legacy_json_kept_only_for_existing_files(tmp_path: Path):
    folder, legacy = tmp_path / "glosy", tmp_path / "voice_library.json"
    folder.mkdir()
    (folder / "lektor.wav").write_bytes(b"RIFF")
    outside = tmp_path / "moj.wav"
    outside.write_bytes(b"RIFF")
    legacy.write_text(json.dumps({"Mój": str(outside), "Usunięty": str(tmp_path / "brak.wav"),
                                  "Dubel": str(folder / "lektor.wav")}), encoding="utf-8")
    assert load_voice_library(legacy, folder) == {"Lektor": str(folder / "lektor.wav"), "Mój": str(outside)}


def test_missing_or_broken_sources_give_empty_library(tmp_path: Path):
    broken = tmp_path / "voice_library.json"
    broken.write_text("{nie json", encoding="utf-8")
    assert load_voice_library(broken, tmp_path / "brak") == {}
    broken.write_text("[1, 2]", encoding="utf-8")
    assert load_voice_library(broken, tmp_path / "brak") == {}


def test_add_voice_copies_into_folder_without_overwriting(tmp_path: Path):
    folder = tmp_path / "glosy"
    source = tmp_path / "nagranie.wav"
    source.write_bytes(b"RIFF1")
    first = add_voice("Mój lektor!", str(source), folder)
    assert Path(first) == folder / "Mój_lektor.wav" and source.is_file()  # kopia, oryginał zostaje
    source.write_bytes(b"RIFF2")
    second = add_voice("Mój lektor!", str(source), folder)
    assert Path(second) == folder / "Mój_lektor_2.wav" and Path(first).read_bytes() == b"RIFF1"
    assert set(scan_voices(folder)) == {"Mój lektor", "Mój lektor 2"}
