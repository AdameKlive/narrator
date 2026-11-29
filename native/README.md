# Native: źródła B i C

Proxy C++ x64 i własny harness są skompilowane i sprawdzone end-to-end na Windows.
Plugin C# jest szkieletem **bez kompilacji i testu**: brak SDK .NET.
Nie uruchamiano żadnej gry ani nie kopiowano DLL do instalacji Steam.
Szczegóły: [M8_NATIVE_REPORT.md](../docs/M8_NATIVE_REPORT.md).

## Budowanie i test C++

Z katalogu repo w PowerShell:

```powershell
cmd /d /c native\build.cmd
if ($LASTEXITCODE -ne 0) { throw 'Kompilacja nie powiodła się' }
python native/harness/test_e2e.py
```

Wymagane: Windows x64, MSVC Build Tools 2022, Windows SDK, CMake z MASM/NMake,
Python z zależnościami repo i `pywin32`. Skrypt wywołuje `vcvarsall.bat x64`.
MinHook 1.3.4 jest dołączony jako źródła MIT; kompilacja nie wymaga pobierania.
Wyniki w ignorowanym `native/build/`: `version.dll`, `narrator_harness.exe`, PDB.

Test uruchamia wyłącznie ten EXE. Loader Windows pobiera `version.dll` obok EXE
przez tablicę importów; harness sprawdza rzeczywistą ścieżkę DLL. Eksportowane
atrapy mają ABI Wwise/FMOD, a detoury zakłada prawdziwy MinHook.
Sprawdzane są oryginalne argumenty, wyniki i efekty uboczne, odbiór 7 JSON-ów,
mapowanie na 7 `LineHit`, kolejność, metadane i działanie przy nieobecnym serwerze.
Sukces: trzy komunikaty `PASS`, kod procesu 0. Skrypt sam ustawia środowisko,
tworzy bazę tymczasową i potwierdza offline wyłącznie dla własnego harnessu.
Skan anty-cheata Runtime pozostaje aktywny.

Fixture nadaje dostęp do pipe'a SID bieżącej sesji logowania. Jest to konieczne
pod restricted tokenem sandboxa: domyślny DACL odmawiał zapisu (błąd 5).
Zastępuje wyłącznie argument zabezpieczeń prawdziwego `CreateNamedPipe`, bez
atrap transportu, parsera i bazy. Budzi również oczekujący `ConnectNamedPipe`
przy sprzątaniu po awarii EXE. Produkcyjny Python nie został zmieniony.

## Kontrakt i konfiguracja

Klient otwiera `\\.\pipe\narrator-engine-{game_id}` przez `CreateFileW`.
Każda wiadomość to UTF-8 bez BOM, jedno pole tekstowe i LF:

```json
{"event_id": "4471"}
```

Stałe są ręcznie zgodne z `shared/constants.py`; ID musi istnieć w `engine_events`.
Nie są przesyłane wskaźniki ani dodatkowe pola z tekstem dialogu.

| Zmienna procesu | Znaczenie |
|---|---|
| `NARRATOR_GAME_ID` | Wymagana, 1–511 znaków ASCII: litery, cyfry, `_`, `-`; brak wyłącza hooki i klienta |
| `NARRATOR_WWISE_MODULE` | Nazwa już załadowanego modułu; pusta oznacza EXE |
| `NARRATOR_WWISE_EXPORT` | Dokładny eksport liczbowego `PostEvent`; brak wyłącza ten hook |
| `NARRATOR_FMOD_STUDIO_MODULE` | Moduł z eksportami Studio; pusta oznacza EXE |
| `NARRATOR_FMOD_CORE_MODULE` | Moduł z eksportami Core; pusta oznacza EXE |

Harness używa `NARRATOR_WWISE_EXPORT=HarnessPostEvent`, modułem docelowym jest EXE.
Dla prawdziwego Wwise potrzebny jest adapter tytułu i weryfikacja ABI. Przy
statycznym linkowaniu `PostEvent` często nie jest eksportowany. Nie skanujemy
pamięci ani nie zgadujemy offsetów i dekorowanych nazw. Moduły załadowane później
są wyszukiwane ponownie; ich wyładowywanie przy aktywnych hookach jest nieobsługiwane.

* Wwise: liczbowy `PostEvent`, 8 argumentów, ID jako dziesiętny `uint32_t`.
* FMOD Studio: `FMOD_Studio_EventInstance_Start` → `GetDescription` →
  `EventDescription_GetPath`, ID `event:/...`. Brak ścieżki, np. danych strings bank,
  powoduje pominięcie emisji, bez pomijania oryginalnego wywołania.
