"""Bloodborne (FromSoftware, zrzut PS4): oficjalne polskie napisy + angielskie głosy.

Teksty: msg/<język>/menu.msgbnd.dcx = DCX (zlib) -> BND4 -> FMG (UTF-16). Dialogi to FMG 1.
Głosy: sound/*_eng.fsb = FSB5 z ATRAC9, strumienie "v<numer>", do WAV przez vgmstream.
Powiązanie: param/gameparam/gameparam.parambnd.dcx -> TalkParam.param, pary napis -> nagranie.
Polski tekst gry to gotowe RawLine.translation, więc te linie omijają tłumacza.
"""
from __future__ import annotations

import re
import shutil
import struct
import tempfile
import zlib
from pathlib import Path
from typing import Iterator

from shared.constants import (EXTRACT_ABSENT, EXTRACT_CONFIDENT, EXTRACT_FROMSOFT_ENGLISH, EXTRACT_FROMSOFT_POLISH,
                              EXTRACT_FROMSOFT_TALK_FMG, EXTRACT_FROMSOFT_VOICE_SUFFIX)
from shared.models import LineKind, RawLine, RawVoiceClip
from shared.progress import Reporter
from studio.extract.common import LinkedExtractor, audio_clip, run_tool

_VOICE_NAME = re.compile(r"v(\d+)")
_INT = struct.Struct("<i")


def unpack_dcx(data: bytes) -> bytes:
    start = data.find(b"DCA\0")
    if start < 0:
        raise ValueError("To nie jest plik DCX")
    size = struct.unpack_from(">I", data, start + 4)[0]
    return zlib.decompress(data[start + size:])


def _wide_string(blob: bytes, offset: int) -> str:
    for end in range(offset, len(blob) - 1, 2):
        if blob[end:end + 2] == b"\0\0":
            return blob[offset:end].decode("utf-16-le", "replace")
    return blob[offset:].decode("utf-16-le", "replace")


def bnd4_files(bnd: bytes) -> list[tuple[str, int, bytes]]:
    """(nazwa, id, zawartość). Wpis kończy się polami offset/id/nazwa, także gdy ma rozmiar 64-bit."""
    if bnd[:4] != b"BND4":
        raise ValueError("To nie jest archiwum BND4")
    count = struct.unpack_from("<I", bnd, 0x0C)[0]
    size = struct.unpack_from("<Q", bnd, 0x20)[0]
    files = []
    for index in range(count):
        entry = bnd[0x40 + index * size:0x40 + (index + 1) * size]
        length = struct.unpack_from("<Q", entry, 8)[0]
        offset, file_id, name_offset = struct.unpack_from("<IiI", entry, size - 12)
        files.append((_wide_string(bnd, name_offset).rsplit("\\", 1)[-1], file_id, bnd[offset:offset + length]))
    return files


def read_fmg(blob: bytes) -> dict[int, str]:
    """FMG wersji 2 (little-endian, offsety 64-bit): grupy kolejnych id -> indeks w tabeli tekstów."""
    if blob[2] != 2:
        raise ValueError(f"Nieobsługiwana wersja FMG: {blob[2]}")
    groups = struct.unpack_from("<I", blob, 0x0C)[0]
    table = struct.unpack_from("<Q", blob, 0x18)[0]
    out: dict[int, str] = {}
    for group in range(groups):
        index, first, last = struct.unpack_from("<iii", blob, 0x28 + group * 16)
        for step in range(last - first + 1):
            offset = struct.unpack_from("<Q", blob, table + (index + step) * 8)[0]
            if offset:
                out[first + step] = _wide_string(blob, offset)
    return out


