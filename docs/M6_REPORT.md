# M6 - tłumaczenie, 2026-09-06

Implementacja przez Claude bezpośrednio (nie Codex) - Codex wyczerpał limit
użycia konta ChatGPT w trakcie M5 (patrz `docs/M5_REPORT.md`) i był
niedostępny do ~21:56. Właściciel projektu poprosił o kontynuację bez
czekania. Formalna walidacja na prawdziwej rozgrywce nadal odłożona na
koniec. Nie rozpoczęto M7.

## Co zostało zaimplementowane

- **`studio/translate/glossary.py`** (`Glossary`) - `glossary.json`, wpisy
  `term -> {translation, approved, note}`. `propose()` dodaje kandydata
  (niezatwierdzonego), `approve()` zatwierdza. Tylko zatwierdzone wpisy
  (`approved_terms()`) są wymuszane w promptach i sprawdzane przez QA -
  zgodnie z sekcją 6.3 ("LLM proponuje kandydatów, człowiek zatwierdza").
- **`studio/translate/characters.py`** (`CharacterBook`/`CharacterCard`) -
  `characters.json`, rejestr `address_form` (ty/pan), wiek, `curses`, `tic`
  językowy. Domyślna karta dla postaci bez wpisu.
- **`studio/translate/qa.py`** - automatyczne QA: placeholdery zachowane
  dosłownie (`{PLAYER}`, `%s`, `<color=...>`, `[KEY]` - wzorce w
  `PLACEHOLDER_PATTERNS`), liczby niezmienione, terminy z zatwierdzonego
  glosariusza obecne w tłumaczeniu, limit długości z `original_ms` (stała
  orientacyjna `LEKTOR_CHARS_PER_SECOND = 15` znaków/s - **do skalibrowania
  na prawdziwym materiale**, na razie to zgrubne oszacowanie, nie pomiar).
  Flagi trafiają do istniejącej kolumny `lines.qa_flags` (JSON) z M0.
- **`studio/translate/memory.py`** - translation memory w nowej tabeli
  `translation_memory` (`shared/db.py`, `normalized -> translation`).
  Identyczna znormalizowana linia zawsze dostaje to samo tłumaczenie -
  sprawdzone testem że backend NIE jest wywoływany drugi raz dla
  identycznego tekstu w innej scenie.
- **`studio/translate/pipeline.py`** (`translate_all`) - rdzeń:
  - sceny: grupowanie po `context_id`, cap `SCENE_MAX_LINES` (10-30 wg
    briefu, stałe `SCENE_MIN_LINES`/`SCENE_MAX_LINES`)
  - **wznawialność bez osobnej tabeli checkpointów** - `pending_scenes()`
    bierze tylko `WHERE translation IS NULL`, więc przerwane tłumaczenie
    30 tys. linii wznawia się samym ponownym wywołaniem `translate_all()`.
    Sprawdzone testem: backend zawsze rzuca błąd -> tłumaczenie przerwane,
    nic nie jest częściowo zapisane dla nieudanej sceny -> drugie
    wywołanie z działającym backendem kończy resztę.
  - retry z backoffem (`TRANSLATE_RETRY_ATTEMPTS=3`) na błędach backendu
  - **dwa przejścia**: `draft_translator` + opcjonalny `edit_translator` -
    drugie przejście dostaje tekst z pierwszego jako wejście do redakcji.
    To NIE zmienia `Translator` Protocol z M0 (`translate_scene` ma
    niezmieniony podpis) - dwa przejścia to decyzja na poziomie pipeline'u:
    dwie osobne instancje `Translator`, nie dodatkowy parametr.
  - dopasowywanie wyników do linii **pozycyjnie, nie po tekście** - krótkie,
    powtarzające się kwestie (np. dwa razy "Tak." w tej samej scenie) nie
    mogą się pomylić przy przypisywaniu z powrotem do wierszy DB. To był
    realny błąd złapany testem (`test_translate_all_handles_duplicate_lines_in_same_scene_positionally`)
    we wcześniejszej wersji tego kodu opartej o dopasowanie po tekście.
  - checkpoint co `TRANSLATE_CHECKPOINT_SCENES=5` scen (`conn.commit()`)
