# M8 — native B/C, 2026-09-07

## Wynik

Zbudowano `native/build/version.dll` i `native/build/narrator_harness.exe`.
**Prawdziwy test end-to-end przeszedł 5 kolejnych razy** na końcowej wersji:
loader Windows → proxy → MinHook → atrapy ABI Wwise/FMOD → named pipe →
`WindowsNamedPipeListener` → `EnginePipeSource` → SQLite → 7 `LineHit`.
Każdy przebieg obejmował też osobny EXE bez serwera pipe'a i zakończył się kodem 0.
Nie uruchamiano, nie hookowano i nie modyfikowano żadnej gry użytkownika.

C# jest dostarczonym **szkieletem bez kompilacji i testu**, nie ukończonym pluginem
zweryfikowanym w Unity. Produkcyjny Python i jego reguły bezpieczeństwa są bez zmian.

## Rzeczywiście sprawdzone narzędzia

* Istnieje wskazany `vcvarsall.bat`; `x64` konfiguruje kompilację.
* MSVC C/C++ 19.44.35227, MASM 14.44.35227, Windows SDK 10.0.22621.0, CMake/NMake.
* Build `RelWithDebInfo`, C++17, proxy z `/W4`, harness z `/Od` i `noinline`,
  by detoury trafiały rzeczywiste ciała atrap. Bez prawdziwych SDK audio.
* `dotnet --list-sdks` zwrócił pusty wynik. `dotnet build
  native/bepinex_plugin/Narrator.Subtitles.csproj` zgłosił **No .NET SDKs were found**.
  Nie instalowano SDK ani referencji BepInEx/Unity w tej sesji.
* MinHook pobrany z oficjalnego repo, tag 1.3.4,
  commit `c3fcafdc10146beb5919319d0683e44e3c30d537`; źródła i licencje vendored.
  Po usunięciu niesprawnego proxy z konfiguracji pojedynczego polecenia Git
  i użyciu backendu TLS OpenSSL pobranie się powiodło.

Pozostałe komunikaty kompilacji: brak `vswhere.exe` w PATH skryptu producenta
(środowisko mimo tego działa), ostrzeżenie CMake o starym minimum upstreamowego
MinHook i zamierzone przesłonięcie `/O2` przez `/Od` w harnessie. Końcowy kod proxy
nie zgłaszał ostrzeżeń C++ `/W4`.

## Co implementuje proxy

* 17 nazw eksportów i zgodne ordynały `version.dll`, ustalone przez `dumpbin`
  na lokalnej systemowej DLL. Leniwe `LoadLibraryW` z absolutnej ścieżki System32,
  thunki MASM x64 zachowujące argumenty rejestrowe i stos. Obejmuje również
  `GetFileVersionInfoByHandle`; nie zgadujemy jego niepublicznej sygnatury.
* `DllMain` uruchamia wątek bez czekania. Inicjalizacja MinHook i I/O odbywają się
  **poza loader lock** — celowe odstępstwo od dosłownego wykonywania tych operacji
  wewnątrz `DllMain`, konieczne dla poprawnego cyklu życia Windows DLL.
* Trzy detoury: liczbowy Wwise `PostEvent` (8 argumentów), FMOD Studio
  `EventInstance_Start`, FMOD Core `System_PlaySound`. Oryginały przez trampoliny.
* FMOD nie dostarcza ID bezpośrednio w argumentach: Studio pobiera opis i ścieżkę
  eventu, Core nazwę Sound. Nie wysyła adresów obiektów jako rzekomych ID.
* Jedna linia UTF-8 `{"event_id": "..."}\n`, właściwa nazwa pipe'a, klient
  `CreateFileW`/`WriteFile`. Escaping cudzysłowu, backslasha i znaków sterujących.
* Ograniczona kolejka, nieblokujące odkładanie ID, overlapped zapis z timeoutem,
  ponowne próby połączenia. Brak serwera/pełna kolejka oznaczają utratę zdarzenia.
  Nie ma potwierdzeń ani replay; to transport best effort.
