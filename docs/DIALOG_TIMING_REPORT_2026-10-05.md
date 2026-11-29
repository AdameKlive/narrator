# Dopasowanie lektora do czasu dialogu — 2026-10-05

## Wdrożone
- LineHit ma opcjonalne original_elapsed_ms. Fingerprint wyznacza pozycję końca okna w oryginale z przesunięcia dopasowania i długości okna; timestamp obserwacji pobiera przed obliczeniami matchera.
- play_hit wyznacza monotoniczny termin końca: detected_at + (original_duration_ms - original_elapsed_ms)/1000. Termin dociera do Player także dla przygotowanego cache audio i ścieżki LIVE.
- Player odejmuje czas oczekiwania w kolejce i odczytu pliku. Pozostały czas służy do doboru tempa; istniejący limit przyspieszenia 1.15 pozostaje obowiązujący. Cały tekst pozostaje w audio, bez obcięcia końca w tej nowej ścieżce.
- Korekta użytkownika: nie pomijać dialogów z powodu spóźnienia. Kwestia jest odtwarzana w całości także po terminie, z łagodnym przyspieszeniem do 15%. Usunięto wszystkie trzy warunki pomijania oparte na finish_by.
- Gdy 15% przyspieszenia nie wystarcza, log DIALOG ZA DŁUGI wskazuje czas i potrzebę skrócenia tłumaczenia/regeneracji. Log SYNCHRONIZACJA pokazuje dostępny budżet i użyte tempo.
- Dla zdarzeń bez pozycji/czasu oryginału zachowana dotychczasowa kolejka i dopasowanie. OCR nie dostaje zgadywanego terminu.

## Przykład
Oryginał 10 s, koniec rozpoznanego okna przy 350 ms: deadline wypada 9.65 s po timestampie obserwacji. Jeśli kolejka i odczyt zajmą jeszcze 0.20 s, budżet przy przygotowaniu odtwarzania wynosi około 9.45 s. Lektor krótszy pozostaje w swoim tempie, dłuższy może przyspieszyć maksymalnie 15%.

## Walidacja
- 85 passed, 5 deselected w testach playback/live_fingerprint/synthesize bez testów oznaczonych real, przed ostatnimi dodatkami.
- Końcowy suite: 309 passed, 2 deselected in 79.81 s. Wyłączono test_real_windows_named_pipe_end_to_end oraz real_chatterbox (filtr obejmował też real_xtts, ale nie wybrał dodatkowego testu). Nie uruchamiano kosztownego TTS GPU; zmiana dotyczy runtime.
- Testy obejmują wyznaczanie pozycji oryginału, przekazanie deadline przez play_hit, opóźnienie odczytu, odtworzenie mimo przedawnienia podczas kolejki lub odczytu, brak obcinania słów oraz zachowanie wysokości sinusoidy po przyspieszeniu.
- git diff --check bez błędów. Python lokalny 3.10.11; rozbieżność z deklarowanym >=3.11 pozostaje.

## Pliki
shared/models.py, runtime/sources/fingerprint.py, runtime/playback.py, runtime/player.py; testy test_live_fingerprint.py, test_playback.py, test_synthesize.py.

## Granice i następny test
To termin z dopasowania znanego audio, nie obserwacja silnika gry. Brak nowych hooków. Nie gwarantuje wykrycia przerwania dialogu przez gracza, nie dzieli monologu na osobne segmenty, nie skraca automatycznie tłumaczenia ani nie generuje drugiej interpretacji TTS. Dopasowanie offline w shared/synthesis.py już zachowuje cały tekst i flaguje przekroczenie zakresu tempa; to nadal podstawowe miejsce korekty za długich kwestii.

Budżet jest liczony przed operacjami DSP/otwarciem strumienia i nie uwzględnia dokładnie późniejszego czasu przygotowania oraz sprzętowej latencji wyjścia. Timestamp bazuje na obsłudze przechwyconego bloku; duży backlog WASAPI może zawyżyć ocenę pozostałego czasu. Nie należy przedstawiać tej ścieżki jako gwarancji idealnej synchronizacji.

Test podczas gry: oryginał około 10 s z lekko krótszym przygotowanym audio, potem kilka kwestii szybko po sobie; sprawdzić logi SYNCHRONIZACJA/POMINIĘTO/DIALOG ZA DŁUGI oraz odsłuch. Dla poważnie za długich polskich tekstów poprawić tłumaczenie w Studio i ponownie wygenerować. Gra nie była uruchamiana w tej sesji.

Silniki Chatterbox V3/Fish nie zostały w tej zmianie instalowane ani integrowane; poprzedni audyt zawiera odrębny plan. Automatyczne wznowienia pozostają wstrzymane.

