# M1 — kontynuacja i instrukcja wznowienia, 2026-09-09

Status: W TRAKCIE. Wariant rozpoznawania wdrożony opt-in; formalne kryteria M1 nadal NIE POTWIERDZONE.

## Autoryzacja i warunki
Użytkownik upoważnił do autonomicznych poprawek, testów, raportowania i wznowień po limitach. Jest AFK. Renderuje film do około **2026-09-09 02:19 UTC (04:19 Europe/Warsaw)**. Do tego czasu nie uruchamiać agresywnych zadań ani nie traktować wyników CPU jako pomiaru komputera bez obciążenia. Nie zatrzymywać renderu. Automatyzacja heartbeat `kontynuacja-naprawy-narratora` działa co 30 minut w tym zadaniu. Po ukończeniu pracy możliwej samodzielnie należy ją wstrzymać; nie zapętlać pustych kontroli.

## Równoległe zmiany
Początkowy HEAD był 4a3cb82. W międzyczasie inny program dodał d188032, 5d7f9f4, 66206cd i ce399a7 (M6 i dystrybucja). Część naszych stałych FP_* trafiła przy okazji do jednego z tych commitów. NIE cofać tych commitów ani innych zmian. Nasze nowe moduły M1 w większości są jeszcze untracked, modyfikacje istniejących plików uncommitted. Zawsze sprawdzać aktualny git status.

## Najważniejsze ustalenia
1. Stare 50% nie mierzyło prawidłowo samego matchera. ASR przypisał części linii początek segmentu o 20–27 s za wcześnie. Inne etykiety wskazywały inne nagranie tych samych słów.
2. 2010 naprawdę zaczyna się ~148.1675 s, nie 123.84 s. 1766 z nowej sesji to wariant 1767 ~223.4735 s. 2176@193.68 jest częścią pełnego monologu 1964 zaczynającego się ~167.4775 s; oryginał tego monologu koreluje z nagraniem (NCC 0.861).
3. Narzędzie `tools.align_ground_truth` uzyskało **25 propozycji z 30 etykiet**, 5 unresolved (old: 758, 1820, 2088; new: 178, 806). Nie oznaczać propozycji jako ręcznie zweryfikowane. Brakujące 5 nie zniknęło z problemu.
4. Nie ma dowodu, że wszystkie wcześniejsze pudła były skutkiem DSP/szumu. Nie ma też dowodu, że identyczny tekst oznacza identyczny plik lub sklejanie w runtime.

## Wyniki ciągłych replayów obu WAV (900.02 s każdy)
To przyczynowy LiveMatcher, krok 100 ms, okna dostępnego audio. Bez TTS, gry na żywo ani latencji urządzenia. Timingi mogą być zaburzone renderem i równoległymi testami.

| Wariant | Stare: wykryte / 9 propozycji | Nowe: wykryte / 16 propozycji | Razem do 400 ms dostępnego audio |
|---|---:|---:|---:|
| Oryginalne reguły + szybszy indeks RAM | 8/9 | 14/16 | 6/25 |
| `--verify-waveform`, okno 400 ms | 9/9 | 16/16 | 21/25 |

Pozostałe opóźnienia w verifierze: 1949 468 ms, 1959 425 ms, 576 538 ms, 1106 1579 ms. Pełne pliki: `work/m1_audit/replay_old.json`, `replay_new.json`, `verified_old.json`, `verified_new.json`.

- Indeks pełny: 34 836 616 B tablic. Cache ładował się 0.035–0.043 s, eksport z SQLite po optymalizacji ~6.5 s.
- Pełny baseline: wall/audio 0.337 i 0.313; p95 feed 74.4 i 55.0 ms; max 139.0 i 98.4 ms.
- Verifier: wall/audio 0.307 i 0.344; p95 feed 67.1 i 68.1 ms; max 129.6 i 123.7 ms. To nie jest pomiar FPS i nie dowodzi <150 MB całego procesu.
- Surowe trafienia verifiera: 860 i 805 okien. Nie mylić ich z liczbą wypowiedzi.

