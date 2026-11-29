# Narrator - pełne założenia projektu + problem: rozpoznawanie dialogów po dźwięku

> Aktualizacja 2026-09-09: audyt wykazał błędne timestampy ASR i pomylone warianty nagrań w części wcześniejszych etykiet. Historyczne ~50% nie jest wiarygodną samodzielną miarą jakości matchera. Aktualne zmiany, wyniki i ograniczenia: [raport kontynuacji](M1_REPAIR_CONTINUATION_2026-09-09.md). Kryteria M1 nadal niepotwierdzone.


**Lokalizacja projektu**: `D:\Narrator` (Windows). Ten dokument ma dać
zewnętrznemu programowi/AI wystarczający kontekst do audytu całości ORAZ
konkretnego, nierozwiązanego problemu (sekcja niżej).

## Cel i architektura całego projektu

**Narrator** dodaje polskiego lektora (voice-over) do gier bez oficjalnego
polskiego dubbingu. Pełna specyfikacja: `docs/BRIEF.md` (źródło prawdy -
architektura, algorytmy, schemat bazy, kamienie milowe, zasady pracy).

Pipeline: **ekstrakcja** tekstu+audio z plików gry → **tłumaczenie** (LLM) →
**synteza mowy** (TTS, docelowo klonowany głos lektora) → **indeks
synchronizacji** (4 wymienne źródła, patrz niżej) → **pack** (spakowana
paczka dla danego tytułu) → **runtime** (program działający w tle podczas
gry, wykrywa moment i odtwarza pasujący lektor).

### Cztery źródła synchronizacji (które audio/moment gra TERAZ)

- **Źródło A - odcisk akustyczny** (audio fingerprinting, Shazam-style) -
  główne źródło, opisane szczegółowo niżej. **To jest problem, z którym
  potrzebna pomoc.**
- **Źródło B - hook silnika audio** (przechwytywanie zdarzeń audio silnika
  gry przez proxy DLL, C++) - alternatywa/uzupełnienie źródła A.
- **Źródło C - mod silnika** (wtyczka BepInEx/Harmony wstrzykiwana do gry) -
  jak B, ale przez modding zamiast przechwytywania DLL.
- **Źródło D - OCR** (odczyt napisów z ekranu, fallback dla gier bez
  wykrytego dźwięku/hooka) - używa silnika RapidOCR.

### Struktura repo (`D:\Narrator`)

```
shared/    - modele, schemat SQLite, algorytmy wspólne dla Studio i Runtime
             (fingerprint.py, ocr_match.py, constants.py, db.py, models.py)
studio/    - pipeline offline: extract -> translate -> synthesize ->
             fingerprint/ocr_index -> pack (CLI, docelowo z GUI)
runtime/   - to co dziala w tle PODCZAS gry: zrodla sync (sources/), arbiter,
             player, ducking, hotkeys
native/    - kod natywny dla zrodel B/C: proxy DLL C++ (MinHook detours na
             Wwise/FMOD), plugin BepInEx C# (Harmony)
tools/     - pomocnicze skrypty (nagrywanie, budowa ground truth, walidacja)
tests/     - testy jednostkowe (pytest)
docs/      - BRIEF.md + raport z kazdego kamienia milowego (M0-M9)
artifacts/ - dane robocze (bazy SQLite, nagrania, wyniki) - NIE w git
```

### Stan kamieni milowych (M0-M9, z `docs/BRIEF.md` sekcja 10)

Wszystkie M0-M9 "dotknięte" (kod napisany, testy jednostkowe przechodzą), ale
**to nie znaczy gotowe produkcyjnie**:

- **M0** (szkielet) - gotowe.
- **M1** (odcisk akustyczny, offline) - kod gotowy, **ale realny hit-rate na
  żywej grze to ~50% zamiast wymaganych 95% - to jest problem opisany niżej**.
- **M2** (przechwytywanie audio live, WASAPI) - gotowe, testowane.
- **M3** (odtwarzanie, arbiter, ducking, tempo, hotkeys) - gotowe.
- **M4** (ekstraktory: RPG Maker, Unreal Engine 3, Unity, generic) - UE3
  przetestowany na prawdziwej grze (Borderlands), Unity NIGDY nie testowany
  na prawdziwej grze (tylko mocki), UE4/UE5 to pusty szkielet.