* Konfiguracja modułów i eksportu Wwise przez środowisko, brak skanowania pamięci
  i zgadywania adresów. Pusty `NARRATOR_GAME_ID` pozostawia tylko forwarding.
* Przypięcie proxy na czas życia procesu i jawne testowe `NarratorStop`, wymagające
  wcześniejszego zatrzymania wszystkich wywołań audio. Brak hot unload/restartu.

## Testy i obserwacje

Polecenia odtworzenia są w [native/README.md](../native/README.md).
Pięć końcowych przebiegów `python native/harness/test_e2e.py` sprawdziło:

1. Automatyczne ładowanie DLL obok własnego EXE przez importy, z kontrolą ścieżki.
2. Obecność wszystkich 17 nazw i ordynałów. Rzeczywiste porównanie wyniku
   `GetFileVersionInfoSizeW`, `GetFileVersionInfoW`, `GetFileVersionInfoExW`
   z oryginalną DLL i wywołanie `VerQueryValueW`. `InfoExW` sprawdza także piąty
   argument na stosie. **Nie wywoływano wszystkich 17 funkcji**.
3. Aktywność wszystkich 3 detourów i zachowanie argumentów/wyników oryginałów,
   w tym 64-bitowego game object ID i wyjściowego wskaźnika FMOD channel.
4. Wwise ID: `4471`, `9002`, `4294967295`; dwie ścieżki FMOD Studio, w tym test
   cudzysłowu/backslasha/LF; dwie nazwy Sound `voice_001.wav`, `voice_002.wav`.
5. Dokładnie 7 JSON-ów, właściwa kolejność i pola, 7 `LineHit` o ID 1–7,
   `source=engine_pipe`, długości 1234 ms, speaker `Harness`.
6. Nieobecny Runtime nie zmienia wyników atrap i nie zawiesza zakończenia EXE.

Dodatkowo `python -m pytest tests/test_engine_pipe.py -q -k
'not real_windows_named_pipe'` → **13 passed, 1 deselected**.
Nie raportujemy pełnego zestawu repo jako uruchomionego.

### Sandbox i rzeczywiste ograniczenie listenera

Pierwsze połączenie klienta zostało odrzucone przez Windows: `ERROR_ACCESS_DENIED`.
Procesy działają z restricted tokenem; domyślny deskryptor pipe'a nie dopuszczał
zapisu takim tokenem. Także istniejący test `test_real_windows_named_pipe_end_to_end`
w tym środowisku nie zakończył się; przerwano własny proces testowy.

Rozwiązanie wyłącznie w fixture: jawny DACL przyznający dostęp SID bieżącej sesji
logowania. Wrapper nadal wywołuje prawdziwe `CreateNamedPipe`; wszystkie odczyty,
parsowanie, mapowanie i skan anty-cheata pozostają rzeczywiste. To **test z jawnym
ACL fixture**, nie dowód działania domyślnego ACL pod każdym tokenem Windows.
Nie przyznawano dostępu `Everyone`, nie zmieniano zabezpieczeń produkcyjnego Runtime.

Podczas nieudanego połączenia potwierdzono też blokowanie `CloseHandle` w
`WindowsNamedPipeListener.close()` przy oczekującym synchronicznym `ConnectNamedPipe`.
Zrzut stosów pokazał obie operacje zablokowane w różnych wątkach. W tej sesji
problem wystąpił po wielu sekundach oczekiwania, więc wcześniejszy raport M8
opisujący tylko wąskie okno wyścigu jest zbyt optymistyczny. Fixture budzi serwer
połączeniem pomocniczym przed zamknięciem na ścieżce błędu. Produkcyjną naprawę
przez overlapped connect/cancel pozostawiono poza zakresem nadajnika.

