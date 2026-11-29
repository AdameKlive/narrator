# M9 - GUI Studio, packaging, dystrybucja presetów, 2026-09-06

Implementacja przez Claude bezpośrednio (Codex wciąż niedostępny - limit
konta ChatGPT). To jest ostatni kamień milowy z listy M0-M9 w briefie -
wszystkie zostały teraz dotknięte, choć część pracy (native C++/C#, prawdziwa
walidacja na rozgrywce, pełne strojenie progów) jest świadomie odłożona,
patrz listy "do zrobienia na koniec" w każdym raporcie M1-M8.

## Co zostało zaimplementowane

- **`studio/ui/review_tab.py` + `review_model.py`** - edytor korekty
  (sekcja 6.3: "obowiązkowy... Widok: tekst źródłowy | tłumaczenie | flagi
  | czas oryginału vs szacowany czas lektora | edycja | zatwierdź"). Model
  Qt (`QAbstractTableModel`) nad `lines.db`: edycja tłumaczenia w tabeli
  od razu przelicza flagi QA (reużywa `studio/translate/qa.py` z M6) i
  resetuje `reviewed=0`; przycisk "Zatwierdź zaznaczone" ustawia
  `reviewed=1`. Stronicowanie ("Załaduj więcej") zamiast ładowania całej
  bazy naraz - 30 tys. linii nie zmieści się wygodnie w jednej tabeli.
- **`studio/ui/cli_runner.py`** - generyczna zakładka "formularz + Uruchom"
  wywołująca `python -m <moduł>` przez `QProcess`, strumieniująca output.
  Użyta dla Ekstrakcji, Tłumaczenia, Syntezy, Indeksu odcisku, Indeksu OCR -
  zgodnie z sekcją 11 ("Każdy moduł Studio: CLI przed GUI... GUI jest
  cienką nakładką na CLI").
- **`studio/ui/presets_tab.py`** - dystrybucja presetów (sekcja 12):
  edytor JSON walidowany przez `Preset` (pydantic, z M0) przy zapisie i
  wczytaniu - presety są małe i samowystarczalne, nie potrzeba bogatszego
  formularza.
- **`studio/ui/app.py`** - główne okno, `QTabWidget` spinający wszystkie
  zakładki. `python -m studio.ui [lines.db]` - baza opcjonalna (bez niej
  nie ma zakładki Korekty, reszta działa).
- **Packaging**: `[project.scripts]` w `pyproject.toml` - skróty
  (`narrator-extract`, `narrator-translate`, ..., `narrator-studio`)
  zamiast `python -m ...`. **Pełny instalator/PyInstaller NIE zrobiony** -
  brief nie precyzuje szczegółów pakowania poza "packaging", a budowanie
  dystrybucyjnego .exe bez realnej potrzeby dystrybucji teraz byłoby
  spekulacją bez odbiorcy.

## Dwa realne błędy złapane w trakcie (nie przy pisaniu - przy testowaniu)

1. **Wiązanie wartości domyślnej parametru do stałej w czasie definicji
   funkcji.** `load_more(self, limit: int = C.GUI_REVIEW_PAGE_SIZE)` -
   Python wiąże wartości domyślne RAZ, przy `def`, nie przy każdym
   wywołaniu. Podmiana `C.GUI_REVIEW_PAGE_SIZE` (np. testem, ale też
   docelowo przez ustawienia użytkownika w przyszłości) nie miałaby
   żadnego efektu na już zdefiniowaną metodę. Naprawione: `limit:
   int | None = None`, odczyt stałej w ciele funkcji. Złapane testem
   `test_review_model_load_more_paginates` z `monkeypatch`.
2. **`clicked.connect(self.model.load_more)` przekazywałoby `bool
   checked` z sygnału Qt jako pierwszy argument pozycyjny (`limit`)
   metody.** Kliknięcie przycisku "Załaduj więcej" wywoływałoby
   `load_more(False)` - `False` nie jest `None`, więc trafiałoby do
   `LIMIT` zapytania SQL jako `0` - **przycisk ładowałby zero wierszy przy
   każdym kliknięciu**, wyglądając na działający (nic się nie wywala) ale
   nic nie robiąc. Naprawione owinięciem w `lambda: self.model.load_more()`.
   Tego nie złapałby żaden test modelu w izolacji (`ReviewTableModel` sam w
   sobie jest poprawny) - trzeba było przetestować faktyczne budowanie
   okna (`test_build_main_window_with_db_adds_review_tab` i pokrewne),
   stąd wartość testów "czy się w ogóle konstruuje" nawet przy GUI.

## Testy

`python -m pytest -q` -> **163/163 przechodzi** (154 z M0-M8 + 9 nowych).
GUI testowane offscreen (`QT_QPA_PLATFORM=offscreen`, ustawiane w kodzie
testu przed importem `PySide6.QtWidgets` - działa bez zmiennej środowiskowej
ustawionej z zewnątrz). Zgodnie z sekcją 11 nie ma tu głębokich testów
zachowania (nie warto), ale:
- `build_main_window()` faktycznie się konstruuje (z bazą i bez)
- `ReviewTableModel` (logika, nie widget) - filtrowanie, edycja, QA,
  zatwierdzanie, stronicowanie - to wszystko testowalne bez ekranu
- `CliRunnerTab.build_argv()` - budowa argumentów CLI z formularza
- `PresetsTab` - zapis/odczyt presetu z walidacją, `QFileDialog`
  zamockowany (nie testujemy prawdziwego okna wyboru pliku)

Dodatkowo: **realne uruchomienie** `python -m studio.ui` (nie tylko test
skonstruowanego okna) offscreen, zabite timeoutem po 5s bez żadnego
tracebacku - działało, nie tylko konstruowało się w teście.

## Czego NIE zrobiono / świadomie odłożone

- Wybór bazy `lines.db` z poziomu okna (na razie tylko argument CLI przy
  starcie `python -m studio.ui <db>`).
- Edycja glosariusza/kart postaci w GUI (na razie tylko surowe pliki JSON,
  edytowalne edytorem tekstu spoza aplikacji - `Glossary`/`CharacterBook`
  z M6 już to obsługują, brakuje tylko warstwy UI).
- Pełny instalator/pakowanie do `.exe` (PyInstaller czy podobne) - patrz
  wyżej.
- Tray/praca w tle (to dotyczy Runtime GUI, nie Studio - M9 z briefu mówi
  wprost "GUI Studio", `runtime/ui/` pozostaje puste, poza zakresem tego
  milestone'a).

## Stan całego projektu po M9

Wszystkie kamienie milowe M0-M9 z sekcji 10 briefu zostały dotknięte.
**To NIE znaczy że projekt jest gotowy do produkcyjnego użycia** - listy
"do zrobienia na koniec" z każdego raportu M1-M8 się kumulują:
prawdziwe nagranie rozgrywki + ground truth (formalne kryterium M1),
kalibracja progów M2/M7 na realnym sprzęcie/ekranie, prawdziwe wywołania
LLM/XTTS/ElevenLabs (M5/M6), kod natywny C++/C# (M8), instalator (M9).
To naturalny punkt, żeby przejrzeć całość i zdecydować kolejność dalszej
pracy - dalszy zakres ustala człowiek.
