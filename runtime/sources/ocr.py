"""Źródło D - OCR, fallback dla gier bez dubbingu (sekcja 8, koniec; implementacja: M7, po M6).

mss (przechwytywanie) -> skip klatek po diffie -> preprocessing pod jasny
tekst na ciemnym tle -> RapidOCR (ONNX) -> dopasowanie przez indeks
n-gramowy + rapidfuzz (`shared/ocr_match.py`, współdzielone z
`studio/ocr_index/`) -> tryb typewriter dla animowanych napisów.

Cała złożoność OCR dotyczy wyłącznie tego pliku, nie zanieczyszcza reszty
systemu (arbiter/player/inne źródła jej nie widzą). `runtime/` nie
importuje z `studio/` - stąd algorytm dopasowania w `shared/`.
"""
from __future__ import annotations

import sqlite3
from collections import deque
from contextlib import closing
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import monotonic
from typing import Protocol

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field

from shared import constants as C
from shared.models import LineHit
from shared.ocr_match import match_text


class ScreenRegion(BaseModel):
    """Region ekranu do przechwytywania - jedyna konfiguracja, jakiej wymaga źródło D."""

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class ScreenCapture(Protocol):
    def grab(self) -> NDArray[np.uint8]: ...
    def close(self) -> None: ...


class MssCapture:
    """Adapter `mss` - jedyne miejsce, gdzie ten pakiet jest importowany."""

    def __init__(self, region: ScreenRegion) -> None:
        self.region = region
        self._sct: object | None = None

    def grab(self) -> NDArray[np.uint8]:
        import mss

        if self._sct is None:
            self._sct = mss.mss()
        shot = self._sct.grab({
            "left": self.region.x, "top": self.region.y,
            "width": self.region.width, "height": self.region.height,
        })
        return np.asarray(shot)[:, :, :3]  # BGRA -> BGR

    def close(self) -> None:
        if self._sct is not None:
            self._sct.close()  # type: ignore[attr-defined]
            self._sct = None


# (left, top, right, bottom) w pikselach WZGLĘDEM przechwyconej klatki (nie
# całego ekranu) - OcrSource dodaje offset regionu przy emisji LineHit,
# żeby nakładka AR (docs: user 2026-09-12, "zacznij pisać") wiedziała gdzie
# na PRAWDZIWYM ekranie narysować tłumaczenie.
OcrBox = tuple[int, int, int, int]


class OcrEngine(Protocol):
    def recognize(self, frame: NDArray[np.uint8]) -> list[tuple[str, float, OcrBox]]:
        """Zwraca (tekst, pewność 0-1, box) dla każdego wykrytego fragmentu."""
        ...


def _merge_wrapped_lines(ordered) -> list[tuple[str, float, OcrBox]]:
    """Sklej sąsiednie boxy, jeśli przerwa między nimi jest mała względem
    wysokości linii - to ten sam zawinięty tekst jednej kwestii (np. "...it
    still" / "amazes me" z jednego dymka), nie dwie osobne kwestie z historii.

    Real bug 2026-09-11 (Gas Station Case, na żywo): bez tego długa kwestia
    zawinięta na 2 linie trafiała do kolejki jako DWA osobne kandydaty -
    user słyszał "2 osobne audio" zamiast jednej spójnej wypowiedzi. Boxy
    osobnych kwestii w historii (real screenshot z tej samej gry) mają
    wyraźnie większy odstęp niż linie zawinięte w jednym dymku, stąd próg
    względny do wysokości linii, nie sztywna liczba pikseli.
    """
    # text, confidence, left, top, right, bottom
    merged: list[tuple[str, float, float, float, float, float]] = []
    for box, text, confidence in ordered:
        xs = [point[0] for point in box]
        ys = [point[1] for point in box]
        left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
        if merged:
            prev_text, prev_confidence, prev_left, prev_top, prev_right, prev_bottom = merged[-1]
            prev_height = prev_bottom - prev_top
            gap = top - prev_bottom
            if prev_height > 0 and gap <= prev_height * C.OCR_LINE_WRAP_GAP_RATIO:
                merged[-1] = (f"{prev_text} {text}", min(prev_confidence, confidence),
                             min(prev_left, left), prev_top, max(prev_right, right), bottom)
                continue
        merged.append((text, confidence, left, top, right, bottom))
    return [(str(text), float(confidence), (int(left), int(top), int(right), int(bottom)))
            for text, confidence, left, top, right, bottom in merged]


