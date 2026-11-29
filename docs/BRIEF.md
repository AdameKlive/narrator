# BRIEF: Narrator - lektor i tłumaczenie do gier

Dokument dla Claude Code. Projekt pisany **od zera**.

---

## 0. Zasada nadrzędna - własna implementacja

Istnieje projekt `GameReader-pl/GameReaderAPP`, rozwiązujący pokrewny problem metodą OCR. Traktujemy go jak dokumentację problemu, nie jak kod do przejęcia.

- **Wolno**: rozumieć podejście, korzystać z opisanych tam obserwacji o problemach praktycznych (glow wokół liter, animowane napisy, kilka dialogów naraz).
- **Nie wolno**: kopiować ani przepisywać kodu, powielać struktury katalogów jeden do jednego, używać nazwy, logo ani assetów, kopiować fragmentów ich dokumentacji.

Jeśli w trakcie pracy sięgasz do ich pliku, żeby "sprawdzić jak to zrobili", i przepisujesz linia po linii - stop. Opisz problem słowami i rozwiąż od nowa.

---

## 1. Cel

**Uzasadnienie pierwszorzędne: dostępność.** To nie dubbing (nowy produkt rozrywkowy konkurujący z oficjalną lokalizacją), tylko **lektor** - czytanie na głos tekstu, do którego gracz i tak ma legalny dostęp, dla osób którym sam tekst na ekranie nie wystarcza. Dotyczy to m.in. osób z dysleksją i innymi trudnościami w czytaniu (szybko przewijające się napisy w grach akcji są dla nich praktycznie nieczytelne), a ta kategoria ma odrębny, bardziej permisywny status prawny niż zwykłe utwory pochodne "dla rozrywki" (UE: Dyrektywa 2019/882 o dostępności, zasada Traktatu z Marrakeszu o dostępie do treści dla osób z ograniczeniami w czytaniu). To zmienia też analizę "szkody rynkowej" w prawie autorskim - narzędzie nie konkuruje o tego samego odbiorcę co oficjalne tłumaczenie/dubbing, tylko obsługuje kogoś, kto i tak nie skorzystałby z gry w formie samego tekstu. Zobacz też sekcję 12 (prawo autorskie) - to uzasadnienie nie eliminuje ryzyka przy masowej redystrybucji gotowych paczek audio, ale wzmacnia pozycję narzędzia jako takiego.

Aplikacja desktopowa (Windows) dodająca do gier polskiego lektora, z pełną automatyzacją przygotowania materiału:

1. Wyciąga z plików gry **teksty dialogowe oraz oryginalne pliki głosowe**.
2. Tłumaczy teksty na polski w jakości redakcyjnej, nie maszynowej.
3. Generuje audio przez lokalny TTS lub API.
4. Buduje indeks synchronizacji i pakuje wszystko w voice pack.
5. W czasie gry wykrywa, która kwestia właśnie leci, i odtwarza lektora.

---

## 2. Kluczowa decyzja architektoniczna: wymienne źródła synchronizacji

Punkt 5 można zrealizować na kilka sposobów o bardzo różnej dokładności i ryzyku. **Nie wybieramy jednego** - definiujemy interfejs i implementujemy kilka.

```python
@dataclass(frozen=True)
class LineHit:
    line_id: int
    confidence: float          # 0.0-1.0
    detected_at: float         # monotonic
    source: str
    original_duration_ms: int | None   # ile trwa oryginalna kwestia, jeśli wiadomo
    speaker: str | None

class SyncSource(Protocol):
    name: str
    priority: int              # wyższy wygrywa przy równoczesnych trafieniach
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def events(self) -> Iterator[LineHit]: ...
```

Wszystkie źródła produkują to samo zdarzenie i karmią ten sam odtwarzacz. Preset gry wybiera aktywne źródła; można uruchomić kilka naraz (np. odcisk audio dla dialogów + OCR dla tekstu bez głosu) i rozstrzygać po priorytecie i pewności.

### Porównanie źródeł

