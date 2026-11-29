"""Szybki odsłuch głosu na stałym tekście - bez bazy, bez tłumaczenia.
Zapisuje pojedynczy WAV, otwiera go w domyślnym programie systemowym.

    python -m tools.test_voice_style --backend omnivoice --voice lektor.wav
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from shared import constants as C
from shared.models import VoiceConfig
from studio.synthesize.omnivoice_backend import OmniVoiceBackend, OmniVoiceConfig
from studio.synthesize.voxcpm_backend import VoxCPMBackend, VoxCPMConfig

# ~10s przy przeciętnym tempie lektora - kilka różnych dźwięków (pytanie,
# wykrzyknik, przecinki, liczby) żeby usłyszeć intonację, nie tylko monotonny ciąg.
SAMPLE_TEXT_PL = (
    "Zaczekaj chwilę, coś tu nie gra. Znalazłem dwadzieścia trzy sztuki złota "
    "w tej starej skrzyni, ale zamek wygląda na świeżo wyłamany. Ktoś nas "
    "uprzedził? Lepiej się rozejrzeć, zanim ruszymy dalej."
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', choices=['omnivoice', 'voxcpm2'], default='omnivoice')
    parser.add_argument('--voice', default=C.DEFAULT_VOICE, help='Próbka głosu (WAV/MP3)')
    parser.add_argument('--model-dir', type=Path, help='Folder modelu (puste = domyślny z constants.py)')
    parser.add_argument('--device', choices=['cpu', 'cuda'], default='cuda', help='Tylko OmniVoice')
    parser.add_argument('--text', default=SAMPLE_TEXT_PL, help='Nadpisz domyślny tekst próbki')
    parser.add_argument('--out', type=Path, default=Path('voice_style_sample.wav'))
    parser.add_argument('--no-open', action='store_true', help='Nie otwieraj wyniku automatycznie')
    args = parser.parse_args()

    if args.backend == 'omnivoice':
        backend = OmniVoiceBackend(OmniVoiceConfig(model_dir=args.model_dir or Path(C.OMNIVOICE_MODEL_DIR),
                                                   device=args.device))
    else:
        backend = VoxCPMBackend(VoxCPMConfig(model_dir=args.model_dir or Path(C.VOXCPM_MODEL_DIR)))

    voice = VoiceConfig(backend=args.backend, voice_id=args.voice)
    wav_bytes = backend.synthesize(args.text, voice)
    args.out.write_bytes(wav_bytes)
    print(f"Zapisano: {args.out.resolve()}")
    if not args.no_open:
        os.startfile(args.out.resolve())  # noqa: S606 - lokalne narzędzie desktopowe, Windows


if __name__ == '__main__':
    main()
