"""Extractor dla Unreal Engine 4/5: teksty z tabel lokalizacji (.locres) w .pak.

Pierwsza gra: Clive Barker's Hellraiser: Revival (UE5, 2026-10-19) - wcześniej
leciała przez "generic" i dawała 264 tys. śmieci z DLL-i zamiast dialogów.
Audio: dialogi z IoStore + biblioteki Wwise (ue_iostore.py), dopasowane do
napisów po kluczu - pozwala rozpoznawać kwestie po dźwięku (odcisk), nie tylko OCR.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

from shared.constants import EXTRACT_ABSENT, EXTRACT_CONFIDENT
from shared.models import LineKind, RawLine, RawVoiceClip
from shared.progress import Reporter
from studio.extract.common import LinkedExtractor, audio_clip, run_tool
from studio.extract.ue_iostore import Container, WwiseMedia, library_index, packaged_file_hashes
from studio.extract.ue_pak import list_pak, parse_locres, read_entry

# Domyślny język z ExtractConfig to "INT" (UE3); w UE4/5 angielski to "en".
_UE3_TO_UE4_LANGUAGE = {"INT": "en", "": "en"}


def line_kind(namespace: str, key: str) -> LineKind:
    """Rodzaj linii z przestrzeni nazw UE - zgadywany po konwencjach nazw.
    "ST_VO_*" (String Table Voice Over) to napisy dialogów - zweryfikowane na
    Hellraiserze; reszta heurystyka, służy tylko do filtrowania/podglądu."""
    if namespace.upper().startswith(("ST_VO", "VO_", "DIALOG", "SUBTITLE")) or "subtitle" in key.lower():
        return LineKind.DIALOG
    if re.search(r"description|lore|recap|objective", namespace, re.I):
        return LineKind.DESC
    if re.search(r"item|charm|skin|weapon", namespace, re.I):
        return LineKind.ITEM
    return LineKind.UI


class UnrealExtractor(LinkedExtractor):
    name = "unreal"

    def _paks(self, game_path: Path) -> list[Path]:
        return sorted(game_path.glob("*/Content/Paks/*.pak")) + sorted(game_path.glob("Content/Paks/*.pak"))

    def detect(self, game_path: Path) -> float:
        return EXTRACT_CONFIDENT if self._paks(game_path) else EXTRACT_ABSENT

    def extract_text(self, game_path: Path) -> Iterator[RawLine]:
        language = _UE3_TO_UE4_LANGUAGE.get(self.config.language, self.config.language)
        seen: set[str] = set()
        for pak in self._paks(game_path):
            for entry in list_pak(pak):
                parts = entry.path.split("/")
                # .../<Projekt>/Content/Localization/<Cel>/<język>/<Cel>.locres; teksty
                # silnika (Engine/...) to komunikaty systemowe, nie gra.
                if (not entry.path.endswith(".locres") or parts[0] == "Engine"
                        or len(parts) < 3 or parts[-2] != language):
                    continue
                for namespace, key, text in parse_locres(read_entry(pak, entry)):
                    ref = f"{namespace}/{key}"
                    if not text.strip() or ref in seen:
                        continue
                    seen.add(ref)
                    # Klucze dialogów UE często kończą się nazwą postaci
                    # (Hellraiser: VX_Mission01_..._Kv1I_Marlowe) - przyda się tłumaczeniu.
                    speaker = key.rsplit("_", 1)[-1] if key.startswith("VX_") and "_" in key else None
                    yield RawLine(text=text, speaker=speaker, context_id=namespace or None,
                                  kind=line_kind(namespace, key), source_ref=ref)

    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]:
        """Nagrania dialogów z IoStore + biblioteki Wwise (patrz ue_iostore.py).
        Szukamy tylko zasobów nazwanych jak klucz napisu - reszta (efekty,
        muzyka) nie ma czego dopasować i tylko zajmowałaby dysk."""
        keys = {line.source_ref.split("/", 1)[-1] for line in self.extract_text(game_path)
                if line.kind == LineKind.DIALOG and line.source_ref}
        containers = [Container.open(utoc) for pak in self._paks(game_path)[:1]
                      for utoc in sorted(pak.parent.glob("*.utoc"))]
        library: dict[bytes, WwiseMedia] = {}
        for container in containers:
            for path in container.files:
                if path.endswith("AssetLibrary.uasset") and path[:-7] + ".ubulk" in container.files:
                    library.update(library_index(container, path))
        if not library:
            return
        wem_dir, wav_dir = self.config.output / "wem", self.config.output
        wem_dir.mkdir(parents=True, exist_ok=True)
        done: set[str] = set()
        progress = Reporter("nagrania", len(keys))
        for container in containers:
            for path in container.files:
                stem = path.rsplit("/", 1)[-1][:-len(".uasset")] if path.endswith(".uasset") else ""
                if stem not in keys or stem in done:
                    continue
                done.add(stem)
                progress(len(done))
                target = wav_dir / f"{stem}.wav"
                if not target.is_file():
                    # Zdarzenie może wskazywać bank (BKHD) i kilka wariantów nagrania
                    # (np. losowe okrzyki "[grunts]") - bierzemy pierwsze prawdziwe .wem.
                    wem = None
                    for hash_, _ in packaged_file_hashes(container.read(path)):
                        media = library.get(hash_)
                        if media is not None:
                            data = media.container.read(media.ubulk, media.offset, media.size)
                            if data[:4] == b"RIFF":
                                wem = data
                                break
                    if wem is None:
                        continue  # zdarzenie bez nagrania (np. sam efekt)
                    source = wem_dir / f"{stem}.wem"
                    source.write_bytes(wem)
                    run_tool(self.config.vgmstream, ["-o", str(target.resolve()), str(source.resolve())],
                             self.config.timeout_s)
                    source.unlink()
                    if not target.is_file():
                        raise RuntimeError(f"vgmstream nie zapisał WAV: {stem}")
                yield audio_clip(target, stem)
        progress(progress.total)

    def link(self, lines: Iterator[RawLine], clips: Iterator[RawVoiceClip]) -> Iterator[tuple[RawLine, RawVoiceClip]]:
        # Klucz napisu "ST_VO_Mission01/VX_..." vs nazwa nagrania "VX_..." - wspólna jest
        # część po "/"; LinkedExtractor porównuje całe source_ref, więc tu własne parowanie.
        by_key = {line.source_ref.split("/", 1)[-1].casefold(): line for line in lines if line.source_ref}
        for clip in clips:
            line = by_key.get((clip.line_ref or "").casefold())
            if line is not None:
                yield line, clip
