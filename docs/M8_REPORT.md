# M8 - źródła B i C, strona Python (Runtime), 2026-09-06

Implementacja przez Claude bezpośrednio (Codex nadal niedostępny - limit
konta ChatGPT, patrz `docs/M5_REPORT.md`). **To jest tylko część M8** -
strona Python/Runtime. Kod natywny (proxy DLL C++, plugin BepInEx C#) jest
świadomie odłożony - patrz sekcja "Czego NIE zrobiono" poniżej. Nie
rozpoczęto M9.

## Zakres tej sesji: dlaczego tylko Python

M8 z briefu obejmuje dwa bardzo różne rodzaje pracy:

1. **Runtime (Python)**: wykrywanie anty-cheatu, bramka bezpieczeństwa,
   nasłuch na named pipe, parsowanie zdarzeń - to jest testowalne i
   weryfikowalne w tym środowisku, tak jak M1-M7.
2. **Kod natywny (C++ proxy DLL + MinHook detours na `AK::SoundEngine::
   PostEvent`/FMOD, plugin BepInEx/Harmony w C#)**: wymaga (a) toolchaina
   MSVC/Visual Studio Build Tools i SDK MinHook, (b) prawdziwych nagłówków
   Wwise/FMOD do dokładnych sygnatur funkcji do zahaczenia, (c) prawdziwej
   gry z BepInEx do faktycznego przetestowania wstrzykiwania. Pisanie tego
   "na sucho", bez kompilatora pod ręką i bez możliwości uruchomienia w
   procesie prawdziwej gry, byłoby czystą spekulacją bez żadnej weryfikacji -
   dokładnie to, przed czym ostrzega ta sama zasada co przy XTTS/ElevenLabs
   w M5 ("nie zmyślaj że przetestowałeś"), tylko tu ryzyko błędu jest
   wyższe (kod wstrzykiwany w cudzy proces, nie offline backend TTS).
   Właściciel projektu zdecydował, że kod natywny C++/C# to praca dla
   Codexa (ma być używany właśnie do takich zadań, patrz notatka z
   2026-09-06 o preferencji narzędzia) - ta sesja robi to, co da się zrobić
   i zweryfikować w Pythonie, żeby nie marnować czasu na nieprzetestowany
   C++.

## Co zostało zaimplementowane i NAPRAWDĘ przetestowane

- **`scan_for_anticheat()`** (`runtime/sources/engine_pipe.py`) - skanuje
  katalog gry (ograniczony do `ANTICHEAT_SCAN_MAX_DEPTH=4` poziomów) pod
  kątem plików EasyAntiCheat/BattlEye/Denuvo Anti-Tamper po nazwie
  (`ANTICHEAT_FILE_NAMES`) oraz listę uruchomionych procesów (`psutil`,
  `ANTICHEAT_PROCESS_NAMES`). **VAC świadomie pominięty** - to ochrona
  po stronie serwera Steam, nie da się jej wiarygodnie wykryć lokalnie po
  plikach/procesach; zgadywanie fałszywego "bezpiecznie" byłoby gorsze niż
  przyznanie się do luki. Udokumentowane w kodzie i tutaj, zgodnie z zasadą
  "nie spekuluj o mechanikach".
- **`EnginePipeSource`** (implementuje `SyncSource`) - dwie twarde reguły
  bezpieczeństwa wyegzekwowane w kodzie, nie tylko opisane:
  1. `start()` odmawia bez `user_confirmed_offline=True` - **wyłącznie
     przez jawne potwierdzenie**, nie przez heurystykę (błędne
     "wykrycie offline" byłoby gorsze niż brak automatyzacji).
  2. `start()` odmawia, gdy `scan_for_anticheat()` cokolwiek znajdzie -
     **`EnginePipeSource.start()` nie ma żadnego parametru do obejścia
     tego sprawdzenia** (sprawdzone testem introspekcji sygnatury metody).
- **`WindowsNamedPipeListener`** - prawdziwy serwer named pipe Windows
  (`win32pipe`/`win32file`/`pywintypes`, pakiet `pywin32` - już obecny w
  środowisku jako zależność przechodnia innych modułów). Format zgodny z
  briefem: jedna linia JSON na zdarzenie (`{"event_id": "..."}`).
  `PeekNamedPipe` zamiast blokującego `ReadFile` - wątek regularnie
  sprawdza flagę stopu zamiast wisieć w nieskończoność.
- **`shared` schema**: `engine_events` (event_id -> line_id) już istniało
  od M0, nie wymagało zmian.

## Test rzeczywistego named pipe - nie mock

`test_real_windows_named_pipe_end_to_end` uruchamia **prawdziwy**
`WindowsNamedPipeListener` (nie atrapę), osobny wątek łączy się z pipe'em
jak prawdziwy klient (`win32file.CreateFile` + `WriteFile`), i sprawdza że
`EnginePipeSource` poprawnie odbiera, parsuje i mapuje zdarzenie na
`LineHit`. Uruchomiony 5x pod rząd bez pojedynczej awarii (test wątkowy -
warto to wiedzieć przy przyszłych zmianach).

**Realny wyścig znaleziony i naprawiony w trakcie**: `stop()` (wątek
wywołujący) i `finally:` w `_run()` (wątek w tle) mogą oba próbować zamknąć
ten sam uchwyt pipe'a niemal jednocześnie - drugi `CloseHandle()` na już
zamkniętym uchwycie rzucał `pywintypes.error (6, 'Nieprawidłowe dojście')`
i wywalał test. `WindowsNamedPipeListener.close()` jest teraz idempotentny
i bezpieczny przy współbieżnym wywołaniu (`Lock` + swap-and-close), nigdy
nie rzuca.

**Znane, udokumentowane ograniczenie**: `ConnectNamedPipe` (oczekiwanie na
klienta) jest synchroniczne. `stop()` przerywa je zamykając uchwyt z
innego wątku - to udokumentowany sposób na Windows, ale zostawia wąskie
okno czasowe (między `CreateNamedPipe` a `ConnectNamedPipe`) bez pełnej
gwarancji przerwania. Naprawa "od linijki" wymagałaby overlapped I/O
(`OVERLAPPED` + zdarzenie + `GetOverlappedResult`) - świadomie odłożone,
bo to realna złożoność bez realnego ryzyka w typowym użyciu (`stop()`
wołane po dłuższym działaniu źródła, nie milisekundy po `start()`).

## Testy

`python -m pytest -q` -> **154/154 przechodzi** (140 z M0-M7 + 14 nowych).

## Czego NIE zrobiono - świadomie odłożone dla Codexa/człowieka

- **`native/` katalog wciąż pusty.** Proxy DLL (`version.dll`/`dinput8.dll`)
  + MinHook detour na `AK::SoundEngine::PostEvent` (Wwise) i
  `FMOD_Studio_EventInstance_start`/`FMOD_System_playSound` (FMOD) - **nie
  napisane**. Wymaga: MSVC toolchain, MinHook SDK, prawdziwych nagłówków
  Wwise/FMOD, testu wstrzyknięcia w rzeczywisty proces gry.
- **Plugin BepInEx + Harmony (C#) dla Unity** - **nie napisany**. Wymaga
  BepInEx SDK, prawdziwej gry Unity do testu.
- **UE4SS (Unreal) i SKSE/F4SE (Bethesda)** - nie dotknięte, dalej za M8.
- **Mapowanie event ID -> `line_id`** w tabeli `engine_events` zakłada, że
  ktoś już to zbudował offline (Studio) - budowa tego mapowania z `.bnk`
  (Wwise) / archiwów FMOD nie jest częścią tej sesji, tylko odczyt gotowej
  tabeli w runtime.
- Detekcja VAC - patrz wyżej, świadomy brak, nie fałszywe "bezpiecznie".

## Do zrobienia na koniec (wymaga człowieka LUB Codexa z toolchainem C++/C#)

- Napisać i skompilować proxy DLL + hooki MinHook (Codex - lepszy w C++
  wg właściciela projektu).
- Napisać plugin BepInEx/Harmony (C#).
- Przetestować end-to-end na prawdziwej grze z realnym anty-cheatem
  OBECNYM (sprawdzić, że `scan_for_anticheat()` faktycznie blokuje) i
  NIEOBECNYM (sprawdzić, że źródło faktycznie łapie zdarzenia z gry).
- Rozważyć wiarygodną metodę wykrywania VAC zamiast pomijania go
  całkowicie - jeśli taka w ogóle istnieje.
- UI z jawnym, świadomym potwierdzeniem (`user_confirmed_offline`) -
  to już jest wymagane przez kod, ale sam ekran/dialog UI nie istnieje
  (GUI Runtime to dopiero M9).

Odłożona walidacja (M1-M7) i native code (M8) razem tworzą listę do
przeglądu na koniec. Dalszy zakres (M9 - GUI Studio, packaging) ustala
człowiek.