| Źródło | Dokładność | Latencja | Anty-cheat | Zasięg | Konfiguracja przez użytkownika |
|---|---|---|---|---|---|
| **A. Odcisk audio** | bardzo wysoka | ~250-400 ms | bezpieczne | gry z udźwiękowionym dialogiem | **żadna** |
| **B. Hook silnika audio** | idealna | ~0 ms | **ryzykowne** | Wwise / FMOD / Unity | żadna |
| **C. Mod silnika** | idealna | ~0 ms | **ryzykowne** | gry moddowalne | żadna |
| **D. OCR** (fallback) | średnia | 300-800 ms | bezpieczne | wszystko z napisami | region ekranu, progi, rozdzielczość |

Ścieżka główna to **A**. B i C są opcjonalne, opt-in, dla pojedynczych gier. D jest fallbackiem dla gier bez dubbingu (RPG Maker, większość CRPG, indyki, opisy questów i notatki).

---

## 3. Źródło A - odcisk akustyczny

Zasada jak w Shazamie, tylko zamiast bazy piosenek mamy bazę kwestii dialogowych wyciągniętych z tej konkretnej gry.

### Offline (Studio)

1. Ekstrakcja oryginalnych plików głosowych z gry (patrz sekcja 6.1).
2. Dla każdego pliku: dekodowanie do 16 kHz mono, **tylko pierwsze ~2 s** (dłużej nie trzeba, indeks byłby niepotrzebnie wielki).
3. Spektrogram (STFT lub CQT) → wykrycie lokalnych maksimów spektralnych → parowanie punktów `(kotwica, cel)` → hash z `(f_kotwicy, f_celu, Δt)`.
4. Zapis `hash → (line_id, offset_ms)` do tabeli w SQLite z indeksem po hashu.

Skala: 30 tys. kwestii × 2 s × ~40 hashy/s to ~2,4 mln wpisów. SQLite obsłuży to bez problemu, żadnego FAISS ani innych wynalazków nie potrzeba.

### Runtime

1. Przechwytywanie wyjścia audio przez **WASAPI loopback** (`pyaudiowpatch` albo `soundcard`). Uwaga: przechwytujemy miks systemowy, więc lektor musi grać na **osobnym urządzeniu wirtualnym albo być odejmowany**, inaczej wpadniemy w pętlę - patrz "Pułapki".
2. Bufor kroczący ~1,5 s, przeliczany co ~100 ms.
3. Te same hashe co offline → lookup → **histogram po `(line_id, offset)`**. Trafienie uznajemy, gdy N par landmarków zgadza się przy *spójnym* przesunięciu czasowym. To jest sedno metody - pojedyncze kolizje hashy są normalne, liczy się zgodność offsetu.
4. Emisja `LineHit` z `original_duration_ms` z bazy.

### Dlaczego to jest lepsze niż OCR

- Nie ma błędów rozpoznania. Kwestia albo pasuje, albo nie.
- **Znika cała konfiguracja przez użytkownika**: region ekranu, dwa obszary, przeliczanie pod ultrawide, progi wysokości, preprocessing obrazu, tryb typewriter. To jest ponad połowa złożoności typowego rozwiązania OCR-owego.
- Działa przy wyłączonych napisach, w cutscenkach, przy modach na UI, w fullscreen exclusive.
- **Znamy długość oryginalnej kwestii**, więc możemy dobrać tempo lektora tak, żeby się w niej zmieścił. To jest dokładnie to, co robi żywy lektor, i przy OCR jest niedostępne.

### Pułapki - zaadresuj je w projekcie