## Dodatkowe trafienia — przegląd, nie pomiar FPR
`work/m1_audit/verified_event_review.json` grupuje trafienia tego samego ID z przerwą <=1 s: 42 grupy stare +46 nowe. Korelacja z pełnym oryginałem >=0.3 potwierdza dodatkowo 36/42 i 45/46 grup (81/88). Siedem pozostałych wymaga przeglądu: m.in. ucięte intro 2009, przerwane wypowiedzi 2012/2028 i krótki 1868. **Nie są automatycznie false positives, a 81/88 nie jest precyzją klasyfikatora.** Brakuje kompletnego ręcznego ground truth i osobnego zbioru holdout.

## Nowy eksperyment: indeks samych początków
Obserwacja: dla 1949 i 1959 korelacja pierwszych 300–400 ms jest wysoka, lecz właściwego ID nie ma w top-5 hashy. Ekstrakcja całego klipu i krótkiego okna może wybierać inne szczyty (globalny próg, parowanie, krawędzie). Osobny indeks czystych pierwszych 400 ms odzyskał kandydatów.
- `work/m1_audit/prefix.npz`: prototyp, 1 713 665 landmarków, 10 576 572 B tablic, ~23 s budowy. Bez zmian w głównej bazie.
- Celowany test na 25 propozycjach: 25/25 do 3 s, **23/25 do 400 ms**; pozostają 576 438.5 ms i 1106 1578.5 ms. To nie pełny replay i nie formalne zaliczenie M1.
- Wariant dodatkowej fazy STFT +4 ms (`prefix_phase.npz`, 3 449 190 landmarków) dał IDENTYCZNY wynik przy większym indeksie: nie wdrażać.
- Produkcyjna ścieżka opt-in: `python -m tools.export_fingerprint_index --db artifacts/lines_full.db --prefix`; następnie `--verify-waveform --prefix-index artifacts/lines_full.prefix.fp.npz` w replay, benchmark lub runtime.playback. Cache prefix ma odrębną tożsamość konfiguracji; prototypy ze scratch NIE zastępują produkcyjnego cache.
- Połączenie rankingów bierze do 5 kandydatów z każdego indeksu, weryfikuje waveform i deduplikuje konkurentów po line_id. Ten sam klip z dwóch indeksów nie może być własnym runner-up.

## Zmiany w runtime i narzędziach
- `shared/fingerprint_index.py`: zwarty indeks, wektorowy ranking, cache read-only z walidacją bazy/WAL i rodzaju; głosy zgodne z legacy, offset przy remisie koszyków deterministyczny.
- `shared/audio_correlation.py`: korelacja z ochroną przed fałszywymi pikami w ciszy.
- `shared/fingerprint_verifier.py`: opt-in, NCC >=0.6, margin >=0.15, >=200 ms overlap, tolerancja 24 ms, oryginały voice_ref w cache do 8 MiB. Runtime nadal nigdy nie importuje studio.
- `runtime/sources/fingerprint.py`: ładowanie indeksów PRZED WASAPI. FingerprintSource deduplikuje teraz spójny początek odtworzenia w osi próbek; zapobiega restartowi długiego lektora co 3 s po wygaśnięciu cooldownu arbitra. Nowe odtworzenie tego samego pliku pozostaje dozwolone. LiveMatcher domyślnie zwraca surowe okna diagnostyczne; źródło live jawnie włącza deduplikację.
- `tools/replay_fingerprint.py --deduplicate`: test tej samej deduplikacji. Dotychczasowe pełne replaye to surowe okna (sprzed tej poprawki).
- `tools/build_ground_truth.py`: remisy tekstowe różnych ID kierowane do review; nie ogłasza ASR jako pewnego GT.
- `studio/fingerprint/build_index.py`: sygnatura checkpointu obejmuje opcje, parametry i pojawienie się wymaganego tekstu. Następne budowanie starego indeksu może wymusić jednorazowy rebuild. Głównego indeksu w tej sesji NIE przebudowano.

## Testy
- Suite przed naszymi zmianami zawieszał się w `test_real_windows_named_pipe_end_to_end`. Powtórka z faulthandler potwierdziła ConnectNamedPipe/Queue.get. Procesy testowe przerwane; kod M8 nietknięty.
- Ostatni pełny przebieg sprzed prefix/dedup: **192 passed, 1 deselected**, Python 3.10, 65.4 s. Wyłączony tylko powyższy test.
- Po dodaniu ochrony cache i weryfikatora: 35 testów M1/M2 zaliczonych; po dodaniu dedup/prefix: 25 testów modułów zaliczonych. Potrzebny końcowy suite po ostatnich zmianach i aktualizacja liczby (równoległe M6 dodało testy).
- Lokalny Python z zależnościami to 3.10; projekt deklaruje >=3.11. Python 3.13 istnieje, ale nie ma scipy. Ta rozbieżność pozostaje jawna.

