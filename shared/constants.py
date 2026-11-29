"""Stałe globalne projektu. Żadnych magic numbers w logice - wszystko tutaj."""

# --- Odcisk akustyczny (źródło A) ---
FINGERPRINT_SAMPLE_RATE_HZ = 16_000
FINGERPRINT_CHANNELS = 1
FINGERPRINT_WINDOW_S = 12.0         # ile z początku każdej kwestii indeksujemy offline
# UWAGA: 52,8% klipów w realnym korpusie (Borderlands) trwa >2s, bo extract/unreal3.py
# skleja kolejne linie Subtitles[] jednej sekcji w JEDEN RawLine (patrz M1_LIVE_VALIDATION.md).
# Sztywne 2s (dawna wartość) w ogóle nie indeksowały drugiej/trzeciej wypowiedzi w takim
# klipie - żaden strojenie algorytmu tego nie naprawi, bo landmarków tam po prostu nie ma.
# 12s łapie 95,8% klipów w całości (tylko 168/3995 nadal ucięte) za ~1,77x większy indeks.
FINGERPRINT_MIN_RELIABLE_CLIP_S = 0.7  # poniżej tego dopasowanie jest niepewne (sekcja 3, "Pułapki")

# Warianty "zahartowane" indeksowane obok czystego oryginału - gra potrafi
# odtwarzać tę samą kwestię wyraźnie ciszej i z podniesionym szumem tła (np.
# postać mówiąca "telepatycznie"/przez implant zamiast wprost - potwierdzone
# pomiarem widma na Borderlands: nagranie w grze ciszej o 7-15dB niemal w
# całym paśmie + podniesiony szum, NIE klasyczny wąski filtr radiowy - patrz
# docs/M1_LIVE_VALIDATION.md). Zamiast zgadywać efekt KONKRETNEJ gry (każda
# gra ma inny), indeksujemy kilka wariantów głośności/szumu razem - żeby
# trafić w typowe przypadki bez ręcznego strojenia per tytuł. Parami (gain,
# noise), nie iloczynem kartezjańskim - to "drabina" rosnącego zniekształcenia,
# nie wszystkie kombinacje (16 wariantów rozdęłoby indeks tak jak wcześniejszy
# crash, patrz FP_MAX_HASH_OCCURRENCES).
FP_AUGMENT_LEVELS: tuple[tuple[float, float], ...] = (
    (0.0, 0.0), (-6.0, 0.01), (-10.0, 0.02), (-15.0, 0.03),
)
FP_AUGMENT_SEED = 20260908

# Runtime - dopasowywanie na żywo
LIVE_BUFFER_S = 1.5
LIVE_MATCH_INTERVAL_MS = 100

# Tylko eksperyment offline spójności czasowej; nie zmienia runtime.
FP_TEMPORAL_EXPERIMENT_WINDOWS = (2, 3, 4)
FP_TEMPORAL_EXPERIMENT_RADIUS_S = 3.0
FP_TEMPORAL_EXPERIMENT_NOISE_S = 7.5
FP_TEMPORAL_EXPERIMENT_CACHE_HASHES = 16384
FP_TEMPORAL_EXPERIMENT_SQL_CACHE_KIB = 65536
FP_TEMPORAL_EXPERIMENT_EXCLUDED_LINE_IDS = (758,)  # potwierdzony błąd ground truth

# Kryterium wyjścia M1 (sekcja 10)
M1_TARGET_HIT_RATE = 0.95
M1_TARGET_FALSE_POSITIVE_RATE = 0.01
M1_TARGET_MAX_SIGNAL_MS = 400

# --- Tempo lektora względem oryginału ---
TEMPO_MIN_RATIO = 0.9
TEMPO_MAX_RATIO = 1.15

# --- Audio wyjściowe ---
TARGET_LOUDNESS_LUFS = -16.0
PACK_AUDIO_FORMAT = "opus"
PACK_AUDIO_SAMPLE_RATE_HZ = 24_000
PACK_AUDIO_CHANNELS = 1
PACK_CHECK_SAMPLE_SIZE = 50  # ile plików audio faktycznie sprawdzić na dysku przy check_pack

# --- Runtime: ducking ---
DUCKING_FADE_S = 0.2

# --- Runtime: arbiter / hotkeys ---
LINE_DEDUP_WINDOW_S = 3.0
HOTKEY_DEBOUNCE_MS = 250

# --- Cele wydajnościowe runtime (sekcja 8) ---
RUNTIME_TARGET_RAM_MB = 150
RUNTIME_TARGET_CPU_PERCENT = 5
RUNTIME_TARGET_STARTUP_S = 2

# --- Preset ---
PRESET_SCHEMA_VERSION = 1

# --- Baza danych ---
DB_SCHEMA_VERSION = 3  # v3 (2026-09-09): dodano lines.source_ref (klucz dla gier bez audio)

