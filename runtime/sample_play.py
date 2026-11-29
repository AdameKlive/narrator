"""Odtwórz jedną gotową próbkę z voice packa na wybranym wyjściu WASAPI -
test routingu audio przed pierwszym uruchomieniem rozpoznawania (M3, GUI).

Celowo NIE używa FeedbackGuard/Ducker: to ręczny test wyjścia, nie żywe
rozpoznawanie, więc pętla sprzężenia i wyciszanie gry są tu bez znaczenia.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from runtime.device_list import list_wasapi_outputs
from runtime.player import Player
from shared.pack import DB_FILENAME, audio_path


def resolve_sounddevice_index(name: str) -> int | None:
    """Ten sam wzorzec dopasowania po nazwie co `runtime.player.map_output`."""
    import sounddevice as sd

    hosts = sd.query_hostapis()
    devices = sd.query_devices()
    matches = [i for i, device in enumerate(devices)
               if device["name"] == name and device["max_output_channels"] > 0
               and hosts[device["hostapi"]]["name"] == "Windows WASAPI"]
    return matches[0] if len(matches) == 1 else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path)
    parser.add_argument("--narrator-device", type=int, required=True,
                        help="Indeks WASAPI/PyAudioWPatch z listy urządzeń")
    parser.add_argument("--line-id", type=int, help="Konkretna linia; domyślnie pierwsza z gotowym audio")
    args = parser.parse_args()

    devices = {d.index: d.name for d in list_wasapi_outputs()}
    name = devices.get(args.narrator_device)
    if name is None:
        raise SystemExit(f"Nieznany indeks urządzenia WASAPI: {args.narrator_device}")
    sd_index = resolve_sounddevice_index(name)
    if sd_index is None:
        raise SystemExit(f'Nie znaleziono jednoznacznego wyjścia sounddevice dla "{name}"')

    uri = (args.pack / DB_FILENAME).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        if args.line_id is not None:
            row = conn.execute(
                "SELECT id, audio_hash FROM lines WHERE id=? AND audio_hash IS NOT NULL",
                (args.line_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT id, audio_hash FROM lines WHERE audio_hash IS NOT NULL LIMIT 1").fetchone()
    if row is None:
        raise SystemExit("Brak gotowej próbki audio w tym packu")
    line_id, content_hash = row
    path = audio_path(args.pack, content_hash)
    if not path.is_file():
        raise SystemExit(f"Plik audio nie istnieje na dysku: {path}")

    print(f'Odtwarzam linię {line_id} na wyjściu "{name}" (sounddevice #{sd_index})')
    player = Player(output_device=sd_index)
    try:
        player.play(path)
        player.wait()
    finally:
        player.close()
    print("Zakończono.")


if __name__ == "__main__":
    main()
