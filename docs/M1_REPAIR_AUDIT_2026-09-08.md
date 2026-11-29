# M1 — audyt i naprawa, 2026-09-08

Status: W TRAKCIE. Nie oznacza osiągnięcia kryteriów M1.

## Punkt startowy
- Autoryzacja użytkownika: diagnoza, poprawki i raporty do przekazania innemu programowi.
- HEAD: 4a3cb82a6251861396d96dc5c3d753a94576dca9; początkowy git status czysty.
- Indeks artifacts/lines_full.db: 6 261 504 wiersze. Otwierany read-only.
- Python dostępny z bibliotekami: 3.10 (projekt deklaruje >=3.11); Python 3.13 nie ma scipy. Wyniki z 3.10 będą jawnie oznaczone.
- Dane: rozgrywka.wav i artifacts/rozgrywka_nowa.wav; oba pliki ground_truth*.json pozostają niezmienione.

## Kolejność pracy
1. Niezależne wyrównanie oryginalnego audio z nagraniem i audyt timestampów.
2. Ranking prawidłowej kwestii przed progami, przyczyny odrzucenia.
3. Poprawki uzasadnione pomiarem; porównanie z niezmienionym baseline.
4. Testy regresji i instrukcja odtworzenia, jawne ograniczenia.

## Zasady interpretacji
Self-match nie dowodzi odporności na miks. Trafienie w oknie 1,5 s wokół timestampu nie dowodzi wykrycia po 400 ms. Automatyczne wyrównanie jest kandydatem na ground truth, nie ręcznym potwierdzeniem wszystkich zdarzeń. Nie uznajemy nieoznaczonego trafienia na pełnym nagraniu automatycznie za false positive.

## Odkrycia — pierwsze pomiary
- Korelacja przebiegu audio (4 kHz, pierwsza różnica, normalizacja energią okna) znajduje 2010 przy 148.1675 s, NCC 0.699, zamiast etykiety 123.84 s. Analogicznie nowe: 2006 98.524 vs 76.2; 1959 159.17475 vs 147.08; 2008 192.3055 vs 164.96; 1700 341.7455 vs 320.28; 576 554.1615 vs 527.12; 1106 825.5215 vs 820.32.
- Wariant 1767 koreluje z nowym nagraniem przy 223.4735 s (0.759), oczekiwany 1766 nie ma mocnej korelacji. Identyczny tekst nie identyfikuje nagrania.
- Cały monolog 1964 koreluje ze starym nagraniem przy 167.4775 s (0.861, 28.16925 s). To mocny dowód alternatywy dla etykiety krótkiego 2176 przy 193.68 s. Sama zgodność słów nie dowodzi sklejenia plików przez silnik.
- Pierwsza wersja eksperymentu korelacji dawała absurdalne NCC >1 w absolutnej ciszy przez błąd numeryczny FFT / niemal zerowy mianownik. Naprawiono maskę niskiej energii i przeliczono CAŁOŚĆ; wyłącznie drugi przebieg jest podstawą powyższych liczb. Produkcyjne narzędzie musi mieć test tej regresji.
- Wyjścia eksperymentów: work/m1_audit/alignment.json, variants.json, aligned_baseline.json. Skrypty robocze nie są narzędziami produkcyjnymi.

## Zmiany kodu — w trakcie walidacji
- shared/fingerprint_index.py: zwarty indeks w RAM, wektorowe głosowanie i pełny ranking. Bez zmiany hashy/progów. Na razie NIE podłączony do runtime.
- tests/test_fingerprint_index.py: 2 testy, w tym 100 losowych porównań z oryginałem z duplikatami i różnymi offsetami; PASS, Python 3.10.
- shared/constants.py: FP_INDEX_LOAD_BATCH.

## Drugi etap — implementacja i testy
- Zwarty indeks ma 34 836 616 bajtów tablic. Odczyt SQLite bez ORDER BY i sortowanie NumPy skróciły eksport do 6.51 s. Gotowy cache ładuje się w pomiarze około 0.043 s.
- Runtime i benchmark ładują indeks PRZED rozpoczęciem WASAPI (zapobieganie przepełnieniu kolejki przy starcie). Cache jest opcjonalny, oznaczony ścieżką/rozmiarem/mtime bazy i WAL; po zmianie danych następuje powrót do SQLite. Przy przeniesieniu bazy należy ponownie wykonać eksport.
- tools.align_ground_truth: niezmienne wejścia, osobne propozycje; porównuje także warianty tego samego tekstu oraz pełne kwestie zawierające fragment. NCC >=0.3 jest progiem diagnostycznym, nie certyfikatem tożsamości; brak dopasowania oznacza unresolved.
- tools.build_ground_truth: remis tekstowy różnych ID idzie teraz do review, nie do arbitralnie wybranego pierwszego ID. Komunikat CLI mówi o propozycjach, a nie pewnych dopasowaniach. Daty ASR pozostają przybliżone.
- shared/audio_correlation.py + shared/fingerprint_verifier.py: wariant opt-in --verify-waveform, okno 400 ms, top 5 kandydatów (minimum głosów jak dotychczas), korelacja z oryginałem w tolerancji 24 ms, minimum 200 ms porównanego sygnału, NCC >=0.6 i przewaga >=0.15. Cache oryginałów ograniczony do 8 MiB. Wymaga dostępnych voice_ref, NIE można zakładać działania po usunięciu ekstrakcji. Brak pliku powoduje jawny błąd.
- Eksperyment na 25 propozycjach wyrównania: 25/25 wykryte w <=3 s, 21/25 <=400 ms dostępnego audio; NIE jest to wynik końcowy M1 ani ręczny ground truth. Pełne replaye w trakcie.
- studio/fingerprint/build_index.py: checkpoint uwzględnia konfigurację, augmentację i pojawienie się tekstu. Stare sygnatury wymuszą jednorazowy rebuild przy następnym wywołaniu budowania; nie uruchomiono go na głównej bazie.

## Testy i znana przeszkoda niezwiązana z M1
- Pełny suite PRZED zmianami zawieszał się na istniejącym test_real_windows_named_pipe_end_to_end. Przerwany. Powtórka z faulthandler_timeout=45 potwierdziła stos: engine_pipe.py open/ConnectNamedPipe i events/Queue.get. Nie zmieniano kodu natywnego ani testu M8.
- Suite z wyłączeniem tego jednego testu: 189 passed, 1 deselected (65.73 s), przed ostatnimi dodatkami weryfikatora/checkpointów.
- Testy aktualnych modułów: 23 passed (4.71 s), przed nowym testem checkpointów.
- Test krótkiego benchmarku CPU dostał deterministyczny zegar process_time: po przyspieszeniu obliczenia czas CPU bywa poniżej rozdzielczości Windows; zero nie oznacza błędu pomiaru. Timer perf_counter nadal jest realny.

## Kontynuacja 2026-09-09
Najnowszy stan, pełne wyniki, autoryzacja użytkownika AFK, ograniczenie renderowania i instrukcja wznowienia: **docs/M1_REPAIR_CONTINUATION_2026-09-09.md**. Przeczytaj przed kontynuacją. Automatyzacja `kontynuacja-naprawy-narratora` co 30 min jest aktywna.
