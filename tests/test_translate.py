"""Testy M6: glosariusz, karty postaci, QA, translation memory, pipeline scen."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from shared.db import connect
from shared.models import LineKind, RawLine
from studio.translate import memory
from studio.translate.characters import CharacterBook, CharacterCard
from studio.translate.glossary import Glossary
from studio.translate.pipeline import PipelineReport, TranslatedLineResult, pending_scenes, translate_all
from studio.translate.qa import check_line


class FakeTranslator:
    """Tłumacz-atrapa: dopisuje prefiks, liczy wywołania - bez sieci/kluczy."""

    def __init__(self, prefix: str = "PL: ", fail_times: int = 0) -> None:
        self.prefix = prefix
        self.fail_times = fail_times
        self.calls = 0
        self.seen_lines = 0

    def translate_scene(self, lines, glossary, characters):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise ConnectionError("symulowana awaria backendu")
        self.seen_lines += len(lines)
        return [TranslatedLineResult(source=line, translation=self.prefix + line.text) for line in lines]


@pytest.fixture
def db(tmp_path: Path):
    conn = connect(tmp_path / "lines.db")
    yield conn
    conn.close()


def insert_line(conn, *, text: str, context_id: str, original_ms: int | None = None,
                speaker: str | None = None, kind: str = "dialog") -> int:
    cursor = conn.execute(
        "INSERT INTO lines(source_text, normalized, speaker, context_id, kind, original_ms) "
        "VALUES(?,?,?,?,?,?)",
        (text, text, speaker, context_id, kind, original_ms),
    )
    conn.commit()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


# --- glossary ---

def test_glossary_only_approved_terms_are_enforced():
    glossary = Glossary({})
    glossary.propose("Ashen One", "Popielny")
    assert glossary.approved_terms() == {}
    glossary.approve("Ashen One")
    assert glossary.approved_terms() == {"Ashen One": "Popielny"}


def test_glossary_roundtrip(tmp_path: Path):
    path = tmp_path / "glossary.json"
    glossary = Glossary({})
    glossary.propose("Firelink", "Ognisko")
    glossary.approve("Firelink")
    glossary.save(path)
    restored = Glossary.load(path)
    assert restored.approved_terms() == {"Firelink": "Ognisko"}


def test_glossary_missing_file_is_empty(tmp_path: Path):
    assert Glossary.load(tmp_path / "brak.json").approved_terms() == {}


def test_glossary_approve_unknown_term_raises():
    with pytest.raises(KeyError):
        Glossary({}).approve("Nieznany")


# --- characters ---

def test_character_book_default_for_missing_speaker():
    book = CharacterBook({})
    card = book.get("Ktoś")
    assert card == CharacterCard()
    assert card.address_form == "ty"


def test_character_book_roundtrip(tmp_path: Path):
    path = tmp_path / "characters.json"
    book = CharacterBook({"Marcus": CharacterCard(address_form="pan", curses=True, tic="he he he")})
    book.save(path)
    restored = CharacterBook.load(path)
    assert restored.get("Marcus").curses is True
    assert restored.get("Marcus").tic == "he he he"


def test_character_book_none_speaker_gets_default():
    assert CharacterBook({}).get(None) == CharacterCard()


# --- qa ---

def test_qa_placeholder_mismatch_flagged():
    flags = check_line("Hello {PLAYER}!", "Cześć!", original_ms=None)
    assert "qa:placeholder" in flags


def test_qa_placeholder_preserved_ok():
    flags = check_line("Hello {PLAYER}!", "Cześć {PLAYER}!", original_ms=None)
    assert flags == []


def test_qa_number_mismatch_flagged():
    flags = check_line("You got 5 coins", "Masz 10 monet", original_ms=None)
    assert "qa:number" in flags


def test_qa_empty_translation_flagged():
    assert check_line("Tekst", "   ", original_ms=None) == ["qa:empty"]


def test_qa_glossary_violation_flagged():
    glossary = Glossary({})
    glossary.propose("Ashen One", "Popielny")
    glossary.approve("Ashen One")
    flags = check_line("Welcome, Ashen One.", "Witaj, wędrowcze.", original_ms=None, glossary=glossary)
    assert "qa:glossary" in flags


def test_qa_glossary_respected_not_flagged():
    glossary = Glossary({})
    glossary.propose("Ashen One", "Popielny")
    glossary.approve("Ashen One")
    flags = check_line("Welcome, Ashen One.", "Witaj, Popielny.", original_ms=None, glossary=glossary)
    assert "qa:glossary" not in flags


def test_qa_length_limit_flagged():
    # original_ms bardzo krótkie -> limit znaków bardzo mały
    flags = check_line("Hi", "To jest dużo za długie zdanie jak na tak krótką kwestię głosową.",
                       original_ms=200)
    assert "qa:length" in flags


def test_qa_length_within_limit_not_flagged():
    flags = check_line("Hi", "Cześć.", original_ms=5000)
    assert "qa:length" not in flags


def test_qa_ratio_flags_hallucinated_answer_without_original_ms():
    # Real przypadek 2026-09-09 (gra bez dubbingu, brak original_ms): Bielik
    # ROZWIĄZAŁ zagadkę matematyczną zamiast przetłumaczyć polecenie.
    source = "Continue the series: 2, 6, 12, 20, 30, ?"
    hallucinated = ("Kolejna liczba w serii to 42. Seria jest generowana przez dodawanie "
                    "kolejnych liczb naturalnych, zaczynając od 1, do poprzedniej liczby.")
    flags = check_line(source, hallucinated, original_ms=None)
    assert "qa:ratio" in flags


def test_qa_ratio_not_flagged_for_normal_length_translation():
    flags = check_line("Continue the series: 2, 6, 12, 20, 30, ?", "Kontynuuj serię: 2, 6, 12, 20, 30, ?",
                       original_ms=None)
    assert "qa:ratio" not in flags


def test_qa_ratio_not_flagged_for_short_translations_even_if_relatively_long():
    # "OK" -> "Dobrze" to 3x dłużej, ale oba są za krótkie by cokolwiek znaczyć.
    flags = check_line("OK", "Dobrze", original_ms=None)
    assert "qa:ratio" not in flags


def test_qa_ratio_only_applies_without_original_ms():
    # Z original_ms liczy się qa:length, nie qa:ratio - nie dublujemy flag.
    flags = check_line("Hi", "To jest dużo za długie zdanie jak na tak krótką kwestię głosową.",
                       original_ms=200)
    assert "qa:ratio" not in flags


# --- translation memory ---

def test_memory_roundtrip(db):
    assert memory.lookup(db, "kot") is None
    memory.remember(db, "kot", "cat")
    db.commit()
    assert memory.lookup(db, "kot") == "cat"


def test_memory_remember_overwrites(db):
    memory.remember(db, "kot", "cat")
    memory.remember(db, "kot", "kitten")
    db.commit()
    assert memory.lookup(db, "kot") == "kitten"


# --- pending_scenes / grouping ---

def test_pending_scenes_split_by_context_id(db):
    for i in range(3):
        insert_line(db, text=f"a{i}", context_id="ctxA")
    for i in range(2):
        insert_line(db, text=f"b{i}", context_id="ctxB")
    scenes = list(pending_scenes(db))
    assert [len(s) for s in scenes] == [3, 2]


def test_pending_scenes_caps_at_scene_max_lines(db, monkeypatch):
    import shared.constants as C
    monkeypatch.setattr(C, "SCENE_MAX_LINES", 2)
    for i in range(5):
        insert_line(db, text=f"x{i}", context_id="ctxA")
    scenes = list(pending_scenes(db))
    assert [len(s) for s in scenes] == [2, 2, 1]


def test_pending_scenes_ignores_already_translated(db):
    insert_line(db, text="a", context_id="ctxA")
    line_id = insert_line(db, text="b", context_id="ctxA")
    db.execute("UPDATE lines SET translation='b-pl' WHERE id=?", (line_id,))
    db.commit()
    scenes = list(pending_scenes(db))
    assert sum(len(s) for s in scenes) == 1


# --- translate_all: pipeline end-to-end na atrapie ---

def test_translate_all_writes_translation_and_qa(db):
    insert_line(db, text="Hello there", context_id="ctxA", original_ms=5000)
    translator = FakeTranslator()
    report = translate_all(db, translator, sleep=lambda s: None)
    assert report.lines == 1 and report.scenes == 1
    row = db.execute("SELECT translation, qa_flags FROM lines").fetchone()
    assert row[0] == "PL: Hello there"
    assert row[1] is None  # brak placeholderów/liczb -> brak flag


def test_translate_all_reuses_translation_memory(db):
    insert_line(db, text="Watch out!", context_id="ctxA")
    insert_line(db, text="Watch out!", context_id="ctxB")
    translator = FakeTranslator()
    translate_all(db, translator, sleep=lambda s: None)
    # Ta sama znormalizowana linia w dwóch scenach - drugi raz z pamięci, nie z backendu.
    assert translator.seen_lines == 1


def test_translate_all_is_resumable_after_translator_failure(db):
    insert_line(db, text="Linia jeden", context_id="ctxA")
    insert_line(db, text="Linia dwa", context_id="ctxB")
    failing = FakeTranslator(fail_times=10)  # zawsze pada, wyczerpie retry
    with pytest.raises(ConnectionError):
        translate_all(db, failing, sleep=lambda s: None)
    assert db.execute("SELECT COUNT(*) FROM lines WHERE translation IS NULL").fetchone()[0] == 2

    working = FakeTranslator()
    report = translate_all(db, working, sleep=lambda s: None)
    assert report.lines == 2
    assert db.execute("SELECT COUNT(*) FROM lines WHERE translation IS NULL").fetchone()[0] == 0


def test_translate_all_retries_before_succeeding(db):
    insert_line(db, text="Raz dwa trzy", context_id="ctxA")
    translator = FakeTranslator(fail_times=2)  # pada 2x, udaje się za 3. razem
    sleeps: list[float] = []
    report = translate_all(db, translator, sleep=sleeps.append)
    assert report.lines == 1
    assert len(sleeps) == 2  # dwie przerwy między trzema próbami


def test_translate_all_two_pass_uses_edit_translator(db):
    insert_line(db, text="Original text", context_id="ctxA")
    draft = FakeTranslator(prefix="DRAFT: ")
    edit = FakeTranslator(prefix="EDIT: ")
    translate_all(db, draft, edit_translator=edit, sleep=lambda s: None)
    translation = db.execute("SELECT translation FROM lines").fetchone()[0]
    assert translation == "EDIT: DRAFT: Original text"


def test_translate_all_handles_duplicate_lines_in_same_scene_positionally(db):
    # Dwie identyczne krótkie kwestie w JEDNEJ scenie - klucz po tekście by je pomylił.
    # Translation memory dedupuje między scenami/przebiegami, nie wewnątrz jednej sceny -
    # obie trafiają do backendu w tym samym wywołaniu, ale muszą wrócić na właściwe miejsca.
    insert_line(db, text="Tak.", context_id="ctxA")
    insert_line(db, text="Tak.", context_id="ctxA")
    translator = FakeTranslator()
    report = translate_all(db, translator, sleep=lambda s: None)
    assert report.lines == 2
    translations = [row[0] for row in db.execute("SELECT translation FROM lines ORDER BY id")]
    assert translations == ["PL: Tak.", "PL: Tak."]
    assert translator.seen_lines == 2


def test_translate_all_flags_qa_and_keeps_reviewed_false(db):
    insert_line(db, text="You got {ITEM}", context_id="ctxA")

    class DropsPlaceholder(FakeTranslator):
        def translate_scene(self, lines, glossary, characters):
            return [TranslatedLineResult(source=line, translation="Dostałeś przedmiot") for line in lines]

    report = translate_all(db, DropsPlaceholder(), sleep=lambda s: None)
    assert report.flagged == 1
    row = db.execute("SELECT qa_flags, reviewed FROM lines").fetchone()
    assert json.loads(row[0]) == ["qa:placeholder"]
    assert row[1] == 0


def test_translate_all_empty_db_is_noop(db):
    report = translate_all(db, FakeTranslator(), sleep=lambda s: None)
    assert report == PipelineReport()


def test_translate_all_skips_lines_with_empty_normalized_text(db):
    """Widziane w praktyce w artifacts/lines_full.db (~1821/3995, resztki M1) -
    pusty tekst nie ma czego tłumaczyć, a marnował całą ETA jako zwykłe linie."""
    insert_line(db, text="", context_id=None)
    insert_line(db, text="Watch out!", context_id="ctxA")
    translator = FakeTranslator()
    report = translate_all(db, translator, sleep=lambda s: None)
    assert report.lines == 1
    row = db.execute("SELECT translation FROM lines WHERE source_text=''").fetchone()
    assert row[0] is None  # pusta linia zostaje nietknięta, nie "przetłumaczona" na pusto


def test_translate_all_calls_on_line_with_running_count_and_fixed_total(db):
    """CLI liczy z tego ETA (Bielik sam nic nie mówi o postępie) - total musi
    być ustalony na starcie, nie przeliczany po drodze."""
    insert_line(db, text="Hello there", context_id="ctxA")
    insert_line(db, text="Watch out!", context_id="ctxB")
    seen: list[tuple[int, int, str]] = []
    translate_all(db, FakeTranslator(), sleep=lambda s: None,
                 on_line=lambda done, total, result: seen.append((done, total, result.translation)))
    assert [(done, total) for done, total, _ in seen] == [(1, 2), (2, 2)]
    assert seen[0][2] == "PL: Hello there"


def test_translate_all_generates_alt_only_for_flagged_lines(db):
    """Druga proba tlumaczenia (translation_alt) kosztuje wywolanie backendu -
    ma sie zdarzac TYLKO dla linii, ktore QA juz oflagowalo, nie dla wszystkich."""
    insert_line(db, text="You got {ITEM}", context_id="ctxFlagged")  # traci placeholder -> flaga
    insert_line(db, text="Hello", context_id="ctxOk")  # bez problemu -> bez flagi

    class DropsPlaceholderOnce(FakeTranslator):
        def translate_scene(self, lines, glossary, characters):
            self.calls += 1
            out = []
            for line in lines:
                if line.text == "You got {ITEM}":
                    # 1. wywolanie (draft): gubi placeholder -> flaga. 2. wywolanie (alt): inny, poprawny tekst.
                    text = "Dostałeś przedmiot" if self.calls == 1 else "Dostałeś {ITEM}"
                else:
                    text = self.prefix + line.text
                out.append(TranslatedLineResult(source=line, translation=text))
            return out

    translator = DropsPlaceholderOnce()
    translate_all(db, translator, sleep=lambda s: None)

    flagged = db.execute(
        "SELECT translation, translation_alt FROM lines WHERE source_text='You got {ITEM}'"
    ).fetchone()
    assert tuple(flagged) == ("Dostałeś przedmiot", "Dostałeś {ITEM}")

    ok = db.execute(
        "SELECT translation, translation_alt FROM lines WHERE source_text='Hello'"
    ).fetchone()
    assert tuple(ok) == ("PL: Hello", None)  # bez flagi -> bez drugiego wywolania, translation_alt pusty

    # 2 sceny (ctxFlagged, ctxOk) + 1 dodatkowe wywolanie na wariant alt dla ctxFlagged = 3
    assert translator.calls == 3


def test_translate_all_keeps_alt_none_when_second_attempt_matches_first(db):
    """Jesli druga proba da DOKLADNIE to samo tlumaczenie co pierwsza, nie ma
    sensu pokazywac go jako 'wariant 2' - to nie jest alternatywa."""
    insert_line(db, text="You got {ITEM}", context_id="ctxA")

    class DropsPlaceholderAlways(FakeTranslator):
        def translate_scene(self, lines, glossary, characters):
            return [TranslatedLineResult(source=line, translation="Dostałeś przedmiot") for line in lines]

    translate_all(db, DropsPlaceholderAlways(), sleep=lambda s: None)
    row = db.execute("SELECT translation_alt FROM lines").fetchone()
    assert row[0] is None