- **M5** (synteza TTS: Piper, XTTS-v2, ElevenLabs) - Piper przetestowany
  end-to-end, XTTS-v2 zablokowany przez błąd środowiska (torchcodec na
  Windows), ElevenLabs nigdy nie wywołany (brak klucza).
- **M6** (tłumaczenie: Claude API, Ollama lokalne) - kod gotowy, oba backendy
  NIGDY nie wywołane naprawdę (brak klucza/Ollama nie zainstalowane).
- **M7** (OCR fallback) - przetestowany z prawdziwym silnikiem OCR
  (RapidOCR), ale nigdy na żywej grze - tylko syntetyczne obrazy. Odkryto że
  jest bardzo kosztowny CPU (635% jednego rdzenia na żywym teście) - obniża
  FPS gry znacząco.
- **M8** (źródła B/C - hook natywny) - proxy DLL C++ przetestowany na
  własnym atrapowym programie (nie prawdziwej grze), plugin C# **pierwszy
  raz skompilował się** (2026-09-08), ale nigdy nie uruchomiony w
  prawdziwym Unity.
- **M9** (GUI Studio, packaging) - gotowe, cienka nakładka na CLI.

### Zasady pracy (obowiązują cały projekt)

- Stałe do `shared/constants.py`, zero "magicznych liczb" w logice.
- Pełne typowanie Python (`from __future__ import annotations` + adnotacje),
  pydantic dla modeli.
- Testuj NAPRAWDĘ gdzie się da (prawdziwe biblioteki, prawdziwe nagrania) -
  nie tylko mockami.
- `runtime/` nigdy nie importuje z `studio/` - rozdział offline/online.

### Zasady bezpieczeństwa (twarde, nie do złagodzenia)

Źródła B/C ingerują w proces gry: domyślnie wyłączone, wymagają jawnego
potwierdzenia offline przez człowieka, blokada startu przy wykrytym
anty-cheat BEZ opcji obejścia. Program dystrybuuje tylko presety/config, nie
gotowe paczki audio (prawa autorskie - user generuje pack lokalnie ze swojej
kopii gry). Klonowanie głosu tylko za zgodą/własny głos.

### Gra testowa

Borderlands GOTY Enhanced (Unreal Engine 3 + FMOD, NIE UE4/Wwise jak
zakłada ogólny brief dla "Unreal") - `D:\Program Files (x86)\Steam\
steamapps\common\BorderlandsGOTYEnhanced`.

---

# Problem: rozpoznawanie dialogów w grze po dźwięku (audio fingerprinting)

Metoda rozpoznawania: **audio fingerprinting w stylu Shazam** - landmark hashing
(szczyty widma + pary częstotliwość/czas → hash → wyszukiwanie w indeksie SQLite).
Kod: `shared/fingerprint.py` (algorytm), `studio/fingerprint/build_index.py`
(budowa indeksu offline z plików gry), `runtime/sources/fingerprint.py`
(dopasowywanie na żywo).

**Wymagane kryterium** (z oryginalnej specyfikacji projektu, `docs/BRIEF.md`
sekcja 10): ≥95% trafień, <1% fałszywych trafień, sygnał wykryty w ≤400ms.

**Rzeczywisty wynik na prawdziwej rozgrywce, po całym dniu prób naprawy: ~50%
trafień.** Test na dwóch różnych 900-sekundowych nagraniach (jedno z samouczka,
jedno z walki/questów) dał niemal identyczny wynik (50-58%), co wyklucza
"specyfikę treści" jako jedyne wyjaśnienie.

## Jak działa algorytm (skrót techniczny)

1. **Offline (budowa indeksu)**: dla każdego czystego pliku audio z gry (wyciągniętego
   z plików gry) liczymy STFT (`scipy.signal.stft`), szukamy lokalnych maksimów widma
   (`scipy.ndimage.maximum_filter`), tworzymy hashe z par (częstotliwość_A,
   częstotliwość_B, odstęp_czasowy) i zapisujemy do SQLite: `(hash, line_id, offset_ms)`.
2. **Live (dopasowywanie)**: dla 1,5-sekundowego okna dźwięku z mikrofonu/nagrania
   liczymy te same landmarki, szukamy pasujących hashy w bazie, głosujemy które
   `line_id` ma najwięcej spójnych trafień (ten sam offset czasowy) - jeśli liczba
   głosów przekracza próg i wygrywa z przewagą nad drugim kandydatem, to trafienie.

