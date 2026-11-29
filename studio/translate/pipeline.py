"""Orkiestracja tłumaczenia: sceny, dwa przejścia, QA, checkpointing (sekcja 6.3).

Wznawialność jest naturalna dzięki schematowi z M0: linia bez `translation`
to linia do zrobienia. Nie potrzeba osobnej tabeli checkpointów - przerwane
tłumaczenie 30 tys. linii wznawia się samym `SELECT ... WHERE translation IS NULL`.
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from pydantic import BaseModel

from shared import constants as C
from shared.models import RawLine, LineKind
from studio.translate.base import Translator
from studio.translate.characters import CharacterBook
from studio.translate.glossary import Glossary
from studio.translate.memory import lookup, remember
from studio.translate.qa import COMMENTARY_RE, PREAMBLE_RE, check_line, is_untranslated


@dataclass(frozen=True)
class TranslatedLineResult:
    """Konkretna implementacja `TranslatedLine` Protocol z base.py - backendy jej używają."""

    source: RawLine
    translation: str


def _row_to_line(row: sqlite3.Row) -> RawLine:
    kind = LineKind(row["kind"]) if row["kind"] else None
    return RawLine(text=row["normalized"], speaker=row["speaker"], context_id=row["context_id"], kind=kind)


PENDING_FILTER_SQL = "translation IS NULL AND trim(normalized) != ''"
# Puste normalized (widziane w praktyce: ~1821/3995 w artifacts/lines_full.db,
# resztki innych narzędzi np. M1) nie ma czego tłumaczyć - inaczej Bielik
# dostaje pusty prompt, zwraca pusty tekst, a ETA liczy je jak zwykłe linie.


def pending_scenes(conn: sqlite3.Connection) -> Iterator[list[sqlite3.Row]]:
    """Grupuje niedokończone linie po context_id, dzieli na sceny <= SCENE_MAX_LINES."""
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        f"SELECT id, source_text, normalized, speaker, context_id, kind, original_ms "
        f"FROM lines WHERE {PENDING_FILTER_SQL} ORDER BY context_id, id"
    ).fetchall()
    scene: list[sqlite3.Row] = []
    current_context = object()
    for row in rows:
        if row["context_id"] != current_context or len(scene) >= C.SCENE_MAX_LINES:
            if scene:
                yield scene
            scene = []
            current_context = row["context_id"]
        scene.append(row)
    if scene:
        yield scene


class PipelineReport(BaseModel):
    """Liczba przetłumaczonych scen/linii i linii oflagowanych do korekty ręcznej."""

    scenes: int = 0
    lines: int = 0
    flagged: int = 0


def _call_with_retry(
    fn: Callable[[], list],
    *,
    attempts: int = C.TRANSLATE_RETRY_ATTEMPTS,
    backoff_s: float = C.TRANSLATE_RETRY_BACKOFF_S,
    sleep: Callable[[float], None] = time.sleep,
) -> list:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - retry dowolnego błędu backendu
            last_error = exc
            if attempt + 1 < attempts:
                sleep(backoff_s * (attempt + 1))
    assert last_error is not None
    raise last_error


def repair_translations(conn: sqlite3.Connection) -> int:
    """Cofa do tłumaczenia linie zepsute starym przebiegiem: oryginał zapisany bez flagi albo
    komentarz modelu. Linie z qa:untranslated już dostały swoje trzy próby, a poprawione ręcznie
    (reviewed) zostają. Razem z audio i pamięcią tłumaczeń, która rozlewała błąd na powtórki."""
    broken = [(line_id, normalized) for line_id, source, normalized, translation, flags in conn.execute(
                  "SELECT id, source_text, normalized, translation, qa_flags FROM lines "
                  "WHERE translation IS NOT NULL AND reviewed = 0")
              if (is_untranslated(source, translation) and C.QA_FLAG_UNTRANSLATED not in (flags or ""))
              or COMMENTARY_RE.match(translation) or PREAMBLE_RE.match(translation)]
    conn.executemany("UPDATE lines SET translation=NULL, translation_alt=NULL, audio_hash=NULL, duration_ms=NULL, "
                     "qa_flags=NULL WHERE id=?", [(line_id,) for line_id, _ in broken])
    conn.executemany("DELETE FROM translation_memory WHERE normalized=?", [(key,) for _, key in broken])
    conn.commit()
    return len(broken)


def translate_all(
    conn: sqlite3.Connection,
    draft_translator: Translator,
    *,
    edit_translator: Translator | None = None,
    glossary: Glossary | None = None,
    characters: CharacterBook | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_line: Callable[[int, int, TranslatedLineResult], None] | None = None,
) -> PipelineReport:
    """Tłumaczy wszystkie linie bez `translation`. Bezpiecznie przerywalne - wznów tym samym wywołaniem.

    `on_line(zrobione, do_zrobienia_na_starcie, wynik)` - wywoływane po każdej
    zapisanej linii; CLI liczy z tego tempo/ETA (Bielik nie daje żadnego
    postępu sam z siebie, patrz `studio/translate/__main__.py`). Ziarnistość
    to jedna linia w bazie, ale w praktyce aktualizacja przychodzi raz na
    scenę (do `SCENE_MAX_LINES`), bo tyle trwa jedno wywołanie translate_scene.
    """
    glossary = glossary or Glossary({})
    characters = characters or CharacterBook({})
    glossary_terms = glossary.approved_terms()
    character_dicts = {name: card.model_dump() for name, card in characters.root.items()}
    total_pending = conn.execute(f"SELECT COUNT(*) FROM lines WHERE {PENDING_FILTER_SQL}").fetchone()[0]

    report = PipelineReport()
    scenes_since_checkpoint = 0
    for scene_rows in pending_scenes(conn):
        scene_lines = [_row_to_line(row) for row in scene_rows]

        # Pozycyjnie, nie po tekście - krótkie linie ("Tak.") powtarzają się w scenie.
        ordered_drafts: list[TranslatedLineResult | None] = [None] * len(scene_rows)
        pending_indices: list[int] = []
        pending_lines: list[RawLine] = []
        for index, (row, line) in enumerate(zip(scene_rows, scene_lines)):
            cached = lookup(conn, row["normalized"])
            if cached is not None:
                ordered_drafts[index] = TranslatedLineResult(source=line, translation=cached)
            else:
                pending_indices.append(index)
                pending_lines.append(line)

        if pending_lines:
            fresh = _call_with_retry(
                lambda lines=pending_lines: draft_translator.translate_scene(
                    lines, glossary_terms, character_dicts
                ),
                sleep=sleep,
            )
            if len(fresh) != len(pending_lines):
                raise ValueError("Translator zwrócił inną liczbę linii niż otrzymał")
            for index, result in zip(pending_indices, fresh):
                ordered_drafts[index] = TranslatedLineResult(source=result.source, translation=result.translation)

        finals: list[TranslatedLineResult] = [draft for draft in ordered_drafts if draft is not None]

        if edit_translator is not None:
            edit_input = [
                RawLine(text=draft.translation, speaker=draft.source.speaker,
                        context_id=draft.source.context_id, kind=draft.source.kind)
                for draft in finals
            ]
            edited = _call_with_retry(
                lambda lines=edit_input: edit_translator.translate_scene(
                    lines, glossary_terms, character_dicts
                ),
                sleep=sleep,
            )
            if len(edited) != len(finals):
                raise ValueError("Redaktor zwrócił inną liczbę linii niż otrzymał")
            finals = [
                TranslatedLineResult(source=draft.source, translation=edited_result.translation)
                for draft, edited_result in zip(finals, edited)
            ]

        for row, result in zip(scene_rows, finals):
            flags = check_line(row["source_text"], result.translation,
                               original_ms=row["original_ms"], glossary=glossary)
            # Drugi wariant tylko dla oflagowanych - reszta linii nie potrzebuje
            # 2x kosztu tlumaczenia (patrz decyzja wlasciciela 2026-09-08/09).
            alt_translation = None
            if flags:
                try:
                    alt = draft_translator.translate_scene([result.source], glossary_terms, character_dicts)
                    if alt and alt[0].translation != result.translation:
                        alt_translation = alt[0].translation
                except Exception:  # noqa: BLE001 - wzbogacenie opcjonalne, nie ma blokowac zapisu glownego tlumaczenia
                    pass
            conn.execute(
                "UPDATE lines SET translation=?, qa_flags=?, reviewed=0, translation_alt=? WHERE id=?",
                (result.translation, json.dumps(flags) if flags else None, alt_translation, row["id"]),
            )
            if not is_untranslated(row["source_text"], result.translation):
                remember(conn, row["normalized"], result.translation)
            report.lines += 1
            report.flagged += bool(flags)
            if on_line is not None:
                on_line(report.lines, total_pending, result)

        report.scenes += 1
        scenes_since_checkpoint += 1
        if scenes_since_checkpoint >= C.TRANSLATE_CHECKPOINT_SCENES:
            conn.commit()
            scenes_since_checkpoint = 0

    conn.commit()
    return report
