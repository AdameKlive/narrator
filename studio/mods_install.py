"""Instalacja modu Narratora do gry (2026-10-28): Borderlands 2/TPS przez PythonSDK,
gry UE4/UE5 przez UE4SS. Sam loader (SDK/UE4SS) gracz instaluje raz, z oficjalnej
strony - tu kopiujemy tylko nasz mod z `mods/` i mówimy, czego brakuje."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

MODS_DIR = Path(__file__).resolve().parent.parent / "mods"
WILLOW2_EXES = ("Borderlands2.exe", "BorderlandsPreSequel.exe")
WILLOW2_SDK_URL = "https://bl-sdk.github.io/willow2-mod-db/"
UE4SS_URL = "https://github.com/UE4SS-RE/RE-UE4SS/releases/tag/experimental-latest"


@dataclass(frozen=True)
class ModTarget:
    loader: str            # "PythonSDK" / "UE4SS"
    source: Path           # nasz mod w repo
    destination: Path      # folder moda w grze
    loader_installed: bool
    loader_url: str


def find_target(game_dir: Path) -> ModTarget | None:
    """None = silnik, dla którego nie mamy jeszcze moda (wtedy odcisk/OCR)."""
    game_dir = Path(game_dir)
    win32 = game_dir / "Binaries" / "Win32"
    if any((win32 / exe).is_file() for exe in WILLOW2_EXES):
        return ModTarget("PythonSDK", MODS_DIR / "bl2_sdk" / "narrator_hook",
                         game_dir / "sdk_mods" / "narrator_hook",
                         (game_dir / "sdk_mods").is_dir(), WILLOW2_SDK_URL)
    shipping = sorted(game_dir.glob("*/Binaries/Win64/*-Shipping.exe"))
    if shipping:
        win64 = shipping[0].parent
        # Nowy układ UE4SS: wszystko w Win64/ue4ss; stary: UE4SS.dll i Mods/ wprost w Win64.
        old_layout = (win64 / "UE4SS.dll").is_file() and not (win64 / "ue4ss").is_dir()
        root = win64 if old_layout else win64 / "ue4ss"
        return ModTarget("UE4SS", MODS_DIR / "ue4ss" / "NarratorHook", root / "Mods" / "NarratorHook",
                         root.is_dir() and (root / "UE4SS.dll").is_file(), UE4SS_URL)
    return None


def install(target: ModTarget) -> Path:
    if not target.loader_installed:
        raise FileNotFoundError(f"Najpierw zainstaluj {target.loader}: {target.loader_url}")
    shutil.copytree(target.source, target.destination, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    return target.destination
