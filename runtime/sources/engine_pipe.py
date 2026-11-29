"""Źródła B i C - hook silnika audio / mod silnika (sekcje 4, 5). Implementacja: M8.

Wspólny protokół pipe'a dla obu - z punktu widzenia Runtime'u to ten sam
strumień zdarzeń (named pipe, jedna linia JSON na zdarzenie), różni się tylko
strona wysyłająca (proxy DLL + MinHook detour dla B, plugin BepInEx/UE4SS/SKSE
dla C - **kod natywny C++/C# nie jest częścią tego pliku ani tego M8**, patrz
`docs/M8_REPORT.md` - to osobna, jeszcze nieukończona praca).

Twarde reguły bezpieczeństwa wyegzekwowane tutaj, nie tylko opisane:
- domyślnie wyłączone, wymaga świadomego potwierdzenia w UI (`user_confirmed_offline`)
- skan anty-cheatu (EasyAntiCheat, BattlEye, Denuvo Anti-Tamper) przed startem -
  **VAC celowo pominięty, nie da się go wiarygodnie wykryć lokalnie** (ochrona
  po stronie serwera Steam) - patrz komentarz przy stałych w `shared/constants.py`
- blokada przy trybie sieciowym, chyba że użytkownik potwierdzi grę offline -
  **wyłącznie przez jawne potwierdzenie w UI, nie przez heurystykę** (błędne
  wykrycie "offline" byłoby gorsze niż brak automatyzacji w ogóle)
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing
import logging
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic
from typing import Protocol

from pydantic import BaseModel

from shared import constants as C
from shared.models import LineHit
from runtime.sources.base import SyncSource


class AntiCheatDetectedError(RuntimeError):
    """Wykryto proces/plik anty-cheatu - start źródła B/C jest odmawiany bez opcji obejścia."""


def _files_within_depth(root: Path, max_depth: int) -> Iterator[Path]:
    root_depth = len(root.parts)
    for path in root.rglob("*"):
        if path.is_file() and len(path.parts) - root_depth <= max_depth:
            yield path


def scan_for_anticheat(
    game_path: Path,
    *,
    processes: Iterable[str] | None = None,
) -> list[str]:
    """Zwraca listę wykrytych sygnatur anty-cheatu (pusta = brak).

    `processes` istnieje głównie do testów - domyślnie lista nazw procesów
    z `psutil`. Skan plików jest ograniczony do `ANTICHEAT_SCAN_MAX_DEPTH`
    poziomów w głąb katalogu gry (wydajność, nie ma sensu schodzić do assetów).
    """
    found: list[str] = []
    game_path = Path(game_path)
    if game_path.is_dir():
        names = {path.name.casefold() for path in _files_within_depth(game_path, C.ANTICHEAT_SCAN_MAX_DEPTH)}
        for marker in C.ANTICHEAT_FILE_NAMES:
            if marker.casefold() in names:
                found.append(f"plik: {marker}")

    if processes is None:
        import psutil
        processes = (proc.info.get("name") or "" for proc in psutil.process_iter(["name"]))
    for name in processes:
        if name.casefold() in C.ANTICHEAT_PROCESS_NAMES:
            found.append(f"proces: {name}")
    return found


class EnginePipeEvent(BaseModel):
    """Jedna linia JSON na pipe'ie - minimalny kontrakt współdzielony przez B i C.

    Mody silnika (UE4SS/PythonSDK, 2026-10-28) wysyłają nazwę zdarzenia dialogu z gry
    jako `event_id` i opcjonalnie oryginalny napis jako `text` - patrz `LineResolver`."""

    event_id: str
    text: str | None = None
    via: str | None = None  # funkcja gry, z której przyszło zdarzenie - do diagnostyki


def _norm_text(text: str) -> str:
    """Bez znaczników UMG (`<Header>...</>`), które gra ma w napisach i notatkach."""
    return re.sub(r"[^\w]+", " ", re.sub(r"</?\w*>", " ", text).casefold()).strip()


def _speakable(kind: str | None, ref: str | None, text: str) -> bool:
    """Interfejs, ekwipunek i odgłosy typu "[grunts]" nie są dla lektora."""
    if re.fullmatch(r"\s*\[[^\]]*\]\s*", text):
        return False
    return kind in (None, "dialog") or (ref or "").startswith(C.MOD_READABLE_REF_PREFIXES)


def _ref_tail(ref: str) -> str:
    """'ST_VO_Mission05/VX_Mission05_..._Keller' i 'Pakiet.VX_...' -> 'vx_mission05_..._keller'."""
    return re.split(r"[/.:]", ref)[-1].casefold()


class LineResolver:
    """Zdarzenie z moda -> linia bazy, od najpewniejszego dopasowania:
    1. `engine_events` (ręczne mapowanie w Studio),
    2. dokładny `lines.source_ref` (klucz z ekstrakcji - mod widzi tę samą nazwę),
    3. ostatni człon klucza (mod widzi nazwę assetu bez tabeli/pakietu i odwrotnie),
    4. znormalizowany tekst napisu, jeśli mod go przysłał.
    Pod 2-4 trafiają tylko linie, które lektor ma czytać (`_speakable`)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        Row = tuple[int, int | None, str | None]
        self.mapped: dict[str, Row] = {
            event: (line, ms, speaker) for event, line, ms, speaker in conn.execute(
                "SELECT engine_events.event_id, lines.id, lines.original_ms, lines.speaker "
                "FROM engine_events JOIN lines ON lines.id = engine_events.line_id")}
        self.refs: dict[str, Row] = {}
        tails: dict[str, list[Row]] = {}
        texts: dict[str, list[Row]] = {}
        for line, ref, text, kind, ms, speaker in conn.execute(
                "SELECT id, source_ref, source_text, kind, original_ms, speaker FROM lines ORDER BY id"):
            if not _speakable(kind, ref, text):
                continue
            row = (line, ms, speaker)
            if ref:
                self.refs.setdefault(ref, row)
                tails.setdefault(_ref_tail(ref), []).append(row)
            if text:
                texts.setdefault(_norm_text(text), []).append(row)
        # Ten sam człon klucza w kilku liniach to różne kwestie - lepiej cisza niż zła kwestia.
        # Ten sam tekst to ta sama kwestia (jeden lektor), więc wystarczy pierwsza.
        self.tails = {key: rows[0] for key, rows in tails.items() if len(rows) == 1}
        self.texts = {key: rows[0] for key, rows in texts.items() if key}

    def resolve(self, event: EnginePipeEvent) -> tuple[int, int | None, str | None] | None:
        found = (self.mapped.get(event.event_id) or self.refs.get(event.event_id)
                 or self.tails.get(_ref_tail(event.event_id)))
        if found is None and event.text:
            via = (event.via or "").casefold()
            trusted = ":settext" not in via or "subtitle" in via
            if trusted or len(_norm_text(event.text)) >= C.MOD_SETTEXT_MIN_CHARS:
                found = self.texts.get(_norm_text(event.text))
        return found