- **Sprzężenie zwrotne.** Loopback łapie też lektora. Rozwiązania, w kolejności preferencji: (a) lektor idzie na osobne urządzenie wyjściowe wskazane w ustawieniach, a loopback czyta tylko domyślne; (b) bramkowanie - podczas odtwarzania lektora wstrzymujemy dopasowywanie; (c) odejmowanie znanego sygnału. Zacznij od (a) z fallbackiem na (b).
- **Muzyka i efekty w tle.** Metoda landmarkowa jest na to dość odporna, bo szuka lokalnych maksimów, nie porównuje sygnału. Ale trzeba to zmierzyć, nie założyć.
- **DSP gry**: pogłos, tłumienie z odległości, filtr okluzji, pozycjonowanie 3D. Wpływa na amplitudę i barwę, mniej na pozycje maksimów. Największe ryzyko: **losowa zmiana wysokości dźwięku** (niektóre silniki stosują ją do linii bojowych) - to przesuwa wszystkie częstotliwości i psuje hashe. Mitygacja: dopuść kilka wariantów hashy z przeskalowaną częstotliwością, ale tylko jeśli pomiar pokaże, że jest to potrzebne.
- **Kwestie bardzo krótkie** ("Hej!", "Uważaj!") - poniżej ~0,7 s dopasowanie jest niepewne. Oznacz je w bazie i albo pomijaj, albo wymagaj wyższego progu.

---

## 4. Źródło B - hook silnika audio

Przechwycenie **zdarzenia**, nie dźwięku. Gra mówi swojemu silnikowi "zagraj event 4471" - łapiemy ID i mamy idealną informację natychmiast.

- **Wwise**: detour na `AK::SoundEngine::PostEvent`. Mapowanie event ID → plik `.wem` → `line_id` budowane offline z archiwów `.bnk`.
- **FMOD**: `FMOD_Studio_EventInstance_start` / `FMOD_System_playSound`.
- **Unity audio wbudowane**: `AudioSource.Play` - ale tu prościej użyć źródła C.

Technicznie: proxy DLL (`version.dll` / `dinput8.dll`) zamiast wstrzykiwania - mniej agresywne i łatwiejsze do odinstalowania. MinHook do detourów. Komunikacja z Runtime przez **named pipe**, format: jedna linia JSON na zdarzenie.

**Twarde reguły bezpieczeństwa - zaimplementuj je, nie tylko opisz w README:**

- Domyślnie wyłączone. Włączenie wymaga świadomego potwierdzenia w UI z jasnym ostrzeżeniem.
- Przed startem **skanuj procesy i pliki gry pod kątem anty-cheata** (EasyAntiCheat, BattlEye, VAC, Denuvo Anti-Tamper). Wykryty - odmawiamy startu, bez opcji obejścia.
- Blokada, jeśli gra ma jakikolwiek tryb sieciowy, chyba że użytkownik wprost potwierdzi grę wyłącznie offline.

---

## 5. Źródło C - mod silnika

Plugin działający wewnątrz gry, podpięty pod system dialogów.

- **Unity**: BepInEx + Harmony patch na komponent napisów lub menedżer dialogów.
- **Unreal**: UE4SS, hook na subtitle manager.
- **Bethesda**: SKSE / F4SE.

Zaleta nad B: dostajesz nie tylko fakt odtworzenia, ale **czysty tekst, ID linii i mówiącego**. Zero dopasowywania czegokolwiek. Wada: wymaga rozpoznania konkretnej gry, więc to praca per-tytuł.

Ten sam zestaw reguł bezpieczeństwa co przy B.

Zaprojektuj **wspólny protokół pipe'a** dla B i C - z punktu widzenia Runtime'u to to samo źródło zdarzeń, różni się tylko strona wysyłająca.

---

## 6. Studio - pipeline offline

```
extract → normalize → segment → translate → review → synthesize → fingerprint → pack
```

Każdy krok ma CLI (`python -m studio.extract --game ...`) **i** zakładkę w GUI. CLI pierwsze, GUI jest cienką nakładką na CLI.

### 6.1 Ekstrakcja

Interfejs pluginowy - to jest część, której nie da się zrobić uniwersalnie:

```python
class Extractor(Protocol):
    name: str
    def detect(self, game_path: Path) -> float
    def extract_text(self, game_path: Path) -> Iterator[RawLine]
    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]
    def link(self, lines, clips) -> Iterator[tuple[RawLine, RawVoiceClip]]
```

