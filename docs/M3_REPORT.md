# M3 — odtwarzanie, 2026-09-06

Implementacja M3 gotowa do przeglądu. Właściciel świadomie odłożył formalną
walidację na prawdziwej rozgrywce i sprzęcie na koniec. Testy z mockami nie
potwierdzają, że lektora słychać poprawnie w grze. Nie rozpoczęto M4.
Historyczne wyniki i ograniczenia pozostają w [M2_REPORT.md](M2_REPORT.md).

## Implementacja

- `runtime/player.py`: sounddevice OutputStream, osobny wątek, ograniczona
  kolejka oczekujących plików (konfiguracja 1–3, domyślnie 1). Nowe zgłoszenie
  przerywa bieżącą kwestię; przy przepełnieniu wypada najstarsza oczekująca.
  Pozostałe oczekujące są odtwarzane FIFO. `play()` nie blokuje na dekodowaniu.
  `stop()` usuwa kolejkę i żąda przerwania, `wait()` czeka i zgłasza błąd,
  `close()` kończy wątek. Błędy dekodowania/urządzenia są dostępne przez `error`.
  Po błędzie kolejka jest usuwana; następne jawne play() pozwala ponowić próbę.
- Player korzysta z tego samego FeedbackGuard co FingerprintSource. Capture
  przekazuje guardowi nazwy wyjść WASAPI. Indeksy PyAudioWPatch nie trafiają
  bezpośrednio do sounddevice: mapowanie wymaga jednoznacznej, identycznej nazwy
  wyjścia WASAPI po obu stronach. `confirm_output()` następuje dopiero po
  otwarciu OutputStream i sprawdzeniu jego rzeczywistego indeksu. Zamknięcie
  odbiera potwierdzenie przez nowe `revoke_output()`.
  Niejednoznaczne/brakujące mapowanie albo błąd otwarcia wybranego urządzenia
  oznaczają domyślne wyjście i aktywną bramkę. Błąd także tego wyjścia jest jawny.
  Player z guardem odrzuca niezależny parametr output_device.
- Kontekst guard.playback() obejmuje otwieranie, odtwarzanie, przerwanie,
  zamknięcie oraz ducking/przywrócenie głośności. Bramkowanie jest konserwatywne:
  obejmuje też przygotowanie urządzenia i ogon po zakończeniu. Nie jest dowodem
  fizycznej izolacji; wirtualny mikser może połączyć dwa różne wyjścia.
- `runtime/arbiter.py`: źródła wyłącznie przez SyncSource; osobny odbiorca na
  źródło i jeden dispatcher. Okno zbierania 30 ms od odbioru pierwszego zdarzenia,
  następnie jeden zwycięzca: priority źródła, confidence, nowsze detected_at.
  Przy pełnym remisie wygrywa pierwszy odebrany kandydat. Okno dotyczy czasu
  odbioru, nie historycznych timestampów. Przegrane równoczesne trafienia odpadają.
  Deduplikacja według line_id i czasu monotonicznego przyjęcia: 3 s, także między
  źródłami. Wygasłe wpisy są usuwane. Powtórzenia nie przedłużają okna.
  Ograniczona kolejka, start/stop/restart, błędy źródeł i callbacka przez error/wait().
  Callback powinien szybko przekazać pracę Playerowi; zawsze stop() w finally.
  SyncSource.events() musi kończyć się po stop(); przekroczenie czasu jest błędem.
- `runtime/ducking.py`: pycaw/ISimpleAudioVolume, domyślnie tylko wskazana nazwa
  procesu gry (bez rozróżniania wielkości liter, wszystkie jego sesje).
  Domyślny poziom to 25% zastanego poziomu, liniowy fade 0,2 s w 10 krokach.
  Po zakończeniu przywracane są indywidualne poziomy, nie arbitralne 100%.
  Własny proces i sesje bez procesu są pomijane także w opcji wszystkich aplikacji.
  Nie zmieniamy mute. Błąd znikającej sesji nie blokuje przywrócenia pozostałych.
  COM inicjalizowany i zwalniany w wątku Playera; duck/unduck muszą być wołane
  parami w tym samym wątku. Sesje są pobierane przy początku kwestii, bez ciągłego
  wykrywania nowych sesji. Ponowne duck przed unduck nie nadpisuje poziomów.
