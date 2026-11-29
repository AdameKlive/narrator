"""Sprawdzenie wymagań na starcie kreatora - po ludzku, z tym, co doinstalować.

Każdy test jest szybki (do kilku sekund) i nigdy nie rzuca wyjątku - brak
czegoś to wynik do pokazania, nie błąd programu.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from shared import constants as C

_BYTES_PER_GB = 1024 ** 3
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


@dataclass(frozen=True)
class Requirement:
    name: str
    ok: bool
    detail: str
    fix: str = ""        # co zrobić, gdy ok=False - zdanie dla laika
    needed_for: str = ""  # do czego to jest potrzebne (dymek)


def check_gpu() -> Requirement:
    needed = "Tłumaczenie i nagrywanie lektora działają na karcie graficznej NVIDIA."
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=C.WIZARD_TOOL_TIMEOUT_S,
                                creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return Requirement("Karta graficzna", False, "Nie znaleziono karty NVIDIA.",
                           "Bez karty NVIDIA wszystko potrwa wielokrotnie dłużej. Jeśli masz taką kartę, "
                           "zainstaluj aktualny sterownik ze strony nvidia.com.", needed)
    first = result.stdout.strip().splitlines()[0] if result.returncode == 0 and result.stdout.strip() else ""
    if not first:
        return Requirement("Karta graficzna", False, "Sterownik NVIDIA nie odpowiada.",
                           "Zainstaluj ponownie sterownik karty ze strony nvidia.com.", needed)
    name, _, memory = first.rpartition(",")
    try:
        vram_mb = int(float(memory))
    except ValueError:
        return Requirement("Karta graficzna", True, first, needed_for=needed)
    if vram_mb < C.WIZARD_MIN_GPU_VRAM_MB:
        return Requirement("Karta graficzna", False, f"{name.strip()} ({vram_mb // 1024} GB pamięci)",
                           f"Karta ma mniej niż {C.WIZARD_MIN_GPU_VRAM_MB // 1000} GB pamięci - lektor może "
                           "działać bardzo wolno albo wcale.", needed)
    return Requirement("Karta graficzna", True, f"{name.strip()} ({round(vram_mb / 1024)} GB pamięci)",
                       needed_for=needed)


def check_disk(path: Path) -> Requirement:
    needed = "Nagrania z gry i gotowy lektor zajmują zwykle 1-3 GB na grę."
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free_gb = shutil.disk_usage(probe).free / _BYTES_PER_GB
    except OSError as exc:
        return Requirement("Miejsce na dysku", False, f"Nie da się sprawdzić: {exc}", needed_for=needed)
    drive = probe.anchor or str(probe)
    detail = f"{free_gb:.0f} GB wolnego na {drive}"
    if free_gb < C.WIZARD_MIN_FREE_GB:
        return Requirement("Miejsce na dysku", False, detail,
                           f"Zwolnij miejsce - potrzeba co najmniej {C.WIZARD_MIN_FREE_GB:.0f} GB.", needed)
    return Requirement("Miejsce na dysku", True, detail, needed_for=needed)


def check_ollama(url: str = C.OLLAMA_DEFAULT_URL, model: str = C.OLLAMA_DEFAULT_MODEL,
                 autostart: bool = False) -> Requirement:
    """autostart=True: wyłączona, ale zainstalowana Ollama to nie problem - kreator ją uruchomi (start_ollama)."""
    needed = "Ollama z modelem Bielik tłumaczy dialogi na polski - lokalnie i za darmo."
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=C.WIZARD_HTTP_TIMEOUT_S) as response:
            models = [item.get("name", "") for item in json.load(response).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError):
        installed = shutil.which("ollama") is not None
        if installed and autostart:
            return Requirement("Tłumacz (Ollama)", True, "zainstalowana - Narrator włączy ją sam przy tłumaczeniu",
                               needed_for=needed)
        fix = ("Ollama jest zainstalowana, ale nie działa - uruchom ją z menu Start (ikona lamy przy zegarze)."
               if installed else "Zainstaluj Ollamę ze strony ollama.com i uruchom ją.")
        return Requirement("Tłumacz (Ollama)", False, "Ollama nie odpowiada.", fix, needed)
    if not any(name == model or name.split(":")[0] == model.split(":")[0] for name in models):
        return Requirement("Tłumacz (Ollama)", False, "Ollama działa, ale nie ma modelu Bielik.",
                           f"Otwórz wiersz poleceń i wpisz: ollama pull {model}", needed)
    return Requirement("Tłumacz (Ollama)", True, "Ollama działa, model Bielik jest pobrany.", needed_for=needed)


def start_ollama(url: str = C.OLLAMA_DEFAULT_URL) -> Requirement:
    """Zainstalowana, ale wyłączona Ollama - uruchamiamy ją sami zamiast kazać laikowi szukać ikony.
    Osobny, odłączony proces (zamknięcie Studio i tak go sprząta, app._kill_ollama)."""
    executable = shutil.which("ollama")
    if executable is None:
        return check_ollama(url)
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS) if sys.platform == "win32" else 0
    try:
        subprocess.Popen([executable, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=flags)
    except OSError:
        return check_ollama(url)
    deadline = time.monotonic() + C.WIZARD_OLLAMA_START_S
    result = check_ollama(url)
    while not result.ok and time.monotonic() < deadline:
        time.sleep(1.0)
        result = check_ollama(url)
    return result


def check_vgmstream(path: Path = Path(C.WIZARD_DEFAULT_VGMSTREAM)) -> Requirement:
    needed = "Tylko gry z nagraniami Wwise/FMOD (np. Hellraiser) - zamienia ich nagrania na zwykłe WAV."
    if path.is_file() or shutil.which("vgmstream-cli") is not None:
        return Requirement("Konwerter nagrań (vgmstream)", True, "Zainstalowany.", needed_for=needed)
    return Requirement("Konwerter nagrań (vgmstream)", False, "Nie znaleziono.",
                       f"Pobierz vgmstream-cli z vgmstream.org i rozpakuj do {path.parent}. Potrzebny "
                       "tylko dla części gier z dubbingiem.", needed)


def check_tts_model(model_dir: Path = Path(C.OMNIVOICE_MODEL_DIR)) -> Requirement:
    needed = "Model OmniVoice czyta polskie tłumaczenie wybranym głosem."
    if model_dir.is_dir() and any(model_dir.iterdir()):
        return Requirement("Głos lektora (OmniVoice)", True, "Model jest na dysku.", needed_for=needed)
    return Requirement("Głos lektora (OmniVoice)", False, "Brak modelu OmniVoice.",
                       f"Skopiuj pobrany model OmniVoice do folderu {model_dir}.",
                       needed)


def check_all(work_dir: Path = Path(C.WIZARD_ARTIFACTS_DIR)) -> list[Requirement]:
    return [check_gpu(), check_disk(work_dir), check_ollama(autostart=True), check_tts_model(), check_vgmstream()]
