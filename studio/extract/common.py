"""Wspólne łączenie po jawnym ID; nie zgadujemy na podstawie kolejności."""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
from typing import Iterator, Protocol
import shutil
import subprocess
import soundfile as sf
from pydantic import BaseModel, Field
from shared.constants import EXTRACT_AUDIO_EXTENSIONS, EXTRACT_TOOL_TIMEOUT_S, MS_PER_SECOND
from shared.models import RawLine, RawVoiceClip
from shared.proc import NO_WINDOW

class ExtractConfig(BaseModel):
    output: Path = Path("artifacts/extract/audio")
    umodel: Path = Path("umodel_64.exe")
    vgmstream: Path = Path("vgmstream-cli.exe")
    game_override: str = "border"
    language: str = "INT"
    package_glob: str = "*_WAV.upk"
    timeout_s: float = Field(default=EXTRACT_TOOL_TIMEOUT_S, gt=0)

class WhisperLinker(Protocol):
    def link(self, lines: list[RawLine], clips: list[RawVoiceClip]) -> Iterator[tuple[RawLine, RawVoiceClip]]: ...

class DeferredWhisperLinker:
    def link(self, lines: list[RawLine], clips: list[RawVoiceClip]) -> Iterator[tuple[RawLine, RawVoiceClip]]:
        # Świadomie odłożone: model Whisper i fuzzy matching wymagają osobnego etapu.
        raise NotImplementedError("Fallback Whisper jest Świadomie odłożony; skonfiguruj własny WhisperLinker.")

class LinkedExtractor:
    def __init__(self, config: ExtractConfig | None = None, fallback: WhisperLinker | None = None) -> None:
        self.config = config or ExtractConfig()
        self.fallback = fallback

    def link(self, lines: Iterator[RawLine], clips: Iterator[RawVoiceClip]) -> Iterator[tuple[RawLine, RawVoiceClip]]:
        all_lines = list(lines)
        by_ref: dict[str, list[RawLine]] = defaultdict(list)
        for line in all_lines:
            if line.source_ref:
                by_ref[line.source_ref.casefold()].append(line)
        unmatched: list[RawVoiceClip] = []
        for clip in clips:
            candidates = by_ref.get((clip.line_ref or "").casefold(), [])
            if len(candidates) == 1:
                yield candidates[0], clip
            else:
                unmatched.append(clip)
        if unmatched and self.fallback is not None:
            yield from self.fallback.link(all_lines, unmatched)


def audio_clip(path: Path, ref: str | None = None) -> RawVoiceClip:
    try:
        info = sf.info(str(path))
        duration = round(info.duration * MS_PER_SECOND)
    except (RuntimeError, OSError):
        duration = None
    return RawVoiceClip(path=path.resolve(), line_ref=ref, duration_ms=duration)


def loose_audio(root: Path) -> Iterator[RawVoiceClip]:
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in EXTRACT_AUDIO_EXTENSIONS:
            yield audio_clip(path, path.relative_to(root).with_suffix("").as_posix())


def run_tool(binary: Path, arguments: list[str], timeout: float) -> str:
    executable = str(binary.resolve()) if binary.is_file() else shutil.which(str(binary))
    if executable is None:
        raise FileNotFoundError(f"Brak narzędzia {binary}; ustaw ścieżkę do wymaganej binarki.")
    result = subprocess.run([executable, *arguments], capture_output=True, text=True,
                            errors="replace", timeout=timeout, check=False, creationflags=NO_WINDOW)
    if result.returncode:
        raise RuntimeError(f"{binary.name}: kod {result.returncode}: {result.stdout} {result.stderr}")
    return result.stdout
