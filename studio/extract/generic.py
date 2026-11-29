"""Odpowiednik strings w Pythonie: kandydaci, bez klasyfikacji LLM."""
from __future__ import annotations
import re
import warnings
from pathlib import Path
from typing import Iterator
from shared.constants import EXTRACT_ABSENT, EXTRACT_GENERIC_CONFIDENCE, EXTRACT_MIN_STRING, EXTRACT_MAX_BINARY_BYTES
from shared.constants import EXTRACT_GENERIC_SKIP_SUFFIXES
from shared.models import RawLine, RawVoiceClip
from shared.progress import Reporter
from studio.extract.common import LinkedExtractor, loose_audio

class GenericExtractor(LinkedExtractor):
    name = "generic"

    def detect(self, game_path: Path) -> float:
        return EXTRACT_GENERIC_CONFIDENCE if game_path.exists() else EXTRACT_ABSENT

    def extract_text(self, game_path: Path) -> Iterator[RawLine]:
        paths = [game_path] if game_path.is_file() else sorted(game_path.rglob("*"))
        paths = [p for p in paths if p.is_file() and p.suffix.lower() not in EXTRACT_GENERIC_SKIP_SUFFIXES]
        progress = Reporter("pliki", len(paths))
        for done, path in enumerate(paths, start=1):
            progress(done)
            if self.config.output.resolve() in path.resolve().parents:
                continue
            if path.stat().st_size > EXTRACT_MAX_BINARY_BYTES:
                warnings.warn(f"Pominięty duży plik: {path}", stacklevel=2)
                continue
            data = path.read_bytes()
            # Zachowujemy offset i kodowanie; UTF-16LE również przy nieparzystym offsecie.
            patterns = [("utf-8", rb"[\x20-\x7e\x80-\xff]{%d,}" % EXTRACT_MIN_STRING),
                        ("utf-16-le", rb"(?:[\x20-\x7e]\x00){%d,}" % EXTRACT_MIN_STRING)]
            occupied: set[int] = set()
            for encoding, pattern in patterns:
                for match in re.finditer(pattern, data):
                    start = match.start()
                    raw = match[0]
                    if encoding == "utf-16-le":
                        while raw and start in occupied:
                            raw = raw[2:]
                            start += 2
                    try:
                        text = raw.decode(encoding).strip()
                    except UnicodeDecodeError:
                        continue
                    if len(text) >= EXTRACT_MIN_STRING and " " in text and any(c.isalpha() for c in text):
                        occupied.update(range(start, match.end()))
                        relative = path.name if game_path.is_file() else path.relative_to(game_path).as_posix()
                        yield RawLine(text=text, source_ref=f"{relative}@{encoding}:{start}", context_id=relative)

    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]:
        yield from loose_audio(game_path)
