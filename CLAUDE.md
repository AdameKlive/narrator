# CLAUDE.md

Wskazówki dla Claude Code przy pracy nad tym repo.

## Projekt

Narrator - polski lektor i tłumaczenie do gier. Pełna specyfikacja:
`docs/BRIEF.md` (traktuj jako źródło prawdy - architektura, algorytmy,
schemat bazy, kamienie milowe, zasady pracy, ograniczenia bezpieczeństwa).
Raporty z każdego kamienia milowego: `docs/M*_REPORT.md` - czytaj je przed
kontynuacją danego obszaru, mówią co realnie przetestowano a co nie.

Stan na 2026-09-08: M0-M9 dotknięte, kod istnieje dla każdego kamienia
milowego. To NIE znaczy gotowe do produkcji.

**Rdzeń ryzyka (M1, kryterium ≥95% trafień, sekcja 10 briefu) NIE
SPEŁNIONY** - po siedmiu niezależnych próbach naprawy na dwóch prawdziwych
nagraniach rozgrywki, hit-rate uparcie trzyma się ~50%. Pełny dziennik
dochodzenia (co próbowano, co odrzucono, przenośne podsumowanie do
audytu): `docs/M1_LIVE_VALIDATION.md` i
`docs/M1_PROBLEM_SUMMARY_FOR_EXTERNAL_HELP.md`. **Nie zaczynaj kolejnej
próby algorytmicznej bez przeczytania tych plików** - wszystkie oczywiste
kierunki (fanout, wybielanie widma, okno indeksowania, filtr szumu,
spójność czasowa, przycinanie hashy, augmentacja wariantami) już
wypróbowane i odrzucone.

## Uruchomienie

```
pip install -e ".[dev]"      # podstawa + pytest
python -m pytest -q          # cały suite
```

Zależności per funkcja są opcjonalne (`pyproject.toml`
`[project.optional-dependencies]`) - instaluj grupę dopiero gdy faktycznie
testujesz tę funkcję: `synthesis`, `synthesis-omnivoice` (+ `pip install omnivoice==0.2.1
--no-deps`), `synthesis-voxcpm` (+ `pip install voxcpm==2.0.3 --no-deps`), `extract-unity`,
`extract-unreal`,
`playback`, `capture`, `ocr`, `engine-pipe`, `studio-ui`. Zasada z M0:
"nie ciągnij niczego, czego jeszcze nie ma jak użyć" - nie dodawaj
zależności do rdzenia bez potrzeby.

GUI Studio: `python -m studio.ui [lines.db]`. Testy GUI offscreen
(`QT_QPA_PLATFORM=offscreen`, ustawiane w `tests/test_ui_smoke.py` przed
importem PySide6 - nie trzeba ustawiać zmiennej ręcznie).

## Struktura

`shared/` - modele, schemat SQLite, algorytmy współdzielone między
Studio i Runtime (fingerprint, ocr_match) - **`runtime/` nigdy nie
importuje z `studio/`**, więc każdy kod potrzebny obu stronom ląduje tu.
`studio/` - pipeline offline (extract → normalize → translate →
synthesize → fingerprint/ocr_index → pack), CLI przed GUI dla każdego
modułu. `runtime/` - to co działa w tle podczas gry (źródła sync, arbiter,
player, ducking). `native/` - proxy DLL C++ (przetestowany na własnym
harnessie, MinHook detours na Wwise/FMOD) + plugin BepInEx C# (kompiluje
się od 2026-09-08 z wygenerowanymi wrapperami IL2CPP - `native/
bepinex_plugin/tools/TypeForwardFix/`) - **żadne z nich nigdy nie
uruchomione w prawdziwej grze**, tylko na atrapach/testowych EXE. Przed
pierwszym testem na realnej grze przeczytaj `native/README.md` sekcja
"wyłącznie człowiek przy klawiaturze".

## Zasady pracy (z briefu, sekcja 11 - obowiązują dosłownie)

- Stałe do `shared/constants.py`, zero magic numbers w logice.
- Pełne typowanie (`from __future__ import annotations` + adnotacje),
  pydantic dla modeli/konfiguracji.
