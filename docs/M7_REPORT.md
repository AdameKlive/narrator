# M7 - źródło D (OCR), 2026-09-06

Implementacja przez Claude bezpośrednio (Codex nadal niedostępny - limit
konta ChatGPT do ~21:56, patrz `docs/M5_REPORT.md`). Formalna walidacja na
prawdziwej rozgrywce nadal odłożona na koniec. Nie rozpoczęto M8.

## Co zostało zaimplementowane

- **`shared/ocr_match.py`** - algorytm dopasowania współdzielony między
  budową indeksu (Studio) a dopasowaniem na żywo (Runtime), analogicznie do
  `shared/fingerprint.py` dla źródła A (`runtime/` nie importuje z
  `studio/`, więc ten kod musi być w `shared/`). Dwuetapowo: trigramy
  znakowe (`ngrams()`) zawężają kandydatów przez tabelę `ngrams` z M0,
  potem `rapidfuzz.fuzz.token_sort_ratio` ocenia dokładne podobieństwo
  tylko dla top-K kandydatów (`OCR_CANDIDATE_TOP_K=5`) - pełne porównanie
  ze wszystkimi liniami byłoby zbyt wolne przy dziesiątkach tysięcy kwestii.
- **`studio/ocr_index/build_index.py`** - buduje `ngrams` od zera z
  `lines.normalized` (reużywa `ngrams()` z `shared/`). CLI:
  `python -m studio.ocr_index.build_index lines.db`.
- **`runtime/sources/ocr.py`** (`OcrSource`, implementuje `SyncSource`) -
  wątek w tle, mirror wzorca `FingerprintSource` z M2:
  - `MssCapture` (`mss`) - przechwytywanie skonfigurowanego regionu ekranu
    (`ScreenRegion` - **jedyna konfiguracja, jakiej wymaga to źródło**,
    zgodnie z tabelą porównawczą z sekcji 2 briefu)
  - `frame_changed()` - skip klatek po diffie (próg `OCR_DIFF_THRESHOLD`)
  - `preprocess()` - jasny tekst na ciemnym tle: skala szarości + próg
    jasności (`cv2`, `OCR_BRIGHTNESS_THRESHOLD`)
  - `RapidOcrEngine` - RapidOCR na ONNX (**nie EasyOCR** - zgodnie z briefem,
    ~100 MB zamiast ~2,5 GB PyTorcha)
  - `TypewriterTracker` - emituje tekst dopiero gdy ustabilizuje się przez
    `OCR_STABILITY_FRAMES` kolejnych odczytów z rzędu (napis animowany
    "dopisuje się" -> nie emituj w trakcie)

## Realny błąd znaleziony i naprawiony w trakcie budowy (nie w M6-M-czymś-wcześniejszym - tu, na żywca)

Pierwsza wersja wywoływała `TypewriterTracker.observe()` **tylko** wewnątrz
`if frame_changed(...)`. To wygląda naturalnie ("nie rób nic przy
niezmienionej klatce"), ale ma efekt uboczny: gdy ekran się faktycznie
**ustabilizuje** (typewriter effect się skończył, piksele identyczne klatka
po klatce), `frame_changed()` zaczyna zwracać `False` - i `observe()`
przestaje być wywoływane w ogóle. Licznik stabilizacji nigdy nie dobija do
progu, bo nie dostaje kolejnych potwierdzeń tego samego odczytu - **linia
nigdy by się nie wyemitowała**, dokładnie w tym momencie, w którym napis
faktycznie jest gotowy do odczytania.

Naprawa: `frame_changed()` steruje tylko tym, czy warto ponownie wywołać
drogi silnik OCR (cache ostatniego odczytu, `last_text`) - ale
`tracker.observe(last_text)` wykonuje się w KAŻDEJ iteracji pętli,
niezależnie od tego, czy klatka się zmieniła. Zapisany jako test regresyjny:
`test_ocr_source_static_screen_still_stabilizes` (`OCR` wywołany raz,
stabilizacja mimo to potwierdza się na kolejnych, tanich, niezmienionych
klatkach).

## Testy - CO jest realnie sprawdzone, nie tylko zaimplementowane

`python -m pytest -q` -> **140/140 przechodzi** (120 z M0-M6 + 20 nowych).
W przeciwieństwie do M5/M6 (gdzie XTTS/ElevenLabs/Claude/Ollama nie zostały
faktycznie uruchomione), **tutaj `mss`, `rapidfuzz`, `rapidocr-onnxruntime`
i `opencv` zostały zainstalowane i przetestowane naprawdę**:

- `test_rapid_ocr_engine_reads_rendered_text` - renderuje "Uwazaj za soba"
  przez PIL na czarnym tle, uruchamia **prawdziwy** silnik RapidOCR,
  sprawdza że rozpoznany tekst faktycznie zawiera fragment oryginału.
  Modele ONNX są dołączone do paczki `rapidocr-onnxruntime` (w
  `site-packages`, nie pobierane osobno) - działa od razu po instalacji.
- `test_preprocess_bright_text_survives_threshold` - prawdziwy `cv2` na
  syntetycznej klatce.
- `match_text`/`ngrams`/`build_index` - prawdziwe SQLite, prawdziwy
  `rapidfuzz`, bez mocków.
- `OcrSource` (wątek, kolejka zdarzeń, start/stop) - na atrapach
  `FakeCapture`/`FakeOcrEngine` (nie ma prawdziwego ekranu/gry w tym
  środowisku), mirror wzorca testów `FingerprintSource` z M2.

**Nie przetestowane**: prawdziwe `mss` na rzeczywistym ekranie (region
liczony w prawdziwych współrzędnych monitora), rzeczywisty tekst z gry
(czcionki, glow, animacje z prawdziwego UI, nie renderowany PIL), realna
latencja end-to-end.

## Do zrobienia na koniec (wymaga człowieka) - dopisane do listy z M2-M6

- Skonfigurować `ScreenRegion` na prawdziwym ekranie z prawdziwą grą,
  sprawdzić `OCR_BRIGHTNESS_THRESHOLD` na rzeczywistej czcionce z glow/
  cieniem (sekcja 3 briefu wymienia to jako typowy problem OCR).
  `mc-textures`/`GameReader-pl` (sekcja 0 briefu) - obserwacje o
  praktycznych problemach z tym związanych już uwzględnione w projekcie
  (glow, animowane napisy, kilka dialogów naraz) - **nie zweryfikowane
  jeszcze na żywo**.
- Zmierzyć realną latencję end-to-end (`OCR_CAPTURE_INTERVAL_MS=200` to
  wartość z tabeli porównawczej briefu, nie pomiar w tym projekcie).
- Skalibrować `OCR_MATCH_THRESHOLD`/`OCR_STABILITY_FRAMES` na prawdziwych
  napisach z gry (aktualne wartości to rozsądne domysły, nie strojenie).
- Wielu dialogów naraz na ekranie (sekcja 0: "obserwacje o problemach
  praktycznych... kilka dialogów naraz") - `OcrSource` w obecnej postaci
  zwraca jeden połączony tekst z całego regionu; wielodialogowe UI może
  wymagać wielu regionów/instancji `OcrSource` naraz (arbiter z M3 już to
  obsługuje - kilka `SyncSource` jednocześnie).

Odłożona walidacja nie blokuje przeglądu implementacji. Dalszy zakres po
M7 (M8 - źródła B i C, native hooking) ustala człowiek - to wymaga
szczególnej uwagi na twarde reguły bezpieczeństwa z sekcji 4/5 briefu.
