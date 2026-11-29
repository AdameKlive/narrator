"""Paczki plików Wwise AKPK (.pck) i etykiety cue w .wem - nagrania dialogów UE3/Wwise.

Rozpoznane na Borderlands 2 (2026-10-23), krok po kroku na prawdziwych bajtach i
sprawdzone transkrypcją ("Sorry about the mess! Everything Jack kills..." = napis):
- dialogi leżą w English(US)/Audio_Streaming.pck (14702 pliki .wem); paczka bez
  folderu językowego to efekty/muzyka,
- nazwa sekcji napisu w .int NIE musi być nazwą zdarzenia Wwise (sekcja
  vo_ep2_pt1_07a_echox_claptrap gra zdarzenie Play_VO_Ep2_Pt1_07a_Live_Claptrap,
  a kwestie "VOCT_*" to losowe kontenery) - za to każdy .wem dialogu ma w nagłówku
  RIFF znacznik cue z etykietą (LIST/adtl/labl) równą nazwie sekcji napisu. Tak gra
  pokazuje napisy (callback znacznika Wwise), więc to jawny klucz, nie zgadywanie.
- obok etykiety bywa drugi, binarny znacznik Gearboxa "GBX\\x01..." - pomijany.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

AKPK_MAGIC = b'AKPK'
_HEADER = struct.Struct('<4sI')
_LUT_ENTRY_32 = struct.Struct('<5I')    # id, rozmiar bloku, rozmiar, blok startowy, język
_LUT_ENTRY_64 = struct.Struct('<QIIII')  # to samo z 64-bitowym id (nowsze Wwise)
# Etykieta = nazwa sekcji .int; znaczniki binarne (GBX\x01...) nie pasują.
_LABEL = re.compile(r'[A-Za-z0-9_.\-]+')


@dataclass(frozen=True)
class PackedFile:
    """Jeden plik w paczce AKPK (bank albo .wem strumieniowany)."""

    pck: Path
    file_id: int
    offset: int
    size: int

    def read(self) -> bytes:
        with self.pck.open('rb') as source:
            source.seek(self.offset)
            return source.read(self.size)


def _lut(pck: Path, data: bytes) -> list[PackedFile]:
    if len(data) < 4:
        return []
    count = struct.unpack_from('<I', data)[0]
    if not count:
        return []
    entry = {_LUT_ENTRY_32.size: _LUT_ENTRY_32, _LUT_ENTRY_64.size: _LUT_ENTRY_64}.get((len(data) - 4) // count)
    if entry is None or 4 + entry.size * count > len(data):
        raise ValueError(f'Nieznany układ tablicy plików AKPK ({len(data)} B na {count} wpisów): {pck.name}')
    out = []
    for index in range(count):
        file_id, block, size, start, _ = entry.unpack_from(data, 4 + index * entry.size)
        out.append(PackedFile(pck, file_id, start * block, size))
    return out


def read_akpk(pck: Path) -> tuple[list[PackedFile], list[PackedFile]]:
    """(banki, pliki strumieniowane) z nagłówka paczki AKPK."""
    with pck.open('rb') as source:
        magic, header_size = _HEADER.unpack(source.read(_HEADER.size))
        if magic != AKPK_MAGIC:
            raise ValueError(f'To nie jest paczka Wwise AKPK: {pck.name}')
        header = source.read(header_size)
    # Wersja z tablicą plików zewnętrznych ma 5 pól rozmiaru, starsza 4 - wybieramy
    # tę, której suma zgadza się z rozmiarem nagłówka, zamiast zakładać.
    for fields in (5, 4):
        version, *sizes = struct.unpack_from(f'<{fields}I', header)
        if 4 * fields + sum(sizes) == header_size:
            break
    else:
        raise ValueError(f'Nieznany nagłówek AKPK (rozmiar {header_size}): {pck.name}')
    languages, banks, streams = sizes[0], sizes[1], sizes[2]
    pos = 4 * fields + languages
    bank_files = _lut(pck, header[pos:pos + banks])
    pos += banks
    return bank_files, _lut(pck, header[pos:pos + streams])


def cue_labels(wem: bytes) -> list[str] | None:
    """Etykiety znaczników cue (LIST/adtl/labl) z nagłówka RIFF, bez binarnych.
    None = podany początek pliku kończy się przed chunkiem "data" (trzeba więcej
    bajtów). Nie szukamy napisu b"data" w bajtach - zawiera go też sam chunk cue."""
    if wem[:4] != b'RIFF':
        return []
    out: list[str] = []
    pos = 12
    while pos + 8 <= len(wem):
        tag, size = wem[pos:pos + 4], struct.unpack_from('<I', wem, pos + 4)[0]
        if tag == b'data':
            return out  # etykiety są przed danymi audio
        if pos + 8 + size > len(wem):
            return None
        if tag == b'LIST' and wem[pos + 8:pos + 12] == b'adtl':
            sub, end = pos + 12, pos + 8 + size
            while sub + 8 <= end:
                kind, length = wem[sub:sub + 4], struct.unpack_from('<I', wem, sub + 4)[0]
                if kind == b'labl' and sub + 8 + length <= end:
                    text = wem[sub + 12:sub + 8 + length].split(b'\0', 1)[0].decode('latin-1')
                    if _LABEL.fullmatch(text):
                        out.append(text)
                sub += 8 + length + (length & 1)
        pos += 8 + size + (size & 1)
    complete = len(wem) >= 8 + struct.unpack_from('<I', wem, 4)[0]  # rozmiar z nagłówka RIFF
    return out if complete else None
