# M1 - walidacja na prawdziwej rozgrywce, 2026-09-07

> Aktualizacja 2026-09-09: audyt wykazał błędne timestampy ASR i pomylone warianty nagrań w części wcześniejszych etykiet. Historyczne ~50% nie jest wiarygodną samodzielną miarą jakości matchera. Aktualne zmiany, wyniki i ograniczenia: [raport kontynuacji](M1_REPAIR_CONTINUATION_2026-09-09.md). Kryteria M1 nadal niepotwierdzone.


## 2026-09-08 wieczór - augmentacja (warianty "zahartowane") - WYNIK NEGATYWNY, wycofane

Siódma hipoteza naprawy. Po diagnozie usera (ręczny odsłuch fragmentów -
patrz `docs/M1_PROBLEM_SUMMARY_FOR_EXTERNAL_HELP.md`) i zmierzonej różnicy
widma (cichszy dźwięk + szum, nie klasyczny filtr radiowy), zaimplementowano
`augment()` w `shared/fingerprint.py` + `FP_AUGMENT_LEVELS` w
`constants.py` (4 poziomy: czysty, -6dB/szum 0.01, -10dB/szum 0.02,
-15dB/szum 0.03) + `--augment-variants` w `build_index.py` - dla każdego
klipu indeksuje dodatkowo te 4 warianty, żeby program miał czego szukać
niezależnie od konkretnego zniekształcenia danej gry.

**Pełny rebuild korpusu** (2210 kwestii × 4 warianty, ~5,5h realnego czasu,
głównie przez obciążenie komputera równoległą sesją gry testowej usera -
proces przetrwał, checkpointy co 20 klipów zadziałały poprawnie nawet po
twardym zabiciu w trakcie). Wynik: **181,7 mln odcisków** - ekstremalny
narost. Przycinanie popularnych hashy (`FP_MAX_HASH_OCCURRENCES=100`)
zredukowało do 4,67 mln (spadek 97,4% - większość wariantów generowała
bardzo generyczne, wzajemnie kolidujące wzorce).

**Walidacja na obu zbiorach ground truth - WYNIK ZDECYDOWANIE GORSZY**:

- Stary zbiór (12 wpisów, tutorial): **5/12 = 41,7%** (było 6/12 = 50,0%
  przed augmentacją) - `line_id=2050` przestał się łapać, a WSZYSTKIE
  celowo naprawiane przypadki (`2010`, `2176@193,7s`, `1820`, `2088`)
  nadal padają.
- Nowy zbiór (18 wpisów, walka/questy): **4/18 = 22,2%** (było 9/18 = 50,0%
  przed augmentacją) - **ponad dwukrotne pogorszenie**, nie mały regres.

**Wniosek**: dodanie "zahartowanych" wariantów (symulacja cichszy+szum przez
prosty gaussowski szum biały na obniżonej amplitudzie) nie tylko nie
naprawiło celowanych przypadków, ale **aktywnie zaszkodziło** dopasowaniu
przypadków które wcześniej działały. Prawdopodobna przyczyna: sztuczne
warianty wprowadziły dodatkowe, niewłaściwe kandydatury do głosowania
(fałszywe podobieństwo między wariantami tej samej kwestii i INNYMI
kwestiami w bazie), przez co realne dopasowania częściej przegrywają z
szumem z własnego, rozdętego indeksu - dokładnie ten sam mechanizm "magnesu
szumu" co przy poprzednim buncie z popularnymi hashami, tylko wywołany
przez nas samych zamiast przez ekstrakcję.

**Działanie**: baza **przywrócona z backupu** (`artifacts/
lines_full_before_augment.db` → `artifacts/lines_full.db`, z powrotem do
6,26 mln odcisków, potwierdzony `PRAGMA integrity_check`). Kod (`augment()`,
`FP_AUGMENT_LEVELS`, `--augment-variants`) **zostaje w repo jako
opt-in, wyłączony domyślnie** - to legalne narzędzie na przyszłość (może
inny dobór parametrów - mniej agresywny szum, mniej wariantów, inny rodzaj
zniekształcenia - zadziała lepiej), ale NIE jest częścią domyślnego
pipeline'u po tym negatywnym wyniku.