- `runtime/hotkeys.py`: biblioteka keyboard, dowolny słownik akcja → kombinacja,
  debounce 250 ms osobno dla każdej akcji, walidacja nieznanych/pustych/powtórzonych
  wpisów. Configure zastępuje cały zestaw; pusty zestaw wyłącza skróty.
  Błąd rejestracji zachowuje poprzednią konfigurację. Usuwane są tylko własne
  uchwyty. Stare callbacki są nieaktywne nawet po błędzie usunięcia; stop ponawia
  sprzątanie pozostawionych uchwytów. Błędy callbacków są dostępne przez error.
  Skróty nie tłumią klawiszy gry. Nie ma jeszcze GUI/persistencji ustawień.
- `runtime/tempo.py`: testowalny wokoder fazowy numpy/scipy zachowujący wysokość,
  wejście mono lub ramki × kanały, tempo 0,9–1,15. Przy podanym original_duration_ms
  dłuższe audio jest automatycznie przyspieszane najwyżej do 1,15, a pozostały
  nadmiar ucinany. Krótsza kwestia nie jest automatycznie wydłużana ani dopełniana
  ciszą; spowolnienie można zadać jawnie. Tempo nie zmienia sample rate.
  To prosty fallback runtime, bez normalizacji LUFS, TTS, cache i QA tłumaczenia M5.
- `runtime/playback.py`: małe CLI łączące FingerprintSource → Arbiter → odczyt
  audio_hash z SQLite → Player oraz hotkeys/ducking. Brak gotowego audio daje
  ostrzeżenie; nie uruchamia syntezy M5. Ścieżka musi pozostać w audio voice packa.
  Odczyt bazy jest tylko do odczytu i w wątku odbiorcy.
- Zależności opcjonalne `playback`: sounddevice>=0.5, pycaw>=20240210 (Windows),
  keyboard>=0.13.5. Importy natywnych backendów są opóźnione, testy nie wymagają
  urządzeń ani instalowania tych bibliotek. Runtime nie importuje Studio.

