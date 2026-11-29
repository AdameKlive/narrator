"""Odczyt archiwów Unreal Engine 4/5 bez zewnętrznych narzędzi: indeks .pak
(wersja >= 8, z FullDirectoryIndex), wypakowanie pliku (bez kompresji albo
Oodle przez pyooz) i parser .locres (tabela tłumaczeń UE).

Pisane pod Hellraiser: Revival (UE5, 2026-10-19): klasyczny .pak trzyma pliki
inne niż assety - w tym Content/Localization/*/<język>/*.locres - a assety
leżą w IoStore (.utoc/.ucas), którego tu nie ruszamy. Szyfrowane archiwa
(klucz AES) świadomie nieobsługiwane - zgłaszamy czytelny błąd.
"""
from __future__ import annotations

import io
import struct
from dataclasses import dataclass
from pathlib import Path

PAK_MAGIC = 0x5A6F12E1
PAK_FOOTER_SCAN = 300  # stopka v8+ ma ~221 B; szukamy magic od końca
PAK_ENTRY_HEADER = 53  # offset+size+usize (24) + metoda (4) + SHA1 (20) + flagi (1) + rozmiar bloku (4)
LOCRES_MAGIC = bytes.fromhex('0e147475674a03fc4a15909dc3377f1b')


@dataclass(frozen=True)
class PakEntry:
    path: str
    offset: int
    size: int
    compressed_size: int
    method: str  # 'none' albo nazwa metody ze stopki (np. 'Oodle', 'Zlib')
    encrypted: bool
    block_size: int
    block_sizes: tuple[int, ...]


def _fstring(r: io.BytesIO) -> str:
    n = struct.unpack('<i', r.read(4))[0]
    if n == 0:
        return ''
    if n < 0:
        return r.read(-n * 2)[:-2].decode('utf-16-le')
    return r.read(n)[:-1].decode('utf-8', errors='replace')


def _footer(f, size: int) -> tuple[int, int, list[str]]:
    f.seek(max(0, size - PAK_FOOTER_SCAN))
    tail = f.read()
    i = tail.rfind(struct.pack('<I', PAK_MAGIC))
    if i < 0:
        raise ValueError('To nie jest archiwum .pak Unreal Engine')
    if tail[i - 1]:
        raise ValueError('Indeks .pak jest zaszyfrowany (klucz AES) - nieobsługiwane')
    r = io.BytesIO(tail[i + 4:])
    version, index_offset, index_size = struct.unpack('<iqq', r.read(20))
    if version < 8:
        raise ValueError(f'Wersja .pak {version} nieobsługiwana (potrzebna >= 8, UE4.22+)')
    r.read(20)  # SHA1 indeksu
    methods = [r.read(32).rstrip(b'\0').decode() for _ in range(5)]
    return index_offset, index_size, [m for m in methods if m]


def _decode(encoded: bytes, pos: int, path: str, methods: list[str]) -> PakEntry:
    r = io.BytesIO(encoded[pos:])
    bits = struct.unpack('<I', r.read(4))[0]

    def number(flag_bit: int) -> int:
        small = bool(bits & (1 << flag_bit))
        return struct.unpack('<I' if small else '<Q', r.read(4 if small else 8))[0]

    method = (bits >> 23) & 0x3F
    offset, size = number(31), number(30)
    compressed = number(29) if method else size
    blocks = (bits >> 6) & 0xFFFF
    encrypted = bool(bits & (1 << 22))
    block_size = (bits & 0x3F) << 11
    if (bits & 0x3F) == 0x3F:
        block_size = struct.unpack('<I', r.read(4))[0]
    if blocks == 1 and not encrypted:
        block_sizes: tuple[int, ...] = (compressed,)
    else:
        block_sizes = struct.unpack(f'<{blocks}I', r.read(4 * blocks)) if blocks else ()
    return PakEntry(path, offset, size, compressed, methods[method - 1] if method else 'none',
                    encrypted, block_size or size, tuple(block_sizes))