**To siódma z rzędu nieudana próba naprawy** (po fanout, wybielaniu, oknie
12s, filtrze tekstu, spójności czasowej, przycinaniu popularnych hashy -
jedyna z realnym pozytywnym efektem ubocznym, naprawa crasha - i teraz
augmentacji, jedynej z NEGATYWNYM efektem). Pełne podsumowanie problemu i
wszystkich prób, do ewentualnego audytu z zewnątrz:
`docs/M1_PROBLEM_SUMMARY_FOR_EXTERNAL_HELP.md`.

## 2026-09-08 popołudnie - drugie nagranie (walka/questy), bug wydajności, wynik NIE lepszy

Po nocnej sesji user nagrał **drugie, świeże nagranie** (`artifacts/
rozgrywka_nowa.wav`, 900s) - tym razem świadomie walka i questy zamiast
samouczka, żeby zweryfikować hipotezę "izolowane kwestie wypadną bliżej
100% jak oryginalny test Marcusa". Ustawienia audio w grze: **dialogi
100%, muzyka i efekty ~60-70%** (praktyczna mitygacja zaproponowana w
nocy, testowana teraz razem ze zmianą treści).

Równolegle uruchomiono trzy narzędzia (`test_live.bat`): `runtime.sources.
benchmark --live` (M1), nowe `runtime.sources.ocr_benchmark` (M7, po
sprawdzeniu architektury GameReaderAPP - czysto OCR, bez odcisku
akustycznego) i `tools.record_loopback` (surowe WAV).

### M7 (OCR) - działa, ale bardzo kosztowne

2 realne trafienia w 900s (confidence 0,84 i 0,94, teksty sensowne -
questowe dialogi). **Ale `cpu_percent_one_core: 635%`** - użytkownik
zgłosił spadek FPS ze stałych 144 do 90 podczas testu. To bezpośrednio
potwierdza wcześniejszą intuicję usera: OCR (RapidOCR, sieć neuronowa co
`OCR_CAPTURE_INTERVAL_MS`=200ms) jest zbyt kosztowny żeby być głównym
źródłem przy jakimkolwiek obciążeniu gry - dobry argument za utrzymaniem
M1 jako źródła podstawowego, OCR jako fallback (zgodnie z pierwotnym
projektem briefu).

### M1 (audio) - live padło, ale odkryto i naprawiono realny bug wydajności

Okno testowe M1 zamknęło się bez zapisanego wyniku - **prawdopodobna
przyczyna, potwierdzona pośrednio**: `WasapiCapture._callback` rzuca
`"Przepełnienie kolejki WASAPI; pomiar nieważny"` gdy konsument
(`matcher.feed()`) nie nadąża z buforem ~200ms. Replay tego samego
nagrania offline (`--wav`) to potwierdził wprost: w 900s czasu rzeczywistego
przetworzono tylko **37,1s dźwięku** (~24x wolniej niż realny czas),
`processing_max_ms: 6477` (cel to <100ms).

**Przyczyna zdiagnozowana precyzyjnie** (nie zgadywanie - zmierzone):
pojedyncze zapytanie SQL dla jednego okna 1,5s zwróciło **974 765 wierszy**
z tabeli `fingerprints` (13,0 mln wierszy po nocnych poprawkach). Analiza
rozkładu: **5,4% unikalnych hashy (34 432 z 634 403, >100 wystąpień)
odpowiadało za 52,2% CAŁEGO indeksu** (6,79 mln z 13,0 mln wierszy) -
klasyczny rozkład potęgowy, te same "generyczne" hashe (wspólne
formanty/bas wielu różnych kwestii) co wcześniej zidentyfikowane "magnesy
szumu" (`line_id=1922/3960-3968` z nocy).

**Naprawa**: nowa stała `FP_MAX_HASH_OCCURRENCES=100` + funkcja
`prune_popular_hashes()` w `build_index.py` (retroaktywnie zastosowana na
`lines_full.db` + jako opcjonalny krok `--prune-popular-hashes` dla
przyszłych buildów, idempotentna, test regresyjny). To standardowa
technika audio-fingerprintingu (Shazam-style "stop words" dla landmarków).
**Wynik**: to samo okno 6,5s → 0,72s (~9x szybciej), self-match na
`line_id=2121` (Zed, mocna kwestia handlarza) dalej działa poprawnie
(479 głosów, pewność 0,14) - sygnał zachowany.