# M1: landmarki, pomiar i checkpointy (sekcja 3).
MS_PER_SECOND = 1000
FP_FFT_SIZE = 512
FP_HOP_SIZE = 128
FP_PEAK_FREQ_RADIUS = 5
FP_PEAK_TIME_RADIUS = 3
FP_PEAK_RELATIVE_FLOOR = 0.015
FP_MIN_FREQ_BIN = 3
FP_FANOUT = 6
FP_MIN_PAIR_FRAMES = 2
FP_MAX_PAIR_FRAMES = 30
FP_OFFSET_BIN_MS = 24
FP_MIN_VOTES = 6
FP_SHORT_MIN_VOTES = 12
FP_MIN_MARGIN = 2
FP_MIN_CONFIDENCE = 0.03
FP_SQL_BATCH = 500
FP_INDEX_LOAD_BATCH = 20000
FP_INDEX_CACHE_VERSION = 1
# Audyt ground truth: niezależna korelacja przebiegu, wyłącznie offline.
ALIGN_SAMPLE_RATE_HZ = 4000
ALIGN_PADDING_S = 5.0
ALIGN_MIN_NCC = 0.3
ALIGN_MIN_ENERGY = 1e-8
REPLAY_PROGRESS_S = 30
# Jawnie włączana weryfikacja przebiegu; progi eksperymentalne, nie kalibracja FPR.
FP_VERIFY_WINDOW_S = 0.4
FP_VERIFY_TOP_K = 5
FP_VERIFY_MIN_NCC = 0.6
FP_VERIFY_NCC_MARGIN = 0.15
FP_VERIFY_MIN_OVERLAP_S = 0.2
FP_VERIFY_TOLERANCE_MS = 24
FP_VERIFY_CACHE_BYTES = 32 * 1024 * 1024
LIVE_ONSET_TOLERANCE_MS = 96
DIAGNOSTIC_HITS_DIRNAME = "diagnostyka_trafien"  # okna dźwięku rozpoznań (--save-hits)
# Hashe pojawiające się w więcej niż tylu wierszach fingerprints są usuwane z
# indeksu po zbudowaniu ("stop words" audio-fingerprintingu, Shazam-style) -
# na pełnym korpusie Borderlands (13M wierszy) 5,4% hashy (>100 wystąpień)
# odpowiadało za 52% CAŁEGO indeksu i pojedyncze zapytanie okna potrafiło
# zwrócić ~975 tys. wierszy (6+ sekund, ~24x wolniej niż czas rzeczywisty -
# realny crash bufora WASAPI na żywo). Te hashe są zbyt generyczne (wspólne
# formanty/bas w wielu różnych kwestiach), nie niosą sygnału rozróżniającego.
FP_MAX_HASH_OCCURRENCES = 100
STUDIO_CHECKPOINT_ITEMS = 20
FP_ALGORITHM_VERSION = "landmark-stft-v3-augmented"
MEASUREMENT_STEP_MS = 100
MEASUREMENT_WINDOW_MS = 1500
MEASUREMENT_SEED = 42
MEASUREMENT_NOISE_SNR_DB = (20, 10, 0)
MEASUREMENT_SIGNAL_MS = (200, 400, 700, 1500)
FIXTURE_MIN_DURATION_S = 1200
FIXTURE_MAX_DURATION_S = 1800
RECORD_BLOCK_FRAMES = 4096
FP_AUDIO_EXTENSIONS = (".ogg", ".wav", ".flac", ".opus")
MEASUREMENT_FIXTURE_COUNT = 24
MEASUREMENT_DB_POWER_DIVISOR = 20

# M2: przechwytywanie i telemetria.
LIVE_CAPTURE_BLOCK_MS = 20
LIVE_CAPTURE_QUEUE_BLOCKS = 10
LIVE_EVENT_QUEUE_SIZE = 64
LIVE_POLL_S = 0.1
LIVE_STOP_TIMEOUT_S = 5.0
FEEDBACK_TAIL_S = 0.2
BENCHMARK_DURATION_S = 10.0
PERCENT_SCALE = 100
BENCHMARK_P95 = 95

