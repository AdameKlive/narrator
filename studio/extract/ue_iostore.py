"""IoStore UE5 (.utoc/.ucas) + nagrania Wwise z "Asset Library" - bez zewnętrznych
narzędzi poza dekompresorem Oodle (pyooz) i vgmstream do .wem.

Rozpoznane na Hellraiser: Revival (2026-10-19), krok po kroku i sprawdzone
transkrypcją ("Ah, a wise question." = tekst napisu):
- napis w .locres ma klucz równy nazwie zasobu dźwięku, np.
  ST_VO_Mission01 / VX_Mission01_01Prison_CellAwake_Kv1I_Marlowe,
- ten zasób (.uasset, ~1,4 KB) to zdarzenie Wwise z rekordem "packaged file"
  (hash 4 B) - samo nagranie leży w bibliotece *AssetLibrary.ubulk (1,8 GB),
- *AssetLibrary.uasset ma mapę bloków (offset/rozmiar, pokrywa cały .ubulk)
  i tablicę rekordów "packaged file" w tej samej kolejności; rekord z prefetchem
  zajmuje dwa bloki (prefetch + pełny plik), pozostałe jeden.
Rekordy to niewersjonowana serializacja UE - wzorce bajtów niżej są z tej gry;
inna gra/wersja Wwise może mieć inne, wtedy walidacja (suma bloków) to wykryje.
"""
from __future__ import annotations

import io
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

TOC_FLAG_ENCRYPTED, TOC_FLAG_SIGNED, TOC_FLAG_INDEXED = 2, 4, 8
_NONE = 0xFFFFFFFF
BULK_ENTRY = struct.Struct('<qqqII')  # offset, duplikat (-1), rozmiar, flagi, wyrównanie
# Rekord FWwisePackagedFile: 80 11 <typ> <0x>, ostatnie 4 B = hash. Typ 0x46 =
# plik strumieniowany z prefetchem (2 bloki w .ubulk), reszta 1 blok.
_RECORD = re.compile(
    rb'\x80\x11(?:'
    rb'\x5e[\x00-\x0f]\x10\x00\x00\x00(?P<a>....)'
    rb'|\x46[\x00-\x0f]\x01....\x10\x00\x00\x00(?P<b>....)'
    rb'|\x5a[\x00-\x0f]\x00{8}\x10\x00\x00\x00(?P<c>....)'
    rb'|\x56[\x00-\x0f]\x01....(?P<d>....))', re.S)


def _fstring(r: io.BytesIO) -> str:
    n = struct.unpack('<i', r.read(4))[0]
    if n == 0:
        return ''
    if n < 0:
        return r.read(-n * 2)[:-2].decode('utf-16-le')
    return r.read(n)[:-1].decode('utf-8', errors='replace')