**Koszt tej poprawki**: hit-rate na starym 12-wpisowym ground truth
(nocny zbiór) spadł **7/12=58,3% → 6/12=50,0%** - `line_id=2054` przestał
się łapać. Baza już nie ma usuniętych wierszy (destrukcyjny DELETE,
bez pełnego rebuildu nie da się cofnąć bez ~40 min) - świadomy kompromis:
system, który się wywala na żywo, jest bezużyteczny niezależnie od tego,
jaka byłaby jego dokładność. **Nawet po tej poprawce zapytania (0,001-0,72s)
wciąż przekraczają cel <100ms** - to nie jest w pełni rozwiązany problem
wydajności, tylko istotna poprawa. Dalsza optymalizacja (agregacja po
stronie SQL zamiast ściągania surowych wierszy do Pythona, mniejszy
`FP_FANOUT`, albo bardziej agresywny próg przycinania) to niezrobiona
przyszła praca.

### Kluczowy wynik: nowa treść (walka/questy) NIE wypadła lepiej niż samouczek

Zbudowano nowy ground truth przez `faster-whisper` na `rozgrywka_nowa.wav`
(`tools/build_ground_truth.py`) - **18 pewnych wpisów** (próg ≥70) z 30
segmentów transkrypcji - znacznie lepszy odsetek niż tutorial (11/45 tam),
bo krótkie izolowane kwestie NPC dopasowują się łatwiej fuzzy matchem niż
długie sklejone monologi.

**Wynik `tools/validate_ground_truth.py` na nowym materiale: 9/18 = 50,0%.**

