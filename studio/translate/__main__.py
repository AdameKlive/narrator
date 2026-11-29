"""CLI Studio: `python -m studio.translate <lines.db> --backend ollama|claude [...]` (sekcja 11: CLI przed GUI)."""
from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path
import time

from shared import constants as C
from shared.db import connect
from shared.models import RawLine
from studio.translate.characters import CharacterBook
from studio.translate.glossary import Glossary
from studio.translate.pipeline import PENDING_FILTER_SQL, translate_all


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


class _Progress:
    """Bielik (w odróżnieniu od Claude) sam z siebie nie daje żadnego wglądu w
    postęp - tempo/ETA liczymy tu, z rzeczywistego czasu między liniami.
    Wołane po KAŻDEJ linii (jedno wywołanie HTTP do Ollamy), nie dopiero po
    całej scenie (do 30 linii) - inaczej cisza trwa kilka minut na start."""

    # Okno do liczenia tempa - dłuższe od PARALLEL_REQUESTS, żeby uśredniać
    # po kilku "falach" równoległych zapytań, nie tylko po jednej.
    _RATE_WINDOW = 20

    def __init__(self, total: int) -> None:
        self.total = total
        self.done = 0
        self.start = time.monotonic()
        self._last = self.start
        # Średnia z ostatnich N linii, nie od startu - inaczej jednorazowe
        # ładowanie modelu (kilkanaście-kilkadziesiąt sekund na linię 1)
        # zawyża ETA aż do samego końca zamiast zniknąć po kilkunastu liniach.
        self._recent: deque[float] = deque(maxlen=self._RATE_WINDOW)

    def report(self, translation: str) -> None:
        self.done += 1
        now = time.monotonic()
        self._recent.append(now - self._last)
        self._last = now
        rate = sum(self._recent) / len(self._recent)
        eta = rate * max(0, self.total - self.done)
        preview = translation[:C.TRANSLATE_PROGRESS_PREVIEW_CHARS]
        if len(translation) > C.TRANSLATE_PROGRESS_PREVIEW_CHARS:
            preview += "..."
        fraction = self.done / self.total if self.total else 1.0
        print(f"{self.done}/{self.total} ({fraction:.1%}) | {rate:.2f} s/linia śr. | "
             f"ETA {_format_duration(eta)} | {preview}", flush=True)
        print(f"@postep tlumaczenie {self.done} {self.total}", flush=True)


def _make_translator(name: str, model: str | None, url: str | None, parallel: int | None = None):
    if name == "claude":
        from studio.translate.claude_backend import ClaudeTranslator
        kwargs = {"model": model} if model else {}
        return ClaudeTranslator(**kwargs)
    if name == "ollama":
        from studio.translate.ollama_backend import OllamaTranslator
        kwargs = {}
        if model:
            kwargs["model"] = model
        if url:
            kwargs["url"] = url
        if parallel:
            kwargs["parallel_requests"] = parallel
        return OllamaTranslator(**kwargs)
    raise ValueError(f"Nieznany backend: {name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("--backend", choices=["claude", "ollama"], default="ollama")
    parser.add_argument("--edit-backend", choices=["claude", "ollama"], default=None,
                        help="Drugie przejście redakcyjne - pomiń dla samego draftu")
    parser.add_argument("--model")
    parser.add_argument("--edit-model")
    parser.add_argument("--url", help="Adres Ollama, jeśli inny niż domyślny")
    parser.add_argument("--parallel", type=int, default=None,
                        help=f"Równoległe zapytania HTTP do Ollamy (tylko backend ollama, "
                             f"domyślnie {C.OLLAMA_PARALLEL_REQUESTS}; 1 = po staremu sekwencyjnie)")
    parser.add_argument("--glossary", type=Path, default=Path("glossary.json"))
    parser.add_argument("--characters", type=Path, default=Path("characters.json"))
    args = parser.parse_args()

    conn = connect(args.db)
    draft = _make_translator(args.backend, args.model, args.url, args.parallel)
    edit = (_make_translator(args.edit_backend, args.edit_model, args.url, args.parallel)
           if args.edit_backend else None)
    glossary = Glossary.load(args.glossary)
    characters = CharacterBook.load(args.characters)

    total_pending = conn.execute(f"SELECT COUNT(*) FROM lines WHERE {PENDING_FILTER_SQL}").fetchone()[0]
    print(f"Do przetłumaczenia: {total_pending} linii "
         f"(model={getattr(draft, 'model', args.backend)}). Pierwsza może być wolna - ładowanie modelu.",
         flush=True)
    progress = _Progress(total_pending)

    on_line = None
    if hasattr(draft, "on_translated"):
        # Realny postęp z każdego wywołania Ollamy - nie dopiero po całej scenie.
        # Real bug 2026-10-23 (BL2): linie oznaczone przez QA idą do modelu drugi raz
        # i licznik dochodził do 2007/1911 (105%) - każda linia liczy się raz.
        counted: set[tuple[str, str | None, str | None]] = set()

        def report_once(line: RawLine, translation: str) -> None:
            key = (line.text, line.context_id, line.source_ref)
            if key not in counted:
                counted.add(key)
                progress.report(translation)
        draft.on_translated = report_once
    else:
        on_line = (lambda done, total, result: progress.report(result.translation))

    report = translate_all(conn, draft, edit_translator=edit, glossary=glossary, characters=characters,
                           on_line=on_line)
    print(report.model_dump_json(indent=2))
    conn.close()


if __name__ == "__main__":
    main()
