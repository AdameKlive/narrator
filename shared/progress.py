"""Jednolity postęp długich zadań CLI + szacowany czas do końca (ETA) dla GUI.

User 2026-10-23: "dać wszędzie ETA bo to robi 30 min już". Każde długie zadanie
(ekstrakcja, tłumaczenie, synteza, indeks odcisku, OCR napisów w filmie) wypisuje
wiersz `@postep <etap> <zrobione> <wszystkie>`; GUI (CliRunnerTab, kreator) go nie
pokazuje w logu, tylko zamienia w pasek i "zostało ~12 min".
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from shared import constants as C

PROGRESS_LINE = re.compile(r'^@postep (\S+) (\d+) (\d+)\s*$')
STAGE_NAMES = {
    'tekst': 'Teksty z gry', 'nagrania': 'Nagrania z gry', 'pliki': 'Przeszukiwanie plików gry',
    'tlumaczenie': 'Tłumaczenie', 'synteza': 'Nagrywanie lektora', 'odcisk': 'Rozpoznawanie nagrań',
    'napisy_obraz': 'Odczyt napisów z obrazu', 'indeks_ocr': 'Indeks napisów',
}


class Reporter:
    """Wypisuje postęp, ale nie częściej niż co PROGRESS_MIN_INTERVAL_S (plus zawsze
    ostatni krok) - 1 mln plików nie może zasypać potoku GUI milionem wierszy."""

    def __init__(self, stage: str, total: int) -> None:
        self.stage, self.total = stage, max(total, 0)
        self._last: float | None = None  # pierwszy wiersz zawsze od razu - GUI pokazuje pasek od startu

    def __call__(self, done: int) -> None:
        now = time.monotonic()
        if self._last is None or done >= self.total or now - self._last >= C.PROGRESS_MIN_INTERVAL_S:
            self._last = now
            print(f'@postep {self.stage} {min(done, self.total)} {self.total}', flush=True)


def parse(line: str) -> tuple[str, int, int] | None:
    match = PROGRESS_LINE.match(line.strip())
    return (match[1], int(match[2]), int(match[3])) if match else None


def format_eta(seconds: float) -> str:
    if seconds < 60:
        return 'mniej niż minuta'
    minutes = round(seconds / 60)
    if minutes < 60:
        return f'~{minutes} min'
    return f'~{minutes // 60} h {minutes % 60} min'


@dataclass
class Eta:
    """Szacunek z tempa od początku etapu; zmiana etapu zaczyna liczenie od nowa.
    Bez szacunku, dopóki nie ma dość danych - wczesne "zostało 3 h" tylko straszy."""

    stage: str = ''
    started: float = field(default_factory=time.monotonic)
    first_done: int = 0

    def update(self, stage: str, done: int, total: int, now: float | None = None) -> str:
        now = time.monotonic() if now is None else now
        if stage != self.stage or done < self.first_done:
            self.stage, self.started, self.first_done = stage, now, done
        name = STAGE_NAMES.get(stage, stage)
        percent = 100 * done // total if total else 0
        text = f'{name}: {done} / {total} ({percent}%)'
        elapsed, progressed = now - self.started, done - self.first_done
        if total and done < total and elapsed >= C.PROGRESS_ETA_MIN_S and progressed > 0:
            text += ' · zostało ' + format_eta(elapsed / progressed * (total - done))
        elif total and done >= total:
            text += ' · gotowe'
        return text