def talk_pairs(param: bytes, messages: set[int], voices: set[int]) -> dict[int, int]:
    """nagranie -> napis z TalkParam (64-bit PARAM: 24-bajtowe wpisy od 0x40). W wierszu napis stoi
    tuż przed nagraniem; kilka wierszy może wskazywać tę samą parę."""
    rows = struct.unpack_from("<H", param, 0x0A)[0]
    offsets = [struct.unpack_from("<Q", param, 0x40 + index * 24 + 8)[0] for index in range(rows)]
    size = offsets[1] - offsets[0] if rows > 1 else 0
    pairs: dict[int, int] = {}
    for offset in offsets:
        values = [_INT.unpack_from(param, offset + 4 * i)[0] for i in range(size // 4)]
        for message, voice in zip(values, values[1:]):
            if message in messages and voice in voices:
                pairs.setdefault(voice, message)
    return pairs


def fsb_stream_names(path: Path) -> list[str]:
    with path.open("rb") as source:
        header = source.read(0x3C)
        if header[:4] != b"FSB5":
            raise ValueError(f"To nie jest FSB5: {path.name}")
        count, sample_headers, names_size = struct.unpack_from("<III", header, 8)
        source.seek(0x3C + sample_headers)
        table = source.read(names_size)
    offsets = struct.unpack_from(f"<{count}I", table)
    return [table[offset:table.index(b"\0", offset)].decode("latin-1") for offset in offsets]


def _talk_table(root: Path, language: str) -> dict[int, str]:
    path = root / "msg" / language / "menu.msgbnd.dcx"
    for _name, file_id, blob in bnd4_files(unpack_dcx(path.read_bytes())):
        if file_id == EXTRACT_FROMSOFT_TALK_FMG:
            return read_fmg(blob)
    raise ValueError(f"Brak dialogów w {path}")


def _bank_voices(root: Path) -> dict[Path, list[int]]:
    voices: dict[Path, list[int]] = {}
    for bank in sorted((root / "sound").glob(f"*{EXTRACT_FROMSOFT_VOICE_SUFFIX}")):
        found = [int(match[1]) for name in fsb_stream_names(bank) if (match := _VOICE_NAME.fullmatch(name))]
        if found:
            voices[bank] = found
    return voices


def voice_messages(root: Path) -> dict[int, int]:
    """nagranie -> napis, tylko dla kwestii z tekstem."""
    params = dict((name, blob) for name, _id, blob in bnd4_files(unpack_dcx(
        (root / "param" / "gameparam" / "gameparam.parambnd.dcx").read_bytes())))
    messages = {message for message, text in _talk_table(root, EXTRACT_FROMSOFT_ENGLISH).items() if text.strip()}
    return talk_pairs(params["TalkParam.param"], messages, {v for found in _bank_voices(root).values() for v in found})


class FromSoftExtractor(LinkedExtractor):
    name = "fromsoft"

    @staticmethod
    def data_root(game_path: Path) -> Path | None:
        for candidate in (game_path, *sorted(game_path.glob("CUSA*"))):
            root = candidate / "dvdroot_ps4"
            if (root / "msg" / EXTRACT_FROMSOFT_ENGLISH / "menu.msgbnd.dcx").is_file():
                return root
        return None

    def detect(self, game_path: Path) -> float:
        return EXTRACT_CONFIDENT if self.data_root(game_path) is not None else EXTRACT_ABSENT

    def _root(self, game_path: Path) -> Path:
        root = self.data_root(game_path)
        if root is None:
            raise FileNotFoundError(f"Brak dvdroot_ps4/msg w {game_path}")
        return root

    def extract_text(self, game_path: Path) -> Iterator[RawLine]:
        root = self._root(game_path)
        english = _talk_table(root, EXTRACT_FROMSOFT_ENGLISH)
        polish = _talk_table(root, EXTRACT_FROMSOFT_POLISH)
        for message, text in sorted(english.items()):
            if text.strip():
                # Setki/tysiące numeru grupują kwestie jednej rozmowy.
                yield RawLine(text=text, source_ref=f"talk_{message}", context_id=f"talk_{message // 100}",
                              kind=LineKind.DIALOG, translation=polish.get(message, "").strip() or None)

    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]:
        root = self._root(game_path)
        voices = _bank_voices(root)
        pairs = voice_messages(root)
        self.config.output.mkdir(parents=True, exist_ok=True)
        progress = Reporter("nagrania", len(voices))
        for done, (bank, found) in enumerate(voices.items(), start=1):
            progress(done - 1)
            wanted = [voice for voice in found if voice in pairs]
            target = {voice: self.config.output / f"v{voice}.wav" for voice in wanted}
            if not all(path.is_file() for path in target.values()):
                # vgmstream rozpakowuje naraz cały bank; z tymczasowego bierzemy tylko dialogi.
                with tempfile.TemporaryDirectory(dir=self.config.output) as temporary:
                    run_tool(self.config.vgmstream, ["-S", "0", "-o", str(Path(temporary) / "?n.wav"),
                                                     str(bank.resolve())], self.config.timeout_s)
                    for voice, path in target.items():
                        decoded = Path(temporary) / path.name
                        if decoded.is_file():
                            shutil.move(decoded, path)
            for voice, path in target.items():
                if path.is_file():
                    yield audio_clip(path, f"talk_{pairs[voice]}")
        progress(len(voices))
