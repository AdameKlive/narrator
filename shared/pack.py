"""Format voice packa i manifestu (sekcja 6.5).

voicepack/
├── manifest.json      # gra, wersja, hash plików, aktywne źródła sync, głos
├── lines.db           # SQLite: linie + indeks odcisków
├── glossary.json
├── characters.json
└── audio/{xx}/{hash}.opus

Audio jest content-addressed: hash z (tekst + głos + parametry). Numeracja
pozycyjna rozjeżdżałaby się przy każdej regeneracji i przy aktualizacji gry.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
import sqlite3

from shared.constants import PACK_AUDIO_FORMAT, PACK_CHECK_SAMPLE_SIZE
from shared.models import Manifest, VoiceConfig

MANIFEST_FILENAME = "manifest.json"
DB_FILENAME = "lines.db"
GLOSSARY_FILENAME = "glossary.json"
CHARACTERS_FILENAME = "characters.json"
AUDIO_DIRNAME = "audio"


def audio_content_hash(text: str, voice: VoiceConfig, *,
                       parameters: dict[str, str | int | float | None] | None = None) -> str:
    """Hash stabilny między regeneracjami - klucz cache'a audio."""
    data: dict[str, object] = {"text": text, "voice": voice.model_dump()}
    if parameters is not None:
        data["parameters"] = parameters
    payload = json.dumps(
        data,
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def audio_path(pack_root: Path, content_hash: str) -> Path:
    """audio/{xx}/{hash}.opus - dwuznakowy prefiks jako podkatalog (unika jednego wielkiego folderu)."""
    return pack_root / AUDIO_DIRNAME / content_hash[:2] / f"{content_hash}.{PACK_AUDIO_FORMAT}"


def pack_layout(pack_root: Path) -> dict[str, Path]:
    return {
        "manifest": pack_root / MANIFEST_FILENAME,
        "db": pack_root / DB_FILENAME,
        "glossary": pack_root / GLOSSARY_FILENAME,
        "characters": pack_root / CHARACTERS_FILENAME,
        "audio_dir": pack_root / AUDIO_DIRNAME,
    }


def write_manifest(pack_root: Path, manifest: Manifest) -> None:
    layout = pack_layout(pack_root)
    layout["manifest"].write_text(
        manifest.model_dump_json(indent=2), encoding="utf-8"
    )


def read_manifest(pack_root: Path) -> Manifest:
    layout = pack_layout(pack_root)
    return Manifest.model_validate_json(layout["manifest"].read_text(encoding="utf-8"))


@dataclass
class PackCheck:
    """Wynik kontroli packa przed startem runtime.playback (GUI, pierwszy test).

    `ready` mówi tylko, czy start jest bezpieczny - liczba linii bez audio
    to normalny stan roboczej bazy, nie błąd (sekcja "baza badawcza to nie
    gotowy voice pack", `docs/CLAUDE_GUI_FIRST_TEST_HANDOFF.md`).
    """

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    lines_total: int = 0
    lines_with_audio: int = 0
    lines_with_voice_ref: int = 0

    @property
    def ready(self) -> bool:
        return not self.errors


def check_pack(pack_root: Path, *, verify_waveform: bool = False,
               prefix_index: Path | None = None) -> PackCheck:
    """Kontrola przed Start (nie duplikuje walidacji runtime, tylko zgaduje
    wcześniej te same przyczyny, żeby GUI pokazało je czytelnie zamiast
    traktować brak audio jako "brak rozpoznania")."""
    result = PackCheck()
    layout = pack_layout(pack_root)
    if not layout["db"].is_file():
        result.errors.append(f'Brak bazy: {layout["db"]}')
        return result
    try:
        uri = layout["db"].resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.execute("SELECT id,audio_hash,voice_ref FROM lines LIMIT 0")
            conn.execute("SELECT hash,line_id,offset_ms FROM fingerprints LIMIT 0")
            result.lines_total = conn.execute("SELECT COUNT(*) FROM lines").fetchone()[0]
            result.lines_with_audio = conn.execute(
                "SELECT COUNT(*) FROM lines WHERE audio_hash IS NOT NULL").fetchone()[0]
            result.lines_with_voice_ref = conn.execute(
                "SELECT COUNT(*) FROM lines WHERE voice_ref IS NOT NULL").fetchone()[0]
            sample_hashes = [row[0] for row in conn.execute(
                "SELECT audio_hash FROM lines WHERE audio_hash IS NOT NULL "
                "ORDER BY id LIMIT ?", (PACK_CHECK_SAMPLE_SIZE,))]
    except sqlite3.DatabaseError as exc:
        result.errors.append(f"Baza uszkodzona lub zły format: {exc}")
        return result
    except sqlite3.OperationalError as exc:
        result.errors.append(f"Bazie brakuje oczekiwanych tabel/kolumn: {exc}")
        return result
    if result.lines_total == 0:
        result.errors.append("Baza jest pusta (0 linii)")
    if result.lines_with_audio == 0:
        result.errors.append("Żadna linia nie ma gotowego audio - najpierw uruchom syntezę")
    missing = [h for h in sample_hashes if not audio_path(pack_root, h).is_file()]
    if missing:
        result.warnings.append(
            f"{len(missing)}/{len(sample_hashes)} sprawdzonych plików audio brakuje na dysku "
            "mimo wpisu w bazie (audio_hash bez pliku)")
    if not layout["audio_dir"].is_dir():
        result.errors.append(f'Brak katalogu audio: {layout["audio_dir"]}')
    if not layout["manifest"].is_file():
        result.warnings.append("Brak manifest.json - GUI nie pokaże gry/głosu packa")
    if verify_waveform and result.lines_with_voice_ref == 0:
        result.errors.append(
            "--verify-waveform wymaga oryginałów voice_ref, a żadna linia ich nie ma")
    if prefix_index is not None and not prefix_index.is_file():
        result.errors.append(f"Wskazany indeks początków nie istnieje: {prefix_index}")
    if prefix_index is not None and not verify_waveform:
        result.errors.append("Indeks początków wymaga włączonej weryfikacji waveform")
    return result
