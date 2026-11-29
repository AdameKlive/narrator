"""Narrator - most do polskiego lektora dla Borderlands 2 / TPS (PythonSDK, willow2-mod-manager).

Plik musi zostac czystym ASCII: menedzer modow SDK czyta poczatek __init__.py kodowaniem
systemu (cp1250) i polski znak wywraca start CALEGO SDK (real bug 2026-11-04).

Acustic Interactive, 2026-10-28. Odpowiednik modu UE4SS dla UE3: podpina sie pod funkcje
gry od dialogow (nazwy pasujace do WZORCE) i wysyla do Narratora nazwy obiektow/teksty
z ich argumentow; Narrator dopasowuje je do kwestii paczki (klucz dialogu z ekstrakcji,
np. "Anemone_VO_ECHO_Assault_00100_HECTOR"), reszte ignoruje.

ROZPOZNAWANIE = True: kazde wywolanie trafia tez do konsoli/logu SDK z prefiksem [Narrator].
Bardziej surowe rozpoznanie wszystkich funkcji: w konsoli gry (~)
    py unrealsdk.hooks.log_all_calls(True)   ... zagraj kwestie ...   py unrealsdk.hooks.log_all_calls(False)
zapisuje unrealsdk.calls.tsv w folderze Binaries/Win32.

Tylko gra offline/single player.
"""
from __future__ import annotations

import json
import time

import unrealsdk
from unrealsdk.hooks import Type, add_hook

PIPE = r"\\.\pipe\narrator-engine-mod"
ROZPOZNAWANIE = True
WZORCE = ("dialog", "subtitle", "echo", "akevent", "speak", "conversation")
POMIJAJ = ("tick", "tooltip", "__delegate", "mouse", "focus")
LIMIT_LOGU_NA_FUNKCJE = 40
PONOW_POLACZENIE_S = 2.0
IDENTYFIKATOR = "narrator_hook"

_pipe = None
_ostatnia_proba = -100.0
_licznik_logu: dict[str, int] = {}
_podpiete: set[str] = set()


def _wyslij(event_id: str, via: str) -> None:
    global _pipe, _ostatnia_proba
    if _pipe is None:
        if time.monotonic() - _ostatnia_proba < PONOW_POLACZENIE_S:
            return
        _ostatnia_proba = time.monotonic()
        try:
            _pipe = open(PIPE, "wb", buffering=0)  # noqa: SIM115 - trzymany przez cala gre
        except OSError:
            return
        print("[Narrator] polaczono z Narratorem")
    try:
        _pipe.write((json.dumps({"event_id": event_id, "text": event_id, "via": via}) + "\n").encode("utf-8"))
    except OSError:
        _pipe = None
        print("[Narrator] Narrator rozlaczony")


def _opisz(wartosc: object) -> str | None:
    if isinstance(wartosc, (str, int, float, bool)):
        return str(wartosc)
    nazwa = getattr(wartosc, "Name", None)  # UObject
    return str(nazwa) if nazwa is not None else None


def _argumenty(args: unrealsdk.unreal.WrappedStruct) -> list[str]:
    opisy = []
    for prop in args._type._properties():
        try:
            opis = _opisz(getattr(args, prop.Name))
        except Exception:
            continue
        if opis and 3 <= len(opis) <= 400:
            opisy.append(opis)
    return opisy


def _hook(sciezka: str):
    def callback(obj, args, ret, func) -> None:
        try:
            opisy = _argumenty(args)
            for opis in opisy:
                _wyslij(opis, sciezka)
            if ROZPOZNAWANIE:
                n = _licznik_logu[sciezka] = _licznik_logu.get(sciezka, 0) + 1
                if n <= LIMIT_LOGU_NA_FUNKCJE:
                    print(f"[Narrator] WYWOLANIE {sciezka} | obiekt={getattr(obj, 'Name', '?')} | {' | '.join(opisy)}")
        except Exception as exc:  # blad w hooku nigdy nie moze wysypac gry
            print(f"[Narrator] blad hooka {sciezka}: {exc}")
    return callback


def szukaj() -> int:
    nowe = 0
    for funkcja in unrealsdk.find_all("Function", exact=False):
        sciezka = funkcja._path_name()
        male = sciezka.lower()
        if sciezka in _podpiete or not any(w in male for w in WZORCE) or any(p in male for p in POMIJAJ):
            continue
        _podpiete.add(sciezka)
        try:
            add_hook(sciezka, Type.PRE, IDENTYFIKATOR, _hook(sciezka))
            nowe += 1
            if ROZPOZNAWANIE:
                print(f"[Narrator] podpieto {sciezka}")
        except Exception as exc:
            print(f"[Narrator] nie podpieto {sciezka}: {exc}")
    print(f"[Narrator] wyszukiwanie: {nowe} nowych funkcji")
    return nowe


szukaj()

try:  # wpis w menu MODS; sam hook dziala i bez tego
    from mods_base import build_mod
    build_mod(name="Narrator - lektor", author="Acustic Interactive",
              description="Wysyla kwestie dialogowe do programu Narrator (polski lektor AI).")
except Exception as exc:
    print(f"[Narrator] menu modow niedostepne: {exc}")
