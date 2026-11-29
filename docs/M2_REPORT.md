# M2 — odcisk akustyczny na żywo, 2026-09-06

Implementacja M2 gotowa do przeglądu. Formalna walidacja M1/M2 na rozgrywce
została świadomie odłożona przez właściciela na koniec. Nie rozpoczęto M3.
Historyczne wyniki M1 pozostają w [M1_REPORT.md](M1_REPORT.md).

## Implementacja

- `runtime/sources/capture.py`: protokół AudioCapture, walidowany AudioFormat,
  adapter PyAudioWPatch. Loopback wyłącznie domyślnego wyjścia WASAPI wskazanego
  przy starcie. Natywna częstotliwość i liczba kanałów. Callback tylko kopiuje
  próbki do ograniczonej kolejki; przepełnienie/status błędu przerywa pracę
  z jawnym błędem. Zależność capture podniesiona do >=0.2.12.6 (używane API).
- `runtime/sources/fingerprint.py`: osobny wątek, baza tylko do odczytu,
  ograniczona kolejka zdarzeń, start/stop/restart, przekazywanie błędów przez events().
  Konsument powinien stale odbierać events() i wywołać stop() w finally.
  Adapter read() musi wracać w skończonym czasie (WASAPI: 100 ms).
- LiveMatcher: 1,5 s bufora w natywnej częstotliwości, mono i resampling całego
  okna, krok 100 ms także podczas rozgrzewania. Reużywa landmarks/match_landmarks
  z M1, emituje LineHit z czasem monotonicznym, długością i speaker z bazy.
  Powtarzalne trafienia są celowe — arbiter/deduplikacja należą do M3.
- FeedbackGuard: wybór dostępnego osobnego wyjścia WASAPI, fallback na domyślne.
  Bramkowanie pozostaje aktywne, dopóki odtwarzacz nie potwierdzi faktycznie
  otwartego osobnego urządzenia przez confirm_output(). Indeksy z sounddevice
  nie są wymienne z indeksami PyAudioWPatch. Integracja M3 musi mapować urządzenia.
  Kontekst playback() obejmuje faktyczne odtwarzanie, także błędy/przerwania.
  Bramkowanie czyści okno, odrzuca blok przecinający zmianę stanu, obsługuje
  zagnieżdżone odtwarzanie i ogon 200 ms. Wykrywa start/stop między odczytami.
  Osobne wyjście wymaga potwierdzenia ponownie po każdym starcie przechwytywania.
- Nie zaimplementowano Playera M3. M2 udostępnia wybór urządzenia i sprawdzany
  kontrakt ochrony; pełny routing lektora wymaga podłączenia odtwarzacza w M3.

API wyboru: FeedbackGuard(FeedbackConfig(narrator_device_index=...)), przekazany
jako guard do FingerprintSource. Po start() selected_output wskazuje wybrane
wyjście. confirm_output() wywołuje się dopiero po udanym otwarciu tego wyjścia.
Zmiana domyślnego urządzenia w Windows wymaga stop()/start(); automatyczne
przełączanie urządzeń nie jest częścią M2.

API adaptera sprawdzono w dokumentacji upstream:
https://github.com/s0d3s/PyAudioWPatch (metody WASAPI i callback PortAudio).

## Pomiar i uruchomienie

```powershell
python -m runtime.sources.benchmark --db artifacts/lines.db --duration 10 --output artifacts/m2-synthetic.json
python -m runtime.sources.benchmark --db artifacts/lines.db --wav rozgrywka.wav --duration 1800 --ground-truth ground_truth.json --output artifacts/m2-wav.json
python -m runtime.sources.benchmark --db artifacts/lines.db --live --duration 1800 --output artifacts/m2-live.json
python -m pytest -q
```

Bez --live/--wav źródłem jest deterministyczny szum Gaussa; bez sprzętu.
WAV jest czytany strumieniowo w tempie rzeczywistym. Raport zawiera czas audio,
czas ścienny, CPU procesu (100% = jeden rdzeń), p95/max przetwarzania bloków
uruchamiających matcher oraz surowe trafienia z czasem od startu benchmarku.
CPU obejmuje również generowanie sygnału i przechwytywanie; nie obejmuje otwierania
urządzenia/bazy ani zapisu raportu. Przekroczenie kolejki w live unieważnia pomiar.

