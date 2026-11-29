# Przekazanie do Claude — GUI i pierwszy test Narratora

## Zadanie użytkownika
Podłącz istniejące GUI i runtime tak, aby użytkownik mógł wykonać pierwszy test programu podczas gry. Najpierw przeczytaj CLAUDE.md, docs/BRIEF.md oraz docs/M1_REPAIR_CONTINUATION_2026-09-09.md. Nie zaczynaj od kolejnego strojenia M1. Zachowaj wszystkie niezatwierdzone zmiany: część plików M1 jest nadal untracked, równolegle powstawały zmiany M6/dystrybucji. Zrób własny przegląd git status. Raportuj zmiany i rzeczywiście wykonane testy.

## Istniejące GUI i runtime
- GUI PySide6: studio/ui/app.py, wejście studio/ui/__main__.py.
- Uruchomienie z D:\Narrator: `python -m studio.ui artifacts/lines_full.db`.
- Zakładki: Ekstrakcja, Tłumaczenie, Korekta (z bazą), Synteza, Indeks odcisku, Indeks OCR, Presety. Nie ma obecnie zakładki runtime/playback w app.py. Samo otwarcie Studio nie uruchamia lektora gry.
- Runtime CLI: runtime/playback.py; łączy FingerprintSource, Arbiter, Player, Ducker, Hotkeys i opcjonalny LiveSynthesizer. Wykorzystaj istniejące komponenty.
- GUI powinno działać niezależnie od obliczeń audio: worker/subprocess, bez blokowania pętli Qt. Zapewnij Start, Stop, zatrzymanie bieżącej wypowiedzi, status oraz czytelny błąd.

## Co podłączyć do pierwszego testu
1. Panel testu: folder voice packa, proces gry, wejście/loopback i wyjście lektora, tryb rozpoznawania, Start/Stop, log ostatnich trafień i odtworzeń. Pokaż użytkownikowi nazwy urządzeń. Rozróżnij indeksy PyAudioWPatch i sounddevice; istniejący Player mapuje urządzenia po WASAPI/nazwie.
2. Zachowaj FeedbackGuard. Przetestuj routing i jego fallback: lektor nie może wyzwalać własnego rozpoznawania. Nie wyłączaj bramki, żeby ukryć błędy konfiguracji.
3. Ducking domyślnie tylko procesu gry; nie włączaj --all-apps. Przy Stop/błędzie/zamknięciu odtwórz głośność i zakończ źródło, player oraz skróty. Start drugi raz nie może mnożyć wątków.
4. Dodaj kontrolę przed Start: baza, gotowe audio, voice_ref dla waveform, aktualność cache, dostępność urządzeń i zależności. Brak audio ma być widoczny, nie udawany jako brak rozpoznania.
5. W pierwszym teście użyj gotowych plików lektora, żeby oddzielić koszt rozpoznawania od syntezy. --live/Piper sprawdź osobno dopiero później. Nie uruchamiaj automatycznie ciężkich modeli/GPU.

## Uwaga: baza badawcza to nie gotowy voice pack
runtime.playback wymaga folderu z `lines.db` oraz `audio/{xx}/{hash}.opus` zgodnie z shared/pack.py. `artifacts/lines_full.db` nie jest automatycznie kompletnym packiem. Sprawdź istniejące packi oraz audio_hash i pliki audio; nie wymyślaj ścieżki ani nie zmieniaj nazwy jedynej oryginalnej bazy. Jeżeli przygotowujesz kopię/pack, zachowaj ID i potrzebne referencje.

Cache indeksu jest powiązany ze ścieżką/rozmiarem/mtime bazy i WAL. NIE przekazuj cache od lines_full.db jako cache innej bazy. Po przygotowaniu docelowego packa eksportuj cache dla jego lines.db:

```powershell
python -m tools.export_fingerprint_index --db "<PACK>\lines.db"
python -m tools.export_fingerprint_index --db "<PACK>\lines.db" --prefix
python -m tools.export_fingerprint_index --db "<PACK>\lines.db" --references
```

