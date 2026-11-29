"""Odczyt i zapis banków FSB5. Zapis tylko w PCM16 - nie mamy kodera ATRAC9, a FMOD gry czyta
PCM bez dodatkowego dekodera. Kolejność i nazwy strumieni zostają, bo wskazują je pliki .fev."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct

import numpy as np
from numpy.typing import NDArray

_HEADER_SIZE = 0x3C
_MODE_PCM16 = 2
_CHUNK_LOOP = 3


@dataclass
class Stream:
    name: str
    frequency_code: int  # indeks częstotliwości FSB5, kopiowany bez zmian
    frames: int
    loop: bytes | None


def read_bank(path: Path) -> tuple[bytes, list[Stream]]:
    with path.open("rb") as source:
        header = source.read(_HEADER_SIZE)
        if header[:4] != b"FSB5" or struct.unpack_from("<I", header, 4)[0] != 1:
            raise ValueError(f"Nieobsługiwany bank: {path.name}")
        count, sample_headers, names_size = struct.unpack_from("<III", header, 8)
        table = source.read(sample_headers + names_size)
    position = 0
    entries = []
    for _ in range(count):
        value = struct.unpack_from("<Q", table, position)[0]
        position += 8
        more = value & 1
        loop = None
        while more:
            chunk = struct.unpack_from("<I", table, position)[0]
            more, size, kind = chunk & 1, (chunk >> 1) & 0xFFFFFF, (chunk >> 25) & 0x7F
            if kind == _CHUNK_LOOP:
                loop = table[position + 4:position + 4 + size]
            position += 4 + size
        entries.append(((value >> 1) & 0xF, value >> 34, loop))
    names = table[sample_headers:]
    offsets = struct.unpack_from(f"<{count}I", names)
    return header, [Stream(names[offset:names.index(b"\0", offset)].decode("latin-1"), code, frames, loop)
                    for offset, (code, frames, loop) in zip(offsets, entries)]


def write_bank(path: Path, header: bytes, streams: list[Stream], audio: list[NDArray[np.float32]]) -> None:
    sample_headers, body_size = bytearray(), 0
    aligned = []
    for stream, pcm in zip(streams, audio):
        body_size += -body_size % 32
        aligned.append(body_size)
        loop = stream.loop if len(pcm) == stream.frames else None
        stereo = int(pcm.ndim == 2)
        value = (len(pcm) << 34) | ((body_size // 16) << 6) | (stereo << 5) | (stream.frequency_code << 1)
        sample_headers += struct.pack("<Q", value | int(loop is not None))
        if loop is not None:
            sample_headers += struct.pack("<I", (len(loop) << 1) | (_CHUNK_LOOP << 25)) + loop
        body_size += pcm.size * 2
    sample_headers.extend(b"\0" * (-len(sample_headers) % 32))
    start = 4 * len(streams)
    offsets, text = [], bytearray()
    for stream in streams:
        offsets.append(start + len(text))
        text += stream.name.encode("latin-1") + b"\0"
    names = struct.pack(f"<{len(offsets)}I", *offsets) + bytes(text)
    names += b"\0" * (-len(names) % 32)
    out = bytearray(header)
    struct.pack_into("<IIIII", out, 8, len(streams), len(sample_headers), len(names), body_size, _MODE_PCM16)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("wb") as target:  # działająca gra trzyma stary plik - podmiana na końcu
        target.write(out + sample_headers + names)
        written = 0
        for start_at, pcm in zip(aligned, audio):
            target.write(b"\0" * (start_at - written))
            data = np.clip(pcm * 32767, -32768, 32767).astype("<i2").tobytes()
            target.write(data)
            written = start_at + len(data)
    temporary.replace(path)