Opcjonalny ground truth ma postać:
`[{"line_id":1,"start_s":2.0,"end_s":4.0}]`.
Czasy muszą być zsynchronizowane ze startem pomiaru. detection_latency_ms podaje
pierwsze poprawne trafienie podczas każdej kwestii minus jej początek, null = pudło.
To nie jest automatyczny pomiar opóźnienia sprzętu: live wymaga niezależnego
znacznika początku i synchronizacji. Koszt przetwarzania nie jest latencją detekcji.
Trafienia po końcu kwestii nie zaliczają się w tej prostej ewaluacji.

Pomiar syntetyczny na istniejącym artifacts/lines.db, bez równoległego pytest:
10,0 s ściennie, 9,9 s audio, CPU 74,22% jednego rdzenia, p95 109,10 ms,
max 110,00 ms, zero trafień. To test obciążenia szumem, nie wynik dla rozgrywki.
**Cel CPU <5% nie został potwierdzony; koszt przekracza krok 100 ms.**
Formalne M2 wymaga profilowania/strojenia na reprezentatywnym indeksie i sygnale,
nie tylko uruchomienia testu audio. Bez tego live może zgłosić przepełnienie kolejki.
Nie zmieniano algorytmu/progów M1 na podstawie samego syntetycznego pomiaru.

Testy obejmują kadencję, rozmiar/treść okna, metadane i rzeczywisty matcher,
niezależność od podziału bloków przy stereo 48 kHz, bramkowanie, zagnieżdżenia,
zmiany między blokami, fallback routingu, start/stop/restart/EOF, błędy adaptera,
zatrzymanie przy ciszy/timeout, brak tworzenia nieistniejącej bazy, niepoprawne
próbki, benchmark syntetyczny i liczenie latencji. Nie testują sprzętu WASAPI.

## Do zrobienia na koniec (wymaga człowieka)

- M0/M1: nagrać 20–30 min loopback WAV z gry, przygotować oryginalne klipy
  i ręczny ground truth, oddzielić materiał do strojenia od walidacyjnego.
- M1: sprawdzić >=95% trafień, <1% fałszywych, <=400 ms sygnału;
  policzyć także fałszywe zdarzenia na nieznanych dialogach i odcinkach bez mowy.
- M1: zmierzyć muzykę, efekty, pogłos, okluzję, pozycjonowanie, zmianę wysokości
  oraz krótkie kwestie; duży spadek przy silnym szumie w M1 nadal jest ryzykiem.
- M2: sprawdzić instalację capture i prawdziwe WASAPI, różne częstotliwości,
  konfiguracje wielokanałowe, ciszę, odłączenie i zmianę urządzenia (restart).
- M2: zsynchronizować realny początek dialogu z zegarem benchmarku, zmierzyć
  praktyczne opóźnienie WASAPI i rozkład latencji detekcji, CPU na docelowym PC
  podczas gry oraz na indeksie o docelowej wielkości. Rozwiązać przekroczenia
  budżetu CPU/kroku 100 ms, jeśli wystąpią w reprezentatywnym pomiarze.
- M2/M3: po podłączeniu Playera sprawdzić fizyczny routing osobnego wyjścia,
  brak domieszania lektora do loopbacku (także wirtualne miksery), fallback po
  nieudanym otwarciu wyjścia oraz poprawne zdarzenia start/koniec/przerwanie.
- M2: empirycznie dobrać ogon bramkowania do buforów urządzenia; ocenić utratę
  dialogów gry podczas lektora. Żaden test jednostkowy nie potwierdza izolacji audio.

Odłożona walidacja nie blokuje przeglądu implementacji, ale M1 i formalne M2
pozostają niezaliczone. Dalszy zakres po M2 ustala człowiek.

Weryfikacja końcowa: python -m pytest -q — 32 passed in 37.49s. CLI --help działa.