## Korekta — zachowanie wszystkich spóźnionych kwestii
Użytkownik wybrał pełną treść zamiast pomijania. Przy dodatnim budżecie dobierane jest potrzebne tempo do 1.15; przy wyczerpanym budżecie używane jest 1.15. Nie ma próby dzielenia przez zero ani obcinania audio w ścieżce deadline. Opóźnienie może narastać, gdy tekstów jest za dużo, więc log DIALOG ZA DŁUGI pozostaje wskazówką do korekty tłumaczenia przed grą. Istniejące jawne Stop/przerwanie i ograniczenie pojemności kolejki nie były zmieniane przez tę poprawkę.
Walidacja po korekcie: 88 passed, 5 deselected in 11.67 s, playback/live_fingerprint/synthesize, filtr not real. Testy obejmują przedawnienie przed startem, podczas odczytu i podczas oczekiwania w kolejce. Pełny wynik 309 testów powyżej pochodzi sprzed tej korekty.


## Przygotowanie przed grą — etap B
- `shared/dialog_timing.py` wyznacza cel: czas oryginału minus min(300 ms, 10% czasu oryginału). Przykłady: 10 s -> 9.7 s; 1 s -> 0.9 s. Stałe są w shared/constants.py.
- `shared/synthesis.py` dopasowuje gotowy TTS do tego celu, maksymalnie 1.15x i z zachowaniem wysokości głosu. Krótszych kwestii nie zwalnia, aby wypełnić oryginał. Pełna wypowiedź zostaje zachowana.
- Gdy ograniczenie tempa nie wystarcza, zapisuje `synthesis_dialogue_too_long` i dotychczasowe `synthesis_tempo_out_of_range`. Konieczna jest ręczna korekta tłumaczenia lub krótsza interpretacja TTS; brak automatycznego usuwania treści.
- Cache ma nową wersję `m5-dialog-budget-v2`, a jego klucz uwzględnia także budżet. Ponowne uruchomienie syntezy nie użyje starego wariantu audio. Istniejący pack nie jest automatycznie regenerowany w tle.
- GUI Korekta pokazuje zmierzony czas audio, gdy duration_ms istnieje, oraz nową kolumnę Cel lektora. Bez audio pozostaje szacunek z długości tekstu. Dymki wyjaśniają różnicę i flagę przekroczenia czasu.
- Edycja tłumaczenia (także wybranie wariantu 2) usuwa powiązanie audio_hash oraz duration_ms: stary głos nie zostanie uznany za nagranie nowego tekstu. Plik cache pozostaje na dysku, może być użyty dla identycznych parametrów.
- Naprawiono mapowanie kolumn SELECT w modelu GUI; test regresji sprawdza rzeczywisty czas, cel i unieważnienie audio po edycji.

## Instrukcja dla kolejnego programu / Claude
1. Kontynuować w D:\Narrator. Zmiany dotyczą synchronizacji runtime i przygotowania offline, nie nowych silników TTS.
2. Dla używanej bazy uruchomić ponownie syntezę z tym samym backendem i głosem przez GUI lub `python -m studio.synthesize --db <baza> ...`, potem ponownie utworzyć pack. Najpierw sprawdzić kwestię około 10 s. W tej sesji nie regenerowano całego materiału ani nie uruchamiano modelu GPU.
3. W Korekcie porównać Czas lektora i Cel lektora; naprawić kwestie z synthesis_dialogue_too_long i ponownie wygenerować. Nie usuwać słów automatycznie.
4. W grze sprawdzić kilka szybkich kolejnych kwestii i logi SYNCHRONIZACJA/DIALOG ZA DŁUGI. Nie ma jeszcze potwierdzenia synchronizacji na żywej grze.
5. Nie implementować poprzedniej sugestii użytkownika o pomijaniu / nieproponowaniu: została odwołana. Opóźnienie samo w sobie nie pomija audio. Istniejące jawne Stop, interrupt_on_new i limit kolejki pozostają osobnymi zachowaniami.

Walidacja etapu B: 112 passed, 5 deselected in 15.61 s (dialog_timing, synthesis, GUI smoke, playback, live fingerprint; filtr not real). Testy postprocess używają prawdziwego FFmpeg/Opus oraz sygnału testowego, nie mowy nowego modelu TTS.


## Końcowy wynik tej iteracji
- Pełny suite po etapie B: **314 passed, 2 deselected in 76.39 s**. Filtr: `not test_real_windows_named_pipe_end_to_end and not real_chatterbox and not real_xtts`. Dwa faktycznie pominięte testy: rzeczywisty Windows named pipe i rzeczywisty Chatterbox. Wyniki wcześniejszych etapów powyżej pozostają historią.
- Po ostatnim dodaniu objaśnień GUI: **21 passed in 3.64 s**, tests/test_ui_smoke.py.
- `git diff --check` bez błędów. Brak testu odsłuchowego na żywej grze, brak nowej syntezy mowy na GPU.
- Zmienione pliki: shared/dialog_timing.py, shared/constants.py, shared/models.py, shared/synthesis.py, runtime/player.py, runtime/playback.py, runtime/sources/fingerprint.py, studio/ui/review_model.py; testy dialog_timing, synthesize, playback, live_fingerprint, ui_smoke.
- Kolejny krok: ponowna synteza używanej bazy i aktualizacja packa, korekta kwestii za długich, ręczny test kilku dialogów w grze. Limit 15% nie gwarantuje dopasowania dowolnie długiego tłumaczenia. Nowe pomiary CPU/GPU podczas gry nie były wykonywane.