class RapidOcrEngine:
    """Adapter RapidOCR (ONNX) - ~100 MB, nie EasyOCR (~2,5 GB PyTorcha, sekcja 8)."""

    def __init__(self) -> None:
        self._engine: object | None = None

    def recognize(self, frame: NDArray[np.uint8]) -> list[tuple[str, float, OcrBox]]:
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR
            self._engine = RapidOCR()
        # use_cls=False: pomija klasyfikację orientacji tekstu - napisy w grach
        # nigdy nie są obrócone, ten etap jest zbędny. Zmierzone 2026-09-11 (user:
        # "da się przyśpieszyć dopasowania?"): ~10% szybciej (494ms -> 447ms na
        # przykładowym zdaniu), bez ryzyka funkcjonalnego.
        result, _ = self._engine(frame, use_cls=False)  # type: ignore[operator]
        if not result:
            return []
        # Real bug 2026-09-11 (Gas Station Case, na żywo): RapidOCR NIE gwarantuje
        # kolejności bloków według pozycji na ekranie - user zgłosił, że dostaje
        # "pierwszą rozpoznaną" kwestię zamiast tej faktycznie wyżej/niżej.
        # `box` to czworokąt punktów [x,y] - sortujemy po najmniejszym Y, żeby
        # kolejność bloków zawsze była góra->dół, niezależnie od kolejności detekcji.
        ordered = sorted(result, key=lambda item: min(point[1] for point in item[0]))
        return _merge_wrapped_lines(ordered)