`link()` jest nowy i kluczowy dla źródła A - **musimy wiedzieć, który plik audio odpowiada której linii tekstu**. Zwykle da się to wyprowadzić z konwencji nazw, ID lokalizacyjnych albo mapowania w archiwum. Gdy się nie da - fallback: Whisper transkrybuje pliki głosowe i dopasowujemy fuzzy do listy tekstów. Wolne, ale skuteczne i robione raz.

Implementacje w kolejności:

1. **Unity** (`UnityPy`) - TextAsset, I2Localization, AudioClip.
2. **Wwise / FMOD** (`vgmstream`, `ww2ogg`, `fsbext`) - jako osobny moduł audio, bo bywa niezależny od silnika.
3. **Unreal** (`repak`, `UnrealLocres`).
4. **RPG Maker MV/MZ** - zwykły JSON, trywialne, dobre do testowania pipeline'u.
5. **Generic fallback** - `strings` + heurystyki + klasyfikacja LLM.

### 6.2 Normalizacja i segmentacja

- usuwanie tagów formatowania (`<color=...>`, `{PLAYER}`, `%s`, kody klawiszy)
- **placeholdery zachowane jako tokeny** - muszą przetrwać tłumaczenie i wrócić na miejsce
- sklejanie kwestii rozbitych na kilka ekranów, deduplikacja
- klasyfikacja `dialog / ui / item / desc` - reguły plus jedno przejście LLM na wątpliwych

### 6.3 Tłumaczenie

Tu projekt wygrywa albo przegrywa.

- **Tłumacz scenami, nie liniami.** Okno 10-30 kolejnych linii z tego samego kontekstu.
- **Glosariusz** (`glossary.json`) - nazwy własne, przedmioty, lokacje. LLM proponuje kandydatów, człowiek zatwierdza, potem wymuszane w każdym prompcie. Bez tego "Ashen One" będzie pięcioma różnymi rzeczami.
- **Karty postaci** (`characters.json`) - rejestr (ty/pan), wiek, czy przeklina, tik językowy. To robi największą różnicę między "maszynowym" a "ludzkim".
- **Dwa przejścia** - draft, potem osobne przejście redakcyjne ("wytnij kalki z angielskiego, skróć"). Tanie i podnosi jakość skokowo.
- **Styl lektorski to nie dubbing.** Lektor kondensuje, mówi neutralnie, nie gra emocji. Twardy limit długości: **skoro znamy `original_duration_ms` z pliku głosowego, limit znaków liczymy z realnego czasu kwestii**, a nie z szacunku. To jest bezpośrednia korzyść ze źródła A i trzeba ją wykorzystać już na etapie tłumaczenia.
- **Translation memory** - identyczne zdanie źródłowe zawsze dostaje to samo tłumaczenie.
- **QA automatyczne** - placeholdery, liczby, terminy z glosariusza, przekroczony limit długości. Odrzucone idą do kolejki ręcznej.

Backend za interfejsem `Translator` (Claude API / OpenAI / Ollama), z batchingiem, retry i **checkpointingiem** - przerwane tłumaczenie 30 tys. linii musi dać się wznowić.

**Edytor korekty w GUI jest obowiązkowy.** LLM da ~85% gotowego materiału. Bez ekranu do przejrzenia linii oznaczonych flagami QA zawsze będzie czuć AI. Widok: tekst źródłowy | tłumaczenie | flagi | czas oryginału vs szacowany czas lektora | edycja | zatwierdź.

### 6.4 Synteza

```python
class TTSBackend(Protocol):
    def synthesize(self, text: str, voice: VoiceConfig) -> bytes
    def supports_streaming(self) -> bool
```

