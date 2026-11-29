# M4 — ekstraktory, 2026-09-06

Zaimplementowano M4 w zakresie opisanym poniżej. Walidacja na nagraniu rozgrywki
pozostaje odłożona decyzją właściciela. Nie rozpoczęto M5.

## Implementacja i uruchomienie

- RPG Maker MV/MZ był pierwszą implementacją. Obsługuje katalog gry oraz `www`,
  `MapXXX.json`, strony zdarzeń i `CommonEvents.json`. Łączy kontynuacje 401
  komunikatu 101, obsługuje przewijany tekst 105/405, wybory 102 i nazwę mówcy MZ.
  Zachowuje kody formatowania do późniejszej normalizacji. Modele Pydantic
  walidują strukturę zdarzeń. ID zawiera plik, zdarzenie, stronę i indeks komendy;
  jest deterministyczne, ale przesunięcie komend w aktualizacji gry zmienia ID.
  Standard MV/MZ nie definiuje dubbingu: skan audio zwraca luźne pliki, a jawna
  konwencja łączenia to ścieżka względem `audio` bez rozszerzenia równa ID tekstu.
  SE/BGM nie są automatycznie łączone z następnym komunikatem. Pluginy dubbingu,
  zaszyfrowane audio i skrypty wymagają adaptera konkretnej gry.
- Osobny `unreal3.py` obsługuje UPK i SoundNodeWave. `unreal.py` pozostaje
  szkieletem UE4, świadomie poza działającym CLI. Repak/UnrealLocres nie są
  właściwymi narzędziami dla referencyjnego Borderlands UE3 + FMOD Ex.
  Detekcja rozpoznaje katalog `CookedPC` bezpośrednio lub pod katalogiem gry.
  Eksport obejmuje `CookedPC/Packages/Audio/VO/*_WAV.upk`, z konfigurowalnym globem.
  UE Viewer uruchamiany jest przez subprocess, bez shell, z timeoutem i kontrolą
  kodu wyjścia oraz obecności OGG. Brak binarki daje czytelny FileNotFoundError.
  Checkpoint per pakiet używa SHA-256 zawartości, ścieżki narzędzia i game override;
  nie obejmuje wersji binarki, więc po jej podmianie należy wybrać nowy output.
  Marker powstaje po eksporcie; brak pliku wynikowego powoduje ponowny eksport.
- `.INT`: UTF-16 z BOM, UTF-16LE bez BOM, UTF-8 i fallback CP1252. Zachowane są
  sekcja/plik, klucz i tekst, bez interpolowania `%`. Parser czyta wartości
  cytowane, SpokenText i tablice Subtitles, składając segmenty w kolejności
  indeksów. Czasy segmentów nie trafiają do RawLine. Inne cytowane właściwości
  pozostają kandydatami bez przypisywania im kategorii dialogu.
- Unity: opcjonalne `extract-unity` (`UnityPy>=1.20,<2`), import opóźniony.
  AudioClip.samples eksportowane pod hashem zawartości; nazwa assetu jest ID.
  TextAsset obsługuje płaski JSON ID → tekst i CSV z `Key` oraz kolumną języka
  (`--language English` dla takiego eksportu I2). Natywne I2 MonoBehaviour,
  zagnieżdżone formaty i szyfrowane assety wymagają dalszego materiału/adaptera.
  Nie jest to pełny ekstraktor wszystkich systemów dialogowych Unity.
- Wwise/FMOD: adapter zewnętrznego vgmstream dla WEM/FSB/bank. Odczytuje liczbę
  strumieni, eksportuje każdy osobno, wyłącza pętle przez `-i`. ID to ścieżka
  względna bez rozszerzenia, z numerem strumienia dla banków wielostrumieniowych.
  Nie odczytuje napisów. BNK zgłasza jawny błąd wymagający demultipleksowania do
  WEM; brak parsera HIRC i mapowania event ID. Nie udajemy obsługi banków Wwise.
  Ponowne uruchomienie tego adaptera ponawia dekodowanie; checkpoint per pakiet
  zaimplementowano dla realnie sprawdzonego, dłuższego eksportu UE3.
- Generic: odpowiednik strings w Pythonie, UTF-8 oraz ASCII w UTF-16LE,
  minimalna długość i heurystyka obecności spacji/liter. ID zachowuje offset
  i kodowanie. Limit pliku 64 MiB zgłasza ostrzeżenie zamiast cicho pomijać.
  Wynik jest listą kandydatów, nie potwierdzonymi dialogami. Brak klasyfikacji LLM,
  rozpakowywania archiwów i pełnego Unicode dla UTF-16.
- Wspólne `link()` łączy tylko jednoznaczne ID (case-insensitive), odrzuca
  kolizje i nie zgaduje po kolejności. Opcjonalny WhisperLinker otrzymuje pełny
  zbiór tekstów i niepołączone klipy. `DeferredWhisperLinker` świadomie zgłasza
  NotImplementedError dopiero przy potrzebie fallbacku. Bez hooka link zwraca
  częściowy wynik; CLI zapisuje jawnie `unmatched_clips`. Nie pobiera modelu.