To eksporty pomocnicze, nie przebudowa głównej tabeli fingerprints. Oryginały voice_ref muszą istnieć. Cechy .features.npz leżą przy nich i są opcjonalne; brak/stare/uszkodzone powodują dekodowanie. Obecny zbiór ma 3995 sidecarów (~404 MB).

Wzorzec uruchomienia po sprawdzeniu packa (podstaw prawdziwe wartości):

```powershell
python -m runtime.playback "<PACK>" --game-process "<gra.exe>" --verify-waveform --prefix-index "<PACK>\lines.prefix.fp.npz"
```

Dla wybranego wyjścia sprawdź także `--narrator-device` (indeks WASAPI/PyAudioWPatch). GUI ma dobrać to poprawnie, a nie wymagać zgadywania numerów. Nie uruchamiaj hooków/DLL; pierwszy test przez loopback audio, grę uruchamia użytkownik.

## Aktualne M1 — co zachować
- Waveform opt-in: 400 ms, top 5 z pełnego indeksu i top 5 z prefix, korelacja oryginalnego audio, cache RAM referencji 32 MiB.
- FingerprintSource deduplikuje zdarzenia jednej wypowiedzi, także dłuższej niż cooldown. Replay flag --deduplicate odpowiada tej ścieżce.
- Pełne replaye obu nagrań po optymalizacjach mają dokładnie te same 71 zdarzeń, czasy i confidence. 25/25 automatycznych propozycji wykrytych; 23/25 do 400 ms sygnału. Dwie pozostałe: ~439 i ~1579 ms. Pięć pierwotnych etykiet unresolved. Nie jest to formalnie zaliczone M1 ani pomiar FPR.
- Ostatnie CPU: 126.69/132.13 s na 900.02 s audio, ~14–15% jednego rdzenia. Przy 16 logicznych CPU to szacunek ~0.9% całkowitej pojemności w realtime, NIE pomiar całego programu w grze. Peak RAM ~205 MB.
- Najnowsza preferencja użytkownika: CPU/GPU ważniejsze niż dawny próg 150 MB. Nie zmniejszaj cache RAM kosztem CPU. Matcher jest CPU-only; nie mierzono GPU całego programu/TTS.
- Pełny suite przed zmianą samego limitu cache: 207 passed, 1 deselected. Po zmianie limitu: 16 testów regresji oraz pełne replaye. Pominięto znany zawieszający się test_real_windows_named_pipe_end_to_end. Python lokalnie 3.10, projekt wymaga >=3.11: ustal właściwe środowisko, nie instaluj wszystkiego bez potrzeby.

## Plan pierwszego testu z użytkownikiem
1. Otwórz GUI, sprawdź pack i routing. Odtwórz jedną gotową próbkę przyciskiem testowym, potwierdź Stop.
2. Użytkownik uruchamia grę. Włącz loopback i rozpoznawanie na 5–10 minut znanej sceny, z gotowym lektorem.
3. Zapisuj: monotoniczny czas hitu, line_id, confidence, start/koniec odtwarzania, pominięcie i powód (np. brak audio), błędy/kolejkę, CPU i pamięć procesu wraz z procesami potomnymi. Nie loguj audio bez uzgodnienia. Sam timestamp hitu nie daje latencji od początku kwestii; do tego potrzebne nagranie/oznaczenie rzeczywistego onsetu.
4. Użytkownik zaznacza: poprawne, pominięte, błędne, powtórzone i wyraźnie spóźnione kwestie. Oznacz też przerwane dialogi. Bez pełnych etykiet nie nazywaj nieoznaczonych hitów false positives.
5. Zakończ przez Stop oraz zamknięcie GUI. Sprawdź przywróconą głośność i brak pozostawionych procesów. Zapisz raport pierwszego testu z konfiguracją i ograniczeniami.

Na teraz oczekiwany rezultat: działające połączenie GUI → runtime → gotowe audio, prosty pierwszy test i raport; nie deklaracja produkcyjnej gotowości.