# M3: odtwarzanie i sterowanie.
PLAYER_QUEUE_MIN = 1
# User (2026-09-11): "daj kolejkowanie tekstu tak do 20 audio" - realny bug:
# runtime.playback nie ustawiał queue_size w ogóle, więc Player używał
# domyślnego PLAYER_QUEUE_MIN=1 (tylko 1 oczekująca kwestia - kolejne
# NADPISYWAŁY najstarszą, cicho, bez odtworzenia, przy szybko napływających
# trafieniach OCR z historii dialogu).
PLAYER_QUEUE_MAX = 20
PLAYER_BLOCK_FRAMES = 480
# Głośność lektora, zmienialna w locie (user, 2026-09-11) - mnożnik amplitudy,
# aplikowany per blok audio, więc zmiana słychać natychmiast, nawet w trakcie
# trwania jednej kwestii, nie dopiero od następnej.
PLAYER_VOLUME_MIN = 0.0
PLAYER_VOLUME_MAX = 2.0
PLAYER_VOLUME_DEFAULT = 1.0
PLAYER_VOLUME_STEP = 0.1  # skrót Ctrl+Alt+strzałka góra/dół
# Tempo lektora ustawiane przez gracza (user 2026-10-28, punkt 2 po analizie GameReadera) -
# mnożnik NAD tempem z syntezy (TEMPO_MIN/MAX_RATIO zostają dla M5), więc ma własny zakres.
PLAYER_SPEED_MIN = 0.8
PLAYER_SPEED_MAX = 1.5
PLAYER_SPEED_DEFAULT = 1.0
PLAYER_SPEED_STEP = 0.1
# Nadrabianie zaległości: każda czekająca kwestia dokłada krok tempa, aż do limitu
# (nigdy wolniej niż tempo gracza). 1,3 brzmi jeszcze naturalnie.
PLAYER_CATCHUP_MAX = 1.3
PLAYER_CATCHUP_STEP = 0.1
PLAYER_CATCHUP_MIN_PENDING = 2  # jedna czekająca kwestia to norma - rozciąganie słychać bardziej niż czekanie
# Dźwięki potwierdzenia skrótów - generowane w kodzie, ciche i krótkie.
TONE_SAMPLE_RATE_HZ = 24000
TONE_DURATION_MS = 70
TONE_GAP_MS = 25
TONE_LEVEL = 0.12
# Krótki fade-in/fade-out na starcie/końcu każdej kwestii (declick) - user
# 2026-09-11: "płynne przejścia między jednym audio a drugim". Wystarczająco
# krótki, żeby nie ściąć słyszalnie początku/końca wypowiedzi.
PLAYER_FADE_MS = 20
# Górny limit suwaka w GUI - wyżej i fade zacznie ucinać słyszalny fragment
# krótkich kwestii (fade jest i tak przycinany do połowy długości klipu).
PLAYER_FADE_MS_MAX = 300

# Nakładka AR (2026-09-12) - ile sekund tłumaczenie zostaje na ekranie, jeśli
# nie nadejdzie kolejna kwestia. LineHit nie niesie "koniec kwestii", więc bez
# limitu nakładka zostałaby przyklejona do ostatniego tłumaczenia na zawsze.
# User: "znikanie daj do ustawienia przez gracza" - konfigurowalne w GUI.
# Limit podniesiony (user: "przy novelkach ten czas może być nawet dłuższy") -
# visual novele/RPG Maker trzymają tekst na ekranie bez limitu czasowego,
# dopóki gracz sam nie kliknie dalej.
OVERLAY_DISPLAY_S = 6.0
OVERLAY_DISPLAY_S_MAX = 300.0
ARBITER_SIMULTANEOUS_S = 0.03
DUCKING_LEVEL = 0.25
DUCKING_FADE_STEPS = 10
TEMPO_WSOLA_WINDOW_MS = 30.0  # okno sklejania mowy, ~2 okresy najniższego głosu
TEMPO_WSOLA_TOLERANCE_MS = 10.0  # jak daleko szukamy pasującej fali
TEMPO_WSOLA_MIN_WEIGHT = 1e-3
M3_STOP_HOTKEY = "ctrl+alt+s"
M3_QUIT_HOTKEY = "ctrl+alt+q"
# Sterowanie w grze (user 2026-10-28) - akcja -> domyślny skrót; zmienialne w GUI.
M3_CONTROL_HOTKEYS = {
    'volume_up': "ctrl+alt+up", 'volume_down': "ctrl+alt+down",
    'speed_up': "ctrl+alt+right", 'speed_down': "ctrl+alt+left",
    'repeat': "ctrl+alt+r", 'mute': "ctrl+alt+p",
}
M3_SOURCE_PRIORITY = 1

# M4: ekstrakcja i formaty zdarzeń RPG Maker.
EXTRACT_CONFIDENT = 1.0
EXTRACT_ABSENT = 0.0
EXTRACT_GENERIC_CONFIDENCE = 0.1
EXTRACT_TOOL_TIMEOUT_S = 300
# Bloodborne (2026-11-06): języki w msg/, FMG z dialogami i banki angielskich głosów.
EXTRACT_FROMSOFT_ENGLISH = "engus"
EXTRACT_FROMSOFT_POLISH = "polpl"
EXTRACT_FROMSOFT_TALK_FMG = 1
EXTRACT_FROMSOFT_VOICE_SUFFIX = "_eng.fsb"
EXTRACT_MIN_STRING = 6
EXTRACT_MAX_BINARY_BYTES = 64 * 1024 * 1024
RPG_SHOW_TEXT = 101
RPG_TEXT_LINE = 401
RPG_CHOICES = 102
RPG_SCROLL_TEXT = 105
RPG_SCROLL_LINE = 405
RPG_SPEAKER_INDEX = 4
EXTRACT_AUDIO_EXTENSIONS = (".wav", ".ogg", ".flac", ".opus", ".mp3", ".m4a")
EXTRACT_BANK_EXTENSIONS = (".wem", ".fsb", ".bank", ".bnk")
# UE3 + Wwise (Borderlands 2): język z .int -> folder językowych paczek .pck w CookedPCConsole.
EXTRACT_WWISE_LANGUAGE_DIRS = {"INT": "English(US)", "DEU": "German", "FRA": "French(France)",
                               "ITA": "Italian", "ESN": "Spanish(Spain)", "JPN": "Japanese"}