* FMOD Core: `FMOD_System_PlaySound` → `FMOD_Sound_GetName`, ID jako nazwa dźwięku.
  Nazwa nie musi być unikalna i wymaga mapowania per tytuł; to nie GUID Studio
  ani indeks subsound. `FMOD_LOWMEM` może uniemożliwić odczyt nazwy.

Publiczne eksporty C FMOD mają wielkie litery `Start`/`PlaySound`.
`proxy/abi.h` zawiera minimalne deklaracje ABI, bez kopiowania SDK.

## Cykl życia i ograniczenia

`DllMain` uruchamia wątek; MinHook i pipe działają poza blokadą loadera.
Eksporty Windows są rozwiązywane leniwie z absolutnej ścieżki
`GetSystemDirectoryW()\version.dll`. Thunki MASM zachowują ABI x64 i argumenty
na stosie. Dostępne są wszystkie 17 nazw i ordynałów systemowego `version.dll`.

Hook odkłada ID do kolejki (256 wpisów, ID poniżej 1024 bajtów) i wywołuje
oryginalną funkcję. Wątek używa overlapped `WriteFile`, limitu 200 ms i pollingu
10 ms. Próbuje łączyć się ponownie. Zajęta blokada, pełna kolejka albo brak Runtime
oznacza utratę zdarzenia; nie ma potwierdzeń ani odtwarzania starych dialogów po
powrocie serwera. Po częściowym zapisie nie ponawia fragmentów wiadomości.
Obecny Runtime kończy sesję po rozłączeniu; nowy klient wymaga restartu źródła.

Proxy jest przypięte do końca procesu. `NarratorStatus` zwraca maskę hooków:
Wwise=1, Studio=2, Core=4. `NarratorStop` służy do kontrolowanego zakończenia:
wywołać z jednego wątku **po zatrzymaniu wszystkich wywołań audio**, poza `DllMain`.
Wyłącza własne hooki i czeka na klienta maksymalnie 5 s. Nie obsługuje restartu,
hot unload ani współdzielenia cyklu inicjalizacji tej samej kopii MinHook.
Przy zakończeniu EXE bez `NarratorStop` zasoby odzyskuje Windows.

Skan anty-cheata i zgoda offline pozostają w Runtime. Brak serwera zapobiega
odbiorowi, ale **nie usuwa hooków z procesu**.

## BepInEx / Harmony — szkielet

`bepinex_plugin/` celuje w BepInEx 5 / Unity Mono i `netstandard2.0`, nie w IL2CPP.
Patch postfix na fikcyjnym `ExampleSubtitleComponent.ShowSubtitle` wysyła pierwszy
argument jako `event_id`. Klient ma kolejkę, escaping JSON, UTF-8 bez BOM,
ograniczone czasy połączenia/zapisu i sprzątanie. `GameId` domyślnie pusty,
`EmitExample=false`.

Po instalacji SDK .NET i dostarczeniu zgodnych bibliotek referencyjnych:

```powershell
dotnet build native/bepinex_plugin/Narrator.Subtitles.csproj -c Release `
  -p:BepInExCore=D:\TestUnity\BepInEx\core `
  -p:UnityManaged=D:\TestUnity\TestUnity_Data\Managed
```

To instrukcja przyszłej kompilacji, **nie wynik sesji**. Nie instalowano SDK
ani nie pobierano referencji z gier użytkownika. Pierwszy test: własna aplikacja
Unity, fikcyjny komponent i prawdziwy listener. Potem adapter konkretnego tytułu.
Nie używać proxy i pluginu jednocześnie dla tej samej nazwy pipe'a: serwer obsługuje
jednego klienta. UE4SS i SKSE/F4SE pozostają poza zakresem.

## Dokumentacja ABI

* [Wwise 2024.1.5: AkSoundEngine.h](https://www.audiokinetic.com/en/public-library/2024.1.5_8803/?id=AkSoundEngine.h&source=SDK)
* [FMOD EventInstance](https://www.fmod.com/docs/2.03/api/studio-api-eventinstance.html),
  [EventDescription](https://www.fmod.com/docs/2.03/api/studio-api-eventdescription.html),
  [System](https://www.fmod.com/docs/2.03/api/core-api-system.html),
  [Sound](https://www.fmod.com/docs/2.03/api/core-api-sound.html)
* [MinHook 1.3.4](https://github.com/TsudaKageyu/MinHook/tree/v1.3.4),
  [MIT](vendor/minhook/LICENSE.txt), [pochodzenie](vendor/MINHOOK.md)
* [BepInEx 5](https://docs.bepinex.dev/articles/dev_guide/plugin_tutorial/2_plugin_start.html),
  [Harmony](https://harmony.pardeike.net/api/HarmonyLib.HarmonyPatch.html)
