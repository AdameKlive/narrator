# M5 - synteza, 2026-09-06

Implementacja przez Codex (gpt-6-astra), pod nadzorem Claude. Sesja Codexa
**urwała się w trakcie pracy** - trafił na limit użycia konta ChatGPT
("You've hit your usage limit... try again at 9:56 PM") tuż przed napisaniem
własnego podsumowania. Kod na dysku jest kompletny i wszystkie testy
przechodzą, ale Codex nie zdążył sam opisać swojej pracy - ten raport pisze
Claude na podstawie przeglądu kodu i weryfikacji po fakcie. Formalna
walidacja na prawdziwym nagraniu rozgrywki nadal odłożona (decyzja
właściciela, patrz M1-M4). Nie rozpoczęto M6.

## Co zostało zaimplementowane

- **`studio/synthesize/piper.py`** - backend Piper (`PiperBackend`), CPU,
  domyślny. **Naprawdę przetestowany end-to-end** przez Claude po fakcie:
  Codex nie mógł zainstalować `piper-tts` z PyPI w swoim sandboxie
  (`WinError 10061`, proxy blokuje ruch wychodzący - to nowa obserwacja,
  wcześniejsze milestony nie ujawniły tego bo instalacje robił Claude po
  sesji, nie w trakcie niej). Claude doinstalował `piper-tts` i pobrał
  polski głos `pl_PL-gosia-medium` z Hugging Face
  (`rhasspy/piper-voices`, 63 MB, `.models/piper/` - poza gitem) - z tym
  test `test_real_piper_end_to_end` faktycznie syntetyzuje polskie zdanie
  i produkuje sensowne audio (WAV mono, 0.5-30s, niezerowa amplituda),
  potem cache'uje przez `AudioCache` do Opusa.
- **`studio/synthesize/xtts.py`** - `XTTSBackend`, dokładnie tryb "klon
  głosu z pliku referencyjnego" opisany w `docs/BRIEF.md` sekcja 6.4:
  `voice.voice_id` to ścieżka do WAV z głosem (referencyjny, nie nazwa
  gotowego głosu). Wymaga lokalnych plików modelu XTTS-v2
  (`config.json`/`model.pth`/`vocab.json`) i `coqui-tts`+PyTorch -
  **NIE pobrane ani nie uruchomione** (kilka GB, poza rozsądnym zakresem
  tej sesji). Kod jest kompletny i sprawny logicznie (rzuca jasne błędy przy
  braku plików modelu/CUDA), przetestowany testami jednostkowymi z mockiem
  silnika, ale rzeczywista jakość klonowania głosu **nie jest
  zweryfikowana**.
- **`studio/synthesize/elevenlabs.py`** - `ElevenLabsBackend`, wywołanie
  HTTP do prawdziwego API ElevenLabs, ale **nigdy nie wywołane naprawdę**
  (brak klucza, płatne). Szacowanie kosztu przed startem wymaga jawnego
  potwierdzenia (stała `ELEVENLABS_USD_PER_1000_CHARS = "0.30"` w
  `shared/constants.py`, oznaczona w komentarzu jako orientacyjna - **do
  zweryfikowania w prawdziwym cenniku ElevenLabs przed pierwszym użyciem**).
  Testy na mocku HTTP.
- **`shared/synthesis.py`** (`AudioCache`) - cache content-addressed,
  reużywa `audio_content_hash()` z `shared/pack.py` (M0), teraz z
  opcjonalnym `parameters` (np. hash plików modelu XTTS - żeby zmiana
  modelu unieważniała cache). Zapisuje wynik jako Opus, aktualizuje
  `lines.qa_flags`/`duration_ms`/`audio_hash` w `lines.db`.
- **`runtime/live_synth.py`** - tryb LIVE (sekcja 8: "linia bez gotowego
  audio -> Piper generuje w locie i dopisuje do cache"). Zaimplementowane
  jako osobny moduł w `runtime/`, korzysta z Pipera bezpośrednio (nie przez
  `studio/synthesize/`) - zachowuje regułę "runtime nie importuje z
  studio". Zintegrowane z `runtime/playback.py`.
- Normalizacja głośności/post-processing: nowe stałe `SYNTHESIS_TRUE_PEAK_DB`,
  `SYNTHESIS_LOUDNESS_RANGE` w `shared/constants.py` (do `TARGET_LOUDNESS_LUFS`
  z M0). Dopasowanie tempa nadal przez `runtime/tempo.py` z M3, reużyte.

## Stan testów

`python -m pytest -q` -> **92/92 przechodzi** (po doinstalowaniu
`piper-tts` i pobraniu modelu przez Claude; przed tym Codex zostawił ten
jeden test jako `skip` z jawnym powodem, zgodnie z zasadą "nie zmyślaj że
przetestowałeś"). Brak mojibake w nowych plikach.

## Do zrobienia na koniec (wymaga człowieka) - dopisane do listy z M2-M4

- XTTS-v2/F5-TTS: pobrać prawdziwy model, przetestować klonowanie na
  realnym pliku referencyjnym (własny głos albo głos lektora za zgodą),
  ocenić jakość słuchem - to jest kluczowa ścieżka dla "VoiceDrop-style"
  trybu i **nie jest jeszcze zweryfikowana wcale**, tylko zaimplementowana.
- ElevenLabs: zweryfikować aktualny cennik (stała w `constants.py` jest
  orientacyjna), przetestować z prawdziwym kluczem na małej próbce przed
  użyciem na 30 tys. linii.
- Piper: przesłuchać jakość głosu `pl_PL-gosia-medium` - test sprawdza tylko
  że audio istnieje i ma sensowną amplitudę/długość, nie ocenia brzmienia.
- Sandbox Codexa blokuje ruch sieciowy wychodzący (nie tylko zapis do
  `.git`) - każda przyszła sesja wymagająca `pip install`/pobrania modelu
  będzie wymagać tego samego kroku po stronie Claude, jak w M1/M2/M5.

Odłożona walidacja nie blokuje przeglądu implementacji. Dalszy zakres po
M5 (M6 - tłumaczenie) ustala człowiek.