# Ile .wem na jedno wywołanie vgmstream - ~6 tys. osobnych procesów to minuty samego startu.
EXTRACT_VGMSTREAM_BATCH = 64
# Początek .wem czytany w poszukiwaniu etykiet cue - w BL2 kończą się przed ~200. bajtem.
EXTRACT_WEM_HEAD_BYTES = 4096
# UE3: polska lokalizacja gry (oficjalna albo spolszczenie) - Localization/POL/*.pol.
EXTRACT_UE3_POLISH_DIR = "POL"
# Spolszczenie BL2 (2019) nie ma polskich liter w pliku: używa znaków Latin-1, którym
# podmieniona czcionka gry rysuje polskie glify ("wyjaôniÿ" = "wyjaśnię"). Ustalone na
# prawdziwych plikach 2026-10-23: każdy z 18 znaków stoi wyłącznie w miejscu polskiej litery.
EXTRACT_UE3_POLISH_FONT_REMAP = {
    "ý": "ą", "ê": "ć", "ÿ": "ę", "ú": "ł", "ù": "ń", "ô": "ś", "õ": "ź", "ö": "ż",
    "Ý": "Ą", "Ü": "Ć", "Û": "Ę", "Ú": "Ł", "Ù": "Ń", "Ô": "Ś", "Õ": "Ź", "Ö": "Ż",
}

# M5: synteza i wersjonowany post-processing. Silniki od 2026-10-23: OmniVoice,
# VoxCPM2 (lokalne, z próbką głosu) i ElevenLabs (chmura); Piper/XTTS/Chatterbox
# usunięte po ślepym teście (patrz pamięć project_narrator_tts_silniki).
DEFAULT_VOICE = r"D:\Narrator\glosy\lektor.wav"  # próbka głosu lektora (własny/za zgodą)
# Folder głosów: każde nagranie wrzucone tutaj samo pojawia się na liście głosów
# (shared/voice_library.py, user 2026-10-23). Poza gitem - osobiste próbki.
VOICES_DIR = r"D:\Narrator\glosy"
VOICE_EXTENSIONS = (".wav", ".mp3", ".flac", ".ogg", ".m4a")
SYNTHESIS_VERSION = "m5-dialog-budget-v2"
SYNTHESIS_TIMEOUT_S = 120
SYNTHESIS_TRUE_PEAK_DB = -1.0
SYNTHESIS_LOUDNESS_RANGE = 11.0
SYNTHESIS_OPUS_BITRATE = "48k"
SYNTHESIS_DIGEST_CACHE_SIZE = 128
PCM_SAMPLE_BYTES = 2
SYNTHESIS_LANGUAGE = "pl"  # OmniVoice (language), ElevenLabs (language_code)
# OmniVoice (k2-fsa) - wybrany lektor po odsłuchu 2026-10-06 (Codex, porównanie
# z XTTS/Chatterbox). Ustawienia jak w zwycięskim teście: fp16, 32 kroki.
OMNIVOICE_MODEL_DIR = r"D:\TTs\omnivoice"
OMNIVOICE_NUM_STEP = 32
# Model zaleca 3-10 s referencji; dłuższa spowalnia i psuje klonowanie.
# Tniemy na granicy zdania z transkrypcji, nie w pół słowa.
OMNIVOICE_REFERENCE_MAX_S = 12.0
OMNIVOICE_ASR_MODEL = "small"  # faster-whisper, CPU int8 - jak w teście Codexa
# VoxCPM2 (OpenBMB) - remis z OmniVoice w ślepym teście 2026-10-13. Ustawienia
# jak w teście: BF16, cfg 2.0, 10 kroków. max_len w tokenach audio - limit
# chroniący przed zapętleniem, z zapasem na najdłuższe kwestie gry.
VOXCPM_MODEL_DIR = r"D:\TTs\voxcpm2"
VOXCPM_CFG_VALUE = 2.0
VOXCPM_INFERENCE_TIMESTEPS = 10
VOXCPM_MAX_LEN = 2000
ELEVENLABS_MODEL = "eleven_multilingual_v2"
ELEVENLABS_URL = "https://api.elevenlabs.io/v1/text-to-speech/"
# USD/1000 znaków; orientacyjna, do zweryfikowania w cenniku ElevenLabs.
ELEVENLABS_USD_PER_1000_CHARS = "0.30"
ELEVENLABS_BILLING_UNIT = 1000

