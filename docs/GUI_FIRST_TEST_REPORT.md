# GUI ↔ runtime, pierwszy test - 2026-09-09

Wg `docs/CLAUDE_GUI_FIRST_TEST_HANDOFF.md`. M1 (praca równoległa) nietknięte.

## Zmiany
- Nowa zakładka **"Test w grze"** w Studio (`studio/ui/runtime_test_tab.py`):
  pack, proces gry, wybór wyjścia WASAPI (`runtime/device_list.py`), kontrola
  packa przed Start (`shared/pack.py::check_pack`), próbka audio
  (`runtime/sample_play.py`), Start/Stop `runtime.playback` w osobnym procesie.
- Logi INFO w `runtime/playback.py` = log trafień/odtworzeń w GUI.
- **Bug (prawdziwy, złapany na żywo)**: CTRL_BREAK_EVENT na Windows to
  SIGBREAK, nie SIGINT - bez handlera proces ginął natychmiast, pomijając
  przywrócenie głośności. Naprawione (`signal.signal(SIGBREAK, ...)`).

## Testy - naprawdę wykonane
- 217/218 testów (pominięty tylko znany zawieszający się named-pipe test).
- Realne uruchomienie `runtime.playback` (prawdziwe WASAPI): START→GOTOWE→
  CTRL_BREAK→ZAKOŃCZONO, kod 0. To złapało powyższego buga.
- Realna lista 12 urządzeń WASAPI tej maszyny.
- `check_pack()` na `artifacts/` (prawdziwa baza) - poprawnie odrzucona jako
  pack niegotowy (zrzut wysłany na czacie).

## Otwarte
Brak gotowego voice packa z audio (`lines_full.db` ma 3995 linii, 0 syntezy).
Właściwy test z grą wymaga usera - patrz instrukcja w czacie.