## Aktualizacja 2026-09-08 (Claude, noc) - pierwsza próba realnej kompilacji C#

Zainstalowano naprawdę .NET SDK 8.0.424 (wcześniej był tylko runtime, kompilacja
niemożliwa) i pobrano realne binaria **BepInEx 5.4.23.5** (GitHub release, MIT,
`BepInEx.dll`+`0Harmony.dll`) do `references/BepInEx/core/`. `dotnet build`:
**BepInEx/Harmony rozwiązują się poprawnie** - żadnego błędu dotyczącego tych
dwóch zestawów, co potwierdza że użycie ich API w `Plugin.cs` (atrybuty, klasy
bazowe, wzorzec Harmony postfix) jest syntaktycznie poprawne względem prawdziwych
binariów, nie tylko szkicu.

**Jedyny pozostały blokujący błąd**: `CS0012 - typ MonoBehaviour zdefiniowany w
nieprzywoływanym zestawie UnityEngine` - `BaseUnityPlugin` z BepInEx dziedziczy
z `UnityEngine.MonoBehaviour`, więc kompilator wymaga realnego `UnityEngine.dll`
nawet mimo że kod nigdy nie odwołuje się jawnie do `UnityEngine` (brak `using
UnityEngine`). Sprawdzono bibliotekę Steam użytkownika (REPO, Beat Saber, Heroes
of Might and Magic Olden Era i inne) - **żadna nie ma zwykłego `Managed/
UnityEngine.dll`**, bo współczesne gry Unity w tej bibliotece używają backendu
**IL2CPP** (kod natywny, brak osobnych zarządzanych DLL silnika). Nie pobrano
żadnego `UnityEngine.dll` z internetu - nieznane pochodzenie/licencja takiego
pliku to realne ryzyko, nie tylko formalność. Prawdziwe dokończenie tego testu
wymaga jednego z: (a) gry Unity z backendem Mono w bibliotece właściciela, (b)
Il2CppDumper na grze IL2CPP (generuje DummyDll ze stubami, legalne dla własnych
zakupionych gier), (c) Unity Editor zainstalowany lokalnie (ma pełne DLL silnika
w `Editor/Data/Managed`).

**Aktualizacja tej samej nocy - opcja (b) faktycznie wypróbowana**: pobrano
Il2CppDumper 6.7.46 (GitHub, otwarte źródło) i uruchomiono na "Heroes of Might
and Magic Olden Era" (IL2CPP, własna gra z biblioteki Steam właściciela) -
`GameAssembly.dll`+`global-metadata.dat` → 90+ plików DummyDll, w tym
`UnityEngine.dll`+`UnityEngine.CoreModule.dll` realnych rozmiarów. Po
odrzuceniu skopiowanych `mscorlib.dll`/`System*.dll` z dumpa (kolidowały z
prawdziwym `netstandard.library` SDK, CS0433) liczba błędów kompilacji spadła
z 17 do dokładnie 4 - wszystkie to ten sam `CS7069` na `MonoBehaviour`.
**Przyczyna zidentyfikowana precyzyjnie**: wygenerowany `UnityEngine.dll`
(fasada, 2KB) przekierowuje (type forward) `MonoBehaviour` do zestawu
`Il2CppDummyDll` - ale ten plik ma tylko **5 typów** (zweryfikowane
`Assembly.GetTypes()`), `MonoBehaviour` wśród nich brak. To błąd/ograniczenie
generowania dumpa dla TEGO konkretnego tytułu/wersji Unity (Il2CppDumper nie
zawsze poprawnie odtwarza pełny łańcuch przekierowań typów bazowych silnika),
nie coś do naprawienia przez dobór parametrów kompilacji. Zmieniono
`Narrator.Subtitles.csproj`, żeby referencjonował CAŁY folder `references/
Managed/*.dll` (nie dwa nazwane pliki) - to jest realna, ogólna poprawka
przydatna dla przyszłych prób z innym/pełniejszym dumpem, zachowana mimo że
nie rozwiązała tego konkretnego przypadku.