# M6: tłumaczenie - sceny, glosariusz, karty postaci, QA, checkpointing.
SCENE_MIN_LINES = 10
SCENE_MAX_LINES = 30
# Ile POPRZEDNICH linii tej samej sceny dołączyć jako kontekst przy tłumaczeniu
# jednej linii - user (2026-09-12, po pełnym przejściu gry): "gubiło
# wątek/osobę" - każda linia tłumaczy się dziś kompletnie osobno (patrz
# ollama_backend.py, real przyczyna trzymania jednego wywołania HTTP na linię),
# więc zaimki/forma osobowa (on/ona, zrobił/zrobiła) nie mają z czego się
# domyślić. Tylko ORYGINALNY tekst (nie tłumaczenie) - żeby nie wymuszać
# kolejności między równoległymi wątkami tłumaczenia.
TRANSLATE_CONTEXT_LINES = 3
TRANSLATE_CHECKPOINT_SCENES = 5
TRANSLATE_RETRY_ATTEMPTS = 3
TRANSLATE_RETRY_BACKOFF_S = 2.0
TRANSLATE_PROGRESS_PREVIEW_CHARS = 60  # CLI: ile znaków tłumaczenia pokazać w linii postępu
# Orientacyjne tempo czytania lektora po polsku - do limitu znaków z original_ms.
LEKTOR_CHARS_PER_SECOND = 15.0
QA_FLAG_PLACEHOLDER = "qa:placeholder"
QA_FLAG_NUMBER = "qa:number"
QA_FLAG_GLOSSARY = "qa:glossary"
QA_FLAG_LENGTH = "qa:length"
QA_FLAG_EMPTY = "qa:empty"
QA_FLAG_RATIO = "qa:ratio"  # tłumaczenie nieproporcjonalnie dłuższe niż oryginał
QA_FLAG_UNTRANSLATED = "qa:untranslated"  # model trzy razy oddał oryginał (zwykle imię/okrzyk)
# QA_FLAG_LENGTH liczy się tylko gdy original_ms jest znane (jest audio do
# dopasowania) - gry bez dubbingu (--text-only) nigdy go nie mają, więc bez
# tego progu halucynacje (Bielik "odpowiada" na krótki tekst zamiast go
# tłumaczyć - real przypadek 2026-09-09, "Continue the series: 2, 6, 12..."
# -> Bielik ROZWIĄZAŁ zagadkę zamiast przetłumaczyć polecenie) przechodziły
# bez flagi. Prosty próg: >40 znaków I >3x długość źródła.
QA_RATIO_MIN_CHARS = 40
QA_RATIO_MAX_MULTIPLIER = 3.0
# Wzorce placeholderów do zachowania dosłownie w tłumaczeniu (sekcja 6.2/6.3).
PLACEHOLDER_PATTERNS = (
    r"\{[^{}]*\}",       # {PLAYER}, {0}
    r"%[sdif]",          # %s %d %i %f
    r"<[^<>]*>",         # <color=...>, <bold>
    r"\[[^\[\]]*\]",     # [KEY]
)
ANTHROPIC_TRANSLATE_MODEL = "claude-sonnet-5"
OLLAMA_DEFAULT_MODEL = "SpeakLeash/bielik-11b-v3.0-instruct:Q4_K_M"  # M6: 2,7s/linia, jakość ~= Q6_K (docs/M6_REPORT.md)
OLLAMA_DEFAULT_URL = "http://localhost:11434"
TRANSLATE_MIN_CHARS_FOR_CUT = 40  # krótszego tekstu nie ratujemy cięciem na znaczniku - to zwykle wywód
TRANSLATE_HTTP_TIMEOUT_S = 120
# Zmierzone 2026-09-09 (RTX 3080, ten sam model): sekwencyjnie ~2,3s/linia,
# 4 równoległe zapytania do `ollama serve` -> ~1,0s/linia efektywnie (serwer
# sam obsługuje kilka generacji naraz, VRAM starcza - 8,3/10,2GB zajęte przy
# 1 zapytaniu). Wyżej nie testowane - 4 to bezpieczny margines VRAM.
OLLAMA_PARALLEL_REQUESTS = 4

# M7: OCR - fallback dla gier bez dubbingu (sekcja 8, koniec). Implementuj dopiero po M6.
OCR_CAPTURE_INTERVAL_MS = 200
# Frakcja zmienionych pikseli (0-1) wymagana, żeby w ogóle odpalić OCR na nowej klatce.
OCR_DIFF_THRESHOLD = 0.01
# Ile kolejnych identycznych odczytów OCR uznajemy tekst za "ustabilizowany"
# (tryb typewriter - dopóki napis się dopisuje, nie emitujemy trafienia).
OCR_STABILITY_FRAMES = 2
OCR_NGRAM_SIZE = 3
OCR_CANDIDATE_TOP_K = 5
# rapidfuzz.fuzz score 0-100 - minimum żeby uznać dopasowanie.
OCR_MATCH_THRESHOLD = 70.0
OCR_MIN_TEXT_LENGTH = 3
OCR_CONFIDENCE_MIN = 0.5
# Próg jasności (0-255) dzielący "jasny tekst na ciemnym tle" od reszty klatki.
OCR_BRIGHTNESS_THRESHOLD = 180
# Ile ostatnio wyemitowanych bloków tekstu pamiętamy, żeby nie odtwarzać ich
# drugi raz, gdy gra pokazuje historię kilku kwestii naraz w jednym regionie
# (real bug 2026-09-11, Gas Station Case - patrz komentarz w OcrSource._run).
OCR_EMITTED_HISTORY = 20
# Przerwa pionowa między dwoma boxami RapidOCR, poniżej której traktujemy je
# jako zawinięty tekst TEJ SAMEJ kwestii (sklejamy), nie dwie osobne kwestie -
# wyrażona jako wielokrotność wysokości poprzedniej linii, nie w pikselach
# (różne gry/rozdzielczości mają różną wielkość czcionki). Real bug 2026-09-11:
# bez tego długa, zawinięta kwestia grała jako 2 osobne, niespójne audio.
OCR_LINE_WRAP_GAP_RATIO = 1.5