@dataclass
class Container:
    """Jeden kontener IoStore: spis plików i odczyt danych z .ucas (1 partycja)."""

    utoc: Path
    offlens: list[tuple[int, int]] = field(default_factory=list)
    blocks: list[tuple[int, int, int, int]] = field(default_factory=list)
    block_size: int = 0
    files: dict[str, int] = field(default_factory=dict)

    @classmethod
    def open(cls, utoc: Path) -> 'Container':
        data = utoc.read_bytes()
        header_size, entries, block_count, _, method_count, method_len, block_size, dir_size, partitions = \
            struct.unpack_from('<9I', data, 20)
        flags = data[80]
        if flags & TOC_FLAG_ENCRYPTED:
            raise ValueError(f'Kontener zaszyfrowany (klucz AES): {utoc.name}')
        if partitions > 1:
            raise ValueError(f'Kontener z wieloma partycjami nieobsługiwany: {utoc.name}')
        seeds, no_hash = struct.unpack_from('<I', data, 84)[0], struct.unpack_from('<I', data, 96)[0]
        container = cls(utoc, block_size=block_size)
        pos = header_size + 12 * entries  # identyfikatory chunków - niepotrzebne
        for i in range(entries):
            raw = data[pos + 10 * i: pos + 10 * i + 10]
            container.offlens.append((int.from_bytes(raw[:5], 'big'), int.from_bytes(raw[5:], 'big')))
        pos += 10 * entries + 4 * (seeds + no_hash)
        for i in range(block_count):
            raw = data[pos + 12 * i: pos + 12 * i + 12]
            container.blocks.append((int.from_bytes(raw[:5], 'little'), int.from_bytes(raw[5:8], 'little'),
                                     int.from_bytes(raw[8:11], 'little'), raw[11]))
        pos += 12 * block_count + method_len * method_count
        if flags & TOC_FLAG_SIGNED:
            hash_size = struct.unpack_from('<i', data, pos)[0]
            pos += 4 + 2 * hash_size + 20 * block_count
        if flags & TOC_FLAG_INDEXED and dir_size:
            container._read_directory(io.BytesIO(data[pos:pos + dir_size]))
        return container

    def _read_directory(self, r: io.BytesIO) -> None:
        mount = _fstring(r).replace('../', '')
        dirs = [struct.unpack('<4I', r.read(16)) for _ in range(struct.unpack('<i', r.read(4))[0])]
        entries = [struct.unpack('<3I', r.read(12)) for _ in range(struct.unpack('<i', r.read(4))[0])]
        names = [_fstring(r) for _ in range(struct.unpack('<i', r.read(4))[0])]
        stack = [(0, mount)] if dirs else []
        while stack:
            index, prefix = stack.pop()
            while index != _NONE:
                name, child, sibling, first_file = dirs[index]
                here = prefix + (names[name] + '/' if name != _NONE else '')
                file_index = first_file
                while file_index != _NONE:
                    file_name, next_file, chunk = entries[file_index]
                    self.files[here + names[file_name]] = chunk
                    file_index = next_file
                stack.append((child, here))
                index = sibling

    def read(self, path: str, start: int = 0, length: int | None = None) -> bytes:
        offset, size = self.offlens[self.files[path]]
        length = size - start if length is None else min(length, size - start)
        if length <= 0:
            return b''
        bs = self.block_size
        first, last = (offset + start) // bs, (offset + start + length - 1) // bs
        out = bytearray()
        with self.utoc.with_suffix('.ucas').open('rb') as f:
            for index in range(first, last + 1):
                block_offset, compressed, uncompressed, method = self.blocks[index]
                f.seek(block_offset)
                raw = f.read(compressed)
                if method == 0:
                    out += raw
                else:
                    try:
                        import ooz
                    except ImportError as exc:
                        raise ImportError('IoStore z Oodle wymaga: pip install ".[extract-unreal]" (pyooz)') from exc
                    out += ooz.decompress(raw, uncompressed)
        skip = offset + start - first * bs
        return bytes(out[skip:skip + length])


def packaged_file_hashes(data: bytes) -> list[tuple[bytes, int]]:
    """[(hash, liczba bloków)] rekordów FWwisePackagedFile w kolejności z pliku."""
    out = []
    for match in _RECORD.finditer(data):
        if match['b'] is not None:
            out.append((match['b'], 2))
        else:
            out.append((match['a'] or match['c'] or match['d'], 1))
    return out


def bulk_map(data: bytes, total_size: int) -> list[tuple[int, int]]:
    """Mapa bloków pakietu (offset, rozmiar) - pierwszy ciąg wpisów od offsetu 0,
    ciągły i pokrywający dokładnie cały .ubulk; inaczej błąd zamiast zgadywania."""
    start = data.find(b'\x00' * 8 + b'\xff' * 8)
    while start >= 0:
        entries, pos = [], start
        while pos + BULK_ENTRY.size <= len(data):
            offset, duplicate, size, _, _ = BULK_ENTRY.unpack_from(data, pos)
            if duplicate != -1 or offset != (entries[-1][0] + entries[-1][1] if entries else 0) or size <= 0:
                break
            entries.append((offset, size))
            pos += BULK_ENTRY.size
        if entries and entries[-1][0] + entries[-1][1] == total_size:
            return entries
        start = data.find(b'\x00' * 8 + b'\xff' * 8, start + 1)
    raise ValueError('Nie znaleziono mapy bloków pokrywającej cały .ubulk biblioteki Wwise')


@dataclass(frozen=True)
class WwiseMedia:
    container: Container
    ubulk: str
    offset: int
    size: int


def library_index(container: Container, uasset: str) -> dict[bytes, WwiseMedia]:
    """hash rekordu -> pełny plik .wem w .ubulk biblioteki."""
    ubulk = uasset[:-len('.uasset')] + '.ubulk'
    total = container.offlens[container.files[ubulk]][1]
    data = container.read(uasset)
    entries = bulk_map(data, total)
    records = packaged_file_hashes(data)
    if sum(n for _, n in records) != len(entries):
        raise ValueError(f'Rekordy biblioteki ({sum(n for _, n in records)} bloków) nie zgadzają się z mapą '
                         f'({len(entries)}) - inna wersja Wwise niż Hellraiser, wzorce do aktualizacji')
    index, cursor = {}, 0
    for hash_, count in records:
        offset, size = entries[cursor + count - 1]  # ostatni blok = pełny plik (pierwszy to prefetch)
        index[hash_] = WwiseMedia(container, ubulk, offset, size)
        cursor += count
    return index