**Aktualizacja - Il2CppInterop też wypróbowany, przyczyna znaleziona
precyzyjnie na poziomie metadanych**: pobrano i uruchomiono Il2CppInterop CLI
1.5.3 (dedykowane narzędzie modderskie, następca UnhollowerBaseLib, używane
przez BepInEx 6 IL2CPP) na tym samym dumpie - wygenerował osobny, kompletniejszy
zestaw assembly. Napisano mały inspektor metadanych (`System.Reflection.Metadata`,
realny kod C#, nie zgadywanie) i **potwierdzono źródło problemu wprost z tabel
IL**: `MonoBehaviour` jest zdefiniowany naprawdę i bezpośrednio w
`UnityEngine.CoreModule.dll` (potwierdzone: `TypeDefinition`, nie
`ExportedType`), ale wygenerowana fasada `UnityEngine.dll` (2KB, ma być tylko
przekierowaniem – tak działały starsze Unity przed rozbiciem na moduły) **nie
ma żadnego wpisu przekierowania na `MonoBehaviour`** (`ExportedTypes` tej
fasady nie zawiera tego typu wcale). Realny `BepInEx.dll` (skompilowany przez
zespół BepInEx przeciw prawdziwym assembly Unity) oczekuje znaleźć ten typ
przez assembly nazwane dosłownie "UnityEngine" - dokładnie tego wpisu
przekierowania brakuje w obu wypróbowanych generatorach dummy DLL dla tej
konkretnej gry/wersji Unity. Próba obejścia przez podmianę pliku (fizyczne
skopiowanie zawartości CoreModule pod nazwą `UnityEngine.dll`) nie zadziałała -
tożsamość assembly w manifeście MSIL (nie nazwa pliku) nadal mówi
"UnityEngine.CoreModule", więc referencja się nie zgadza (`CS0012` zamiast
`CS7069`, ale dalej blokujące).

**Następny krok, jasno zdefiniowany**: dopisać ręcznie brakujący wpis
przekierowania typu (`ExportedType`/`TypeForwardedTo`) dla `MonoBehaviour` (i
prawdopodobnie kilku innych podobnie rozdzielonych typów jak `Component`,
`Object`) do fasady `UnityEngine.dll` przez edycję IL (np. `AsmResolver` -
biblioteka już obecna jako zależność Il2CppInterop, albo `Mono.Cecil`). To
precyzyjnie zlokalizowany, mechaniczny fix na poziomie bajtkodu - dobre
zadanie dla Codexa (silny w C#/manipulacji assembly), nie zgadywanie.

## Czego nie zweryfikowano

* C#: kompilacja BepInEx/Harmony **zweryfikowana** (patrz wyżej), ale nie
  UnityEngine (brakuje realnych DLL silnika - patrz wyżej), nie wykonanie
  Harmony, sesja Unity, ani test managed pipe. Kod zawiera BepInEx 5
  `BaseUnityPlugin`, fikcyjny cel postfixu, klienta pipe, konfigurację i
  sprzątanie.
* Brak realnego SDK i procesu Wwise/FMOD. Harness potwierdza zadeklarowane ABI
  Windows x64; nie potwierdza ABI każdej wersji silnika i każdego wariantu linkowania.
* Brak adaptera konkretnej gry, offsetów dla statycznego Wwise i mapowania banków.
  FMOD Studio potrzebuje dostępnej ścieżki; nazwa Core może być nieunikalna.
* Nie testowano x86, IL2CPP, wyładowywania modułów docelowych, współbieżnego
  wywoływania audio przy `NarratorStop`, przeciążenia kolejki, wolnego odbiorcy,
  reconnect po restarcie Runtime ani każdego eksportu version jako wywołania.
* Nie mierzono latencji pod obciążeniem. Polling 10 ms nie oznacza latencji 0 ms.
* Proxy i plugin mają być alternatywnymi klientami: Python przyjmuje jednego.

## Następny krok — wyłącznie człowiek przy klawiaturze

1. Właściciel projektu najpierw buduje i testuje C# we własnej aplikacji Unity,
   weryfikuje wybrane wersje BepInEx/Harmony i odbiór przez Runtime.
2. Programista adaptera ustala architekturę, ABI, dokładny moduł/eksport oraz
   stabilne mapowanie `event_id` konkretnego tytułu. Brak eksportu Wwise oznacza
   brak obsługi tym adapterem, nie zachętę do zgadywania adresów.
3. Przed testem gry: człowiek wybiera dozwoloną instalację testową offline,
   sprawdza zasady modowania i ochrony tytułu. Zachowuje backup i plan usunięcia
   proxy/pluginu. Nie nadpisuje istniejącego `version.dll` innego moda.
4. Runtime uruchamiany po jawnym potwierdzeniu offline i rzeczywistym skanie.
   Wykryty anty-cheat oznacza rezygnację z ładowania proxy/pluginu, bez obchodzenia
   blokady. Nie uruchamiać hooka w chronionym procesie w celu „sprawdzenia blokady”.
   Negatywny test ochrony wykonywać na fixture plików/procesów przed ładowaniem DLL.
5. Uwzględnić lukę detekcji VAC opisaną w M8; brak wykrytych sygnatur nie jest
   dowodem braku ochrony. Zablokować tryby sieciowe i nie zmieniać trybu w sesji.
6. Człowiek wykonuje krótki scenariusz z kilkoma znanymi dialogami, porównuje ID,
   `LineHit`, odtwarzanie i stabilność. Kończy grę przed usunięciem DLL.
   Dalsze testy odporności transportu i naprawa cancel listenera poprzedzają wydanie.

W tej sesji wykonano tylko własne programy testowe. Pliki gier Steam pozostały nietknięte.

## Aktualizacja 2026-09-08 (Codex) - forwarder naprawiony, build nadal zablokowany

Dodano powtarzalne narzędzie .NET 8 w
`native/bepinex_plugin/tools/TypeForwardFix/` z bezpośrednimi referencjami
AsmResolver. Rzeczywista lokalizacja bibliotek to
`D:\ClaudeCode\narrator_tools\il2cppinterop` (bez podkatalogu `net6.0`).
Projekt pluginu wyklucza teraz `tools/**/*.cs` ze swoich źródeł.
Narzędzie sprawdza tożsamości assembly, definicję typu, konflikty eksportów,
weryfikuje zapis i zachowuje kopię oryginalnej fasady. Powtórne uruchomienie
potwierdziło idempotencję: „Already correct; no file written”.

W lokalnym, ignorowanym przez git `references/Managed/UnityEngine.dll`
dodano dokładnie jeden `ExportedType` z flagą `Forwarder`:
`UnityEngine.MonoBehaviour` -> `UnityEngine.CoreModule, Version=0.0.0.0,
Culture=neutral, PublicKeyToken=null`. Tożsamość celu odczytano z manifestu
CoreModule, nie przyjęto jej na podstawie nazwy pliku. AsmResolver ponownie
odczytał zapisany plik i potwierdził eksport oraz tożsamość jego celu.

**Nie uzyskano udanej kompilacji pluginu.** Początkowe 4 błędy CS7069
na MonoBehaviour zniknęły. Po naprawie pozostały 4 błędy CS0012 w Plugin.cs
(linie 8, 9, 12, 13): wymagany typ `Il2CppObjectBase` z assembly
`Il2CppInterop.Runtime, Version=0.0.0.0, Culture=neutral, PublicKeyToken=null`.
Nie pojawiło się żądanie kolejnych forwarderów Component/Behaviour/Object/Transform.
Wyszukiwanie plików w `D:\ClaudeCode`, `D:\Narrator` i
`C:\Users\Adam\.nuget` nie znalazło Il2CppInterop.Runtime ani źródła
Il2CppObjectBase. Nie tworzono atrap tej zależności ani nie podmieniano dumpa.
Dalsza kompilacja wymaga dostarczenia zgodnego runtime lub osobnego wyboru
zgodnego zestawu referencji; jej wyniku nie można obecnie potwierdzić.

Dowody (pełne logi):

- [Przed naprawą, --no-restore](M8_CSHARP_BUILD_INITIAL_2026-09-08.log).
- [Po naprawie, --no-restore](M8_CSHARP_BUILD_AFTER_FIX_2026-09-08.log).
- [Końcowy build -v:normal](M8_CSHARP_BUILD_2026-09-08.log), kod wyjścia 1,
  1 ostrzeżenie MSB3277 i 4 błędy. Uruchomiony z lokalnym RestoreSources
  oraz NuGetAudit=false, aby restore nie korzystał z sieci.

Narzędzie naprawcze skompilowało się i wykonało poprawnie na SDK 8.0.424.
W tej wersji AsmResolver TypeAttributes jest w Metadata.Tables (bez .Rows);
po skorygowaniu importu API działa. Nie testowano pluginu w Unity,
Harmony ani managed pipe. Nie używano sieci, nie dotykano instalacji gier,
nie tworzono commita. Wcześniejsze opisy braku kompilacji pozostają historią;
niniejsza sekcja opisuje końcowy stan tej próby.

## Aktualizacja 2026-09-08 (Claude) - KOMPILACJA PRZESZŁA, pierwszy raz w historii projektu

Codex trafił na dokładnie brakujący element: `Il2CppInterop.Runtime.dll`
(zawiera `Il2CppObjectBase`) nie był pobrany w tej sesji - istnieje jako
**osobny** pakiet release Il2CppInterop (`Il2CppInterop.Runtime.1.5.3.zip`),
którego Claude wcześniej nie ściągnął razem z CLI/Generator. Pobrany teraz
(GitHub release, ta sama wersja 1.5.3, MIT), skopiowany do
`D:\ClaudeCode\narrator_tools\il2cppinterop\` (uzupełnia zestaw dla Codexa
na przyszłość) oraz do `native/bepinex_plugin/references/Managed/`.

```
dotnet build native/bepinex_plugin/Narrator.Subtitles.csproj -v:normal
...
Ostrzeżenia: 10
Liczba błędów: 0
Kompilacja powiodła się.
```

Wszystkie 10 ostrzeżeń to `MSB3277` (konflikty wersji referencji - normalne
przy mieszaniu wygenerowanych IL2CPP interop assembly z netstandard.library,
nieszkodliwe). Wynikowy `obj/Debug/netstandard2.0/Narrator.Subtitles.dll`
(10KB) powstał naprawdę - pełny log: `M8_CSHARP_BUILD_SUCCESS_2026-09-08.log`.

**To pierwsza udana kompilacja tego kodu C# w historii projektu** - od
"czysty szkic, nigdy nie kompilowany" (raport z 2026-09-07) do zielonego
build w ciągu jednej nocy, przez współpracę Claude (SDK, BepInEx, Il2CppDumper,
Il2CppInterop, diagnoza IL) i Codex (narzędzie TypeForwardFix, naprawa
forwardera). Wciąż PRAWDZIWE ograniczenia, nie zmienione tą aktualizacją:
kod nigdy nie uruchomił się w prawdziwym Unity/Harmony/pipe, referencje to
wygenerowane wrappery jednej konkretnej gry (Heroes of Might and Magic Olden
Era) nie zweryfikowane pod kątem zgodności z docelowym tytułem, `native/README.md`
sekcja "Następny krok - wyłącznie człowiek przy klawiaturze" (wyżej) nadal
w całości obowiązuje przed jakimkolwiek testem na prawdziwej grze.