- **Piper** - CPU, szybki, dobre polskie głosy. Domyślny.
- **XTTS-v2 / Chatterbox Multilingual / F5-TTS** - GPU, klonowanie głosu,
  lepsza jakość, offline. Zmierzone 2026-09-09 (RTX 3080, realne linie
  Borderlands): Chatterbox WOLNIEJSZY niż XTTS na krótkich kwestiach gier
  (7,5-17 vs 25 znak/s) - oba dostępne jako osobne backendy, żaden nie
  zastępuje drugiego, patrz `docs/M5_CHATTERBOX_SWAP.md`.
  **To jest tryb "z pliku referencyjnego"** (jak VoiceDrop, tylko tu głos to
  lektor, nie dowolny klon na sprzedaż): `VoiceConfig.voice_id` wskazuje
  ścieżkę do krótkiego nagrania WAV z głosem lektora zamiast nazwy gotowego
  głosu Pipera, model klonuje ten głos i nim czyta wszystkie kwestie w
  grze. Dotyczy to wprost zasady z sekcji 12: wolno klonować **własny głos
  użytkownika albo głos lektora, który się na to świadomie zgodził** -
  nigdy głosu obcej, znanej osoby bez zgody. To ma być realna, przetestowana
  ścieżka w M5, nie tylko szkielet Protocol - warunek wejścia: krótki plik
  referencyjny na wejściu, spójny głos na wyjściu dla wielu linii z rzędu.
- **ElevenLabs** - najlepszy polski, ale Studio ma **pokazać szacowany koszt przed startem** i wymagać potwierdzenia. 30 tys. linii to realne pieniądze.

Po syntezie: dopasowanie tempa do `original_duration_ms` (pitch-preserving, dopuszczalny zakres 0,9-1,15× - poza tym brzmi źle, lepiej oflagować linię do skrócenia w tłumaczeniu) i normalizacja do -16 LUFS.

### 6.5 Odcisk i pakowanie

Budowa indeksu landmarkowego z sekcji 3, potem:

```
voicepack/
├── manifest.json      # gra, wersja, hash plików, aktywne źródła sync, głos
├── lines.db           # SQLite: linie + indeks odcisków
├── glossary.json
├── characters.json
└── audio/{xx}/{hash}.opus
```

Audio **content-addressed** - hash z `(tekst + głos + parametry)`. Numeracja pozycyjna rozjeżdża się przy każdej regeneracji i przy aktualizacji gry; hash jest stabilny i daje cache za darmo. Format: **Opus 24 kHz mono**, 3-4× mniejszy niż ogg przy tej samej jakości mowy.

---

## 7. Schemat bazy

```sql
CREATE TABLE lines (
    id            INTEGER PRIMARY KEY,
    source_text   TEXT NOT NULL,
    normalized    TEXT NOT NULL,
    translation   TEXT,
    speaker       TEXT,
    context_id    TEXT,
    kind          TEXT,                 -- dialog | ui | item | desc
    voice_ref     TEXT,                 -- oryginalny plik głosowy, jeśli istnieje
    original_ms   INTEGER,
    audio_hash    TEXT,
    duration_ms   INTEGER,
    qa_flags      TEXT,
    reviewed      INTEGER DEFAULT 0
);

CREATE TABLE fingerprints (           -- źródło A
    hash      INTEGER NOT NULL,
    line_id   INTEGER NOT NULL,
    offset_ms INTEGER NOT NULL
);
CREATE INDEX idx_fp ON fingerprints(hash);

CREATE TABLE engine_events (          -- źródła B i C
    event_id  TEXT PRIMARY KEY,
    line_id   INTEGER NOT NULL
);

CREATE TABLE ngrams (                 -- źródło D
    gram TEXT, line_id INTEGER
);
CREATE INDEX idx_ngram ON ngrams(gram);
```

---

## 8. Runtime - reszta

Poza źródłami synchronizacji Runtime potrzebuje tylko:

- **Arbiter zdarzeń** - kilka źródeł naraz, rozstrzyganie po `priority` i `confidence`, okno deduplikacji (ta sama linia nie odpala się dwa razy w ciągu X sekund).
- **Odtwarzacz** - `sounddevice` (PortAudio), kolejka 1-3, przerwanie przy nowej linii, wybór urządzenia wyjściowego (istotne dla źródła A, patrz sprzężenie zwrotne).
- **Ducking** - pycaw / ISimpleAudioVolume, fade ~0,2 s, **domyślnie tylko proces gry**. Wyciszanie Spotify i Discorda to niespodzianka, nie feature; opcja "wszystkie aplikacje" jako świadomy wybór.
- **Tryb LIVE** - linia bez gotowego audio → Piper generuje w locie (~150-300 ms) i dopisuje do cache. Rozwiązuje problem aktualizacji gry psujących voice pack.
- **Hotkeys** z debounce ~250 ms, pełna rekonfiguracja.
- **Presety** JSON z wersjonowanym schematem i walidacją przed startem.
- **GUI** PySide6 + tray, praca w tle.
- **Telemetria lokalna** - trafienia, pudła, latencje do pliku. Progi stroimy na danych, nie na wyczucie.

Cel: < 150 MB RAM, < 5% CPU, start w 2 s. Runtime nie importuje niczego z `studio/`.

Źródło D (OCR) implementuj **dopiero po M6** i traktuj jak zwykłą implementację `SyncSource`: przechwytywanie `mss`, skip klatek po diffie, preprocessing pod jasny tekst na ciemnym tle, RapidOCR na ONNX (nie EasyOCR - ~100 MB zamiast ~2,5 GB PyTorcha), dopasowanie przez indeks n-gramowy i `rapidfuzz`, tryb typewriter dla animowanych napisów. Cała ta złożoność dotyczy wyłącznie tego jednego źródła i nie zanieczyszcza reszty systemu.

---

## 9. Struktura repo

```
narrator/
├── shared/
│   ├── models.py          # RawLine, LineHit, VoiceConfig, ...
│   ├── db.py              # schemat, migracje
│   └── pack.py            # format voice packa, manifest
├── studio/
│   ├── extract/           # pluginy per silnik
│   ├── normalize/
│   ├── translate/
│   ├── synthesize/
│   ├── fingerprint/
│   └── ui/
├── runtime/
│   ├── sources/           # fingerprint.py, engine_pipe.py, ocr.py
│   ├── arbiter.py
│   ├── player.py
│   ├── ducking.py
│   └── ui/
├── native/                # proxy DLL, hooki (C++), plugin BepInEx (C#)
└── tests/
```

---

## 10. Kamienie milowe

Każdy kończy się czymś, co się uruchamia.

**M0 - szkielet i materiał testowy.** Struktura repo, modele, schemat SQLite, protokoły bez implementacji. Do tego zestaw testowy, który zdecyduje o całym projekcie: **nagrania 20-30 min rzeczywistej rozgrywki (loopback WAV) z jednej gry z dubbingiem, plus wyekstrahowane oryginalne pliki głosowe tej gry, plus ręcznie opisany ground truth** (o której sekundzie która kwestia leci). Bez tego nie zmierzysz niczego.

**M1 - odcisk audio, offline.** Budowa indeksu + dopasowywanie nagranego pliku WAV do bazy, bez czasu rzeczywistego. Raport: skuteczność, fałszywe trafienia, wpływ muzyki w tle, minimalna długość kwestii dająca pewne dopasowanie.

Kryterium wyjścia: **≥ 95% trafień przy < 1% fałszywych, przy sygnale ≤ 400 ms.** *To jest cały rdzeń ryzyka projektu.* Jeśli te liczby nie wychodzą po strojeniu, zatrzymaj się i zaraportuj - nie buduj reszty na fundamencie, który nie działa.

**M2 - odcisk audio na żywo.** WASAPI loopback, bufor kroczący, rozwiązanie sprzężenia zwrotnego. Pomiar latencji i CPU.

**M3 - odtwarzanie.** Player, arbiter, ducking, hotkeys, dopasowanie tempa do długości oryginału. Pierwszy moment, w którym słychać lektora w grze.

**M4 - ekstraktory.** Unity + Wwise/FMOD + `link()`, z fallbackiem przez Whisper. RPG Maker jako prosty test interfejsu.