## Następne kroki (dla automatyzacji / innego programu)
1. Sprawdź bieżący stan plików i procesów. Nie uruchamiaj drugi raz zakończonych eksperymentów bez nowej zmiany.
2. Dokończ eksport produkcyjnego prefix cache, zweryfikuj CLI i testy.
3. Pełne replaye z prefix + waveform; osobno sprawdź deduplikację długich kwestii. Porównaj pierwsze trafienia na tych samych 25 propozycjach i przegląd nowych grup trafień. Nie obiecuj <1% false positives bez adnotacji.
4. Po 02:19 UTC zmierz real-time factor, p95/max i pamięć całego procesu bez renderu. Nie uruchamiaj gry ani nie zmieniaj ustawień renderowania.
5. Rozstrzygnij, czy dalsza zmiana algorytmu ma uzasadnienie poza dostrajaniem pod 25 przykładów. Ewentualny nowy zbiór/odsłuch właściciela trzeba oznaczyć jako brakujące potwierdzenie, nie udawać osiągnięcia M1.
6. Zaktualizuj raport główny i oba stare dokumenty M1 odsyłaczem do korekty diagnozy, przygotuj zwięzły raport użytkownika w katalogu outputs bieżącego zadania. Nie nadpisuj równoległych prac M6/dystrybucji.

## Wznowienie 01:32 UTC — pamięć i porządkowanie walidacji
- Eksport produkcyjnego prefix cache zakończony poprawnie; cache został załadowany w próbie pamięci. Nie powtarzać eksportu bez zmiany konfiguracji/bazy.
- `work/m1_audit/memory_probe.json`: próbka 24 s audio z przerwami, wyłącznie pomiar pamięci, nie recall ani latency. RSS przed indeksami 90 488 832 B, po załadowaniu 140 054 528 B, po próbce 163 168 256 B; peak working set 169 955 328 B (~170 MB / 162 MiB). Wariant prefix+waveform przekracza cel 150 MB już bez pełnego runtime/TTS. Prywatny commit procesu był większy (~1.15 GB); nie mylić go z fizycznym working set.
- Cache referencji 8 192 072 B, obie tablice indeksów 45 413 188 B. Sama redukcja cache nie gwarantuje spełnienia limitu całego procesu.
- Benchmark odrzuca teraz prefix bez waveform przed inicjalizacją WASAPI i otwarciem bazy; test sprawdza, że błędne opcje nie inicjalizują capture.
- Oba historyczne dokumenty M1 mają odsyłacz do korekty diagnozy.
- Nie było nowych procesów Python z tej sesji; widoczny jedyny PID 3100 wystartował 5 września, pozostawiono go bez zmian. CIM odmówił odczytu listy procesów; podstawowe Get-Process wystarczyło.
- Pełne replaye i pomiary po 02:19 UTC pozostają do wykonania.
- Walidacja tego wznowienia: 18 passed in 6.22 s (test_live_fingerprint, test_fingerprint_index, test_fingerprint_verifier); git diff --check bez błędów, tylko ostrzeżenia LF/CRLF. HEAD ce399a7. Raport dla użytkownika zapisany w C:\Users\Adam\Documents\Codex\2026-09-08\po\outputs\Narrator_raport_postepu.md. Kolejne wznowienie przed 02:19 UTC powinno nadal odłożyć ciężkie replaye.

## Kontynuacja na prośbę użytkownika, 02:09 UTC
- Nowy test prawdziwego sześciosekundowego sygnału (6 s), podawanego blokami 20 ms, potwierdził dokładnie jedno zdarzenie przez 60 prób matchera. Chroni przed restartem długiej wypowiedzi po cooldownie arbitra.
- Replay odrzuca prefix bez waveform przed otwarciem wejść; raport nie może nadpisać jawnie podanego prefix cache.
- Testy live: 13 passed in 8.31 s. Pełny suite: 206 passed, 1 deselected in 68.42 s, Python 3.10. Pominięty wyłącznie znany test_real_windows_named_pipe_end_to_end. Proces testowy zakończony, nie powtarzać suite bez nowych zmian.
- Nadal przed 02:19 UTC: pełne replaye prefix+waveform oraz pomiary pamięci/wydajności pozostają do następnego wznowienia po renderze.