- Polskie komentarze/docstringi, krótkie, z odwołaniami do sekcji briefu
  w nawiasach jak "(sekcja 3)".
- Testy jednostkowe dla `shared/`, dopasowań, arbitra - GUI i sama warstwa
  audio bez testów jednostkowych (nie warto), ale "czy się w ogóle
  konstruuje" (smoke test) jest tani i złapał realne bugi w M9 - warto.
- Gdzie się da, testuj NAPRAWDĘ (zainstaluj bibliotekę, pobierz mały
  model, uruchom prawdziwy silnik) zamiast tylko mockiem - tak
  zweryfikowano OmniVoice/VoxCPM2 (M5, próbka głosu z mowy Windows w
  `tests/voice_fixture.py`), RapidOCR (M7), Windows named pipe (M8).
  Gdzie się nie da (brak klucza API, model za duży, brak sprzętu) -
  napisz kod poprawnie, przetestuj logikę mockiem, i **napisz to wprost**
  w raporcie kamienia milowego - nie udawaj że przetestowano.
- Jeden kamień milowy = jeden commit z pełnym opisem (nie branch per
  milestone, mimo że brief to sugeruje - w praktyce jedna gałąź `main` z
  commitami wystarczyła).

## Zasady bezpieczeństwa (sekcje 4, 5, 12 briefu - twarde, nie do złagodzenia)

Źródła B/C (`runtime/sources/engine_pipe.py`) ingerują w proces gry:
- Domyślnie wyłączone, wymagają jawnego `user_confirmed_offline=True` -
  wyłącznie przez świadome potwierdzenie w UI, nigdy przez heurystykę.
- Blokada startu przy wykrytym anty-cheat (`scan_for_anticheat()`) -
  **bez żadnej opcji obejścia**. Nie dodawaj parametru do ominięcia tego
  sprawdzenia, nawet "tylko do testów".
- VAC świadomie pomijany w wykrywaniu - nie da się go wiarygodnie wykryć
  lokalnie (ochrona po stronie serwera Steam). Nie zgaduj tej mechaniki.
- Architektura wspiera dystrybucję presetów (parametry, glosariusz,
  mapowania), nie gotowych paczek audio - użytkownik generuje pack
  lokalnie ze swojej kopii gry (kwestia prawa autorskiego, sekcja 12).
- Silniki mowy: tylko OmniVoice, VoxCPM2 (lokalne) i ElevenLabs (chmura) -
  Piper/XTTS/Chatterbox usunięte 2026-10-23 po ślepym teście, nie przywracaj.
- Nie klonuj głosów prawdziwych, żywych osób bez zgody (OmniVoice/VoxCPM2 -
  własny głos użytkownika albo głos lektora za zgodą, nigdy cudzy bez niej).

## Narzędzia pomocnicze poza repo

- **Codex CLI** (`gpt-6-astra`) - preferowane narzędzie do implementacji
  (lepsze modele, ale gubi kontekst między sesjami - Claude zostaje
  orkiestratorem/nadzorcą, nie przesiada się na niego całkowicie). Wzorzec
  pracy i pułapki (daemon żyje po "completed", `.git` zablokowane w jego
  sandboxie, mojibake w plikach `.md`) - w pamięci Claude,
  `feedback_codex_cli_quirks.md`.
- **umodel** (`D:\ClaudeCode\umodel\umodel_64.exe`) - ekstrakcja audio z
  Unreal Engine 3 (`-game=border` dla Borderlands). Eksportuje `.ogg`
  mimo że pliki źródłowe nazywają się `*_WAV.upk`.
- Gra testowa: Borderlands GOTY Enhanced
  (`D:\Program Files (x86)\Steam\steamapps\common\BorderlandsGOTYEnhanced`) -
  UE3 + FMOD Ex, nie UE4/Wwise jak zakłada ogólny brief dla "Unreal".
- **torch z CUDA zainstalowany** (2.6.0+cu124, RTX 3080 wykrywana) - ale
  `shared/fingerprint.py` (STFT + peak-picking) dalej czysto CPU;
  przepisanie na GPU przy gwarancji identycznych wyników odłożone jako
  osobna, nietrywialna praca.
