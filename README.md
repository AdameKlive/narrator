# Narrator

Aplikacja desktopowa (Windows) dodająca do gier polskiego lektora, z pełną
automatyzacją przygotowania materiału: ekstrakcja tekstu i głosu z plików
gry → tłumaczenie redakcyjne → synteza TTS → indeks synchronizacji → voice
pack → wykrywanie na żywo, która kwestia leci, i odtwarzanie lektora.

Pełna specyfikacja: [`docs/BRIEF.md`](docs/BRIEF.md). Ten plik to tylko
orientacja po strukturze repo.

## Zasada nadrzędna

Projekt `GameReader-pl/GameReaderAPP` rozwiązuje pokrewny problem metodą
OCR - traktujemy go jak dokumentację problemu, nie jak kod do przejęcia.
Wolno rozumieć podejście i obserwacje o problemach praktycznych; nie wolno
kopiować kodu, struktury katalogów, nazwy ani assetów. Szczegóły w
`docs/BRIEF.md` sekcja 0.

## Struktura

```
shared/     # modele, schemat SQLite, format voice packa - używane przez oba niższe
studio/     # pipeline offline: extract -> normalize -> translate -> synthesize -> fingerprint
runtime/    # to co działa w tle podczas gry: źródła sync, arbiter, player, ducking
native/     # proxy DLL / hooki (C++), plugin BepInEx (C#) - źródła B i C, dopiero M8
tests/      # pytest dla shared/, dopasowań odcisków i arbitra
```

`runtime/` nie importuje niczego z `studio/`.

## Architektura synchronizacji

Cztery wymienne źródła zdarzeń (`SyncSource` w `runtime/sources/base.py`),
wszystkie emitujące ten sam `LineHit`:

| Źródło | Plik | Status |
|---|---|---|
| A - odcisk akustyczny | `runtime/sources/fingerprint.py` | M1 (offline) / M2 (live) |
| B - hook silnika audio | `runtime/sources/engine_pipe.py` | M8, domyślnie wyłączone |
| C - mod silnika | `runtime/sources/engine_pipe.py` (wspólny pipe z B) | M8, domyślnie wyłączone |
| D - OCR (fallback) | `runtime/sources/ocr.py` | M7, dopiero po M6 |

Ścieżka główna to A. Rdzeń ryzyka całego projektu: kryterium wyjścia M1 to
**≥95% trafień przy <1% fałszywych, przy sygnale ≤400 ms** (`shared/constants.py`).
Jeśli to nie wyjdzie, projekt się zatrzymuje - nic dalej nie ma sensu budować
na tym fundamencie.

## Stan: M0

Szkielet repo, modele danych (`shared/models.py`), schemat SQLite
(`shared/db.py`), format voice packa (`shared/pack.py`), protokoły bez
implementacji (`SyncSource`, `Extractor`, `Translator`, `TTSBackend`).
Materiał testowy (nagranie WAV + oryginalne pliki głosowe + ground truth) do
M1 - jeszcze nie zebrany.

## Uruchomienie testów

```
pip install -e ".[dev]"
pytest
```

## Kamienie milowe

Zob. `docs/BRIEF.md` sekcja 10. Jeden kamień milowy = jedna gałąź, commity
konwencjonalne. Nie optymalizuj przed M1.