## Wznowienie 05:15 UTC — pełny replay rozpoczęty
- Nie wykryto wcześniejszego replay procesu; istniejący Python PID 3100 pozostawiono.
- Trwa python -u -m tools.replay_fingerprint --db artifacts/lines_full.db --recording rozgrywka.wav --alignment work/m1_audit/alignment_old.json --verify-waveform --prefix-index artifacts/lines_full.prefix.fp.npz --deduplicate --output work/m1_audit/prefix_full_old.json.
- Sesja narzędzia 20039. Ostatni postęp: 90 s audio / 65.2 s wall, 2 zdarzenia. NIE uruchamiać duplikatu; sprawdzić wynik i proces przy wznowieniu. Następnie analogiczny replay nowego WAV do prefix_full_new.json. To nie są jeszcze wyniki końcowe. Termin renderowania minął; faktyczne zakończenie renderu niepotwierdzone.

## Wznowienie 05:56 UTC — pierwszy pełny prefix replay zakończony
- prefix_full_old.json: 900.02 s audio, 615.0986 s wall, 597.5156 s CPU, RTF 0.68343. p50 67.67 ms, p95 113.04 ms, max 165.39 ms; cache load 0.1477 s. 33 zdarzenia po deduplikacji. Wszystkie 9/9 propozycji wykryte do 400 ms dostępnego audio (2010 poprawione do 232.5 ms). Trzy unresolved pozostają unresolved.
- p95 przekracza krok 100 ms: latencja dostępnego audio nie obejmuje obliczeń i kolejkowania; formalny cel end-to-end nadal niepotwierdzony. CPU/audio około 66.4% jednego rdzenia; nie utożsamiać z procentem całego komputera.
- Sesja 20039 zakończona exit 0. Sprawdzenie psutil nie wykazało innego replayu.
- Uruchomiono analogiczny replay artifacts/rozgrywka_nowa.wav, alignment_new.json, prefix+waveform+deduplicate, wyjście work/m1_audit/prefix_full_new.json; aktywna sesja 6612. Nie dublować. Po zakończeniu porównać 16 propozycji i wykonać pomiar pamięci w osobnym procesie.
- Dalsza optymalizacja powinna zacząć od profilowania rank dwóch indeksów, zanim zmieni się progi jakości. Nie powtarzać pełnego suite bez zmiany kodu.

## Wznowienie 06:37 UTC — pełne replaye i profil zakończone
- Sesja 6612 zakończona exit 0. prefix_full_new.json: 16/16 propozycji wykrytych, 14/16 do 400 ms; 576 438.5 ms i 1106 1578.5 ms. 38 zdarzeń ogółem. 900.02 s audio, 636.3787 s wall, 630.0469 s CPU, RTF .70707; p95 112.37 ms, max 172.60 ms.
- Razem obu pełnych replayów: 25/25 propozycji, 23/25 do 400 ms dostępnego audio, 71 zdarzeń. Nadal 5 unresolved i brak kompletnego ręcznego GT/FPR.
- Profil 24 s w work/m1_audit/profile_full.pstats: verifier 18.25 s, z czego reference 11.64 s, read_audio 9.91 s, rank 5.21 s (480 wywołań, 3.43 s czasu własnego). 1260 odczytów/dekodowań przy 2133 żądaniach referencji: thrashing cache 8 MiB. Dominują dekodowanie i resampling, nie tylko ranking.
- memory_after_render.json powstał POD cProfile; peak 175349760 B zawiera narzut profilera, nie traktować jako czysty pomiar pamięci runtime. wall 18.40 s dla 24 s próbki; próbka jest nieciągła. Profilująca sesja 52389 zakończona, brak naszego trwającego testu.
- Następna uzasadniona praca: przygotowany offline cache cech referencji na dysku (z walidacją źródła/konfiguracji), odczyt bez ponownego dekodowania i resamplingu, ograniczony RAM. Nie zwiększać ślepo cache RAM. Dodatkowo rank może kończyć budowanie listy po top K przy zachowaniu domyślnego pełnego rankingu i testu zgodności. Dopiero potem ponowić porównanie wydajności; nie zmieniać progów pod 25 przykładów.

