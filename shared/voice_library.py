"""Biblioteka głosów lektora: folder, do którego user wrzuca nagrania, a program sam je
rozpoznaje (user 2026-10-23: "folder do którego wrzucam audio lektorów i program sam
rozpoznaje" - wcześniej ręczny voice_library.json rozjeżdżał się po zmianie nazw plików).

Nazwa głosu = nazwa pliku ("lektor_film.wav" -> "Lektor film"), więc zmiana nazwy pliku
to zmiana nazwy głosu. Stary voice_library.json jest dalej czytany (zgodność), ale tylko
wpisy, których plik istnieje. Folder i JSON świadomie poza gitem - to osobiste próbki.
Program NIE sprawdza zgody: user wrzuca tylko własny głos albo taki, na który ma zgodę
(CLAUDE.md, klonowanie głosu) - przypomina o tym GUI przy dodawaniu.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from shared import constants as C

VOICE_LIBRARY_PATH = Path(r"D:\Narrator\voice_library.json")
VOICES_DIR = Path(C.VOICES_DIR)


def voice_name(path: Path) -> str:
    """"lektor_film_2.wav" -> "Lektor film 2" - czytelna nazwa z nazwy pliku."""
    text = re.sub(r"[_\-\s]+", " ", path.stem).strip()
    return text[:1].upper() + text[1:] if text else path.name


def scan_voices(folder: Path = VOICES_DIR) -> dict[str, str]:
    """Nagrania leżące bezpośrednio w folderze (bez podfolderów - tam jest cache
    przygotowanych próbek .synthesis_cache)."""
    if not folder.is_dir():
        return {}
    voices: dict[str, str] = {}
    for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
        if path.is_file() and path.suffix.lower() in C.VOICE_EXTENSIONS and not path.name.startswith("."):
            name, number = voice_name(path), 2
            while name in voices:  # "lektor.wav" i "lektor.mp3" -> dwa wpisy
                name, number = f"{voice_name(path)} ({number})", number + 1
            voices[name] = str(path)
    return voices


def _legacy_json(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(name): str(voice) for name, voice in data.items() if Path(str(voice)).is_file()}


def load_voice_library(path: Path = VOICE_LIBRARY_PATH, folder: Path = VOICES_DIR) -> dict[str, str]:
    """{nazwa: ścieżka}: najpierw folder głosów, potem stare wpisy JSON z istniejącymi
    plikami spoza folderu. Nigdy nie wywala GUI - brak folderu/pliku to pusta lista."""
    voices = scan_voices(folder)
    known = {Path(voice).resolve() for voice in voices.values()}
    for name, voice in _legacy_json(path).items():
        if Path(voice).resolve() not in known and name not in voices:
            voices[name] = voice
    return voices


def add_voice(name: str, voice_path: str, folder: Path = VOICES_DIR) -> str:
    """Kopiuje nagranie do folderu głosów pod nazwą z kreatora i zwraca nową ścieżkę.
    Wywołujący musi wcześniej przypomnieć o zgodzie (CLAUDE.md, klonowanie głosu)."""
    source = Path(voice_path)
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w\- ]+", "", name).strip().replace(" ", "_") or source.stem
    target = folder / f"{stem}{source.suffix.lower()}"
    number = 2
    while target.exists() and target.resolve() != source.resolve():
        target = folder / f"{stem}_{number}{source.suffix.lower()}"
        number += 1
    if target.resolve() != source.resolve():
        shutil.copy2(source, target)
    return str(target)