```powershell
python -m studio.extract --help
python -m studio.extract --game tests/fixtures/rpgmaker --extractor rpgmaker --output artifacts/m4/rpgmaker
python -m studio.extract --game "D:\Program Files (x86)\Steam\steamapps\common\BorderlandsGOTYEnhanced" --extractor unreal3 --umodel D:\ClaudeCode\umodel\umodel_64.exe --package-glob VO_Missions_Marcus_WAV.upk --output artifacts/m4/borderlands
python -m studio.extract --game D:\UnityGame --extractor unity --language English --output artifacts/m4/unity
python -m studio.extract --game D:\AudioBanks --extractor wwise_fmod --vgmstream D:\Tools\vgmstream-cli.exe --output artifacts/m4/banks
python -m studio.extract --game D:\OtherGame --extractor generic --output artifacts/m4/generic
python -m pytest -q
```

Każda działająca implementacja jest dostępna przez wspólne CLI. `--text-only`
pomija eksport audio, `--whisper` jawnie wybiera odłożony hook. Wynik `result.json`
zawiera teksty, klipy, pary i niepołączone klipy; zapis przez plik tymczasowy.
Output musi leżeć poza grą. Auto wybiera najwyższą pewność; przy remisie
obowiązuje kolejność RPG Maker, UE3, Unity, Wwise/FMOD, Generic.
Opcjonalne zależności należy instalować Pythonem >=3.11 zgodnie z pyproject.

API sprawdzono w źródłach upstream:
[UnityPy README](https://github.com/K0lb3/UnityPy/blob/master/README.md),
[vgmstream usage](https://github.com/vgmstream/vgmstream/blob/master/doc/USAGE.md).

## Prawdziwy materiał UE3

Uruchomiono ekstraktor na lokalnej instalacji Borderlands GOTY Enhanced z
`D:\ClaudeCode\umodel\umodel_64.exe`, ograniczając audio do
`VO_Missions_Marcus_WAV.upk` (9 649 836 bajtów). Wynik:

- 280 plików lokalizacji: 81 z BOM UTF-16, 199 pozostałych;
- 14 238 wyciągniętych wpisów tekstowych ze wszystkich lokalizacji INT;
- 168 wyeksportowanych klipów, wszystkie 44 100 Hz mono (sprawdzone soundfile);
- 166 jednoznacznych par tekst/audio;
- `SAL_Marcus_Live_63.ogg`: 2241 ms, powiązany przez sekcję
  `[sal_marcus_live_63 SoundNodeWave]` w `vo_missions_marcus_wav.int` i Subtitles[0];
- brak wpisów ID `SAL_Marcus_Live_6a` oraz `SAL_Marcus_Live_7a` we wszystkich
  przeszukanych plikach INT; te dwa klipy pozostały niepołączone.

Mapowanie znaleziono bez parsowania binarnych GameData/Dialog UPK. Nie analizowano
ich dalej, ponieważ lokalizacja zawiera bezpośrednie klucze. Nie sprawdzono całej
biblioteki VO ani wszystkich postaci. Nie wykonano odsłuchu ani ręcznej oceny
zgodności mowy z tekstem; liczba par oznacza zgodność ID, nie jakość transkrypcji.
Powtórne wywołanie korzystało z checkpointu. Wyniki i audio pozostają w ignorowanym
`artifacts/m4/`, nie dodano materiałów gry do repozytorium.

## Testy i ograniczenia

Fixture RPG Maker to autorski syntetyczny JSON: dwa MapXXX, CommonEvents i System.
Test tworzy mały WAV w katalogu tymczasowym i sprawdza pełny pipeline, długość,
łączenie, tekst bez audio, wybory, mówcę MZ i powtarzalność. Nie było prawdziwej gry
RPG Maker. Testy UE3 obejmują kodowania, segmenty, eksport z mockiem, checkpoint,
usunięty wynik i zmieniony pakiet. Unity i vgmstream mają wyłącznie mocki API/CLI;
nie instalowano UnityPy ani nie uruchamiano prawdziwego vgmstream. Sprawdzono też
brak narzędzia, błędny exit code, Generic z binarnym fixture, kolizje ID,
odłożony Whisper oraz CLI. Runtime nie zmieniono i nie importuje Studio.

Wymagają dalszej walidacji: rzeczywiste Unity/I2 i banki Wwise/FMOD, inne profile
UE3, zaszyfrowane zasoby, pluginy RPG Maker i jakość heurystyk Generic. Świadomie
pozostawiono UE4 oraz realny Whisper. Walidacja M0–M3 na sprzęcie/rozgrywce nadal
obowiązuje na końcu zgodnie z poprzednimi raportami.

Weryfikacja końcowa: `python -m pytest -q` — **70 passed in 30.11s**
(57 wcześniejszych + 13 M4). CLI `--help` i przebieg fixture RPG Maker działają;
`git diff --check` bez błędów. Lokalny interpreter to nadal Python 3.10,
nie potwierdzono instalacji extras na deklarowanym Pythonie >=3.11.

Git: utworzenie gałęzi `m4-extractors` oraz `git add -A` zostały zablokowane
przez Permission denied na plikach lock w `.git`. Próba commitu również nie
mogła zapisać indeksu. Zmiany pozostają nieskomitowane. W trakcie pracy pojawiła
się niezależna zmiana `docs/BRIEF.md` dotycząca referencyjnego głosu w M5;
nie jest częścią implementacji M4 i nie była przeze mnie edytowana.