- **Backendy `Translator`**:
  - `studio/translate/claude_backend.py` (`ClaudeTranslator`) - prawdziwy
    kod pod pakiet `anthropic`, wymaga `ANTHROPIC_API_KEY`. **Nie
    zainstalowano pakietu, nie wywołano API** - brak klucza, tak jak
    ElevenLabs w M5. Rzuca czytelny błąd przy braku klucza/pakietu.
  - `studio/translate/ollama_backend.py` (`OllamaTranslator`) - lokalny,
    offline, HTTP do `localhost:11434`. **Ollama nie jest zainstalowane w
    tym środowisku** - sprawdzone (`curl localhost:11434` nie odpowiada),
    więc backend też nieprzetestowany na żywo, tylko logika (parsowanie
    JSON, obsługa braku połączenia) w testach jednostkowych z mockiem.
  - **Żaden prawdziwy przebieg tłumaczenia LLM nie został wykonany** - cały
    pipeline (sceny, TM, QA, checkpointing, dwa przejścia, retry) jest
    przetestowany na atrapie `FakeTranslator` (w `tests/test_translate.py`,
    dopisuje prefiks zamiast tłumaczyć), nie na prawdziwym modelu.
- **`studio/translate/__main__.py`** - CLI:
  `python -m studio.translate <lines.db> --backend ollama|claude [--edit-backend ...] --glossary --characters`

## Testy

`python -m pytest -q` -> **120/120 przechodzi** (92 z M0-M5 + 28 nowych).
Testy M6 pokrywają: glosariusz (propose/approve/roundtrip), karty postaci
(domyślna karta, roundtrip), QA (placeholdery, liczby, glosariusz, limit
długości, pusta linia), translation memory (roundtrip, nadpisywanie),
grupowanie scen (po context_id, cap na SCENE_MAX_LINES, pomijanie już
przetłumaczonych), pełny pipeline (zapis tłumaczenia+QA, reużycie TM
między scenami, wznawialność po awarii, retry z odliczaniem prób, dwa
przejścia, poprawne pozycyjne dopasowanie duplikatów).

## Czego NIE zrobiono / świadomie odłożone

- ~~**Edytor korekty w GUI**... nie zbudowany.~~ **Nieaktualne** - powstał
  tego samego dnia, tylko w ramach M9 (`docs/M9_REPORT.md`), nie tutaj:
  `studio/ui/review_tab.py` + `review_model.py`, `python -m studio.ui
  [lines.db]`. Tabela tekst źródłowy | tłumaczenie (edytowalne) | flagi
  QA | czas oryg. vs lektor | zatwierdzone, stronicowanie, przycisk
  "Zatwierdź zaznaczone".
- Prawdziwe wywołanie żadnego LLM (Claude/Ollama) - patrz wyżej.
- Kalibracja `LEKTOR_CHARS_PER_SECOND` na prawdziwym materiale głosowym -
  obecna wartość to orientacyjne 15 znaków/s, nie pomiar.
