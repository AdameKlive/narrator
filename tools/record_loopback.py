"""Nagranie WASAPI loopback do WAV - materiał testowy M0 (BRIEF sekcja 10,
"M0 - szkielet i materiał testowy": 20-30 min rzeczywistej rozgrywki).

**Bez żadnego dodatkowego programu** (OBS itp.) - używa dokładnie tego
samego WASAPI loopback co `runtime/sources/capture.py` (M2), tylko zapisuje
surowo do pliku zamiast dopasowywać w locie. `pyaudiowpatch` jest już
zainstalowane w tym środowisku.

Użycie:
    python tools/record_loopback.py rozgrywka.wav --duration 900

Nagrywa domyślne wyjście dźwięku (to co słychać z głośników/słuchawek) -
uruchom grę PRZED odpaleniem tego skryptu, wejdź w rozgrywkę, dopiero potem
startuj nagranie. Ctrl+C przerywa i zapisuje to, co zdążyło się nagrać.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import soundfile as sf

from runtime.sources.capture import WasapiCapture
from runtime.sources.feedback import FeedbackGuard


def record(output: Path, duration_s: float) -> float:
    """Nagrywa do `output` przez `duration_s` sekund (albo do Ctrl+C). Zwraca faktyczny czas nagrania."""
    guard = FeedbackGuard()
    capture = WasapiCapture(guard)
    fmt = capture.start()
    print(f"Nagrywam {duration_s:.0f}s z domyślnego wyjścia audio "
          f"({fmt.sample_rate} Hz, {fmt.channels} kan.). Ctrl+C żeby przerwać wcześniej.")
    collected_s = 0.0
    try:
        with sf.SoundFile(output, mode="w", samplerate=fmt.sample_rate,
                          channels=fmt.channels, subtype="PCM_16") as f:
            while collected_s < duration_s:
                block = capture.read()
                if block is None:
                    continue
                f.write(block)
                collected_s += len(block) / fmt.sample_rate
    except KeyboardInterrupt:
        print("Przerwano ręcznie.")
    finally:
        capture.stop()
    print(f"Zapisano {output} ({collected_s:.0f}s).")
    return collected_s


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--duration", type=float, default=900.0,
                        help="sekundy, domyślnie 900 (15 min)")
    args = parser.parse_args()
    record(args.output, args.duration)


if __name__ == "__main__":
    main()
