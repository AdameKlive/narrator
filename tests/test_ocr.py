"""Testy M7: n-gramy, dopasowanie OCR, preprocessing, tryb typewriter, OcrSource."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from shared.db import connect
from shared.models import LineHit
from shared.ocr_match import match_text, ngrams
from studio.ocr_index.build_index import build_index
from runtime.sources.ocr import (
    OcrSource,
    RapidOcrEngine,
    ScreenRegion,
    TypewriterTracker,
    _merge_wrapped_lines,
    frame_changed,
    preprocess,
)


@pytest.fixture
def db(tmp_path: Path):
    conn = connect(tmp_path / "lines.db")
    yield conn
    conn.close()


def insert_line(conn, *, source_text: str, normalized: str | None = None,
                original_ms: int | None = None, speaker: str | None = None) -> int:
    cursor = conn.execute(
        "INSERT INTO lines(source_text, normalized, original_ms, speaker) VALUES(?,?,?,?)",
        (source_text, normalized if normalized is not None else source_text, original_ms, speaker),
    )
    conn.commit()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


# --- ngrams / shared/ocr_match.py ---

def test_ngrams_trigrams_of_short_word():
    assert ngrams("kot") == {"kot"}


def test_ngrams_longer_text():
    grams = ngrams("Uważaj!")
    assert "uwa" in grams
    assert len(grams) == len("uważaj!") - 2


def test_ngrams_empty_string_is_empty_set():
    assert ngrams("") == set()


def test_match_text_finds_indexed_line(db, tmp_path: Path):
    insert_line(db, source_text="Watch out behind you!", normalized="watch out behind you!")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)
    conn = connect(db_path)
    match = match_text(conn, "watch out behind you!")
    assert match is not None
    assert match.score >= 70
    conn.close()


def test_match_text_below_threshold_returns_none(db, tmp_path: Path):
    insert_line(db, source_text="A completely unrelated sentence about pandas")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)
    conn = connect(db_path)
    assert match_text(conn, "xyz totally different gibberish qq") is None
    conn.close()


def test_match_text_too_short_query_returns_none(db, tmp_path: Path):
    insert_line(db, source_text="Hi")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)
    conn = connect(db_path)
    assert match_text(conn, "ab") is None
    conn.close()


def test_build_index_reruns_cleanly(tmp_path: Path):
    db_path = tmp_path / "lines.db"
    conn = connect(db_path)
    insert_line(conn, source_text="Repeated text here")
    conn.close()
    first = build_index(db_path)
    second = build_index(db_path)
    assert first == second  # DELETE FROM ngrams na starcie - bez duplikatów


# --- frame_changed ---

def test_frame_changed_identical_arrays_false():
    frame = np.zeros((10, 10, 3), dtype=np.uint8)
    assert frame_changed(frame.copy(), frame) is False


def test_frame_changed_none_previous_true():
    assert frame_changed(None, np.zeros((5, 5, 3), dtype=np.uint8)) is True


def test_frame_changed_different_shape_true():
    a = np.zeros((5, 5, 3), dtype=np.uint8)
    b = np.zeros((6, 6, 3), dtype=np.uint8)
    assert frame_changed(a, b) is True


def test_frame_changed_large_diff_true():
    a = np.zeros((10, 10, 3), dtype=np.uint8)
    b = np.full((10, 10, 3), 255, dtype=np.uint8)
    assert frame_changed(a, b) is True


# --- preprocess (real cv2, lekkie) ---

def test_preprocess_bright_text_survives_threshold():
    frame = np.zeros((20, 60, 3), dtype=np.uint8)
    frame[5:15, 5:55] = 255  # jasny prostokąt na czarnym tle
    mask = preprocess(frame)
    assert mask.shape == (20, 60)
    assert mask[10, 30] == 255
    assert mask[2, 2] == 0


def test_preprocess_blue_text_survives_where_luminance_would_fail():
    """Real bug 2026-09-11 (Gas Station Case, zrzut ekranu usera): tekst
    niebieski/cyjanowy wizualnie jasny wypadał "ciemny" pod starą, ważoną
    luminancją (BGR2GRAY, waga niebieskiego 0,114) i ginął pod progiem."""
    frame = np.zeros((20, 60, 3), dtype=np.uint8)
    # BGR: niebieski/cyjanowy, jasny (V=max(B,G,R)=220) ale ważona luminancja
    # (0,299*100 + 0,587*200 + 0,114*220 = 172,4) wypadłaby PONIŻEJ progu 180.
    frame[5:15, 5:55] = (220, 200, 100)  # B=220, G=200, R=100
    mask = preprocess(frame)
    assert mask[10, 30] == 255


# --- _merge_wrapped_lines ---

def _box(top: int, bottom: int) -> list[list[int]]:
    return [[0, top], [100, top], [100, bottom], [0, bottom]]


def test_merge_wrapped_lines_joins_tightly_spaced_lines():
    # Real bug 2026-09-11: kwestia zawinięta na 2 linie w jednym dymku
    # ("...it still" / "amazes me") wchodziła do kolejki jako 2 osobne
    # kandydaty - user słyszał 2 niespójne audio zamiast jednej wypowiedzi.
    ordered = [
        (_box(0, 20), "it still", 0.9),
        (_box(25, 45), "amazes me", 0.95),  # przerwa 5px << 1,5x wysokości linii (20px)
    ]
    merged = _merge_wrapped_lines(ordered)
    assert merged == [("it still amazes me", 0.9, (0, 0, 100, 45))]  # box scalony (top z pierwszego, bottom z drugiego)


def test_merge_wrapped_lines_keeps_far_apart_entries_separate():
    ordered = [
        (_box(0, 20), "Oh, hey, Dan.", 0.9),
        (_box(100, 120), "Not a single bite", 0.95),  # przerwa 80px >> 1,5x 20px
    ]
    merged = _merge_wrapped_lines(ordered)
    assert merged == [("Oh, hey, Dan.", 0.9, (0, 0, 100, 20)), ("Not a single bite", 0.95, (0, 100, 100, 120))]


def test_merge_wrapped_lines_orders_top_to_bottom_even_if_input_reversed():
    ordered = sorted(
        [(_box(100, 120), "Not a single bite", 0.95), (_box(0, 20), "Oh, hey, Dan.", 0.9)],
        key=lambda item: min(p[1] for p in item[0]),
    )
    merged = _merge_wrapped_lines(ordered)
    assert [text for text, _confidence, _box in merged] == ["Oh, hey, Dan.", "Not a single bite"]


# --- RapidOCR - PRAWDZIWY silnik, nie mock ---

def test_rapid_ocr_engine_reads_rendered_text():
    image = Image.new("RGB", (300, 60), color=(0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.text((10, 15), "Uwazaj za soba", fill=(255, 255, 255))
    frame = np.array(image)
    engine = RapidOcrEngine()
    results = engine.recognize(frame)
    assert results
    text, confidence, box = results[0]
    assert "waz" in text.casefold() or "uwa" in text.casefold()
    assert 0.0 <= confidence <= 1.0
    left, top, right, bottom = box
    assert right > left and bottom > top  # real box, nie zaślepka


# --- TypewriterTracker ---

def test_typewriter_tracker_needs_stability_frames_before_emitting():
    tracker = TypewriterTracker(stability_frames=2)
    assert tracker.observe("Uwa") is None       # 1. odczyt, jeszcze się dopisuje
    assert tracker.observe("Uważaj") is None    # inny tekst - reset stabilizacji
    assert tracker.observe("Uważaj") == "Uważaj"  # 2. identyczny z rzędu - stabilny


def test_typewriter_tracker_does_not_reemit_same_text():
    tracker = TypewriterTracker(stability_frames=2)
    tracker.observe("Tekst")
    tracker.observe("Tekst")
    assert tracker.observe("Tekst") is None  # już wyemitowany, nic się nie zmieniło


def test_typewriter_tracker_ignores_empty_text():
    tracker = TypewriterTracker(stability_frames=2)
    assert tracker.observe("") is None
    assert tracker.observe("") is None


def test_typewriter_tracker_emits_again_after_new_line():
    tracker = TypewriterTracker(stability_frames=2)
    tracker.observe("Pierwsza")
    assert tracker.observe("Pierwsza") == "Pierwsza"
    tracker.observe("Druga")
    assert tracker.observe("Druga") == "Druga"


# --- OcrSource: pełna integracja na atrapach (bez prawdziwego ekranu) ---

class FakeCapture:
    """Kolejne klatki z listy; po wyczerpaniu powtarza ostatnią (statyczny ekran)."""

    def __init__(self, frames: list[np.ndarray]) -> None:
        self.frames = frames
        self.index = 0
        self.closed = False

    def grab(self) -> np.ndarray:
        frame = self.frames[min(self.index, len(self.frames) - 1)]
        self.index += 1
        return frame

    def close(self) -> None:
        self.closed = True


class FakeOcrEngine:
    """Zwraca kolejne teksty ze skryptu, niezależnie od zawartości klatki."""

    def __init__(self, texts: list[str]) -> None:
        self.texts = texts
        self.calls = 0

    def recognize(self, frame: np.ndarray) -> list[tuple[str, float, tuple[int, int, int, int]]]:
        text = self.texts[min(self.calls, len(self.texts) - 1)]
        self.calls += 1
        return [(text, 1.0, (0, 0, 10, 10))] if text else []


def _distinct_frames(n: int) -> list[np.ndarray]:
    """Klatki różniące się PO preprocessingu (przetworzonej, binarnej wersji),
    nie tylko w surowym pikselu - diff liczy się teraz na przetworzonej klatce
    (real bug 2026-09-11, patrz komentarz w OcrSource._run), więc jednolity kolor
    zmieniający się o 1 (np. fill_value=1,2,3...) dawałby identyczną, pustą
    (czarną) maskę za każdym razem i test przestałby wymuszać kolejne OCR.
    Naprzemienne wartości poniżej/powyżej OCR_BRIGHTNESS_THRESHOLD gwarantują,
    że binarna maska faktycznie się zmienia klatka do klatki."""
    return [np.full((4, 4, 3), fill_value=(220 if i % 2 else 40), dtype=np.uint8) for i in range(1, n + 1)]


def test_ocr_source_emits_hit_after_stable_text(db, tmp_path: Path, monkeypatch):
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    line_id = insert_line(db, source_text="Watch out behind you!", original_ms=2000, speaker="Marcus")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    capture = FakeCapture(_distinct_frames(3))
    engine = FakeOcrEngine(["Watch out behind you!", "Watch out behind you!", "Watch out behind you!"])
    source = OcrSource(1, str(db_path), ScreenRegion(x=0, y=0, width=4, height=4),
                       capture=capture, engine=engine)
    source.start()
    hits: list[LineHit] = []
    for hit in source.events():
        hits.append(hit)
        if hits:
            break
    source.stop()

    assert len(hits) == 1
    assert hits[0].line_id == line_id
    assert hits[0].source == "ocr"
    assert hits[0].speaker == "Marcus"
    assert hits[0].original_duration_ms == 2000


def test_ocr_source_hit_carries_screen_box_with_region_offset(db, tmp_path: Path, monkeypatch):
    """Nakładka AR (2026-09-12) rysuje tłumaczenie dokładnie tam, gdzie był
    oryginalny napis - LineHit.screen_box musi być bezwzględny na EKRANIE,
    nie względny do przechwyconej klatki (region.x/y jako offset)."""
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    line_id = insert_line(db, source_text="Watch out!")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    capture = FakeCapture(_distinct_frames(3))
    engine = FakeOcrEngine(["Watch out!"] * 3)  # FakeOcrEngine: box lokalny stały (0,0,10,10)
    source = OcrSource(1, str(db_path), ScreenRegion(x=300, y=500, width=100, height=50),
                       capture=capture, engine=engine)
    source.start()
    hit = next(iter(source.events()))
    source.stop()

    assert hit.line_id == line_id
    assert hit.screen_box == (300, 500, 310, 510)  # (300,500) offset regionu + box lokalny (0,0,10,10)
    assert capture.closed


def test_ocr_source_static_screen_still_stabilizes(db, tmp_path: Path, monkeypatch):
    """Regresja: skip klatek po diffie nie może zablokować stabilizacji na statycznym ekranie."""
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    line_id = insert_line(db, source_text="Frozen subtitle stays on screen")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    identical_frame = np.full((4, 4, 3), fill_value=7, dtype=np.uint8)
    capture = FakeCapture([identical_frame])  # ta sama klatka za każdym razem - brak diffu
    engine = FakeOcrEngine(["Frozen subtitle stays on screen"])
    source = OcrSource(1, str(db_path), ScreenRegion(x=0, y=0, width=4, height=4),
                       capture=capture, engine=engine)
    source.start()
    hit = next(iter(source.events()))
    source.stop()

    assert hit.line_id == line_id
    assert engine.calls == 1  # OCR wywołany raz - reszta stabilizacji z cache'u ostatniego odczytu


def test_ocr_source_ignores_raw_pixel_noise_that_does_not_change_mask(db, tmp_path: Path, monkeypatch):
    """Real bug 2026-09-11 (Gas Station Case, zmierzone na żywo): recognize()
    zajmował 700ms-2,8s i odpalał się niemal na KAŻDEJ klatce, bo tło gry
    (ziarno/animacja pod półprzezroczystym paskiem napisów) cały czas zmienia
    surowe piksele, mimo że sam tekst stoi w miejscu. Diff musi liczyć się na
    PRZETWORZONEJ (binarnej) klatce - kolorowy szum poniżej progu jasności
    znika w preprocessingu i nie powinien wymuszać kolejnego (drogiego) OCR."""
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    line_id = insert_line(db, source_text="Static subtitle behind noisy background")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    # Wszystkie klatki są RÓŻNE w surowym pikselu (ciemny szum tła się zmienia),
    # ale wszystkie są POD progiem jasności (40 < 180) - po preprocessingu dają
    # tę samą, pustą (czarną) maskę.
    noisy_dark_frames = [np.full((4, 4, 3), fill_value=30 + i, dtype=np.uint8) for i in range(10)]
    capture = FakeCapture(noisy_dark_frames)
    engine = FakeOcrEngine(["Static subtitle behind noisy background"])
    source = OcrSource(1, str(db_path), ScreenRegion(x=0, y=0, width=4, height=4),
                       capture=capture, engine=engine)
    source.start()
    hit = next(iter(source.events()))
    source.stop()

    assert hit.line_id == line_id
    assert engine.calls == 1  # szum w surowym pikselu NIE wymusił kolejnych (drogich) OCR


def test_ocr_source_no_hit_below_stability(db, tmp_path: Path, monkeypatch):
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    insert_line(db, source_text="Never fully appears")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    # Tekst dopisuje się w nieskończoność - nigdy się nie stabilizuje.
    capture = FakeCapture(_distinct_frames(5))
    engine = FakeOcrEngine(["N", "Ne", "Nev", "Neve", "Never"])
    source = OcrSource(1, str(db_path), ScreenRegion(x=0, y=0, width=4, height=4),
                       capture=capture, engine=engine)
    source.start()
    import time
    time.sleep(0.05)
    # events() po stop() zawsze zwraca pusty generator (wątek wyzerowany) - sprawdzamy
    # bezpośrednio kolejkę, żeby odróżnić "nic nie trafiło" od "nie da się już odebrać".
    assert source._events.empty()
    source.stop()


class FakeMultiBlockOcrEngine:
    """Zwraca kilka osobnych bloków na wywołanie - jak gra pokazująca historię
    kilku ostatnich kwestii naraz w jednym regionie (real bug: Gas Station Case,
    2026-09-11, patrz komentarz przy `candidates[-1]` w runtime/sources/ocr.py)."""

    def __init__(self, blocks_per_call: list[list[str]]) -> None:
        self.blocks_per_call = blocks_per_call
        self.calls = 0

    def recognize(self, frame: np.ndarray) -> list[tuple[str, float, tuple[int, int, int, int]]]:
        blocks = self.blocks_per_call[min(self.calls, len(self.blocks_per_call) - 1)]
        self.calls += 1
        # Boxy rosnące w dół (i*20), jak kolejne linie historii dialogu na ekranie.
        return [(text, 1.0, (0, i * 20, 100, i * 20 + 18)) for i, text in enumerate(blocks)]


def test_ocr_source_queues_both_blocks_not_just_newest(db, tmp_path: Path, monkeypatch):
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    older = insert_line(db, source_text="Oh, hey, Dan.")
    newest = insert_line(db, source_text="Not a single bite")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    capture = FakeCapture(_distinct_frames(3))
    # Każde wywołanie zwraca DWA bloki naraz (stara + nowa kwestia razem na ekranie) -
    # gdyby kod dalej brał tylko ostatni blok, "Oh, hey, Dan." nigdy nie dostałoby
    # własnego zdarzenia (real bug 2026-09-11: user zgłosił, że starsza kwestia w
    # takim układzie w ogóle nie jest czytana). Oba muszą trafić do kolejki, w
    # kolejności od góry.
    engine = FakeMultiBlockOcrEngine([["Oh, hey, Dan.", "Not a single bite"]] * 3)
    source = OcrSource(1, str(db_path), ScreenRegion(x=0, y=0, width=4, height=4),
                       capture=capture, engine=engine)
    source.start()
    hits: list[LineHit] = []
    for hit in source.events():
        hits.append(hit)
        if len(hits) == 2:
            break
    source.stop()

    assert [hit.line_id for hit in hits] == [older, newest]


def test_ocr_source_skips_late_arriving_earlier_block(db, tmp_path: Path, monkeypatch):
    """Real bug 2026-09-11 (Gas Station Case, zrzut ekranu usera): niebieski
    tekst nie przeszedł progu pewności OCR w pierwszej klatce (biały obok
    niego - tak), więc system zagrał najpierw biały (niższy w historii), a
    dopiero potem "spóźniony" niebieski (wyższy w historii, powinien być
    PIERWSZY). Taki spóźniony, wcześniejszy blok ma być pominięty, nie
    zagrany po fakcie i psujący kolejność."""
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    earlier = insert_line(db, source_text="Just heading home, I like stopping by after work")
    later = insert_line(db, source_text="And who do you work for?")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    capture = FakeCapture(_distinct_frames(6))
    engine = FakeMultiBlockOcrEngine([
        # Pierwsze klatki: niebieski ("earlier") nie przeszedł progu pewności -
        # widać tylko biały ("later"), mimo że wizualnie jest NIŻEJ na ekranie.
        ["And who do you work for?"], ["And who do you work for?"],
        # Niebieski w końcu się odczytał - oba bloki, w poprawnej kolejności Y (góra->dół).
        ["Just heading home, I like stopping by after work", "And who do you work for?"],
        ["Just heading home, I like stopping by after work", "And who do you work for?"],
    ])
    source = OcrSource(1, str(db_path), ScreenRegion(x=0, y=0, width=4, height=4),
                       capture=capture, engine=engine)
    source.start()
    from queue import Empty
    hits: list[LineHit] = []
    for _ in range(30):
        try:
            hits.append(source._events.get(timeout=0.2))
        except Empty:
            break
    source.stop()

    # "later" zagrane raz (pierwszy odczyt), "earlier" NIGDY - spóźniony, pominięty
    # zamiast zagrany po fakcie i psujący kolejność.
    assert [hit.line_id for hit in hits] == [later]


def test_ocr_source_dedups_by_matched_line_not_raw_text(db, tmp_path: Path, monkeypatch):
    """Real bug 2026-09-11: przy długo wyświetlonej, statycznej kwestii RapidOCR
    czasem zwraca lekko inny tekst klatka do klatki (szum rozpoznawania) - dedup
    na surowym tekście łapał to jako "nowy" blok i kwestia grała po raz drugi.
    Fuzzy match trafia w tę samą linię mimo szumu - dedup musi być po line_id."""
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    line_id = insert_line(db, source_text="Yeah, I've always lived in the forest")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    capture = FakeCapture(_distinct_frames(6))
    # Kolejne odczyty tego samego, statycznego napisu - lekko inny szum OCR za
    # każdym razem (brak przecinka, inna spacja), ale ten sam sens/linia.
    engine = FakeMultiBlockOcrEngine([
        ["Yeah, I've always lived in the forest"], ["Yeah, I've always lived in the forest"],
        ["Yeah Ive always lived in the forest"], ["Yeah Ive always lived in the forest"],
    ])
    source = OcrSource(1, str(db_path), ScreenRegion(x=0, y=0, width=4, height=4),
                       capture=capture, engine=engine)
    source.start()
    from queue import Empty
    hits: list[LineHit] = []
    for _ in range(20):
        try:
            hits.append(source._events.get(timeout=0.2))
        except Empty:
            break
    source.stop()

    assert [hit.line_id for hit in hits] == [line_id]  # dokładnie RAZ, nie dwa


def test_ocr_source_does_not_reemit_already_seen_block(db, tmp_path: Path, monkeypatch):
    """Blok, który już trafił do kolejki, nie wraca drugi raz mimo że nadal
    widnieje na ekranie w kolejnych, rosnących odczytach historii."""
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    older = insert_line(db, source_text="Oh, hey, Dan.")
    newest = insert_line(db, source_text="Not a single bite")
    db.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    capture = FakeCapture(_distinct_frames(6))
    engine = FakeMultiBlockOcrEngine([
        ["Oh, hey, Dan."], ["Oh, hey, Dan."],
        ["Oh, hey, Dan.", "Not a single bite"], ["Oh, hey, Dan.", "Not a single bite"],
    ])
    source = OcrSource(1, str(db_path), ScreenRegion(x=0, y=0, width=4, height=4),
                       capture=capture, engine=engine)
    source.start()
    hits: list[LineHit] = []
    for hit in source.events():
        hits.append(hit)
        if len(hits) == 2:
            break
    source.stop()

    assert [hit.line_id for hit in hits] == [older, newest]
