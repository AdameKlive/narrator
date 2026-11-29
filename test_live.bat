@echo off
REM Test na zywo M1 (odcisk akustyczny) + M7 (OCR) rownolegle, patrz docs/M1_LIVE_VALIDATION.md
REM Uzycie: test_live.bat [sekundy]  (domyslnie 300 = 5 minut)
REM
REM UWAGA region OCR (--x --y --width --height): domyslnie dol ekranu 1920x1080
REM (napisy zwykle na dole, srodek). Jesli masz inna rozdzielczosc lub napisy
REM sa gdzie indziej - popraw liczby ponizej (X Y SZEROKOSC WYSOKOSC piksele).
REM Borderlands MUSI byc w trybie OKIENKOWYM (nie fullscreen exclusive) i z
REM wlaczonymi napisami w ustawieniach gry.

setlocal
set DURATION=%1
if "%DURATION%"=="" set DURATION=900

set OCR_X=460
set OCR_Y=850
set OCR_WIDTH=1000
set OCR_HEIGHT=180

echo Test na zywo: %DURATION%s
echo M1 (audio) loguje do artifacts\live_benchmark.json
echo M7 (OCR)   loguje do artifacts\live_ocr.json
echo Surowe nagranie do artifacts\rozgrywka_nowa.wav (do pozniejszej analizy)
echo.
echo Zamknij okna po skonczonym teście (Ctrl+C w kazdym jesli trzeba przerwac wczesniej).
echo.

start "Narrator - test M1 (audio live)" cmd /k python -m runtime.sources.benchmark --db artifacts\lines_full.db --live --duration %DURATION% --output artifacts\live_benchmark.json

start "Narrator - test M7 (OCR live)" cmd /k python -m runtime.sources.ocr_benchmark --db artifacts\lines_full.db --duration %DURATION% --x %OCR_X% --y %OCR_Y% --width %OCR_WIDTH% --height %OCR_HEIGHT% --output artifacts\live_ocr.json

start "Narrator - nagranie surowe" cmd /k python -m tools.record_loopback artifacts\rozgrywka_nowa.wav --duration %DURATION%

echo Uruchomiono trzy okna rownolegle.