def preprocess(frame: NDArray[np.uint8]) -> NDArray[np.uint8]:
    """Jasny tekst na ciemnym tle (sekcja 8) - próg jasności.

    Real bug 2026-09-11 (Gas Station Case, na żywo): zwykła skala szarości
    (BGR2GRAY) liczy luminancję ważoną per kanał (wagi ITU-R BT.601: R*0,299 +
    G*0,587 + B*0,114) - niebieski/cyjanowy tekst napisów ma wtedy SZTUCZNIE
    zaniżoną "jasność" (waga niebieskiego to 0,114, prawie nic), mimo że
    wizualnie jest wystarczająco jasny/czytelny. Kanał V z HSV (po prostu
    max(R,G,B), bez ważenia) traktuje każdy kolor uczciwie - tego właśnie
    chcemy przy progu "jasny tekst niezależnie od koloru".
    """
    import cv2

    value_channel = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 2]
    _, mask = cv2.threshold(value_channel, C.OCR_BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
    return mask


def frame_changed(previous: NDArray[np.uint8] | None, current: NDArray[np.uint8]) -> bool:
    """Skip klatek po diffie (sekcja 8) - OCR jest drogi, nie odpalaj go bez potrzeby."""
    if previous is None or previous.shape != current.shape:
        return True
    return float(np.mean(previous != current)) >= C.OCR_DIFF_THRESHOLD


class TypewriterTracker:
    """Tryb typewriter: emituje tekst dopiero gdy przestaje się dopisywać (sekcja 8)."""

    def __init__(self, stability_frames: int = C.OCR_STABILITY_FRAMES) -> None:
        self.stability_frames = stability_frames
        self._history: deque[str] = deque(maxlen=stability_frames)
        self._last_emitted: str | None = None

    def observe(self, text: str) -> str | None:
        """Zwraca ustabilizowany tekst raz na stabilizację, inaczej None (jeszcze się zmienia/pusty)."""
        self._history.append(text)
        if len(self._history) < self.stability_frames or not text:
            return None
        if len(set(self._history)) == 1 and text != self._last_emitted:
            self._last_emitted = text
            return text
        return None


class OcrSource:
    name = "ocr"

    def __init__(
        self,
        priority: int,
        db_path: str,
        region: ScreenRegion,
        *,
        capture: ScreenCapture | None = None,
        engine: OcrEngine | None = None,
        clock=monotonic,
        stability_frames: int = C.OCR_STABILITY_FRAMES,
        notes_only: bool = False,
    ) -> None:
        self.priority = priority
        self.db_path = db_path
        self.region = region
        # Drugie źródło obok moda gry (user 2026-11-06: "jak jest jakaś kartka z tekstem"):
        # dialogi daje mod, tu tylko notatki. RapidOCR zwraca blok na wiersz, a notatka to
        # jedna długa linia bazy, więc cały odczyt regionu dopasowujemy jako jeden tekst.
        self.notes_only = notes_only
        self._capture = capture or MssCapture(region)
        self._engine = engine or RapidOcrEngine()
        self.clock = clock
        # Konfigurowalne (user, 2026-09-11: "da się przyśpieszyć dopasowania?") -
        # niżej = szybsza reakcja, ale większe ryzyko złapania jeszcze
        # dopisującego się (animowanego) tekstu i złego dopasowania.
        self.stability_frames = stability_frames
        self._stop = Event()
        self._done = Event()
        self._thread: Thread | None = None
        self._events: Queue[LineHit] = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        self._error: BaseException | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        with closing(sqlite3.connect(Path(self.db_path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("SELECT gram, line_id FROM ngrams LIMIT 0")
            conn.execute("SELECT id, original_ms, speaker FROM lines LIMIT 0")
        self._stop.clear()
        self._done.clear()
        self._error = None
        self._events = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        self._thread = Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        conn: sqlite3.Connection | None = None
        tracker = TypewriterTracker(stability_frames=self.stability_frames)
        previous_processed: NDArray[np.uint8] | None = None
        last_candidates: list[tuple[str, OcrBox]] = []
        # Real bug 2026-09-11 (Gas Station Case, na żywo): niektóre gry pokazują
        # w regionie CAŁĄ HISTORIĘ ostatnich kwestii naraz (rosnący stos w dół),
        # nie tylko bieżącą linię. Branie tylko ostatniego (najnowszego) bloku
        # gubiło starsze kwestie, jeśli dwie pojawiły się razem w jednej klatce
        # (dialog leci szybko) - nigdy nie dostawały własnego zdarzenia. Zamiast
        # tego pamiętamy, co już wyemitowaliśmy, i po każdej stabilizacji
        # kolejkujemy WSZYSTKIE nowe bloki w kolejności od góry (top-to-bottom =
        # kolejność zwracana przez RapidOCR), nie tylko ostatni.
        #
        # Real bug 2026-09-11: dedup na SUROWYM tekście OCR łapał tylko dokładnie
        # identyczny odczyt - przy długo wyświetlonej, statycznej kwestii RapidOCR
        # czasem zwraca lekko inny tekst klatka do klatki (szum rozpoznawania:
        # inna interpunkcja, spacja), więc "nowy" (choć inny o jeden znak) tekst
        # przechodził dedup i kwestia grała drugi/trzeci raz. Dedup po `line_id`
        # dopasowanej linii jest stabilny - fuzzy match i tak trafia w tę samą
        # linię mimo drobnego szumu OCR.
        emitted: deque[int] = deque(maxlen=C.OCR_EMITTED_HISTORY)
        try:
            conn = sqlite3.connect(Path(self.db_path).resolve().as_uri() + "?mode=ro", uri=True)
            notes = {line for line, ref in conn.execute("SELECT id, source_ref FROM lines")
                     if (ref or "").startswith(C.MOD_READABLE_REF_PREFIXES)} if self.notes_only else None
            while not self._stop.is_set():
                frame = self._capture.grab()
                # Real bug 2026-09-11 (Gas Station Case, na żywo, zmierzone): diff na
                # SUROWEJ klatce łapie ziarno/animację tła gry prześwitujące przez
                # półprzezroczysty pasek napisów - drogi recognize() (700ms-2,8s
                # zmierzone) odpalał się niemal na KAŻDEJ klatce mimo statycznego
                # tekstu, user zgłosił "strasznie wolno wykrywa dialogi". preprocess()
                # jest tani (próg jasności, pojedyncze ms) i usuwa ten szum - liczymy
                # diff na PRZETWORZONEJ (czarno-białej) klatce, nie surowej.
                processed = preprocess(frame)
                if frame_changed(previous_processed, processed):
                    # Klatka faktycznie inna - to jedyny moment, gdy warto wywołać drogi OCR.
                    previous_processed = processed
                    # Kartka to zwykle ciemny tekst na jasnym papierze - próg "jasny tekst" by go zjadł.
                    results = self._engine.recognize(frame if notes is not None else processed)
                    last_candidates = [(t, box) for t, confidence, box in results
                                       if confidence >= C.OCR_CONFIDENCE_MIN]
                # Nawet gdy klatka jest identyczna (ekran się ustabilizował), śledzenie
                # stabilizacji MUSI dostawać kolejne potwierdzenia ostatniego odczytu -
                # inaczej skip klatek po diffie nigdy nie pozwoliłby dobić do progu
                # OCR_STABILITY_FRAMES i tryb typewriter nigdy by nic nie wyemitował.
                # Identyfikator stabilizacji to sklejone bloki - dopasowanie i tak
                # dzieje się osobno, per blok, niżej.
                stable = tracker.observe(" \x1f ".join(text for text, _box in last_candidates))
                if stable:
                    # Real bug 2026-09-11 (Gas Station Case, zrzut ekranu usera): kolor
                    # tekstu wpływa na pewność OCR - niebieski blok czasem nie przechodzi
                    # progu pewności w PIERWSZEJ klatce (biały obok niego już tak), więc
                    # system widzi wtedy tylko biały, odtwarza go, a niebieski (wyżej w
                    # historii - powinien być odtworzony PIERWSZY) dochodzi dopiero w
                    # kolejnej klatce - "po fakcie". `last_candidates` jest posortowane
                    # góra->dół; jeśli nowy blok jest WYŻEJ niż coś już odtworzonego z tej
                    # samej listy, to spóźniony odczyt wcześniejszej kwestii, nie nowa -
                    # pomijamy go (zaburzenie kolejności byłoby gorsze niż jego brak).
                    blocks = last_candidates
                    if notes is not None and blocks:
                        blocks = [(" ".join(text for text, _box in blocks), blocks[0][1])]
                    matches = [match_text(conn, text) for text, _box in blocks]
                    if notes is not None:
                        matches = [m if m is not None and m.line_id in notes else None for m in matches]
                    last_emitted_index = max(
                        (i for i, m in enumerate(matches) if m is not None and m.line_id in emitted),
                        default=-1)
                    for index, match in enumerate(matches):
                        if match is None:
                            continue  # nic do zapamiętania - spróbujemy dopasować ponownie następnym razem
                        if match.line_id in emitted:
                            continue
                        if index < last_emitted_index:
                            continue  # spóźniony odczyt wcześniejszej kwestii - pomiń, nie zaburzaj kolejności
                        emitted.append(match.line_id)
                        _text, local_box = blocks[index]
                        # Box lokalny (względem przechwyconej klatki) -> bezwzględny na
                        # ekranie, dodając offset regionu - tego właśnie potrzebuje
                        # nakładka AR, żeby narysować tłumaczenie w prawym miejscu.
                        left, top, right, bottom = local_box
                        screen_box = (self.region.x + left, self.region.y + top,
                                     self.region.x + right, self.region.y + bottom)
                        hit = LineHit(match.line_id, match.score / C.PERCENT_SCALE, self.clock(),
                                     self.name, match.original_duration_ms, match.speaker,
                                     screen_box=screen_box)
                        try:
                            self._events.put_nowait(hit)
                        except Full:
                            raise RuntimeError("Odbiorca nie nadąża z odbiorem LineHit") from None
                self._stop.wait(C.OCR_CAPTURE_INTERVAL_MS / C.MS_PER_SECOND)
        except BaseException as exc:
            self._error = exc
        finally:
            if conn is not None:
                conn.close()
            self._capture.close()
            self._done.set()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(C.LIVE_STOP_TIMEOUT_S)
            if self._thread.is_alive():
                raise RuntimeError("OcrSource nie zakończył pracy w terminie")
            self._thread = None

    def events(self):
        if self._thread is None:
            return
        while not self._done.is_set() or not self._events.empty():
            try:
                yield self._events.get(timeout=C.LIVE_POLL_S)
            except Empty:
                continue
        if self._error is not None:
            raise self._error