## Co wiemy na pewno (zmierzone, nie zgadywane)

1. **Self-match działa idealnie** - dopasowanie czystego pliku źródłowego do
   samego siebie zawsze się udaje z wysoką pewnością. Indeks i algorytm same w
   sobie są poprawne.
2. **Diagnoza przez ręczny odsłuch** (kluczowe odkrycie usera, nie moje): wyciąłem
   fragmenty audio "złapane" i "nie złapane" tej samej kwestii z dwóch różnych
   momentów gry i user ich **posłuchał**. Okazało się że:
   - Ta sama krótka fraza ("I'll contact you again soon") jest doklejana przez
     silnik gry do RÓŻNYCH dłuższych wypowiedzi (różni NPC, różne konteksty) -
     typowa oszczędność nagrań w grach (jeden "podpis" używany wielokrotnie).
   - Ta konkretna postać (Anioł Stróż) mówi do gracza "telepatycznie"/przez
     implant, nie fizycznym głosem w pomieszczeniu - **user zauważył że to może
     być modulowane przez jakiś efekt** (dystans, urządzenie, otoczenie).
3. **Zmierzone widmo różnicy** między czystym plikiem źródłowym a nieudanym
   fragmentem z nagrania (FFT porównanie): **NIE jest to klasyczny wąski filtr
   radiowy** (300-3400Hz pasmowoprzepustowy) - symulacja takiego filtra dała
   tylko marginalną poprawę. Rzeczywista różnica to **ogólne wyciszenie o
   7-15dB w niemal całym paśmie częstotliwości + podniesiony szum tła** -
   bardziej pasuje do "dźwięk gra po prostu ciszej/dalej w tym momencie" niż
   do konkretnego efektu dźwiękowego.
4. **user zwrócił uwagę na ważną rzecz architekturalną**: deweloperzy gier
   często nagrywają wiele krótkich fraz osobno i sklejają je kodem w czasie
   gry (potwierdzone w punkcie 2) - nasza baza traktuje każdy plik jako
   osobną, kompletną kwestię, co może nie odpowiadać rzeczywistej strukturze
   dźwięku w grze.

## Co próbowaliśmy (WSZYSTKO nieskuteczne, w kolejności)

1. **`FP_FANOUT` 6→15** (więcej par landmarków na kotwicę, redundancja) - zero zmiany.
2. **Wybielanie widmowe** (żeby bas nie dominował wyboru szczytów) - zero zmiany +
   3 crashe z braku pamięci (RAM), w pełni wycofane.
3. **Rozszerzenie okna indeksowania** 2s→12s na klip (niektóre kwestie w grze to
   sklejone, długie monologi - to prawdziwy, zachowany fix, ale nie ruszył wyniku
   na trudnych przypadkach).
4. **Filtr klipów bez tekstu** (44,7% "kwestii" w bazie to w rzeczywistości
   ambient/muzyka błędnie zebrane przez automatyczną ekstrakcję jako "głos") -
   prawdziwy, zachowany fix (usunął czysty szum z indeksu), zero zmiany wyniku.
5. **Spójność czasowa między sąsiednimi oknami** (wymaganie że to samo `line_id`
   wygrywa kilka okien z rzędu zamiast oceniać każde okno osobno) - zero zmiany,
   ANI pomogło, ANI zaszkodziło.
6. **Przycinanie zbyt popularnych "generycznych" hashy** (Shazam-style "stop
   words" - niektóre wzorce widmowe pojawiają się w tysiącach różnych kwestii i
   tylko zaśmiecają wyszukiwanie) - **to jedyna próba z realnym efektem ubocznym**:
   naprawiła prawdziwy crash (indeks 13 mln wierszy dawał zapytania trwające
   6+ sekund zamiast <100ms, co wywalało bufor audio na żywo) - ALE kosztem
   utraty jednego trafienia (spadek z 58%→50% na starym zbiorze testowym).
