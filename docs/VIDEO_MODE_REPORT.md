# Tryb wideo (MVP) - raport 2026-10-21

Lektor do filmu/anime z napisami: `python -m studio.video film.mkv --voice lektor.wav`
(GUI: "Filmy > Film z napisami"). Wynik: nowy `<film>.lektor.mkv` z dodatkową ścieżką
"Polski - lektor" (pol, AAC 192k), reszta strumieni bez rekompresji.

## Przebieg
- Napisy: wbudowane (wybór: polskie > angielskie > pierwsze tekstowe, albo `--subtitle-stream`)
  lub osobny `--subs`. Każdy format tekstowy (SRT/ASS/mov_text/VTT) idzie przez ffmpeg do SRT.
- Czyszczenie: tagi, opisy dźwięków `[...]`/`(...)`/♪, etykiety `JOHN:`, myślniki dialogowe.
- `lines.db` w `<film>.narrator/` - nowa kolumna `lines.start_ms`, `original_ms` = czas napisu
  + cisza po nim (maks. 1,5 s, nie dalej niż następny napis), sceny = przerwy > 5 s.
- Tłumaczenie: `translate_all` (Bielik/Claude); polskie napisy czytane wprost.
- Synteza: ta sama co zakładka Synteza (cache, dopasowanie tempa, zła linia nie zatrzymuje).
- Miks: kwestie bez nakładania (za długa przesuwa następną), oryginał ściszony do 0,3
  z narastaniem i wyciszaniem 150 ms, lektor -2 dB, limiter. Wszystko strumieniowo (film 2 h nie trafia do RAM-u).

## Sprawdzone naprawdę
- Klip 16 s (testsrc2 + ton + szum, 4 angielskie kwestie z SDH), MP4 (mov_text) i MKV + osobny .srt.
- Bielik przetłumaczył, OmniVoice (`lektor.wav`) przeczytał, faster-whisper (CPU) odczytał
  wszystkie 4 kwestie w sekundach 1/4/8/12 - zgodnie z napisami.
- MD5 strumienia obrazu i oryginalnego audio identyczne przed/po.
- Poziom oryginału poza lektorem = źródło (RMS 0,0304 vs 0,0305).
- `tests/test_video.py` (12): parser, wybór ścieżki, import, plan osi, obwiednia, pełne CLI
  z prawdziwym ffmpeg (ściszenie mierzone FFT: 0,3 pod lektorem, 1,0 poza nim).

## Znalezione i naprawione po drodze
- `aformat` mono→stereo dzieli przez √2: ściszenie 0,21 zamiast 0,3 i oryginał -3 dB wszędzie. Teraz `pan`.
- `alimiter` domyślnie sam wyrównuje poziom - wyłączone (`level=disabled`).

## Napisy wypalone w obraz (`--burned`, 2026-10-21)
- `studio/video/burned.py` + `winocr.ps1`: dolny pas kadru 25 kl./s -> maska "biały tekst z czarną
  obwódką" -> odcinek = jeden napis -> OCR Windows (pl) na 3 kadrach odcinka -> najczystszy odczyt.
- Polskie napisy = bez Bielika (oficjalne tłumaczenie czytane wprost). Film bez dźwięku = sam lektor.
- Wynik OCR w `<film>.narrator/burned_cues.json` - wznowienie go nie powtarza, literówki można poprawić ręcznie.
- **Dlaczego OCR Windows, nie RapidOCR:** na tym samym kadrze RapidOCR gubił ogonki ("zyja", "pokonac")
  i ciął zdania; Windows z pakietem pl: "żyją", "rozwiązać", ~13 ms/kadr (RapidOCR ~1,3 s).
- **Zmierzone** na anime z CDA (S02E01, 1080p, polskie napisy, plik BEZ dźwięku), fragment 3 min:
  - 36 kwestii, odczyt + synteza OmniVoice + mux 2 min; sam przegląd obrazu ~2 s na 30 s filmu.
  - faster-whisper na ścieżce lektora: 36 segmentów mowy na 36 kwestii, mediana startu lektora
    +0,08 s względem napisu, tekst 1:1 w większości kwestii.
  - Literówki OCR, które zostały: "zaatakowălli", "ludzia", "swoićh", "Desir-Her-r-man." (4/36).
    Wybór z 3 kadrów naprawił 5 innych ("rozv0iązanie", "Dzięku;ję", "offucierpią"...).
  - Przesunięte kwestie: 5/36, najwięcej o 0,56 s.
- Ograniczenia: tylko biały napis z ciemną obwódką (żółte/kolorowe - nie), tylko dolny pas
  (napisy u góry ekranu i tablice/szyldy pomijane), tylko Windows z pakietem językowym pl.
  Pełny odcinek 23 min nie przepuszczony (szacunek z fragmentu: ~2 min przeglądu + synteza).

## Ograniczenia
- Napisy-obrazki z Blu-ray/DVD (PGS/VobSub) - odrzucane z komunikatem; potrzebny OCR ścieżki napisów
  (inna droga niż `--burned`, nie zrobiona).
- Jeden napis = jedna kwestia; zdania rozbite na 2 napisy nie są sklejane.
- Tempo przyspiesza najwyżej 1,15x - długie polskie tłumaczenia szybkiej rozmowy przesuwają
  kolejne kwestie (raport `max_przesuniecie_ms` na końcu). Brak skracania tłumaczeń pod czas.
- `(...)` w napisach traktowane jako opis dźwięku - zwykły nawias w dialogu też znika.
- Lektor jest zawsze stereo; oryginał 5.1 jest downmiksowany do stereo w ścieżce lektora.
- Kopia `-map 0` bez strumieni danych (`-0:d`, np. timecode MP4); dla nietypowych strumieni
  wynik niesprawdzony. Nie testowano na pełnometrażowym filmie (czas, pamięć - założenia, nie pomiar).
- Folder roboczy po nazwie pliku: `film.mp4` i `film.mkv` w jednym folderze dzielą bazę.
- Whisper na GPU nie działa (brak `cublas64_12.dll` dla ctranslate2) - weryfikacja szła na CPU.