- Klasyfikacja `dialog/ui/item/desc` (sekcja 6.2, "reguły plus jedno
  przejście LLM na wątpliwych") - `studio/normalize/normalize.py` nadal
  jest szkieletem z M0, nie dotknięty w M6. `kind` w `lines` trzeba
  ustawić wcześniej w pipeline'ie (M4 ekstraktory już to robią częściowo).

## Do zrobienia na koniec (wymaga człowieka) - dopisane do listy z M2-M5

- ~~Zainstalować `anthropic`/uruchomić Ollama i przetestować oba backendy na
  prawdziwym tekście, ocenić jakość tłumaczenia i stylu lektorskiego.~~
  Ollama+Bielik zrobione i przetestowane 2026-09-08, patrz sekcja niżej.
  `anthropic`/Claude nadal nieprzetestowane - brak klucza.
- Skalibrować `LEKTOR_CHARS_PER_SECOND` na realnym nagraniu lektora.
- Zbudować edytor korekty GUI (PySide6, zgodnie z sekcją 8/11).
- Przetestować pipeline na realnym wolumenie (setki/tysiące linii), nie
  tylko pojedynczych scenach w testach - sprawdzić realny czas i koszt.

Odłożona walidacja nie blokuje przeglądu implementacji. Dalszy zakres po
M6 (M7 - OCR, dopiero po M6 wg briefu) ustala człowiek.

---

## Ollama + Bielik - pierwszy prawdziwy test, 2026-09-08

Pierwsze realne wywołanie LLM w M6 (dotąd tylko `FakeTranslator`/atrapa).
Instalacja: Ollama for Windows (`ollama.com/download/windows`,
`OllamaSetup.exe`, ~1,5 GB), potem `ollama pull` dwóch wariantów Bielika
(SpeakLeash, model PL-natywny, lepszy w języku polskim niż generyczny
llama3.1 - domyślny w `OLLAMA_DEFAULT_MODEL`):
`SpeakLeash/bielik-11b-v3.0-instruct:Q4_K_M` (6,7 GB) i `:Q6_K` (9,2 GB).
RTX 3080 (10 GB VRAM), oba warianty mieszczą się bez problemu.

### Referencja do porównania: fanowski dubbing Borderlands GOTY

Borderlands GOTY Enhanced (fixtura testowa całego projektu, patrz
`project_narrator_borderlands_fixture.md`) ma fanowskie pełne spolszczenie
z dubbingiem ("Borderlands Enhanced Edition - Polski", pakiet lokalny
użytkownika, nie w repo) - **fanowskie, nie oficjalne od wydawcy**
(Borderlands nigdy nie miał oficjalnej polskiej lokalizacji od
Gearbox/2K). Tekst leży w `WillowGame/Localization/POL/*.pol` - format
INI jak `.int` (angielski), ale **własne, ręcznie zrobione kodowanie
bajtowe** (nie cp852/cp1250/iso-8859-2/Mazovia - żaden standard), ustalone
empirycznie z dziesiątek słów-kontekstów (np. `0xFF`='ę', `0xFA`='ł',
`0xEA`='ć' - pełna tabela w `work/bielik_eval/extract_pl_reference.py`).
Dopasowanie do `lines_full.db` przez `context_id` (ten sam klucz
`<plik>/<sekcja>` co przy `.int`, tylko `.pol`) dało **2199/2210 (99,5%)
trafień dokładnych** (nie fuzzy) - `work/bielik_eval/pl_reference_pairs.json`.

### Hipoteza 1 (ODRZUCONA): prompt scenowy jak dla Claude

`OllamaTranslator` pierwotnie wysyłał całą scenę (do 20 linii) jako jeden
JSON zgodnie z `Translator` Protocol i tym samym `_SYSTEM_PROMPT` co
`ClaudeTranslator` ("zwróć WYŁĄCZNIE tablicę JSON stringów"). Na próbce
200 losowych linii (seed 20260908) z dopasowanej pary EN/fan-PL:

| Model | Realnie przetłumaczone | Reszta to |
|---|---|---|
| Q4_K_M | 30/200 (15%) | błąd kształtu JSON (2/10 batchy) LUB odbicie EN 1:1 (81% niepustych) |
| Q6_K | 84/200 (42%) | błąd kształtu JSON (4/10 batchy) LUB odbicie EN 1:1 (28% niepustych) |

Bielik nie trzyma się instrukcji "zwróć wyłącznie tablicę" - zamiast tego
często odbija całą strukturę wejściową `{characters, glossary, lines:
[{text: "...", ...}]}` z przetłumaczonym tekstem w polu `text` (rozpoznane
i sparsowane fallbackiem), albo po prostu zwraca angielski tekst
niezmieniony mimo poprawnego kształtu JSON. Claude sobie z tym radzi,
Bielik (11B, lokalny) nie - **to nie jest kwestia jakości tłumaczenia,
tylko nieposłuszeństwa formatowi**.

### Hipoteza 2 (POTWIERDZONA): prompt per-linia, bez JSON

Zero struktury do pogubienia - jedna linia gołego tekstu, prosta
odpowiedź tekstowa (bez `format: "json"`). Ta sama próbka 200 linii:

| Model | Błędy | Odbicie EN | Podobieństwo do fan-PL (SequenceMatcher) | Czas |
|---|---|---|---|---|
| Q4_K_M | 0/200 | 0/200 | 0,542 | 544s (2,7s/linia) |
| Q6_K | 0/200 | 0/200 | 0,549 | 958s (4,8s/linia) |

100% skuteczności na obu wariantach. Różnica jakości Q4 vs Q6 w granicach
szumu (125/200 = 62,5% linii identyczne między wariantami) - **Q4_K_M
wystarcza**, jest 1,8x szybszy i 2,5 GB mniejszy, nie ma powodu ciągnąć
Q6_K do produkcji. `SequenceMatcher` to zgrubna metryka znakowa (kara za
inne słowa nawet przy tym samym sensie) - ręczny przegląd próbek pokazuje
tłumaczenia poprawne i naturalne, mniej idiomatyczne niż fan-dub (np.
"pięść" zamiast potocznego "pięcha"), ale nie maszynowe/dosłowne.

**Poprawka wdrożona do produkcji** (`studio/translate/ollama_backend.py`,
commit patrz historia repo): `OllamaTranslator.translate_scene` teraz
woła Ollamę **raz na linię** zamiast raz na całą scenę, mimo że
`Translator` Protocol dostaje całą scenę naraz - to celowe odejście od
`ClaudeTranslator`, nie tymczasowy skrót. Glosariusz i karty postaci
(`address_form`/`curses`/`tic`) są teraz doklejane do promptu systemowego
per wywołanie zamiast wysyłane jako JSON w treści. 5 nowych testów
jednostkowych z mockiem `urllib.request.urlopen`
(`tests/test_ollama_backend.py`) - sprawdzają kształt requestu (goły
tekst, nie JSON), doklejanie glosariusza/karty postaci, obcinanie
cudzysłowów/prefiksów z odpowiedzi. Pełny suite: **198 passed, 1
deselected** (deselect to znany, niezwiązany zawis M8
`test_real_windows_named_pipe_end_to_end`).

### Rejestr słownictwa - "neutralny" to nie "sztywny"

Właściciel projektu zauważył, że tłumaczenia są poprawne, ale sztywne
("Nie mam czasu, żeby tu tak **stać**" zamiast bardziej naturalnego
"...żeby tu tak **sterczeć**" jak w fan-dubie). `_BASE_SYSTEM` mówił
"styl lektorski: neutralny" - **to dotyczy TONU PODANIA** (brief sekcja
6.3: "lektor kondensuje, mówi neutralnie, nie gra emocji" - to o
delivery/prozodii, nie o rejestrze słownictwa), nie zamierzano nim
wymuszać książkowego/sztywnego doboru słów. Dopisano osobną, jawną
instrukcję o rejestrze ("tłumacz swobodnie i potocznie... żargon i skróty
myślowe pasujące do klimatu gry, nie sztywne/książkowe kalki") bez
ruszania instrukcji o tonie. Efekt na tej samej próbce 15 linii: **realna,
ale skromna poprawa** - "Hi there." → było "Hej." → teraz "Hej, co tam?";
"Mowin' 'em down!" → było błędnie przetłumaczone jako "Zamknij się!" →
teraz poprawnie "Dawaj ich!" (naprawiło też sens, nie tylko styl). Długie,
złożone zdania (np. log Tannis) zostały praktycznie bez zmian - prompt-
-tuning na modelu 11B ma ograniczony zasięg, to nie przełom. **Niewypróbowane
dalsze kierunki**: wypełnienie `characters.json` dla postaci Borderlands
(np. `curses=True` dla bandytów) - mechanizm już istnieje w kodzie
(`_character_note`), ale **problem jest głębszy niż brak danych**:
sprawdzone w `lines_full.db` - **0 z 3995 linii ma ustawiony `speaker`**.
Ekstraktor UE3 (`studio/extract/unreal3.py`) rozpoznaje tylko klucz
lokalizacyjny (plik dźwiękowy), nie mówcę - zanim karty postaci cokolwiek
zrobią, trzeba by najpierw dodać rozpoznawanie `speaker` do ekstraktora
(prawdopodobnie z nazwy pliku audio, np. `btld_bandit_captain_wav` ->
"Bandit Captain" - nowa robota w M4, nie tylko wypełnienie JSON-a); few-shot
przykłady w prompcie zamiast czystej instrukcji.

**Poprawka rejestru per-postać** (2026-09-09, uwaga właściciela): pole
`curses: bool` w karcie postaci nie może być twardą regułą "ta postać
nigdy nie przeklina" - realny scenariusz to np. spokojny doktor, który
raz na 1000 linii przeklnie, bo coś poszło nie tak. Sprawdzone: kod
`_character_note` już wtedy (`curses=False`) nic nie dokleja do promptu
(brak gałęzi "nie przeklina"), więc twardej blokady faktycznie nie było -
ale to było przypadkowe, nie jawne. Dopisano do `_BASE_SYSTEM` ogólną
zasadę: opis postaci to TENDENCJA, nie sztywna reguła - konkretne zdanie
odbiegające od typowego zachowania (przekleństwo w oryginale u zwykle
spokojnej postaci) ma być przetłumaczone wiernie, nie wygładzone pod
charakterystykę.

**Werdykt właściciela projektu** (2026-09-08, po ręcznym przeglądzie
próbek): tłumaczenie jest "polityczne" - bezpieczne, bez błędów sensu,
ale unika ryzykownych/potocznych decyzji, które fan-dub podejmuje
swobodnie (skróty myślowe, wulgaryzmy, gra słów). To różnica między
**przekładem** (ktoś interpretuje i ubarwia) a **tłumaczeniem** (ktoś
bezpiecznie przenosi znaczenie) - Bielik robi to drugie, nawet z
dopisaną instrukcją o żargonie. Ocena: wystarczające do użycia
("gitówa"), nie próbowano dalej naciskać na styl w tej sesji.

### Drugi wariant tłumaczenia dla linii oflagowanych (2026-09-09)

Życzenie właściciela: nie tylko automat, jakaś forma wyboru/edycji przez
człowieka zamiast pojedynczego "strzału" LLM. Zaimplementowane:

- `shared/db.py`: nowa kolumna `lines.translation_alt` (`DB_SCHEMA_VERSION`
  1->2). Migracja dla istniejących baz przez `ALTER TABLE ... ADD COLUMN`
  w try/except na `duplicate column name` - SQLite **nie wspiera**
  `IF NOT EXISTS` przy `ALTER TABLE ADD COLUMN` (tylko przy `CREATE
  TABLE`/`INDEX` - błędne pierwsze założenie, poprawione po realnym
  teście, nie zgadywane dalej).
- `studio/translate/pipeline.py` (`translate_all`): po policzeniu flag QA
  dla linii - jeśli oflagowana, drugie wywołanie `draft_translator` na
  TEJ JEDNEJ linii, zapisane jako `translation_alt` (tylko gdy różni się
  od pierwszego wyniku - identyczny drugi strzał nie jest "wariantem").
  Celowo TYLKO dla oflagowanych, nie dla wszystkich linii - 2x koszt
  tłumaczenia tylko tam gdzie faktycznie coś nie zagrało.
- `studio/ui/review_model.py` + `review_tab.py`: nowa kolumna "Wariant 2"
  (podgląd, `-` gdy brak) + przycisk "Użyj wariantu 2 dla zaznaczonych"
  (`ReviewTableModel.use_alt()`) - podmienia przez ten sam `setData()` co
  ręczna edycja, więc QA/flagi przeliczają się tak samo; `translation_alt`
  czyści się przy KAŻDEJ zmianie `translation` (ręcznej i przez `use_alt`)
  - skonsumowany wariant nie zostaje jako mylący ślad.
- Zweryfikowane wizualnie - offscreen render `ReviewTab` z przykładowymi
  danymi (`QT_QPA_PLATFORM=offscreen` nie ma domyślnie ŻADNYCH fontów,
  `QFontDatabase.families()` puste - trzeba jawnie donaładować font
  systemowy przez `QFontDatabase.addApplicationFont()`, inaczej cały
  tekst renderuje się jako puste kwadraciki).
- 7 nowych testów (`tests/test_translate.py` x2, `tests/test_ui_smoke.py`
  x3, plus 2 zaktualizowane pod nową kolumnę). Pełny suite: **203 passed,
  1 deselected** (ten sam znany zawis M8).

### Pliki tej sesji (nie w repo - `work/` gitignored)

`work/bielik_eval/extract_pl_reference.py` (parser fanowskiego .pol +
tabela kodowania), `pl_reference_pairs.json` (2199 par EN/PL-fan),
`run_bielik_eval.py` (harness testowy, woła realny `OllamaTranslator`),
`bielik_eval_results_simple.json` (pełne 200×2 wyniki), `quick_test*.json`
(próbki 15 linii przed/po poprawce rejestru), `compare_v1_v2.txt`.