# M8: źródła B/C - hook silnika audio / mod silnika. Twarde reguły bezpieczeństwa,
# sekcja 4/5 briefu - domyślnie wyłączone, blokada anty-cheatu BEZ opcji obejścia.
# VAC celowo pominięty - to ochrona po stronie serwera Steam, nie da się jej
# wiarygodnie wykryć lokalnie po plikach/procesach (nie zgaduj, sekcja "nie
# spekuluj o mechanikach") - dopisać dopiero po znalezieniu wiarygodnej metody.
ANTICHEAT_PROCESS_NAMES = (
    "easyanticheat.exe", "easyanticheat_launcher.exe", "eac_launcher.exe",
    "beservice.exe", "bedaisy.exe", "battleye.exe",
)
ANTICHEAT_FILE_NAMES = (
    "easyanticheat.exe", "easyanticheat_launcher.exe",
    "easyanticheat_x64.dll", "easyanticheat_x86.dll",
    "beservice.exe", "bedaisy.sys", "battleye.dll",
    "denuvo64.dll", "denuvo32.dll", "denuvoletsplay.dll",
)
ANTICHEAT_SCAN_MAX_DEPTH = 4
PIPE_NAME_TEMPLATE = r"\\.\pipe\narrator-engine-{game_id}"
PIPE_BUFFER_SIZE = 65536
# Mody gier (UE4SS dla UE4/5, PythonSDK dla Borderlands 2/TPS, 2026-10-28) - jeden wspólny
# pipe, bo mod nie zna nazwy paczki; ta sama nazwa jest wpisana w plikach modów w mods/.
MOD_PIPE_GAME_ID = "mod"
MOD_FOLDER_NAME = "Narrator_PL"
# Znacznik w dźwięku gry (shared/marker.py). Pasmo ponad mową, ton co 150 Hz, żeby krótkie okno
# je rozdzieliło. Poziom ~-34 dBFS: ma być ledwo słyszalny, a przebić się przez grę.
MARKER_BASE_HZ = 16500.0
MARKER_SPACING_HZ = 150.0
MARKER_SYNC_A_HZ = 16200.0
MARKER_SYNC_B_HZ = 19050.0
MARKER_SYMBOL_MS = 25.0
MARKER_REPEATS = 2
MARKER_LEVEL = 0.02
MARKER_HOPS_PER_SYMBOL = 5
MARKER_MIN_RATIO = 5.0  # ile razy ton musi przewyższać medianę zestawu
MARKER_MIN_LEVEL = 2e-5  # amplituda względna w oknie: odcina ciszę z szumem kwantyzacji
MARKER_REPEAT_GUARD_S = 1.0  # druga kopia ramki nie jest nową kwestią
MARKER_SOURCE_PRIORITY = 3
MOD_SOURCE_PRIORITY = 2  # dokładniejszy niż odcisk - wygrywa przy równoczesnym trafieniu
# User 2026-11-06: "naciśnij W aby chodzić" i całe inventory w lektorze - poza dialogami
# mod czyta tylko to, co jest treścią do przeczytania: notatki i napisy na ścianach.
MOD_READABLE_REF_PREFIXES = ("LoreInfo/", "ST_UI_ArtLoc/")
# Krótki tekst z dowolnego widgetu to zwykle przycisk ("Yes", "Continue"), nawet jeśli
# taka sama kwestia jest w dialogach - poniżej tej długości wierzymy tylko napisom.
MOD_SETTEXT_MIN_CHARS = 40

# M9: GUI Studio - cienka nakładka na CLI (sekcja 6, 11), edytor korekty (sekcja 6.3).
GUI_WINDOW_TITLE = "Narrator Studio"
GUI_REVIEW_PAGE_SIZE = 200
PRESET_FILE_FILTER = "Presety (*.json)"

# GUI: zakładka pierwszego testu runtime.playback (docs/CLAUDE_GUI_FIRST_TEST_HANDOFF.md)
GUI_RUNTIME_STOP_GRACE_MS = round(LIVE_STOP_TIMEOUT_S * MS_PER_SECOND)
GUI_RUNTIME_LOG_MAX_BLOCKS = 2000  # limit rosnącego logu procesu, żeby GUI nie spuchło na długim teście