**M5 - synteza.** Piper + cache + CLI + tryb LIVE.

**M6 - tłumaczenie.** Glosariusz, karty postaci, dwa przejścia, QA, checkpointing, edytor korekty.

**M7 - źródło D (OCR).** Fallback dla gier bez dubbingu.

**M8 - źródła B i C.** Proxy DLL, hooki Wwise/FMOD, plugin BepInEx, protokół pipe, cały mechanizm blokad bezpieczeństwa.

**M9 - GUI Studio, packaging, dystrybucja presetów.**

---

## 11. Zasady pracy

- Wszystkie stałe do `constants.py`, żadnych magic numbers w logice.
- Każdy moduł Studio: CLI przed GUI.
- Typy: pełne adnotacje, `pydantic` dla modeli i konfiguracji.
- Testy: pytest dla `shared/`, dopasowania odcisków i arbitra. Fixture z M0 jako podstawa. GUI i warstwa audio bez testów jednostkowych - nie warto.
- Długie operacje w Studio: checkpoint co N elementów. Nikt nie zrestartuje 6-godzinnego tłumaczenia od zera.
- Jeden kamień milowy = jedna gałąź, commity konwencjonalne.
- **Nie optymalizuj przed M1.** Cały projekt stoi lub upada na jednym pomiarze - dojdź do niego najkrótszą drogą.

---

## 12. Ograniczenia i ryzyka

