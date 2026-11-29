"""UE3 osobno od UE4: UPK/SoundNodeWave zamiast PAK/locres.
Borderlands 1: głosy w pakietach VO (UE Viewer pod config.umodel, nie dependency pip).
Borderlands 2: głosy w paczkach Wwise .pck, klucz = etykieta cue w .wem (wwise_pck.py),
do WAV przez vgmstream (config.vgmstream). Teksty i nagrania DLC (<gra>/DLC/*) też.
Polska lokalizacja w grze (Localization/POL, np. spolszczenie) = gotowe RawLine.translation.
"""
from __future__ import annotations
import hashlib
import json
import re
import tempfile
import warnings
from pathlib import Path
from typing import Iterator
from shared.constants import (EXTRACT_CONFIDENT, EXTRACT_ABSENT, EXTRACT_VGMSTREAM_BATCH,
                              EXTRACT_UE3_POLISH_DIR, EXTRACT_UE3_POLISH_FONT_REMAP, EXTRACT_WEM_HEAD_BYTES,
                              EXTRACT_WWISE_LANGUAGE_DIRS)
from shared.models import RawLine, RawVoiceClip, LineKind
from shared.progress import Reporter
from studio.extract.common import LinkedExtractor, audio_clip, run_tool
from studio.extract.wwise_pck import PackedFile, cue_labels, read_akpk

_QUOTED = re.compile(r'"((?:\\.|[^"\\])*)"')
_SUBTITLE = re.compile(r'Subtitles\[(\d+)\]', re.IGNORECASE)