## Wznowienie 07:09 UTC — ranking ograniczony bez zmiany wyniku
- FingerprintIndex.rank ma opcjonalny dodatni limit, domyślnie nadal pełny ranking. Przerywa tworzenie listy po K różnych line_id. match korzysta z top 2, verifier z top 5 na indeks. Nie zmieniono głosowania, sortowania ani progów.
- Test 100 losowych zapytań porównuje ograniczone rankingi dla K=1,2,5 z odpowiednimi prefiksami pełnego wyniku. Testy index/verifier/live: 19 passed in 7.75 s.
- Ten sam profil 24 s: feed 18.40 -> 14.68 s (~20% mniej). profile_topk.pstats zachowany obok profile_full.pstats. Liczba odczytów referencji identyczna (1260), reference nadal 11.68 s: główny problem dekodowania nierozwiązany.
- profile_probe.py nadpisuje memory_after_render.json; aktualny plik odpowiada optymalizacji top K i profilowaniu (peak 175521792 B), wcześniejsza wartość jest zapisana powyżej. Nie traktować jako pomiar bez narzutu profilera. Sesja 34420 zakończona exit 0.
- Kolejny etap: cache przygotowanych cech na dysku z walidacją źródła/konfiguracji. Nie powtarzać pełnych replayów przed tą zmianą bez nowego uzasadnienia.

## Kontynuacja — cache cech na dysku wdrożony
- Nowy shared/reference_cache.py: opcjonalne pliki voice_ref.features.npz; zawierają float64 oraz sygnaturę ścieżki/rozmiaru/mtime źródła i konfiguracji. Runtime tylko czyta; brak/uszkodzenie/stara sygnatura wraca do dekodowania. Oryginał nadal wymagany. Eksport atomowy. Wersja REFERENCE_CACHE_VERSION w constants; przy zmianie algorytmu cech trzeba ją podnieść.
- tools.export_fingerprint_index --db artifacts/lines_full.db --references generuje cechy. Eksport całej bazy zakończony exit 0 (sesja 13925), nie dublować bez zmiany źródeł. Baza i WAV/OPUS niezmienione; nowe sidecary pod artifacts.
- WaveformVerifier używa load_reference przy chybieniu cache RAM, którego limit pozostał 8 MiB.
- Testy: 20 passed in 8.05 s (reference_cache/index/verifier/live). Nowy test: identyczność cech bez dekodowania, uszkodzony cache i zmienione źródło.
- Ten sam profil 24 s: po topK 14.68 s -> z dyskowym cache 10.17 s (~31% mniej); pierwotnie 18.40 s. profile_diskcache.pstats zachowany. memory_after_render.json ponownie nadpisany przez profil, peak 173043712 B z narzutem cProfile. Limit 150 MB nadal niespełniony. Sesja 7369 zakończona.
- Do wykonania: końcowy suite po nowym module; pełny replay weryfikujący identyczność wszystkich zdarzeń względem prefix_full_old/new; pomiar pamięci bez profilera. Rozważyć koszt przestrzeni dyskowej sidecarów, redukcję tablic indeksów. Nie ogłaszać formalnego M1.