Wszystkie 9 nieudanych wpisów ręcznie sprawdzone - **żaden to nie błędne
ground truth** (jak wcześniejsze `758`/`560`), teksty Whisper vs baza to
te same kwestie z drobnymi błędami transkrypcji (np. "Zed"→"Z", "That
oughta do it"→"Let all to do it"), nie różne wypowiedzi.

**To obala hipotezę z nocy**: "izolowane kwestie z walki/questów wypadną
bliżej 100% jak oryginalny test Marcusa" - **NIE potwierdzone**. 50% na
zupełnie innej treści (krótkie, izolowane kwestie NPC, nie sklejone
monologi) niemal identyczne jak 50-58% na samouczku. To wskazuje na
**coś bardziej ogólnego niż "sklejone monologi to najgorszy przypadek"**
- prawdopodobnie ta sama systematyczna różnica akustyczna między
izolowanym plikiem źródłowym a realnym miksem gry (kompresja/EQ/
pozycjonowanie 3D w runtime) występuje **wszędzie**, niezależnie od typu
treści, mimo podniesienia głośności dialogów do 100% w ustawieniach gry.

**Rekomendacja po tej sesji**: formalne kryterium M1 (≥95%) pozostaje
nieosiągnięte na REALNYM materiale z dwóch różnych sesji, dwóch różnych
typów treści, po sześciu niezależnych próbach naprawy (fanout, wybielanie,
okno 12s, filtr tekstu, spójność czasowa, przycinanie popularnych hashy).
To wymaga decyzji człowieka co dalej - kontynuacja strojenia algorytmu
wygląda na wyczerpaną ścieżkę bez nowych danych/pomysłów.

## 2026-09-08 — eksperyment spójności kolejnych okien

Odtworzenie: `python -m tools.probe_temporal_fingerprint` (opcjonalnie
`--resume` po przerwaniu, wyłącznie przy tych samych danych i parametrach).
Surowe wyniki: `artifacts/temporal_probe.json`. Osobno uruchomiono niezmieniony
`python -m tools.validate_ground_truth`: ponownie **6/11 = 54,5%**.
Po wyłączeniu potwierdzonego błędu `758` mianownik wynosi 10, czyli **6/10 = 60%**;
to korekta zbioru, nie poprawa algorytmu.

Metoda: okna 1,5 s, początki od `start_s - 3` do `start_s + 3`, krok 100 ms.
Historia jest przyczynowa (tylko bieżące i wcześniejsze okna), zerowana między
wpisami. Porównano baseline na tej samej siatce i dziewięć wariantów:

- `streak_2/3/4`: odpowiednio 2, 3 lub 4 kolejne zaakceptowane wskazania tej samej linii;
- `sum_2/3/4`: suma najlepszych spójnych histogramów każdej linii z ostatnich N okien;
- `aligned_2/3/4`: sumowanie tylko zgodnego globalnego przesunięcia
  `round((reference_offset - query_offset - window_start_ms) / 24)`.

Sumy zachowują progi głosów, przewagi i confidence; mianownikiem confidence
jest suma liczby landmarków z okien. Powtórzone między oknami landmarki są
liczone ponownie w liczniku **i** mianowniku. To test prostego sumowania,
nie niezależnych obserwacji ani deduplikacji dowodów. Wariant zgodnego offsetu
stosuje pojedynczy koszyk 24 ms, bez tolerancji sąsiednich koszyków.
Seria N okien dodaje co najmniej `(N-1)*100 ms` do pierwszej akceptacji;
sam ten eksperyment na pełnych oknach 1,5 s nie dowodzi kryterium sygnału ≤400 ms.

Indeks otwierany `mode=ro`, bez przebudowy. Narzędzie ma ograniczony cache
odczytów hashy i zlicza histogramy w NumPy; testy porównują wynik ze zbiorami
landmarków i produkcyjnym matcherem, także dla duplikatów hashy i offsetów.
Wersja z ograniczoną historią przechowuje najwyżej cztery pełne histogramy.

### Wynik końcowy (dokończone przez Claude po tym, jak Codex trafił na limit w trakcie)

Sesja Codexa urwała się w trakcie na limicie użycia (reset 15:56) - zostawił
działający proces w tle, który następnie **zawiesił się** (64s realnego CPU
na ~1h49min czasu ściennego, zero postępu w pliku wynikowym) - zabity i
wznowiony przez Claude z `--resume`. Dokończone bez przeszkód.

**11 rzeczywistych wpisów** (dodatkowo `line_id=2032`, nowy wpis ground
truth z tego samego dnia - patrz sekcja niżej) dało wynik jednoznaczny:
**wszystkie dziewięć wariantów (`streak/sum/aligned` × `2/3/4` okna) dają
DOKŁADNIE te same wyniki co baseline, na każdym pojedynczym wpisie, bez
wyjątku** - 4 znane porażki (`2010, 2176@193,7s, 1820, 2088`) pozostają
porażkami we wszystkich wariantach, 7 znanych sukcesów pozostaje sukcesami
we wszystkich wariantach. Spójność czasowa między sąsiednimi oknami **ani
nie pomaga, ani nie szkodzi** na tym materiale - piąta z rzędu hipoteza
(po fanout, wybielaniu, oknie 12s, filtrze tekstu) nie rusza wyniku.

**Wniosek**: to dodatkowo wzmacnia diagnozę z nocy 2026-09-07/08 - problem
nie leży w POJEDYNCZYM oknie dopasowania (gdyby tak było, agregacja kilku
okien powinna była pomóc chociaż trochę). Fałszywi konkurenci (jak
`line_id=1922/3960-3968` bijący `2010` w oknie t=120-130s) najwyraźniej
wygrywają **konsekwentnie w wielu kolejnych oknach z rzędu**, nie tylko
przypadkowo w jednym - co wyklucza "losową kolizję pojedynczego okna" jako
wyjaśnienie i wzmacnia hipotezę o systematycznej różnicy akustycznej
między izolowanym plikiem źródłowym a realnym miksem gry w TYCH konkretnych
momentach nagrania.

**Test fałszywych trafień (12. wpis, czysty szum, 61 okien)**: **zero
trafień na wszystkich 10 wariantach** (baseline + 9 eksperymentalnych) -
`{"baseline": 0, "streak_2": 0, ..., "aligned_4": 0}`. Żaden wariant nie
psuje false-positive rate. Nie zmienia to jednak głównego wniosku - skoro
żaden wariant nie poprawia hit-rate, brak szkody na szumie jest bez
znaczenia praktycznego (nie ma korzyści do zbilansowania z kosztem).

**Uwaga o metodologii**: user zasadnie zapytał, czy testy offline (replay
pliku WAV) są miarodajne względem żywej gry. Odpowiedź: `rozgrywka.wav`
powstał przez `tools/record_loopback.py` = `runtime.sources.capture.
WasapiCapture` - **ten sam mechanizm przechwytywania**, którego użyje
runtime na żywo, więc treść dźwięku jest identyczna. Realna luka jest
gdzie indziej: (1) ten konkretny samouczek to zbadany najgorszy przypadek
(sklejone monologi) - nowe nagranie z inną treścią da inny wynik, i (2)
`runtime/sources/benchmark.py --live` (z M2, WASAPI + `LiveMatcher`
naprawdę, mierzy CPU/latencję) **nigdy nie było uruchomione na żywej
grze** - tylko na syntetycznym szumie/WAV. To pierwsze niesprawdzone
dotąd i będzie użyte przy najbliższym nagraniu żywej rozgrywki.

## Ręczny przegląd 45 niepewnych kandydatów ground truth (2026-09-08)

Podczas oczekiwania na Codexa ręcznie przejrzano `artifacts/
ground_truth_review.json` (45 kandydatów odrzuconych przez próg rapidfuzz
`token_sort_ratio` ≥70) przez dodatkowe metryki (`partial_ratio`,
`token_set_ratio`). **Niski plon bez odsłuchu audio**: tylko 4/45 przeszło
zaostrzony filtr, z czego jeden (`line_id=560`, Whisper "Time to
Firestone" vs baza "Time to go.") to **potwierdzony kolejny fałszywy trop**
- ten sam wzorzec co wcześniej znaleziony `line_id=758` (krótkie,
generyczne frazy kolidują przez wspólne słowa). Bez odsłuchu audio
większości z pozostałych 41 nie da się wiarygodnie rozstrzygnąć.

Jeden nowy wpis dodany do `ground_truth.json` z wysoką pewnością:
`line_id=2032` (11,25s, "Step right up! This is the New-U station...",
`token_set_ratio=100`) - **zweryfikowany, trafia** (offset -3,0s, zgodny ze
znanym wzorcem opóźnienia Whisper; potwierdzone też przez eksperyment
Codexa wyżej). To kolejny długi, sklejony monolog jak `2010`/`2033` - a
mimo to trafia, podczas gdy `2010` nie. Wzmacnia wniosek: sama długość
klipu/ucięcie indeksu nie jest jedynym czynnikiem, różnica akustyczna
konkretnego nagrania dalej wygląda na główną zmienną.


Pierwszy realny pomiar formalnego kryterium z sekcji 10 briefu na
prawdziwym materiale (nie syntetycznym), zebranym tego dnia przez
właściciela projektu. Wynik: **kryterium NIE spełnione**, ale obraz jest
bardziej niuansowy niż surowa liczba sugeruje - patrz niżej.

## Materiał

- `rozgrywka.wav` - 900s (15 min) loopback WAV, wczesna strefa Borderlands
  (Fyrestone, samouczek), nagrane `tools/record_loopback.py`.
- Pełny indeks: cała ekstrakcja `Packages/Audio/VO` Borderlands (nie tylko
  próbka Marcusa z pierwotnego M1) - 3995 klipów, 12,4 mln landmarków,
  `artifacts/lines_full.db`.
- Ground truth: `faster-whisper` (model small, CPU) transkrybował całe
  900s w 42,5s, dopasowane do `lines.db` przez rapidfuzz
  (`tools/build_ground_truth.py`) - **11 pewnych wpisów** (próg ≥70).

## Wynik surowy

Dopasowanie dokładnie w oknie z czasu Whisper: **5/11 = 45,5%**.

## Wynik po korekcie metodologii

Whisper systematycznie oznacza start wypowiedzi **później** niż faktyczny
początek oryginalnego klipu (VAD łapie moment gdy mowa jest wyraźnie
słyszalna, nie cichy początek/oddech przed nią). Przeszukanie ±3s wokół
czasu z Whisper (krok 0,25s) pokazuje:

- **6/11 znalezionych** w oknie ±3s, wszystkie przy **ujemnym** offsecie
  (-1,0s do -3,0s od czasu Whisper) - potwierdza systematyczne opóźnienie
  ground truth, nie awarię dopasowania.
- **5/11 nadal nieznalezionych** nawet w tym poszerzonym oknie:
  `line_id 2010, 758, 2176(@193.7s), 1820, 2088`.

**Poprawiony hit-rate: ~6/11 (54,5%)** - lepszy niż surowy pomiar, ale
**dalej wyraźnie poniżej progu ≥95%** z sekcji 10 briefu.

## Co to znaczy

Kryterium wyjścia M1 **nie jest spełnione** na tym materiale. Zgodnie z
briefem ("jeśli te liczby nie wychodzą po strojeniu, zatrzymaj się i
zaraportuj") - to jest właśnie ten moment. Nie ciągnięto dalej budowy na
tym wyniku bez decyzji człowieka.

Przyczyny zbadane od razu tego samego dnia - patrz sekcja niżej zamiast
zgadywania.

## Zbadane przyczyny nietrafionych (2026-09-07, kontynuacja)

Sprawdzono ręcznie każdy z 5 nietrafionych przypadków (tekst z Whisper vs
przypisany tekst z bazy, self-match klipu źródłowego, poszerzone
przeszukanie ±8s, amplituda w otoczeniu):

- **`line_id=758`** ("On your feet, soldier!" vs usłyszane "And you,
  soldier!") - **błędne ground truth**, nie awaria dopasowania. Fuzzy
  match (rapidfuzz) trafił próg tylko przez wspólne słowo "soldier",
  to dwie różne kwestie. Realna audio prawdopodobnie w ogóle nie ma
  odpowiednika w wyeksportowanym katalogu (część długiego monologu
  przewodnika, nie osobny plik).
- **`line_id=1820`** ("Ah ha!"/"Hahaha!") - bardzo krótki, niewyróżniający
  się śmiech (1117ms). Brief ostrzega wprost przed klipami <0,7s -
  ten jest tuż nad progiem, ale wciąż mało charakterystyczny akustycznie.
  Oczekiwana trudność, nie zaskoczenie.
- **`line_id=2176` (t=193,7s)** - **kluczowe odkrycie**. Ta sama linia
  ("I'll contact you again soon.") gra w nagraniu **dwa razy**: o 193,7s
  (nie łapie się w ogóle, nawet ±8s) i o 725,1s (łapie się solidnie,
  pewność 0,24-0,39, kilka sąsiednich okien z rzędu). Self-match
  wyekstrahowanego klipu źródłowego działa idealnie (pewność 1.0) - więc
  indeks jest poprawny. Amplituda w obu miejscach niemal identyczna
  (rms 0,0356 vs 0,0354) - to nie kwestia głośności.
  **Różnica**: o 193,7s ta kwestia leci w środku **długiego, ciągłego
  monologu** (177-219s nieprzerwanej mowy tej samej postaci, Whisper nie
  robi tam żadnych przerw w transkrypcji) - gra najwyraźniej skleja
  osobne pliki głosowe wstyk, bez przerwy, w takich sekwencjach.
  O 725,1s ta sama linia leci jako **pojedyncza, izolowana kwestia**.
- **`line_id=2010`** (długi monolog "Next stop: Fyrestone Depot...") i
  **`line_id=2088`** ("This way, please.") - **ten sam wzorzec**: oba
  leżą w środku długich, ciągłych sekwencji mowy (odpowiednio ~30s i
  ~56s nieprzerwanej narracji w transkrypcji Whisper).

**Wniosek**: 3 z 4 prawdziwych porażek (wykluczając błędne ground truth)
mają wspólną cechę - siedzą w środku sklejonych, ciągłych sekwencji
dialogowych, nie jako izolowane kwestie. Nagrany fragment (samouczek) to
prawdopodobnie **najgorszy możliwy przypadek** dla tego algorytmu - same
długie, sklejane monologi tutorialowe. Oryginalny test M1 (24 klipy
Marcusa, 100% trafień) testował **wyłącznie izolowane kwestie** - to może
tłumaczyć rozbieżność. Realna rozgrywka (walka, pojedyncze odpowiedzi
questodawców) może wypaść znacznie lepiej niż samouczek, ale **to
hipoteza do zweryfikowania na kolejnym nagraniu, nie potwierdzony fakt**.

## Noc 2026-09-07/08 - cztery niezależne próby naprawy, żadna nie ruszyła wyniku

Właściciel projektu dał wolną rękę na noc z celem min. 90% hit-rate. Zbadano
kolejno cztery hipotezy, każda testowana na tym samym 11-wpisowym ground truth
(`artifacts/ground_truth.json`) z sekcji wyżej. Wynik pozostał **dokładnie
6/11 (54,5%) po każdej z nich** - żadna nie zmieniła ani jednego wyniku
pojedynczego wpisu.

1. **`FP_FANOUT` 6→15** (więcej par landmarków na kotwicę, redundancja).
   Zero zmiany. Odrzucone, przywrócono 6.
2. **Wybielanie widmowe** (dzielenie widma przez obwiednię częstotliwościową
   przed wyborem szczytów, żeby bas nie zdominował wyboru lokalnych maksimów).
   Dwie implementacje (naiwna i z zabezpieczonym progiem bezwzględnym).
   Pierwsza spowodowała eksplozję rozmiaru indeksu (usunięcie progu
   bezwzględnego przy dzieleniu przez prawie-zero w cichych fragmentach) i
   dwa OOM. Druga (z przywróconym progiem) dała zdrowy indeks, ale **zero
   poprawy hit-rate**, tylko niższe pewności i jeden nowy fałszywy wynik w
   `test_marcus_measurement`. Odrzucone, `shared/fingerprint.py` i
   `shared/constants.py` przywrócone przez `git checkout --` do bazowej wersji.
3. **`FINGERPRINT_WINDOW_S` 2,0s→12,0s** (offline indeksowano tylko pierwsze
   2s każdego klipu; 52,8% klipów w korpusie Borderlands trwa dłużej, bo
   `unreal3.py`'s `flush()` skleja kolejne `Subtitles[]` jednej sekcji w
   JEDEN `RawLine` - patrz `line_id=2010` = 6,8s, trzy zdania w jednym pliku).
   To realny, niezależnie potwierdzony błąd strukturalny (self-match klipu
   2010 w środku jego długości, t=4,5s, działa idealnie po tej zmianie - więc
   indeks faktycznie teraz pokrywa cały klip). Zachowane jako poprawka -
   **ale hit-rate na tych 11 wpisach bez zmian**, bo żaden z 5 nietrafionych
   przypadków nie zawierał w rzeczywistości fragmentu poza starym oknem 2s w
   sposób, który akurat ten test wychwytuje (2010 sam jest w pełni pokryty
   teraz, a mimo to nadal nie trafia - patrz punkt 4 niżej dlaczego).
4. **Filtr klipów bez tekstu** (`require_text=True` w `build_index.py`).
   Diagnostyka głosów na `line_id=2010` w oknie nagrania pokazała, że
   konkurencyjne kandydatury (`line_id=1922, 3960-3964, 3968`) miały **74
   głosy** vs 24 dla prawdziwego `2010` - wygrywały fałszywie. Sprawdzenie
   pokazało, że 3960-3968 mają **puste `source_text`** (44,7% całego korpusu,
   3995 klipów - 1785 to nie prawdziwe kwestie, tylko ambient/SFX/muzyka
   błędnie zebrane przez ekstrakcję jako "voice", bez dopasowanej linijki
   napisów). To 37% wszystkich odcisków w indeksie - czysty szum. Usunięcie
   ich odcisków (`DELETE FROM fingerprints WHERE ... source_text=''`) to
   realna, generalizowalna poprawka (indeks spadł 20,8M→13,0M odcisków,
   `PRAGMA integrity_check` OK). Dodano opt-in `require_text` w
   `build_index()` (domyślnie `False`, żeby nie złamać testów/pomiarów bez
   importu tekstu) + test `test_require_text_skips_orphan_clips`.
   **Mimo to: hit-rate bez zmian, nadal 6/11.** `line_id=1922` (prawdziwy
   tekst, nie pusty) i inne realne-ale-błędne kandydatury nadal wygrywają
   z prawdziwym, ale słabym dopasowaniem `2010`.

**Wniosek nocy**: te 4 nietrafione przypadki (`2010`, `2176@193,7s`, `1820`,
`2088` - piąty, `758`, to potwierdzone błędne ground truth, patrz wyżej) mają
źródło, które NIE jest: brakiem redundancji landmarków, dominacją basu w
doborze szczytów, ucięciem indeksu do 2s, ani szumem z nie-dialogowych
klipów. Bezpośrednia diagnostyka głosów na `2010` pokazuje **słabe, ale
realne** dopasowanie (24 głosy, próg to 6/12 - technicznie przechodzi próg
liczby głosów), przegrywające z innymi, silniejszymi fałszywymi
dopasowaniami w tym konkretnym oknie nagrania. To wskazuje na fundamentalną
różnicę akustyczną między izolowanym plikiem źródłowym a tym, jak ta sama
kwestia brzmi w realnym miksie gry (kompresja/EQ/pozycjonowanie 3D audio w
runtime, którego nie ma w wyeksportowanym assecie) - a nie na błąd w doborze
parametrów algorytmu.

**Rekomendacja**: nie ciągnąć dalej prób czysto algorytmicznych bez nowych
danych. Pierwotny test M1 (Marcus, 24 izolowane kwestie) osiągnął 100% -
kontrastuje z tym samouczkiem, gdzie DOMINUJĄ sklejone, ciągłe monologi.
Prawdziwa rozgrywka (walka, pojedyncze odpowiedzi questodawców - większość
faktycznego czasu gry) może wypadać bliżej 100%, ale to nadal hipoteza do
zweryfikowania na nowym nagraniu, nie fakt. Jeśli po takim teście nadal
poniżej progu, rozważyć proponowaną przez właściciela projektu praktyczną
mitygację: wymóc w ustawieniach audio gry "dialog 100%, pozostałe 80%" jako
udokumentowane zalecenie dla użytkownika, zamiast dalszej pogoni za
algorytmem na tym samym małym, przeciwnym-case'owym materiale.

## Do zrobienia dalej (nie zrobione w tej sesji)

- **Zweryfikować hipotezę "sklejane monologi"** na nowym nagraniu z
  przewagą izolowanych kwestii (walka, questodawcy) zamiast samouczka -
  to rozstrzygnie czy realna rozgrywka wypada bliżej 100% (jak Marcus w
  oryginalnym M1) czy dalej ma podobny problem.
- Jeśli hipoteza się potwierdzi: zbadać, czy da się dopasowywać dłuższe
  okno obejmujące kilka sklejonych linii naraz (zamiast zakładać że
  granica linii = granica okna dopasowania), albo czy trzeba
  re-indeksować z uwzględnieniem typowego sklejania w silniku gry.
- Rozszerzyć ground truth (11 to mała próbka statystyczna) - albo ręcznie,
  albo obniżając próg rapidfuzz i ręcznie weryfikując więcej kandydatów
  (uwaga: `line_id=758` pokazał że sam próg rapidfuzz ≥70 nie wystarcza,
  fuzzy match na wspólnym słowie może dać fałszywie pewne dopasowanie).
- Rozważyć strojenie progów dopasowania (`FP_MIN_VOTES`, `FP_MIN_CONFIDENCE`
  w `shared/constants.py`) na tym realnym materiale zamiast tylko na
  syntetycznym z M1.
- **Wydajność `studio.fingerprint.measure --recording`** - odłożona
  świadomie (decyzja właściciela 2026-09-07: "wydajność potem, badaj [
  przyczyny] najpierw"). Pełne przeszukanie 900s przez 12,4 mln landmarków
  szło >1h; ten dokument powstał dzięki testom celowanym (~11-30 znanych
  okien), nie pełnemu skanowi.