def decode_int(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if b"\x00" in raw:
        return raw.decode("utf-16-le")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")

def unquote(value: str) -> str:
    return re.sub(r'\\(["\\nr])', lambda m: {"n": "\n", "r": "\r"}.get(m[1], m[1]), value)

_POLISH_LETTERS = frozenset("ąćęłńśźżĄĆĘŁŃŚŹŻ")
_FONT_REMAP = str.maketrans(EXTRACT_UE3_POLISH_FONT_REMAP)

def uses_font_remap(text: str) -> bool:
    """Plik spolszczenia z podmienioną czcionką (zastępcze znaki Latin-1 zamiast liter)?
    Ten sam folder POL ma też pliki z prawdziwymi polskimi literami - tych nie ruszamy."""
    remapped = sum(text.count(char) for char in EXTRACT_UE3_POLISH_FONT_REMAP)
    return remapped > sum(text.count(char) for char in _POLISH_LETTERS)

def polish_letters(text: str) -> str:
    return text.translate(_FONT_REMAP)

def _translation_key(path: Path, line: RawLine) -> str:
    """Klucz wspólny dla Foo.int i Foo.pol: kwestie mają sam klucz sekcji, reszta
    nazwę pliku w kluczu - tę bierzemy bez rozszerzenia."""
    ref = line.source_ref or ""
    if ref.startswith(path.name + "/"):
        ref = path.stem + ref[len(path.name):]
    return ref.casefold()

class Unreal3Extractor(LinkedExtractor):
    name = "unreal3"

    # Borderlands 1: CookedPC; Borderlands 2 (real bug 2026-10-23): CookedPCConsole -
    # bez tego wykrywanie wybierało "generic", który mielił grę 30 min na ~1 mln śmieci.
    COOKED_DIRS = ("CookedPC", "CookedPCConsole")

    @classmethod
    def root(cls, game_path: Path) -> Path:
        for cooked in cls.COOKED_DIRS:
            if (game_path / cooked).is_dir():
                return game_path
        candidates = sorted(p.parent for cooked in cls.COOKED_DIRS for p in game_path.glob(f"*/{cooked}")
                            if p.is_dir())
        return candidates[0] if candidates else game_path / "WillowGame"

    @classmethod
    def cooked(cls, game_path: Path) -> Path:
        root = cls.root(game_path)
        return next((root / name for name in cls.COOKED_DIRS if (root / name).is_dir()), root / "CookedPC")

    def detect(self, game_path: Path) -> float:
        return EXTRACT_CONFIDENT if self.cooked(game_path).is_dir() else EXTRACT_ABSENT

    def dlc_dirs(self, game_path: Path) -> list[Path]:
        """Treść DLC (BL2): <gra>/DLC/<nazwa>/{Compat,Lic}/ - teksty w Compat/Localization,
        nagrania w Lic/Audio (Lilac/Tulip: Compat/Audio). Kolejność alfabetyczna."""
        return sorted(path for path in (self.root(game_path).parent / "DLC").glob("*/*") if path.is_dir())

    def extract_text(self, game_path: Path) -> Iterator[RawLine]:
        # Podstawka, potem DLC. Ta sama sekcja w kilku plikach (np. Iris: VO i VOCT,
        # Allium nadpisuje kwestie Poppaba z podstawki) to ~1% kwestii i prawie zawsze
        # ten sam tekst inną wielkością liter - pierwszy wygrywa, bo lines.db i
        # parowanie z nagraniem wymagają jednego wiersza na klucz.
        folders = [self.root(game_path)] + self.dlc_dirs(game_path)
        polish = self._polish_translations(folders)
        seen: set[str] = set()
        for folder in folders:
            for path in sorted((folder / "Localization" / self.config.language).glob("*")):
                if path.suffix.lower() != ".int":
                    continue
                for line in self._parse_int(path):
                    key = (line.source_ref or "").casefold()
                    if key not in seen:
                        seen.add(key)
                        translation = polish.get(_translation_key(path, line))
                        if translation and translation != line.text:  # nieprzetłumaczone = kopia angielskiego
                            line.translation = translation
                        yield line

    def _polish_translations(self, folders: list[Path]) -> dict[str, str]:
        """Polska lokalizacja zainstalowana w grze (Localization/POL/*.pol) - te linie
        nie idą do tłumacza, reszta (czego spolszczenie nie objęło) tak."""
        if self.config.language.upper() == EXTRACT_UE3_POLISH_DIR:
            return {}
        out: dict[str, str] = {}
        for folder in folders:
            for path in sorted((folder / "Localization" / EXTRACT_UE3_POLISH_DIR).glob("*")):
                if path.suffix.lower() not in (".pol", ".int"):
                    continue
                remap = uses_font_remap(decode_int(path))
                for line in self._parse_int(path):
                    text = polish_letters(line.text) if remap else line.text
                    out.setdefault(_translation_key(path, line), text)
        return out

    def _parse_int(self, path: Path) -> Iterator[RawLine]:
        section = ""
        values: list[tuple[str, str]] = []
        def flush() -> Iterator[RawLine]:
            subtitles: list[tuple[int, str]] = []
            for key, value in values:
                match = _SUBTITLE.fullmatch(key)
                quoted = _QUOTED.search(value)
                if match and quoted:
                    subtitles.append((int(match[1]), unquote(quoted[1])))
                elif quoted and quoted[1]:
                    text = unquote(quoted[1])
                    is_spoken = key.casefold() == "spokentext"
                    ref = section.split()[0].rsplit(".", 1)[-1] if is_spoken else f"{path.name}/{section}/{key}"
                    yield RawLine(text=text, source_ref=ref, context_id=f"{path.name}/{section}",
                                  kind=LineKind.DIALOG if is_spoken else None)
            if subtitles:
                text = "\n".join(value for _, value in sorted(subtitles) if value)
                if text:
                    yield RawLine(text=text, source_ref=section.split()[0].rsplit(".", 1)[-1],
                                  context_id=f"{path.name}/{section}", kind=LineKind.DIALOG)
        for raw in decode_int(path).splitlines():
            line = raw.strip()
            if not line or line.startswith((";", "#")):
                continue
            if line.startswith("[") and line.endswith("]"):
                yield from flush()
                section, values = line[1:-1], []
            elif "=" in line and section:
                key, value = line.split("=", 1)
                values.append((key.strip(), value.strip()))
        yield from flush()

    def wwise_packs(self, game_path: Path) -> list[Path]:
        """Paczki .wem Wwise: podstawka, potem DLC; w każdej najpierw folder językowy
        (tam są dialogi), potem wspólna."""
        folder = EXTRACT_WWISE_LANGUAGE_DIRS.get(self.config.language.upper(), self.config.language)
        packs: list[Path] = []
        for audio in [self.cooked(game_path)] + [dlc / "Audio" for dlc in self.dlc_dirs(game_path)]:
            packs += sorted((audio / folder).glob("Audio_Streaming*.pck")) + sorted(audio.glob("Audio_Streaming*.pck"))
        return packs

    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]:
        if self.wwise_packs(game_path):
            yield from self._wwise_audio(game_path)
            return
        source = self.cooked(game_path) / "Packages/Audio/VO"
        self.config.output.mkdir(parents=True, exist_ok=True)
        packages = sorted(source.glob(self.config.package_glob))
        progress = Reporter("nagrania", len(packages))
        for done, package in enumerate(packages, start=1):
            progress(done - 1)
            # Checkpoint per pakiet: hash zawartości i ustawień; marker dopiero po sukcesie.
            digest = hashlib.sha256(package.read_bytes() + self.config.game_override.encode() +
                                    str(self.config.umodel.resolve()).encode()).hexdigest()
            target = self.config.output / digest
            marker = target / "complete.json"
            if marker.exists():
                paths = [target / item for item in json.loads(marker.read_text(encoding="utf-8"))]
                if all(path.is_file() for path in paths):
                    for path in paths:
                        yield audio_clip(path, path.stem)
                    continue
            with tempfile.TemporaryDirectory(dir=self.config.output) as temporary:
                work = Path(temporary)
                run_tool(self.config.umodel, ["-export", "-sounds", f"-out={work}",
                         f"-game={self.config.game_override}", str(package.resolve())], self.config.timeout_s)
                exported = sorted(work.rglob("*.ogg"))
                if not exported:
                    # umodel wykonał się poprawnie, ale pakiet legalnie nie ma
                    # eksportowalnych dźwięków (np. same referencje/placeholdery) -
                    # to nie jest błąd narzędzia, tylko własność konkretnego pakietu.
                    # Wcześniej to przerywało całą partię jednym takim pakietem.
                    warnings.warn(f"Pakiet bez eksportowalnych dźwięków, pomijam: {package}", stacklevel=2)
                    target.mkdir(parents=True, exist_ok=True)
                    marker.write_text(json.dumps([]), encoding="utf-8")
                    continue
                names: list[str] = []
                for path in exported:
                    relative = path.relative_to(work)
                    destination = target / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(path.read_bytes())
                    names.append(relative.as_posix())
                marker.write_text(json.dumps(names), encoding="utf-8")
            for item in names:
                path = target / item
                yield audio_clip(path, path.stem)
        progress(len(packages))

    def _wwise_audio(self, game_path: Path) -> Iterator[RawVoiceClip]:
        """Dialogi z paczek Wwise (BL2): .wem z etykietą cue = nazwa sekcji napisu ->
        WAV nazwany jak sekcja. Gotowy WAV z poprzedniego przebiegu nie jest
        konwertowany drugi raz (checkpoint per kwestia)."""
        keys = {line.source_ref.casefold(): line.source_ref for line in self.extract_text(game_path)
                if line.kind == LineKind.DIALOG and line.source_ref}
        chosen: dict[str, PackedFile] = {}
        for pck in self.wwise_packs(game_path):
            _, streams = read_akpk(pck)
            with pck.open("rb") as source:
                for entry in streams:
                    source.seek(entry.offset)
                    head = source.read(min(entry.size, EXTRACT_WEM_HEAD_BYTES))
                    labels = cue_labels(head)
                    if labels is None:  # długi nagłówek (np. tablica seek) - czytamy całość
                        labels = cue_labels(head + source.read(entry.size - len(head))) or []
                    # Plik z dwiema kwestiami dałby ten sam dźwięk dwóm liniom - odcisk
                    # by je mylił; ta sama kwestia w dwóch plikach - pierwszy wygrywa
                    # (folder językowy przed wspólnym, potem kolejność w paczce).
                    matched = {label.casefold() for label in labels} & keys.keys()
                    if len(matched) == 1 and (key := matched.pop()) not in chosen:
                        chosen[key] = entry
        output = self.config.output
        output.mkdir(parents=True, exist_ok=True)
        pending = [key for key in sorted(chosen) if not (output / f"{keys[key]}.wav").is_file()]
        progress = Reporter("nagrania", len(chosen))
        done = len(chosen) - len(pending)
        for start in range(0, len(pending), EXTRACT_VGMSTREAM_BATCH):
            progress(done)
            batch = [keys[key] for key in pending[start:start + EXTRACT_VGMSTREAM_BATCH]]
            with tempfile.TemporaryDirectory(dir=output) as temporary:
                work = Path(temporary)
                for name in batch:
                    (work / f"{name}.wem").write_bytes(chosen[name.casefold()].read())
                self._vgmstream([work / f"{name}.wem" for name in batch])
                for name in batch:
                    wav = work / f"{name}.wem.wav"
                    if wav.is_file():
                        wav.replace(output / f"{name}.wav")
                    else:
                        warnings.warn(f"vgmstream nie zdekodował nagrania, pomijam: {name}", stacklevel=2)
            done += len(batch)
        progress(len(chosen))
        for key in sorted(chosen):
            path = output / f"{keys[key]}.wav"
            if path.is_file():
                yield audio_clip(path, keys[key])

    def _vgmstream(self, wems: list[Path]) -> None:
        """Jedna paczka plików na proces; gdy vgmstream padnie na którymś, reszta
        partii idzie pojedynczo - jeden zły plik nie przerywa całej ekstrakcji."""
        def convert(files: list[Path]) -> None:
            # "?f" = ścieżka wejścia tak, jak ją podano (pełna) - wyjście ląduje obok jako .wem.wav.
            run_tool(self.config.vgmstream, ["-i", "-o", "?f.wav", *(str(path.resolve()) for path in files)],
                     self.config.timeout_s)
        try:
            convert(wems)
        except RuntimeError:
            for wem in wems:
                if not wem.with_name(wem.name + ".wav").is_file():
                    try:
                        convert([wem])
                    except RuntimeError:
                        pass  # brak WAV zgłasza wywołujący, z nazwą kwestii