REFERENCE_CACHE_VERSION = 1

# Zapas rozpoznania podczas przygotowania dialogów; krótkie kwestie (M1/M5).
DIALOG_START_RESERVE_MS = 300
DIALOG_START_RESERVE_FRACTION = 0.10

# Tryb wideo (studio.video): lektor na film/anime z napisów - czasy z napisów,
# bez rozpoznawania. Oryginał ściszony pod lektorem (klasyczny polski lektor).
VIDEO_DUCK_LEVEL = 0.3            # ~-10 dB oryginału pod lektorem
VIDEO_DUCK_FADE_MS = 150          # zjazd/powrót głośności oryginału
VIDEO_DUCK_HOLD_MS = 250          # oryginał wraca dopiero chwilę po końcu kwestii
VIDEO_LEKTOR_GAIN_DB = -2.0       # lektor jest znormalizowany do TARGET_LOUDNESS_LUFS
VIDEO_ENVELOPE_RATE_HZ = 1000     # obwiednia ściszania - ffmpeg sam ją podniesie do 48 kHz
VIDEO_MIX_SAMPLE_RATE_HZ = 48_000
VIDEO_MIX_LIMIT = 0.95            # limiter na sumie oryginał + lektor (bez przesterowania)
VIDEO_TRACK_CODEC = "aac"
VIDEO_TRACK_BITRATE = "192k"
VIDEO_TRACK_TITLE = "Polski - lektor"
VIDEO_TRACK_LANGUAGE = "pol"
# Kwestia może zająć ciszę po swoim napisie, ale nie więcej niż tyle - inaczej
# lektor "wjeżdża" w następną scenę opóźniony względem obrazu.
VIDEO_SLOT_EXTEND_MS = 1500
VIDEO_MIN_SLOT_MS = 600
VIDEO_LINE_GAP_MS = 120           # minimalna przerwa między kwestiami lektora
VIDEO_SCENE_GAP_MS = 5000         # dłuższa cisza w napisach = nowa scena dla tłumacza
VIDEO_POLISH_DIACRITIC_SHARE = 0.15  # udział kwestii z ąćęłńóśźż -> napisy już po polsku
VIDEO_POLISH_LANGUAGE_TAGS = ("pol", "pl", "polish")
VIDEO_PREFERRED_LANGUAGE_TAGS = ("eng", "en", "english")
# Napisy-obrazki (Blu-ray/DVD) - wymagają OCR, poza MVP trybu wideo.
VIDEO_BITMAP_SUBTITLE_CODECS = ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub")
# MP4 trzyma napisy jako mov_text, którego Matroska nie przyjmie - zamiana na SRT.
VIDEO_SUBTITLE_TO_SRT_CODECS = ("mov_text",)
VIDEO_FFMPEG_TIMEOUT_S = 6 * 3600
# Napisy wypalone w obraz (studio/video/burned.py) - OCR Windows, offline przed seansem.
VIDEO_BURNED_SCAN_FPS = 25          # dokładność czasu ~0,04 s
VIDEO_BURNED_BAND_TOP = 0.72        # napisy szukane w dolnych ~28% kadru
VIDEO_BURNED_OCR_LANGUAGE = "pl"
VIDEO_BURNED_WHITE_MIN = 190        # najciemniejszy kanał białego napisu
VIDEO_BURNED_WHITE_MAX_SPREAD = 40  # biały = kanały RGB prawie równe
VIDEO_BURNED_OUTLINE_MAX = 60       # obwódka napisu - najjaśniejszy kanał poniżej
VIDEO_BURNED_OUTLINE_RADIUS = 3
VIDEO_BURNED_MIN_TEXT_PIXELS = 150  # pikseli maski (w połowie rozdzielczości) = jest napis
VIDEO_BURNED_CHANGE_SHARE = 0.3     # tyle maski się zmieniło = nowy napis
VIDEO_BURNED_SAMPLE_OFFSET = 6      # kadr do OCR ~0,24 s po pojawieniu się napisu (po rozjaśnieniu)
VIDEO_BURNED_SAMPLE_SPACING = 12    # kolejne kadry tego samego napisu do OCR co ~0,5 s
VIDEO_BURNED_MAX_SAMPLES = 3        # kadrów na napis - błąd OCR rzadko powtarza się na wszystkich
VIDEO_BURNED_SAME_TEXT_RATIO = 0.8  # podobieństwo dwóch odczytów = ten sam napis (literówka OCR)
VIDEO_BURNED_MIN_CUE_MS = 300       # krótsze błyski to drganie tła, nie napis
VIDEO_BURNED_MERGE_GAP_MS = 200     # ten sam tekst z przerwą do tylu = jedna kwestia
VIDEO_BURNED_MIN_LETTERS = 2
VIDEO_BURNED_MIN_LETTER_SHARE = 0.5
VIDEO_BURNED_UPSCALE = 1.5
VIDEO_BURNED_PROGRESS_EVERY = 200   # odcinków między komunikatami postępu

