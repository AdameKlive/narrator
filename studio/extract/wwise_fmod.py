"""Audio WEM/FSB/bank przez vgmstream; BNK wymaga wcześniejszego demultipleksowania.
Binarka pod config.vgmstream jest zewnętrznym narzędziem, nie pakietem pip.
"""
from __future__ import annotations
import hashlib
import re
from pathlib import Path
from typing import Iterator
from shared.constants import EXTRACT_BANK_EXTENSIONS, EXTRACT_CONFIDENT, EXTRACT_ABSENT
from shared.models import RawLine, RawVoiceClip
from studio.extract.common import LinkedExtractor, audio_clip, run_tool

class WwiseFmodExtractor(LinkedExtractor):
    name = "wwise_fmod"

    def detect(self, game_path: Path) -> float:
        return EXTRACT_CONFIDENT if any(p.suffix.lower() in EXTRACT_BANK_EXTENSIONS for p in game_path.rglob("*")) else EXTRACT_ABSENT

    def extract_text(self, game_path: Path) -> Iterator[RawLine]:
        # Bank dźwiękowy nie jest bazą napisów; tekst dostarcza ekstraktor silnika.
        return iter(())

    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]:
        for source in sorted(game_path.rglob("*")):
            if source.suffix.lower() not in EXTRACT_BANK_EXTENSIONS:
                continue
            if source.suffix.lower() == ".bnk":
                raise ValueError(f"BNK wymaga demultipleksowania do WEM (brak obsługi HIRC): {source}")
            metadata = run_tool(self.config.vgmstream, ["-m", str(source.resolve())], self.config.timeout_s)
            match = re.search(r"stream count:\s*(\d+)", metadata)
            count = int(match[1]) if match else 1
            if count < 1:
                raise ValueError(f"Nieprawidłowa liczba strumieni: {source}")
            relative = source.relative_to(game_path).with_suffix("").as_posix()
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            for stream in range(1, count + 1):
                target = self.config.output / digest / f"{stream}.wav"
                target.parent.mkdir(parents=True, exist_ok=True)
                run_tool(self.config.vgmstream, ["-s", str(stream), "-i", "-o", str(target.resolve()),
                         str(source.resolve())], self.config.timeout_s)
                if not target.is_file():
                    raise RuntimeError(f"vgmstream nie zapisał WAV: {source}, strumień {stream}")
                yield audio_clip(target, relative if count == 1 else f"{relative}/{stream}")