- **Nie da się zrobić uniwersalnej ekstrakcji.** Każdy silnik to osobny plugin i osobna praca. Nie generalizuj tego ponad interfejs `Extractor`.
- **Źródło A działa tylko dla kwestii udźwiękowionych.** Gry tekstowe wymagają OCR - stąd źródło D w planie, mimo że jest gorsze.
- **Anty-cheat.** Źródła A i D są całkowicie bezpieczne (tylko odczyt ekranu i miksu audio). B i C to ingerencja w proces gry - domyślnie wyłączone, z aktywnym wykrywaniem anty-cheata blokującym start.
- **Prawo autorskie i model dystrybucji paczek** (zaktualizowane 2026-09-09,
  poprzednia wersja tej zasady niżej dla kontekstu). Dialogi gry i
  wygenerowane z nich audio to utwór zależny - to się nie zmienia. Ale
  decyzja właściciela: **galeria gotowych paczek jest dopuszczona**, pod
  trzema twardymi warunkami:
  1. **Zawsze za darmo, nigdy za paywallem.** Model finansowania (jeśli
     jakiś będzie) dotyczy narzędzia/pracy/datków, nie sprzedaży dostępu
     do konkretnej paczki. To jest wzorzec Nexus Mods (darmowe mody z
     cudzym derywatywnym audio, tolerowane masowo przez wydawców) - nie
     wzorzec komercyjnej sprzedaży cudzej pracy.
  2. **Hostowane przez nas** (nie zewnętrzna platforma) - użytkownik
     generuje pack lokalnie jak dotąd, potem opcjonalnie wgrywa do
     wspólnej galerii. Punkt startowy: Oracle Cloud Always Free (10
     TB/mies. egress - dużo; ale tylko 20 GB object storage + 200 GB
     block storage - **to się skończy przy kilkudziesięciu paczkach**,
     nie traktować jako nielimitowane; Oracle przycięło już raz limity
     compute w czerwcu 2026, więc tier może się dalej kurczyć).
     **Logowanie**: pobieranie paczek bez logowania (większość ruchu).
     Upload/ocenianie wymaga logowania - wyłącznie OAuth (Discord), zero
     haseł, zero e-maila (scope tylko "identify"), przechowywane
     wyłącznie `discord_user_id` (nieprzezroczyste ID), nie nazwa/avatar/
     e-mail - minimalizacja pod RODO (nie da się w pełni uniknąć przy
     userach z UE nawet przy samym logowaniu IP na serwerze, ale to
     minimalizuje obciążenie do praktycznie zera). Krótka notka
     prywatności i tak wymagana.
  3. **Etykieta przejrzystości + rating.** Każda paczka oznaczona jedną z
     `AI` / `AI+Human` / `Human` - dotyczy **tekstu tłumaczenia**
     (czy przeszło tylko przez model, czy było ręcznie poprawione/
     zatwierdzone - dokładnie mechanizm "2 warianty + edycja" z M6, sekcja
     6.3), nie samej syntezy głosu (głos zawsze syntetyczny/TTS, to nie
     jest przedmiotem etykiety). Plus system ocen społeczności. Przed
     publikacją paczka musi zawierać **próbkę audio lektora 30-60s**.
     Poprawka 2026-09-09: **stały, predefiniowany tekst referencyjny**
     (ten sam dla każdej paczki/gry), nie wycinek z treści danej gry -
     dzięki temu próbki są porównywalne 1:1 między paczkami (ta sama
     treść, różna jakość/głos), nie tylko "jakiś fragment danej gry".
     Prostsze też do zrobienia: generowane raz na konfigurację głosu/TTS,
     niezależnie od gry - można cache'ować między paczkami z tym samym
     głosem, zamiast wyciągać osobno z treści każdej paczki.
     Uwaga: "przetestuj każdą emocję" dosłownie kłóci się z zasadą lektora
     bez gry aktorskiej (wyżej w tej sekcji brief 6.3) - zamiast emocji
     tekst testuje różne SYTUACJE/rejestry zdania (pytanie, krótki okrzyk
     w akcji, długie zdanie narracyjne, wyliczenie, zwrot bezpośredni,
     placeholder, liczby, komenda) przy zachowaniu neutralnego podania.
     Kandydat tekstu referencyjnego (~52s przy niekalibrowanym 15 zn/s,
     `LEKTOR_CHARS_PER_SECOND`), do doprecyzowania, nie ostateczny:
     > Witaj, {PLAYER}. Zanim ruszysz dalej, posłuchaj uważnie. Zbierz
     > trzy klucze, dwie mapy i jeden zapas amunicji, zanim otworzysz
     > bramę na wschodzie. Czy jesteś na to gotowy? Uważaj - za tym
     > zakrętem czai się patrol! Nie masz czasu do stracenia. Wielu przed
     > tobą próbowało tej drogi i niewielu wróciło, by o niej opowiedzieć
     > - ale ty, jeśli zachowasz spokój i będziesz działać metodycznie,
     > masz szansę tam, gdzie inni zawiedli. W dawnych czasach, kiedy ta
     > twierdza tętniła jeszcze życiem, mówiono, że pod jej fundamentami
     > śpi coś, czego nikt nie odważył się obudzić. Zostało ci sto
     > dwadzieścia sekund. Odnalazłeś skrzynię - w środku dwadzieścia
     > sztuk złota i stary, zardzewiały klucz. Trzymaj się blisko ściany
     > i nie oddalaj się od grupy. Powodzenia. Będziesz tego potrzebować.
  Gry z **już istniejącym oficjalnym polskim tłumaczeniem/dubbingiem**
  (np. testowa fixtura Borderlands GOTY Enhanced) są nadal gorszym
  kandydatem na pierwszą grę do publicznej dystrybucji niż gra bez
  żadnej oficjalnej lokalizacji PL - to się nie zmieniło.

  *Poprzednia, węższa wersja tej zasady (do 2026-09-08): tylko dystrybucja
  presetów (parametry, glosariusz, mapowania), nigdy gotowych paczek audio
  - użytkownik generuje pack wyłącznie lokalnie. Zamienione powyżej na
  wyraźną prośbę właściciela - galeria to świadomie zaakceptowane większe
  ryzyko w zamian za realną wartość dla użytkowników bez zasobów/wiedzy do
  budowy paczki samemu.*
- **Nie klonuj głosów prawdziwych lektorów ani aktorów** bez zgody. Głosy syntetyczne albo własne nagrania.