7. **Augmentacja - indeksowanie "zahartowanych" wariantów** (cichszych + z
   podniesionym szumem gaussowskim, symulujące zmierzoną różnicę z punktu 3)
   obok czystego oryginału, żeby program miał czego szukać niezależnie od
   konkretnego efektu danej gry - **WYNIK ZDECYDOWANIE NEGATYWNY, poważne
   pogorszenie na OBU zbiorach testowych**: stary zbiór spadł 50%→41,7%,
   nowy zbiór spadł **50%→22,2%** (ponad dwukrotnie gorzej). Żaden z celowo
   naprawianych przypadków się nie złapał, a dodatkowo popsuło przypadki,
   które wcześniej działały. Prawdopodobna przyczyna: sztuczne warianty
   wprowadziły nowe fałszywe podobieństwa między różnymi kwestiami w bazie
   (ten sam mechanizm "magnesu szumu" z punktu 6, tylko wywołany przez nas
   samych). **Baza przywrócona do stanu sprzed tej próby**, kod zostaje w
   repo jako wyłączony domyślnie opt-in (`--augment-variants`), do
   ewentualnego przemyślenia z innymi parametrami w przyszłości.

## Kluczowe pliki (dla kogoś kto ma pomóc z zewnątrz)

- `shared/fingerprint.py` - cały algorytm: `landmarks()` (ekstrakcja punktów
  charakterystycznych), `match_landmarks()` (głosowanie/dopasowanie), `augment()`
  (generowanie zahartowanych wariantów, ostatnia próba).
- `shared/constants.py` - WSZYSTKIE parametry algorytmu (żadnych "magicznych
  liczb" w kodzie) - `FP_*` to wszystko co dotyczy fingerprintingu, na dole pliku
  komentarze wyjaśniające historię każdej zmiany.
- `studio/fingerprint/build_index.py` - budowa indeksu offline z plików audio gry
  (`build_index()`, `prune_popular_hashes()`).
- `runtime/sources/fingerprint.py` - dopasowywanie NA ŻYWO (`LiveMatcher`,
  `FingerprintSource`) - używane podczas rzeczywistej rozgrywki.
- `runtime/sources/benchmark.py` - narzędzie pomiaru: `--wav` (replay pliku),
  `--live` (prawdziwe WASAPI), mierzy CPU i trafienia.
- `tools/validate_ground_truth.py` - narzędzie testowe: sprawdza hit-rate na
  znanym zbiorze (`artifacts/ground_truth.json` / `ground_truth_new.json`)
  wobec nagrania (`rozgrywka.wav` / `rozgrywka_nowa.wav`).
- `docs/M1_LIVE_VALIDATION.md` - **pełna historia wszystkich prób i wyników**,
  chronologicznie, z dokładnymi liczbami - to najbardziej szczegółowy zapis.
- `docs/BRIEF.md` - oryginalna specyfikacja całego projektu (nie tylko M1).

## Dane testowe (jeśli potrzebne do odtworzenia)

- `artifacts/lines_full.db` - baza SQLite z indeksem (tabela `fingerprints`:
  hash/line_id/offset_ms; tabela `lines`: tekst/ścieżka do pliku/długość).
- `artifacts/rozgrywka.wav`, `artifacts/rozgrywka_nowa.wav` (a raczej w folderze
  głównym `D:\Narrator\rozgrywka.wav`) - prawdziwe nagrania rozgrywki (WASAPI
  loopback, czyli dokładnie to co słychać z głośników/słuchawek).
- `artifacts/ground_truth.json`, `artifacts/ground_truth_new.json` - znane
  poprawne dopasowania (line_id + czas w nagraniu), zbudowane przez
  transkrypcję Whisper + fuzzy matching do tekstu w bazie.

## Pytanie otwarte / czego szukamy

Dlaczego dopasowanie widmowych "punktów charakterystycznych" (landmark
hashing) tak słabo radzi sobie z audio, które brzmi dla człowieka identycznie,
ale jest ~7-15dB ciszej z dodatkowym szumem tła względem izolowanego pliku
źródłowego z gry? Próby "zahartowania" indeksu (dodanie ciszejszych/zaszumionych
wariantów) NIE pomogły - być może symulacja szumu (gaussowski biały szum) nie
odpowiada rzeczywistemu charakterowi zniekształcenia w grze, albo problem leży
głębiej w samej metodzie (szczyty widma w cichym sygnale są z natury mniej
wyraźne i mniej stabilne, niezależnie od tego czym są "zabrudzone"). Czy jest
lepszy/odporniejszy sposób na acoustic fingerprinting dla tego konkretnego
scenariusza (dopasowanie krótkiego, czystego wzorca do fragmentu miksu gry o
nieznanej, zmiennej głośności/zniekształceniu)?
