"""Zainstalowane gry Steam z lokalnych plików - bez sieci i bez API Steama.

libraryfolders.vdf wskazuje biblioteki, każda ma steamapps/appmanifest_<id>.acf
(nazwa + folder instalacji). Okładki leżą w appcache/librarycache Steama.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from shared import constants as C

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')
_FALLBACK_ROOTS = (r"C:\Program Files (x86)\Steam", r"D:\Program Files (x86)\Steam", r"C:\Steam", r"D:\Steam")
# Pionowe okładki najpierw; nowszy Steam (2025+) nazywa je library_capsule.jpg.
_COVER_NAMES = ("library_600x900.jpg", "library_600x900_2x.jpg", "library_capsule.jpg",
                "header.jpg", "library_header.jpg")


@dataclass(frozen=True)
class SteamGame:
    app_id: str
    name: str
    install_dir: Path
    cover: Path | None


def parse_vdf(text: str) -> dict:
    """Minimalny parser KeyValues Valve: "klucz" "wartość" albo "klucz" { ... }."""
    root: dict = {}
    stack = [root]
    key: str | None = None
    for match in _TOKEN.finditer(text):
        quoted, brace = match.groups()
        if brace == "{":
            child: dict = {}
            stack[-1][key or ""] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = quoted.replace("\\\\", "\\")
        else:
            stack[-1][key] = quoted.replace("\\\\", "\\")
            key = None
    return root


def find_steam_root() -> Path | None:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                value, _ = winreg.QueryValueEx(key, "SteamPath")
            path = Path(value)
            if (path / "steamapps").is_dir():
                return path
        except OSError:
            pass
    return next((Path(p) for p in _FALLBACK_ROOTS if (Path(p) / "steamapps").is_dir()), None)


def library_folders(steam_root: Path) -> list[Path]:
    folders = [steam_root]
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        data = parse_vdf(vdf.read_text(encoding="utf-8", errors="replace")).get("libraryfolders", {})
        for entry in data.values():
            if isinstance(entry, dict) and entry.get("path"):
                folders.append(Path(entry["path"]))
    unique: list[Path] = []
    for folder in folders:
        if folder.is_dir() and all(folder.resolve() != seen.resolve() for seen in unique):
            unique.append(folder)
    return unique


def find_cover(steam_root: Path, app_id: str) -> Path | None:
    """Nowy Steam: librarycache/<id>/[<hash>/]library_600x900.jpg, stary: <id>_library_600x900.jpg."""
    cache = steam_root / "appcache" / "librarycache"
    folder = cache / app_id
    for name in _COVER_NAMES:
        if (folder / name).is_file():
            return folder / name
        if folder.is_dir():
            nested = next(folder.glob(f"*/{name}"), None)
            if nested is not None:
                return nested
        flat = cache / f"{app_id}_{name}"
        if flat.is_file():
            return flat
    return None


def _is_tool(app_id: str, name: str) -> bool:
    return app_id in C.STEAM_TOOL_APP_IDS or name.startswith(C.STEAM_TOOL_NAME_PREFIXES)


def list_installed_games(steam_root: Path | None = None) -> list[SteamGame]:
    root = steam_root or find_steam_root()
    if root is None:
        return []
    games: dict[str, SteamGame] = {}
    for library in library_folders(root):
        for manifest in sorted((library / "steamapps").glob("appmanifest_*.acf")):
            try:
                state = parse_vdf(manifest.read_text(encoding="utf-8", errors="replace")).get("AppState", {})
            except OSError:
                continue
            app_id, name, install = state.get("appid", ""), state.get("name", ""), state.get("installdir", "")
            if not (app_id and name and install) or _is_tool(app_id, name):
                continue
            install_dir = library / "steamapps" / "common" / install
            if install_dir.is_dir():
                games[app_id] = SteamGame(app_id, name, install_dir, find_cover(root, app_id))
    return sorted(games.values(), key=lambda game: game.name.casefold())