class PipeListener(Protocol):
    def open(self) -> None: ...
    def read_line(self) -> str | None:
        """Nieblokujące: None = brak pełnej linii jeszcze, EOFError = pipe zamknięty."""
        ...
    def close(self) -> None: ...


class WindowsNamedPipeListener:
    """Serwer named pipe (`\\\\.\\pipe\\...`) - jedyne miejsce importujące `pywin32`."""

    def __init__(self, pipe_name: str) -> None:
        self.pipe_name = pipe_name
        self._handle: object | None = None
        self._buffer = b""
        self._close_lock = Lock()

    def open(self) -> None:
        import pywintypes
        import win32pipe

        self._handle = win32pipe.CreateNamedPipe(
            self.pipe_name,
            win32pipe.PIPE_ACCESS_INBOUND,
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT,
            1, C.PIPE_BUFFER_SIZE, C.PIPE_BUFFER_SIZE, 0, None,
        )
        try:
            # ConnectNamedPipe jest synchroniczne i blokuje aż klient (proxy DLL/plugin)
            # się podłączy - nie da się tu wstrzyknąć czystego sprawdzenia flagi stopu bez
            # overlapped I/O. EnginePipeSource.stop() zamyka ten uchwyt z innego wątku, co
            # jest udokumentowanym sposobem na przerwanie oczekującego ConnectNamedPipe -
            # ale okno między CreateNamedPipe a tym wywołaniem nie jest w pełni bezpieczne
            # (patrz docs/M8_REPORT.md, znane ograniczenie tej implementacji).
            win32pipe.ConnectNamedPipe(self._handle, None)
        except pywintypes.error:
            self.close()
            raise

    def read_line(self) -> str | None:
        """Nieblokujące (PeekNamedPipe) - zwraca None gdy brak danych, żeby pętla w wątku
        mogła regularnie sprawdzać flagę stopu zamiast wisieć w ReadFile() w nieskończoność."""
        import pywintypes
        import win32file
        import win32pipe

        if b"\n" not in self._buffer:
            try:
                _, available, _ = win32pipe.PeekNamedPipe(self._handle, 0)
            except pywintypes.error as exc:
                raise EOFError("Pipe zamknięty przez drugą stronę") from exc
            if not available:
                return None
            try:
                _, data = win32file.ReadFile(self._handle, C.PIPE_BUFFER_SIZE)
            except pywintypes.error as exc:
                raise EOFError("Pipe zamknięty przez drugą stronę") from exc
            if not data:
                raise EOFError("Pipe zamknięty przez drugą stronę")
            self._buffer += data
            if b"\n" not in self._buffer:
                return None
        line, _, self._buffer = self._buffer.partition(b"\n")
        return line.decode("utf-8").strip() or None

    def close(self) -> None:
        """Idempotentne i bezpieczne przy równoczesnym wywołaniu z dwóch wątków
        (stop() z wątku wołającego i finally: w wątku _run()) - nigdy nie rzuca."""
        import pywintypes
        import win32file

        with self._close_lock:
            if self._handle is None:
                return
            handle, self._handle = self._handle, None
        try:
            win32file.CloseHandle(handle)
        except pywintypes.error:
            pass


