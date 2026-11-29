"""UnityPy: AudioClip i TextAsset JSON/CSV. I2 MonoBehaviour wymaga adaptera gry.

Pakiet Unity Localization (oficjalny, inny od I2) trzyma StringTable jako
osobne assety `.bundle` pod `*_Data/StreamingAssets` (Addressables) - NIE
widać ich przy zwykłym `UnityPy.load(*_Data)` (zweryfikowane empirycznie
na realnej grze, `[HERROR] Gas Station Case`, 2026-09-09), trzeba każdy
`.bundle` załadować osobno jako własne środowisko UnityPy.
"""
from __future__ import annotations
import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Iterator
from shared.constants import EXTRACT_CONFIDENT, EXTRACT_ABSENT
from shared.models import RawLine, RawVoiceClip
from studio.extract.common import LinkedExtractor, audio_clip

class UnityExtractor(LinkedExtractor):
    name = "unity"

    def detect(self, game_path: Path) -> float:
        return EXTRACT_CONFIDENT if any(game_path.glob("*_Data")) or (game_path / "globalgamemanagers").exists() else EXTRACT_ABSENT

    def _objects(self, game_path: Path) -> Iterator[Any]:
        try:
            import UnityPy
        except ImportError as exc:
            raise ImportError('Zainstaluj opcjonalną grupę: pip install ".[extract-unity]"') from exc
        roots = sorted(game_path.glob("*_Data")) or [game_path]
        for root in roots:
            yield from UnityPy.load(str(root)).objects

    def _localization_bundles(self, game_path: Path) -> Iterator[Path]:
        for data_root in sorted(game_path.glob("*_Data")):
            streaming = data_root / "StreamingAssets"
            if streaming.is_dir():
                yield from streaming.rglob("*.bundle")

    def _localization_lines(self, game_path: Path) -> Iterator[RawLine]:
        """StringTable (`m_TableData`+`m_LocaleId`) z pakietu Unity Localization -
        `--language` dopasowuje kod locale (np. "en"), nie kolumnę CSV jak I2."""
        try:
            import UnityPy
        except ImportError as exc:
            raise ImportError('Zainstaluj opcjonalną grupę: pip install ".[extract-unity]"') from exc
        for bundle_path in self._localization_bundles(game_path):
            try:
                env = UnityPy.load(str(bundle_path))
            except Exception:
                continue  # plik .bundle spoza lokalizacji (inny system Addressables) - pomiń
            for obj in env.objects:
                if obj.type.name != "MonoBehaviour":
                    continue
                try:
                    tree = obj.read_typetree()
                except Exception:
                    continue
                if "m_TableData" not in tree or "m_LocaleId" not in tree:
                    continue  # zwykły MonoBehaviour, nie StringTable
                locale = (tree.get("m_LocaleId") or {}).get("m_Code", "")
                if self.config.language and locale != self.config.language:
                    continue
                table_name = tree.get("m_Name") or bundle_path.stem
                for entry in tree.get("m_TableData", []):
                    text = entry.get("m_Localized")
                    if text:
                        yield RawLine(text=text, source_ref=str(entry.get("m_Id", "")),
                                     context_id=f"{table_name}/{locale}")

    def extract_text(self, game_path: Path) -> Iterator[RawLine]:
        yield from self._localization_lines(game_path)
        for obj in self._objects(game_path):
            if obj.type.name != "TextAsset":
                continue
            asset = obj.read()
            script = asset.m_Script
            text = script.decode("utf-8-sig") if isinstance(script, bytes) else script
            context = f"{asset.m_Name}/{obj.path_id}"
            try:
                document = json.loads(text)
            except (ValueError, TypeError):
                # Eksport CSV I2: Key,Type,Desc,English,...; język wybiera konfiguracja.
                for row in csv.DictReader(io.StringIO(text)):
                    key = row.get("Key")
                    value = row.get(self.config.language)
                    if key and value:
                        yield RawLine(text=value, source_ref=key, context_id=context)
            else:
                if isinstance(document, dict):
                    for key, value in document.items():
                        if isinstance(value, str) and value:
                            yield RawLine(text=value, source_ref=key, context_id=context)

    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]:
        for obj in self._objects(game_path):
            if obj.type.name != "AudioClip":
                continue
            asset = obj.read()
            samples = asset.samples
            for index, (name, data) in enumerate(samples.items()):
                # Nazwa z archiwum nigdy nie staje się ścieżkę zapisu.
                digest = hashlib.sha256(data).hexdigest()
                suffix = Path(name).suffix or ".wav"
                path = self.config.output / f"{digest}{suffix}"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                ref = asset.m_Name if len(samples) == 1 else f"{asset.m_Name}/{index}"
                yield audio_clip(path, ref)