API adapterów sprawdzono w dokumentacji upstream:
[sounddevice](https://python-sounddevice.readthedocs.io/en/0.4.5/api/index.html),
[pycaw](https://andremiras.github.io/pycaw/api/index.html),
[keyboard](https://github.com/boppreh/keyboard).
Rzeczywiste wywołania backendów wymagają jeszcze walidacji Windows.

## Pomiar i uruchomienie

```powershell
python -m pip install -e ".[capture,playback]"
python -m runtime.playback --help
python -m runtime.playback D:\voicepack --game-process game.exe --narrator-device 9
python -m pytest -q
```

Indeks 9 jest przykładem, nie wykrytym urządzeniem. Należy podać indeks wyjścia
WASAPI/PyAudioWPatch używany przez M2. Pominięcie --narrator-device oznacza fallback
z bramkowaniem. Domyślne skróty: Ctrl+Alt+S zatrzymuje kwestię i kolejkę,
Ctrl+Alt+Q kończy program. Zmiana przez --stop-hotkey i --quit-hotkey.
`--all-apps` jest jawnym opt-in; bez flagi ducking obejmuje tylko grę.

CLI --help i testy uruchomiono; nie uruchamiano CLI na fizycznym wyjściu audio.
Testy M3 obejmują arbitraż/deduplikację i granicę wygaśnięcia, dwa źródła,
restart/błędy/rollback, ograniczenie kolejki, przerwanie i stop, błąd dekodowania,
otwierania i zapisu, mapowanie wyjść i bramkowanie, przywracanie głośności,
fade i zakres sesji, rekonfigurację/debounce/błędy usuwania skrótów oraz przepływ
źródło → arbiter → SQLite → Player z mockiem wyjścia.
Test numeryczny tempa sprawdza długość i częstotliwość tonu 440 Hz przy obu
krańcach zakresu oraz stereo, krótkie/puste wejście i walidację. Nie zastępuje
odsłuchu mowy ani testu jakości transjentów/fazy stereo.

Nie zmierzono latencji ani CPU całego M3 na grze. Okno arbitra dokłada 30 ms,
fade w dół poprzedza start audio o około 200 ms, a dekodowanie i zmiana tempa
odbywają się przed otwarciem wyjścia. Przerwanie sprawdzane jest między blokami
480 ramek (20 ms przy 24 kHz), ale czas blokującego zapisu, dekodowania i fade
może wydłużyć reakcję. Zawieszony backend zgłasza timeout przy close(); Python
nie potrafi bezpiecznie wymusić zakończenia natywnego wywołania w innym wątku.
To opis ograniczeń, nie zmierzona latencja sprzętu.

## Decyzje przy niejednoznacznym briefie

- keyboard: prosty interfejs rejestrowania/usuwania dowolnych globalnych skrótów.
- 30 ms okna arbitra; priority przed confidence, jeden zwycięzca na okno.
- Pojemność 1–3 liczy oczekujące pliki poza bieżącą kwestią; nadmiar usuwa najstarszy.
- Ducking względny do poziomu użytkownika, domyślnie 25%; bez zmiany mute.
- Zachowawcze mapowanie po unikalnej nazwie WASAPI; przy niepewności bramka.
- Własny prosty wokoder fazowy na istniejących numpy/scipy; twarde przycięcie jest
  świadomym fallbackiem, a naturalne skracanie tekstu i QA pozostają w M5.
- CLI do spięcia gotowego packa, bez rozpoczynania ekstrakcji, syntezy ani GUI.

## Do zrobienia na koniec (wymaga człowieka)

- M0/M1: nagrać 20–30 min gry, przygotować oryginalne klipy i ręczny ground truth,
  oddzielić strojenie od walidacji; sprawdzić >=95% trafień, <1% fałszywych,
  <=400 ms sygnału, nieznane dialogi i odcinki bez mowy.
- M1: zweryfikować muzykę, efekty, DSP, zmianę wysokości i bardzo krótkie kwestie.
- M2: wykonać pełną listę z M2_REPORT: WASAPI, częstotliwości/kanały, cisza,
  zmiana/odłączenie urządzeń, rzeczywista latencja, docelowy indeks i CPU.
  Syntetyczny wynik M2 przekraczał budżet CPU/kroku 100 ms; M3 tego nie naprawia
  ani nie unieważnia. Rozwiązać przekroczenia potwierdzone na reprezentatywnych danych.
- M2/M3: potwierdzić fizyczny routing, zgodność nazw między backendami (także
  identyczne nazwy urządzeń), wirtualne miksery, brak lektora w loopbacku,
  fallback po błędzie otwarcia oraz zachowanie po restartach przechwytywania.
  Zmiana urządzenia wymaga zatrzymania/restartu; brak automatycznego hot-plug.
- M3: odsłuchać WAV/Opus przez docelową instalację soundfile/libsndfile i PortAudio,
  mono/stereo/różne sample rate, przerywanie i serie kwestii; zmierzyć opóźnienie,
  trzaski/niedopełnienia, obciążenie i czas zamknięcia po odłączeniu urządzenia.
- M3: sprawdzić pycaw na realnych sesjach gry (kilka procesów/sesji, restart gry),
  zachowanie poziomu i mute, przywrócenie po błędzie/wyjściu oraz jawny tryb innych
  aplikacji. Oceniać także koszt fade przed każdą kwestią.
- M3: sprawdzić globalne skróty w fullscreen i różnych poziomach uprawnień,
  konflikt z grą/aplikacjami, auto-repeat i rekonfigurację; dobrać kombinacje.
- M3/M5: odsłuchać polską mowę przy 0,9/1,15, artefakty wokodera i ucięte końcówki;
  docelowo skracać tłumaczenie przed syntezą zamiast polegać na przycinaniu.
- M2/M3: dobrać ogon bramkowania do sprzętu, ocenić utratę dialogów podczas lektora
  i łączną latencję detekcja → arbiter → przygotowanie → fade → słyszalny dźwięk.

Odłożona walidacja nie blokuje przeglądu implementacji. M1 i formalne M2 nadal
pozostają niezaliczone; akustyczne kryterium M3 wymaga odsłuchu na końcu.
Dalszy zakres po M3 ustala człowiek.

Weryfikacja końcowa: `python -m pytest -q` — **57 passed in 40.06s**
(32 dotychczasowe + 25 M3). `python -m runtime.playback --help` działa;
`git diff --check` bez błędów. Interpreter środowiska to Python 3.10.11,
choć pyproject deklaruje >=3.11. Nie zmieniono deklaracji ani nie potwierdzono
instalacji extras na 3.11; ścieżki agregacji błędów używają własnego CleanupError,
żeby wymagany lokalny przebieg python -m pytest również działał.

Git: próba utworzenia gałęzi m3-playback zakończyła się Permission denied na
.git/refs/heads/m3-playback.lock. Końcowe git add -A również zostało zablokowane
na .git/index.lock, więc commit nie powstał. Zmiany pozostają nieskomitowane
na dotychczasowej gałęzi, do ręcznego zapisu zgodnie z decyzją właściciela.
Polecenie instalacji extras powyżej należy uruchomić Pythonem >=3.11.