## Końcowe porównanie po cache — oba replaye zakończone
- Suite: 207 passed, 1 deselected in 72.27 s; jedyny pominięty test named pipe, Python 3.10. git diff --check bez błędów.
- work/m1_audit/final_old.json i final_new.json: wszystkie hits i comparisons są DOKŁADNIE IDENTYCZNE z prefix_full_old/new (porównano także confidence i timestampy). Sesja 87435 zakończona exit 0. Skrypt uruchamiać jako python -u -m work.m1_audit.final_replays; bezpośrednia ścieżka nie znajduje tools.
- Stare 900.02 s: wall 159.2804 s (poprzednio 615.0986), CPU 144.2031 s, p95 29.788 ms, max 198.507 ms. Nowe 900.02 s: wall 151.5427 s (poprzednio 636.3787), CPU 150.1094 s, p95 25.411 ms, max 49.582 ms. To ~3.9x i ~4.2x przyspieszenie, nie pomiar latencji WASAPI/TTS.
- Pamięć bez cProfile: peak working set po pierwszym 173371392 B, po drugim 175276032 B (~175 MB); oba w jednym procesie, drugi peak obejmuje także pierwszy. RSS odczytany PO zwolnieniu matchera wyniósł ~104/108 MB i NIE jest pamięcią aktywnego runtime. Cel <150 MB niezaliczony.
- Sidecary: 3995 plików, 404302974 B (~404 MB) dysku. Limit RAM cache referencji nadal 8 MiB.
- Wynik jakości pozostaje 25/25 automatycznych propozycji, 23/25 <=400 ms dostępnego sygnału, 5 unresolved. FPR niezmierzony. Nie przechodzić do twierdzenia M1 spełnione ani automatycznej zmiany domyślnego trybu waveform.
- Dalsza autonomiczna praca, jeśli kontynuowana: ograniczenie pamięci indeksów (sprawdzić zakresy keys/starts przed zawężeniem dtype; arytmetyka rank musi pozostać signed int64), potem jeden pomiar pamięci. Ręczna adnotacja kompletu zdarzeń/niezależny holdout oraz prawdziwy test live nadal potrzebne do formalnego kryterium. Nie powtarzać gotowych replayów bez zmiany.

## ZMIANA PRIORYTETU UŻYTKOWNIKA — CPU/GPU ponad limit RAM
- Użytkownik zaakceptował około 175 MB; priorytetem jest CPU/GPU blisko zera. Nie traktować historycznego progu 150 MB jako blokady ani optymalizować RAM kosztem CPU. Nie obiecywać zera podczas aktywnego rozpoznawania.
- Profil wskazał 7.0 s z 10.2 s na referencje, głównie otwieranie plików. Próba cache 32 MiB zamiast 8: 4.14 s dla tej samej próbki 24 s, peak z profilerem 198979584 B. Wdrożono FP_VERIFY_CACHE_BYTES = 32 MiB; algorytm bez zmian.
- 16 testów reference_cache/verifier/live zaliczonych w 7.97 s.
- Trwa python -u -m work.m1_audit.cpu32_replays, sesja 65674. Wyjścia cpu32_old.json/new.json; porównuje wszystkie hits i comparisons do prefix_full_old/new. Nie dublować procesu. Poprzednie final_old/new zachowane. Po wyniku raportować CPU/audio jako procent jednego rdzenia, osobno normalizację przez liczbę logicznych CPU, nie mylić z pomiarem całego PC. GPU matcher nie używa; innych procesów nie mierzono.

## Cache 32 MiB — oba pełne pomiary zakończone
- Sesja 65674 exit 0. cpu32_old/new.json: wszystkie hits i comparisons DOKŁADNIE IDENTYCZNE do baseline. Stare wall 126.872 s, CPU 126.6875 s / 900.02 s audio; nowe wall 132.469 s, CPU 132.125 s / 900.02 s.
- Średni koszt CPU w tempie realtime: 14.076% / 14.680% jednego rdzenia. Komputer: 8 rdzeni fizycznych, 16 logicznych. Podzielenie przez 16 daje szacunkowo 0.880% / 0.918% całkowitej pojemności CPU; to NIE bezpośredni pomiar Menedżera zadań ani pełnego runtime z TTS. Replay działa bez pacingu, więc podczas samego testu proces obciąża rdzeń znacznie mocniej.
- p95 22.933 / 21.655 ms; max 65.029 / 33.427 ms. Peak working set wspólnego procesu 201469952 / 204623872 B (~205 MB). Użytkownik priorytetyzuje CPU nad dawnym limitem RAM; nie wracać automatycznie do 8 MiB.
- W porównaniu z cache 8 MiB CPU spadło ze 144.20/150.11 do 126.69/132.13 s (~12%). Krótki profil sugerował większy zysk; raportować pełne pomiary.
- Brak trwającego naszego replayu. Nie powtarzać bez zmian. Następny użyteczny pomiar: paced benchmark/WASAPI z całym playback, jeśli można bez ingerencji w grę; rozdzielić obciążenie rozpoznawania i TTS. Nie deklarować zmierzonego 0% GPU: tor fingerprint jest CPU-only, reszty nie profilowano. Jakość nadal wymaga manualnego GT i niezależnej walidacji.
