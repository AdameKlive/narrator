"""Mod Bloodborne ze znacznikami: banki *_eng.fsb z numerem kwestii na początku każdego nagrania.

python -m studio.mod_build <paczka> <folder gry> [--mods <folder modów>] [--bank sprj_sm21]
Gry nie zmieniamy: pliki trafiają do mods\\Narrator_PL\\sound, port nakłada je przy starcie.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import tempfile

import soundfile as sf

from shared import constants as C
from shared.marker import add_marker
from shared.pack import DB_FILENAME
from shared.proc import NO_WINDOW
from shared.progress import Reporter
from studio.extract.fromsoft import FromSoftExtractor, voice_messages
from studio.mod_build.fsb5 import read_bank, write_bank


def build_bank(source: Path, target: Path, lines: dict[str, int], voices: dict[int, int], vgmstream: str) -> int:
    header, streams = read_bank(source)
    marked = 0
    audio = []
    with tempfile.TemporaryDirectory() as temporary:
        subprocess.run([vgmstream, "-S", "0", "-o", str(Path(temporary) / "?s.wav"), str(source)],
                       capture_output=True, check=True, creationflags=NO_WINDOW)
        for index, stream in enumerate(streams, start=1):
            data, rate = sf.read(Path(temporary) / f"{index}.wav", dtype="float32")
            message = voices.get(int(stream.name[1:])) if stream.name[1:].isdigit() and stream.name[0] == "v" else None
            line_id = lines.get(f"talk_{message}")
            if line_id is not None:
                data = add_marker(data, line_id, rate)
                marked += 1
            audio.append(data)
    if marked:
        write_bank(target, header, streams, audio)
    return marked


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path)
    parser.add_argument("game", type=Path, help="Folder portu albo CUSA03173")
    parser.add_argument("--mods", type=Path, help="Domyślnie mods obok folderu gry")
    parser.add_argument("--bank", action="append", help="Tylko te banki, np. sprj_sm21")
    parser.add_argument("--vgmstream", default=C.WIZARD_DEFAULT_VGMSTREAM)
    args = parser.parse_args()
    root = FromSoftExtractor.data_root(args.game)
    if root is None:
        parser.error(f"Brak danych gry w {args.game}")
    mods = args.mods or root.parent.parent / "mods"
    with closing(sqlite3.connect(args.pack / DB_FILENAME)) as conn:
        lines = {ref: line_id for ref, line_id in
                 conn.execute("SELECT source_ref, id FROM lines WHERE source_ref LIKE 'talk_%' AND audio_hash IS NOT NULL")}
    banks = sorted((root / "sound").glob(f"*{C.EXTRACT_FROMSOFT_VOICE_SUFFIX}"))
    if args.bank:
        banks = [bank for bank in banks if bank.name.removesuffix(C.EXTRACT_FROMSOFT_VOICE_SUFFIX) in args.bank]
    voices = voice_messages(root)
    progress = Reporter("mod", len(banks))
    total = 0
    for done, bank in enumerate(banks, start=1):
        progress(done - 1)
        marked = build_bank(bank, mods / C.MOD_FOLDER_NAME / "sound" / bank.name, lines, voices, args.vgmstream)
        total += marked
        print(f"{bank.name}: {marked} kwestii", flush=True)
    progress(len(banks))
    print(f"Gotowe: {total} kwestii ze znacznikiem w {mods / C.MOD_FOLDER_NAME}")


if __name__ == "__main__":
    main()
