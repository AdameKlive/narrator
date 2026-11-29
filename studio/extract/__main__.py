"""CLI M4: python -m studio.extract --game ... --extractor rpgmaker."""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path
from pydantic import BaseModel
from studio.extract.base import Extractor
from studio.extract.common import ExtractConfig, DeferredWhisperLinker
from studio.extract.rpgmaker import RpgMakerExtractor
from studio.extract.unreal3 import Unreal3Extractor
from studio.extract.unreal import UnrealExtractor
from studio.extract.unity import UnityExtractor
from studio.extract.wwise_fmod import WwiseFmodExtractor
from studio.extract.fromsoft import FromSoftExtractor
from studio.extract.generic import GenericExtractor
from shared.models import RawLine, RawVoiceClip

class ExtractionResult(BaseModel):
    extractor: str
    lines: list[RawLine]
    clips: list[RawVoiceClip]
    links: list[tuple[RawLine, RawVoiceClip]]
    unmatched_clips: list[RawVoiceClip]

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--extractor", choices=["auto", "rpgmaker", "fromsoft", "unreal3", "unreal", "unity", "wwise_fmod", "generic"], default="auto")
    parser.add_argument("--output", type=Path, default=Path("artifacts/extract"))
    parser.add_argument("--umodel", type=Path, default=ExtractConfig().umodel)
    parser.add_argument("--vgmstream", type=Path, default=ExtractConfig().vgmstream)
    parser.add_argument("--language", default=ExtractConfig().language)
    parser.add_argument("--game-override", default=ExtractConfig().game_override)
    parser.add_argument("--package-glob", default=ExtractConfig().package_glob)
    parser.add_argument("--text-only", action="store_true")
    parser.add_argument("--whisper", action="store_true", help="Jawny odłożony hook: zgłosi NotImplementedError dla nierozwiązanych klipów")
    args = parser.parse_args()
    if not args.game.is_dir():
        parser.error("--game musi wskazywać istniejący katalog")
    if args.output.resolve() == args.game.resolve() or args.game.resolve() in args.output.resolve().parents:
        parser.error("--output musi leżeć poza katalogiem gry")
    config = ExtractConfig(output=args.output / "audio", umodel=args.umodel, vgmstream=args.vgmstream,
                           language=args.language, game_override=args.game_override, package_glob=args.package_glob)
    fallback = DeferredWhisperLinker() if args.whisper else None
    extractors: list[Extractor] = [cls(config, fallback) for cls in
        (RpgMakerExtractor, FromSoftExtractor, Unreal3Extractor, UnrealExtractor, UnityExtractor, WwiseFmodExtractor, GenericExtractor)]
    extractor = max(extractors, key=lambda item: item.detect(args.game)) if args.extractor == "auto" else next(item for item in extractors if item.name == args.extractor)
    lines = list(extractor.extract_text(args.game))
    clips = [] if args.text_only else list(extractor.extract_audio(args.game))
    links = list(extractor.link(iter(lines), iter(clips)))
    matched = {clip.path for _, clip in links}
    result = ExtractionResult(extractor=extractor.name, lines=lines, clips=clips, links=links,
                              unmatched_clips=[clip for clip in clips if clip.path not in matched])
    args.output.mkdir(parents=True, exist_ok=True)
    previous = _previous_extractor(args.output / "result.json")
    database = args.output / "lines.db"
    if previous is not None and previous != extractor.name and database.is_file():
        # Real bug 2026-10-23 (Borderlands 2): baza z "generic" (~1 mln śmieci z plików
        # binarnych) + ponowna ekstrakcja właściwym ekstraktorem = prawdziwe dialogi
        # dopisane OBOK śmieci. Inny ekstraktor = inne klucze linii, więc baza od nowa.
        database.unlink()
        for leftover in args.output.glob("lines.db-*"):  # -wal/-shm po SQLite
            leftover.unlink()
        print(f"Zmiana ekstraktora {previous} -> {extractor.name}: stara baza usunięta, buduję od nowa.")
    temporary = args.output / "result.json.tmp"
    temporary.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    temporary.replace(args.output / "result.json")
    print(json.dumps(dict(extractor=extractor.name, lines=len(lines), clips=len(clips), links=len(links), unmatched=len(result.unmatched_clips))))
    # Real bug 2026-10-19 (Hellraiser): GUI "Ekstrakcja" kończyła się na result.json,
    # a Tłumaczenie/Synteza czytają lines.db - osobny import_result nigdy nie był
    # uruchamiany z GUI. Ponowna ekstrakcja tylko aktualizuje teksty, tłumaczeń nie rusza.
    from studio.extract.import_result import import_result
    counts = import_result(args.output / "result.json", args.output / "lines.db")
    print(f"Baza: {args.output / 'lines.db'} {json.dumps(counts)}")

def _previous_extractor(result_path: Path) -> str | None:
    """Nazwa ekstraktora z poprzedniego result.json - z początku pliku, bez wczytywania
    całości (po "generic" plik miewa ~80 MB)."""
    if not result_path.is_file():
        return None
    with result_path.open("r", encoding="utf-8", errors="replace") as source:
        head = source.read(256)
    match = re.search(r'"extractor":\s*"([^"]+)"', head)
    return match[1] if match else None


if __name__ == "__main__":
    main()