class EnginePipeSource(SyncSource):
    name = "engine_pipe"

    def __init__(
        self,
        priority: int,
        pipe_name: str,
        user_confirmed_offline: bool,
        *,
        db_path: str = "lines.db",
        game_path: str | Path = ".",
        listener: PipeListener | None = None,
        anticheat_scan: Callable[[], list[str]] | None = None,
        clock: Callable[[], float] = monotonic,
        reconnect: bool = False,
    ) -> None:
        # reconnect (mody gier, 2026-10-28): gra może wystartować po Narratorze albo
        # zostać zrestartowana - po rozłączeniu czekamy na kolejnego klienta zamiast kończyć.
        self.reconnect = reconnect
        self.priority = priority
        self.pipe_name = pipe_name
        self.user_confirmed_offline = user_confirmed_offline
        self.db_path = db_path
        self.game_path = Path(game_path)
        self._listener = listener or WindowsNamedPipeListener(pipe_name)
        self._anticheat_scan = anticheat_scan or (lambda: scan_for_anticheat(self.game_path))
        self.clock = clock
        self._stop = Event()
        self._done = Event()
        self._thread: Thread | None = None
        self._events: Queue[LineHit] = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        self._error: BaseException | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        # Reguła bezpieczeństwa 1: bez świadomego potwierdzenia offline - stop.
        if not self.user_confirmed_offline:
            raise PermissionError(
                "Źródło B/C wymaga jawnego potwierdzenia, że gra jest wyłącznie offline"
            )
        # Reguła bezpieczeństwa 2: wykryty anty-cheat - stop, BEZ opcji obejścia.
        detected = self._anticheat_scan()
        if detected:
            raise AntiCheatDetectedError(
                f"Wykryto anty-cheat, start zablokowany: {', '.join(detected)}"
            )
        with closing(sqlite3.connect(Path(self.db_path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("SELECT event_id, line_id FROM engine_events LIMIT 0")
            conn.execute("SELECT id, original_ms, speaker, source_ref, source_text, kind FROM lines LIMIT 0")
        self._stop.clear()
        self._done.clear()
        self._error = None
        self._events = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        # open() (ConnectNamedPipe) czeka na klienta (proxy DLL / plugin) - może
        # blokować długo, więc odpalamy ją w wątku, nie w start(), żeby start()
        # wracał od razu. stop() przerywa oczekiwanie zamknięciem uchwytu pipe'a.
        self._thread = Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(Path(self.db_path).resolve().as_uri() + "?mode=ro", uri=True)
            resolver = LineResolver(conn)
            self._listener.open()
            logging.info("HOOK mod gry połączony")
            while not self._stop.is_set():
                try:
                    line = self._listener.read_line()
                except EOFError:
                    if not self.reconnect or self._stop.is_set():
                        break
                    logging.info("HOOK mod gry rozłączony - czekam na ponowne połączenie")
                    self._listener.close()
                    try:
                        self._listener.open()
                    except Exception:
                        if self._stop.is_set():
                            break
                        raise
                    logging.info("HOOK mod gry połączony")
                    continue
                if line is None:
                    self._stop.wait(C.LIVE_POLL_S)
                    continue
                try:
                    event = EnginePipeEvent.model_validate_json(line)
                except ValueError:
                    continue  # linia nie do sparsowania - pomiń, nie wywalaj całego źródła
                row = resolver.resolve(event)
                if row is None:
                    # DEBUG: mod w trybie rozpoznawczym wysyła też kroki, muzykę itd.
                    logging.debug("HOOK nieznane zdarzenie %r", event.event_id)
                    continue  # nieznane ID zdarzenia - jeszcze niezmapowane w Studio
                logging.info("HOOK %s -> linia %s (funkcja: %s)", event.event_id, row[0], event.via or "?")
                line_id, original_ms, speaker = row
                hit = LineHit(line_id, 1.0, self.clock(), self.name, original_ms, speaker)
                try:
                    self._events.put_nowait(hit)
                except Full:
                    raise RuntimeError("Odbiorca nie nadąża z odbiorem LineHit") from None
        except BaseException as exc:
            self._error = exc
        finally:
            if conn is not None:
                conn.close()
            self._listener.close()
            self._done.set()

    def stop(self) -> None:
        self._stop.set()
        self._listener.close()  # odblokowuje ewentualne ReadFile() czekające w wątku
        if self._thread is not None:
            self._thread.join(C.LIVE_STOP_TIMEOUT_S / 2)
            if self._thread.is_alive():
                # Wątek mógł właśnie otworzyć nowy pipe przy ponownym łączeniu - zamknij i ten.
                self._listener.close()
                self._thread.join(C.LIVE_STOP_TIMEOUT_S / 2)
            if self._thread.is_alive():
                raise RuntimeError("EnginePipeSource nie zakończył pracy w terminie")
            self._thread = None

    def events(self) -> Iterator[LineHit]:
        if self._thread is None:
            return
        while not self._done.is_set() or not self._events.empty():
            try:
                yield self._events.get(timeout=C.LIVE_POLL_S)
            except Empty:
                continue
        if self._error is not None:
            raise self._error