def list_pak(pak: Path) -> list[PakEntry]:
    with pak.open('rb') as f:
        index_offset, index_size, methods = _footer(f, pak.stat().st_size)
        f.seek(index_offset)
        r = io.BytesIO(f.read(index_size))
        mount = _fstring(r)
        r.read(4 + 8)  # liczba wpisów, ziarno hashy ścieżek
        if struct.unpack('<i', r.read(4))[0]:
            r.read(8 + 8 + 20)  # PathHashIndex - nie potrzebujemy
        if not struct.unpack('<i', r.read(4))[0]:
            raise ValueError('Archiwum bez FullDirectoryIndex - nieobsługiwane')
        directory_offset, directory_size = struct.unpack('<qq', r.read(16))
        r.read(20)
        encoded = r.read(struct.unpack('<i', r.read(4))[0])
        f.seek(directory_offset)
        d = io.BytesIO(f.read(directory_size))
    entries = []
    for _ in range(struct.unpack('<i', d.read(4))[0]):
        directory = _fstring(d)
        for _ in range(struct.unpack('<i', d.read(4))[0]):
            name = _fstring(d)
            pos = struct.unpack('<i', d.read(4))[0]
            if pos >= 0:  # ujemne = wpis niezakodowany (rzadkie, nieobsługiwane)
                entries.append(_decode(encoded, pos, (mount + directory + name).replace('../', ''), methods))
    return entries


def read_entry(pak: Path, entry: PakEntry) -> bytes:
    if entry.encrypted:
        raise ValueError(f'Plik zaszyfrowany (klucz AES): {entry.path}')
    header = PAK_ENTRY_HEADER + (4 + 16 * len(entry.block_sizes) if entry.method != 'none' else 0)
    with pak.open('rb') as f:
        f.seek(entry.offset + header)
        if entry.method == 'none':
            return f.read(entry.size)
        if entry.method == 'Zlib':
            import zlib
            decompress = lambda raw, _want: zlib.decompress(raw)  # noqa: E731
        elif entry.method == 'Oodle':
            try:
                import ooz
            except ImportError as exc:
                raise ImportError('Pliki Oodle wymagają: pip install ".[extract-unreal]" (pyooz)') from exc
            decompress = ooz.decompress
        else:
            raise ValueError(f'Nieobsługiwana kompresja {entry.method}: {entry.path}')
        out, remaining = bytearray(), entry.size
        for block in entry.block_sizes:
            want = min(entry.block_size, remaining)
            out += decompress(f.read(block), want)
            remaining -= want
        if len(out) != entry.size:
            raise ValueError(f'Zły rozmiar po dekompresji {entry.path}: {len(out)} != {entry.size}')
        return bytes(out)


def parse_locres(data: bytes) -> list[tuple[str, str, str]]:
    """[(namespace, klucz, tekst)] z .locres w wersji 1-3 (UE4.20+ i UE5)."""
    r = io.BytesIO(data)
    if r.read(16) != LOCRES_MAGIC:
        raise ValueError('Nieznany format .locres (brak magic - prawdopodobnie bardzo stary UE4)')
    version = r.read(1)[0]
    strings_offset = struct.unpack('<q', r.read(8))[0]
    body = r.tell()
    r.seek(strings_offset)
    strings = []
    for _ in range(struct.unpack('<i', r.read(4))[0]):
        strings.append(_fstring(r))
        if version >= 2:
            r.read(4)  # licznik odwołań
    r.seek(body)
    if version >= 2:
        r.read(4)  # łączna liczba wpisów
    rows = []
    for _ in range(struct.unpack('<I', r.read(4))[0]):
        if version >= 2:
            r.read(4)
        namespace = _fstring(r)
        for _ in range(struct.unpack('<I', r.read(4))[0]):
            if version >= 2:
                r.read(4)
            key = _fstring(r)
            r.read(4)  # hash tekstu źródłowego
            rows.append((namespace, key, strings[struct.unpack('<i', r.read(4))[0]]))
    return rows