# Kreator "Nowa gra" (studio/wizard, studio/ui/wizard_page.py) - jedna ścieżka dla laika
# zamiast 6-7 zakładek po kolei.
WIZARD_ARTIFACTS_DIR = r"D:\Narrator\artifacts"  # tu powstaje folder roboczy każdej gry
WIZARD_QUEUE_REPORT = r"D:\Narrator\artifacts\kolejka_wynik.txt"  # co wyszło po nocnej kolejce
# Zapamiętane ustawienia "Test w grze": głośność, tempo, skróty, dźwięki (user 2026-10-28).
RUNTIME_SETTINGS_PATH = r"D:\Narrator\ustawienia_lektora.json"
WIZARD_PROJECT_FILENAME = "narrator_project.json"
WIZARD_RECENT_LIMIT = 6
# Postęp długich zadań (shared/progress.py): wiersz najwyżej co tyle sekund i ETA
# dopiero po tylu sekundach etapu - wcześniej szacunek skacze i tylko straszy.
PROGRESS_MIN_INTERVAL_S = 1.0
PROGRESS_ETA_MIN_S = 10.0
# Ogólny ekstraktor: w tych plikach nigdy nie ma dialogów (filmy, biblioteki, obrazy,
# archiwa dźwięku/tekstur) - real bug 2026-10-23: Borderlands 2 mielony 30 min.
EXTRACT_GENERIC_SKIP_SUFFIXES = (
    ".exe", ".dll", ".pdb", ".sys", ".bik", ".bk2", ".mp4", ".webm", ".avi", ".wmv", ".usm",
    ".png", ".jpg", ".jpeg", ".dds", ".tga", ".bmp", ".ico", ".tfc", ".wav", ".ogg", ".mp3",
    ".wem", ".bnk", ".pck", ".fsb", ".bank", ".ucas", ".utoc", ".ttf", ".otf", ".zip", ".7z",
)
WIZARD_PACKS_VISIBLE = 5       # wierszy "Twoje paczki lektora" bez przewijania
WIZARD_MIN_FREE_GB = 20.0      # 1 GB WAV z gry + audio lektora + modele - z zapasem (Hellraiser: ~1,5 GB)
WIZARD_MIN_GPU_VRAM_MB = 6000  # Bielik 11B Q4 (~7 GB) i OmniVoice nie mieszczą się na mniejszych kartach
WIZARD_HTTP_TIMEOUT_S = 2.0    # sprawdzenie Ollamy na starcie - nie może przytrzymać okna
WIZARD_TOOL_TIMEOUT_S = 5.0    # nvidia-smi
WIZARD_OLLAMA_START_S = 20.0   # ile czekać, aż samodzielnie uruchomiona Ollama zacznie odpowiadać
WIZARD_PROGRESS_POLL_MS = 2000
WIZARD_COVER_WIDTH = 120
WIZARD_COVER_HEIGHT = 180
WIZARD_SPEED_WINDOW = 20       # ile ostatnich pomiarów tempa uśredniać przy szacowaniu czasu
# Tempo przed pierwszym pomiarem (zmierzone na RTX 3080): Bielik równolegle ~1 s/linia
# (project_narrator_overview), OmniVoice ~1,5 s/kwestia (odsłuch 2026-10-06), odcisk ~0,1 s/klip.
WIZARD_EST_TRANSLATE_S = 1.0
WIZARD_EST_SYNTH_S = 1.5
WIZARD_EST_FINGERPRINT_S = 0.1
WIZARD_EST_OCR_INDEX_S = 0.001
WIZARD_DEFAULT_VGMSTREAM = r"D:\ClaudeCode\vgmstream\vgmstream-cli.exe"
WIZARD_DEFAULT_UMODEL = r"D:\ClaudeCode\umodel\umodel_64.exe"
WIZARD_TTS_BACKEND = "omnivoice"  # wygrał ślepy odsłuch 2026-10-06
# Narzędzia Steama, nie gry - nie pokazujemy ich w bibliotece.
STEAM_TOOL_APP_IDS = frozenset({"228980", "250820", "1070560", "1391110", "1628350", "1493710",
                                "2180100", "1826330", "1887720", "961940", "1054830", "2348590",
                                "431960"})
STEAM_TOOL_NAME_PREFIXES = ("Steamworks", "Proton", "Steam Linux Runtime", "SteamVR", "Wallpaper Engine")
# Pliki .exe, które na pewno nie są procesem gry (do zgadywania nazwy procesu).
WIZARD_NON_GAME_EXE = ("unitycrashhandler", "crashreportclient", "unins", "vc_redist", "vcredist",
                       "dxsetup", "dotnet", "ue4prereq", "ueprereq", "easyanticheat", "launcher",
                       "crashpad", "setup", "redist", "cefprocess", "notification_helper")
