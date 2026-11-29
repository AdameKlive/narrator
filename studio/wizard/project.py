"""Stan kreatora "Nowa gra" na dysku + plan i postęp kroku "Zrób lektora".

Jeden folder roboczy na grę (artifacts/<nazwa>/): lines.db, audio/, result.json
i narrator_project.json z tym, co laik wybrał w kreatorze. Ten folder jest od
razu voice packiem dla "Test w grze" (synteza zapisuje audio obok bazy, sekcja 6.5).
Każdy etap (tłumaczenie, synteza, indeks) sam wznawia się od miejsca przerwania,
więc "Wznów" po zamknięciu programu to po prostu ponowne uruchomienie planu.
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
import time
import unicodedata
from collections import deque
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from shared import constants as C

STAGES_ORDER = ("new", "extracted", "voice", "building", "ready")
_PACK_AUDIO_NAME = re.compile(r"^[0-9a-f]{64}\.opus$")
_TRANSLATE_PROGRESS = re.compile(r"^(\d+)/(\d+) \(")


class WizardProject(BaseModel):
    game_name: str
    game_dir: Path
    work_dir: Path
    app_id: str | None = None
    extractor: str | None = None
    has_dubbing: bool | None = None
    voice_name: str | None = None
    voice_path: str | None = None
    game_process: str | None = None
    region_file: Path | None = None
    stage: str = "new"
    updated: float = 0.0

    @property
    def db_path(self) -> Path:
        return self.work_dir / "lines.db"

    @property
    def audio_dir(self) -> Path:
        return self.work_dir / "audio"

    @property
    def project_file(self) -> Path:
        return self.work_dir / C.WIZARD_PROJECT_FILENAME

    def reached(self, stage: str) -> bool:
        return STAGES_ORDER.index(self.stage) >= STAGES_ORDER.index(stage)

    def advance(self, stage: str) -> None:
        """Nigdy nie cofa - ponowne wejście w krok 2 nie kasuje wybranego głosu."""
        if not self.reached(stage):
            self.stage = stage

    def save(self) -> None:
        self.updated = time.time()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.project_file.with_suffix(".tmp")
        temporary.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        temporary.replace(self.project_file)

    @classmethod
    def load(cls, path: Path) -> WizardProject:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))


def slugify(name: str) -> str:
    name = re.sub(r"['’`]", "", name)  # "Barker's" -> "barkers", nie "barker_s"
    ascii_name = unicodedata.normalize("NFKD", name.replace("ł", "l").replace("Ł", "L"))
    ascii_name = ascii_name.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "_", ascii_name).strip("_") or "gra"


def _all_projects(artifacts: Path) -> list[WizardProject]:
    projects = []
    for path in artifacts.glob(f"*/{C.WIZARD_PROJECT_FILENAME}"):
        try:
            projects.append(WizardProject.load(path))
        except (OSError, ValueError):
            continue  # uszkodzony plik jednej gry nie może zablokować kreatora
    return projects


def recent_projects(artifacts: Path = Path(C.WIZARD_ARTIFACTS_DIR)) -> list[WizardProject]:
    projects = sorted(_all_projects(artifacts), key=lambda project: project.updated, reverse=True)
    return projects[:C.WIZARD_RECENT_LIMIT]


@dataclass(frozen=True)
class PackInfo:
    """Folder gry w artifacts/ - z kreatora (project) albo zrobiony ręcznie w trybie
    zaawansowanym (tylko lines.db, project=None - np. gas_station_omnivoice)."""

    name: str
    work_dir: Path
    project: WizardProject | None
    size_bytes: int
    updated: float


def folder_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def list_packs(artifacts: Path = Path(C.WIZARD_ARTIFACTS_DIR)) -> list[PackInfo]:
    """Wszystkie paczki lektora do pokazania i usunięcia z GUI (user 2026-10-23:
    "usunąć wcześniejsze paczki do innych gier z poziomu GUI"). Foldery bez bazy
    (stare pomiary deweloperskie w artifacts/) nie są paczkami - pomijamy je."""
    packs = []
    if not artifacts.is_dir():
        return packs
    for folder in sorted(p for p in artifacts.iterdir() if p.is_dir()):
        project_file = folder / C.WIZARD_PROJECT_FILENAME
        project = None
        if project_file.is_file():
            try:
                project = WizardProject.load(project_file)
            except (OSError, ValueError):
                project = None
        if project is None and not (folder / "lines.db").is_file():
            continue
        updated = project.updated if project and project.updated else folder.stat().st_mtime
        packs.append(PackInfo(project.game_name if project else folder.name, folder, project,
                              folder_size(folder), updated))
    return sorted(packs, key=lambda pack: pack.updated, reverse=True)


def delete_pack(work_dir: Path, artifacts: Path = Path(C.WIZARD_ARTIFACTS_DIR)) -> None:
    """Usuwa folder paczki. Tylko bezpośredni podfolder artifacts/ z bazą albo plikiem
    projektu - błąd ścieżki nie może skasować gry ani niczego poza Narratorem."""
    import shutil
    import stat

    target, root = work_dir.resolve(), artifacts.resolve()
    if target.parent != root:
        raise ValueError(f"Odmowa: {target} nie jest folderem paczki w {root}")
    if not ((target / "lines.db").is_file() or (target / C.WIZARD_PROJECT_FILENAME).is_file()):
        raise ValueError(f"Odmowa: {target} nie wygląda na paczkę lektora (brak lines.db i pliku projektu)")

    def _retry_read_only(function, path, _error) -> None:
        os.chmod(path, stat.S_IWRITE)  # pliki tylko do odczytu blokowały rmtree na Windows
        function(path)

    shutil.rmtree(target, onerror=_retry_read_only)


def project_for_game(name: str, game_dir: Path, app_id: str | None = None,
                     artifacts: Path = Path(C.WIZARD_ARTIFACTS_DIR)) -> WizardProject:
    """Ta sama gra wybrana drugi raz wraca do swojego folderu, nie zaczyna od zera."""
    resolved = game_dir.resolve()
    for project in _all_projects(artifacts):
        if project.game_dir.resolve() == resolved:
            return project
    slug = slugify(name)
    work_dir = artifacts / slug
    suffix = 2
    while (work_dir / C.WIZARD_PROJECT_FILENAME).exists():
        work_dir = artifacts / f"{slug}_{suffix}"
        suffix += 1
    return WizardProject(game_name=name, game_dir=game_dir, work_dir=work_dir, app_id=app_id)


@dataclass(frozen=True)
class GameSummary:
    total: int = 0
    dialog: int = 0
    with_voice: int = 0
    translatable: int = 0
    translated: int = 0
    synth_total: int = 0
    with_audio: int = 0
    synth_failed: int = 0
    untranslated: int = 0
    fingerprinted: int = 0
    ocr_indexed: bool = False


def _open_ro(db_path: Path) -> sqlite3.Connection:
    # Tylko odczyt, z krótkim czekaniem - etap w tle właśnie zapisuje do tej bazy.
    return sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1.0)


def summarize(db_path: Path) -> GameSummary:
    if not db_path.is_file():
        return GameSummary()
    with closing(_open_ro(db_path)) as conn:
        def count(sql: str) -> int:
            return int(conn.execute(sql).fetchone()[0])

        has_voice = "voice_ref IS NOT NULL AND voice_ref != ''"
        translated = "translation IS NOT NULL AND trim(translation) != ''"
        failed = "qa_flags LIKE '%synthesis_failed%'"
        return GameSummary(
            total=count("SELECT COUNT(*) FROM lines WHERE trim(normalized) != '' OR " + has_voice),
            dialog=count("SELECT COUNT(*) FROM lines WHERE kind='dialog' AND trim(normalized) != ''"),
            with_voice=count(f"SELECT COUNT(*) FROM lines WHERE {has_voice} AND trim(normalized) != ''"),
            translatable=count("SELECT COUNT(*) FROM lines WHERE trim(normalized) != ''"),
            translated=count(f"SELECT COUNT(*) FROM lines WHERE trim(normalized) != '' AND translation IS NOT NULL"),
            synth_total=count(f"SELECT COUNT(*) FROM lines WHERE {translated} AND NOT ({failed})"),
            with_audio=count(f"SELECT COUNT(*) FROM lines WHERE {translated} AND audio_hash IS NOT NULL"),
            synth_failed=count(f"SELECT COUNT(*) FROM lines WHERE {failed}"),
            untranslated=count(f"SELECT COUNT(*) FROM lines WHERE qa_flags LIKE '%{C.QA_FLAG_UNTRANSLATED}%'"),
            fingerprinted=count("SELECT COUNT(*) FROM fingerprint_clips"),
            ocr_indexed=conn.execute("SELECT 1 FROM ngrams LIMIT 1").fetchone() is not None,
        )


def game_clip_count(audio_dir: Path) -> int:
    """Nagrania z gry do odcisku - bez audio lektora, które synteza kładzie w tym samym audio/."""
    if not audio_dir.is_dir():
        return 0
    return sum(1 for path in audio_dir.rglob("*")
               if path.suffix.lower() in C.FP_AUDIO_EXTENSIONS and not _PACK_AUDIO_NAME.match(path.name))


def guess_game_process(game_dir: Path) -> str | None:
    """Nazwa procesu do ściszania gry: UE uruchamia *-Shipping.exe, reszta - największy .exe."""
    candidates = [path for path in game_dir.rglob("*.exe")
                  if not any(word in path.name.lower() for word in C.WIZARD_NON_GAME_EXE)
                  and len(path.relative_to(game_dir).parts) <= 4]
    if not candidates:
        return None
    shipping = [path for path in candidates if path.stem.lower().endswith("shipping")]
    pool = shipping or candidates
    return max(pool, key=lambda path: path.stat().st_size).name


def extract_argv(project: WizardProject) -> list[str]:
    argv = [sys.executable, "-X", "utf8", "-u", "-m", "studio.extract",
            "--game", str(project.game_dir), "--output", str(project.work_dir)]
    for flag, tool in (("--vgmstream", C.WIZARD_DEFAULT_VGMSTREAM), ("--umodel", C.WIZARD_DEFAULT_UMODEL)):
        if Path(tool).is_file():
            argv += [flag, tool]
    return argv


@dataclass(frozen=True)
class StagePlan:
    key: str            # translate | fingerprint | ocr_index | synthesize
    title: str          # po ludzku, do paska postępu
    argv: list[str]
    est_s_per_item: float


def build_plan(project: WizardProject) -> list[StagePlan]:
    """Kolejność: odcisk PRZED syntezą - inaczej odcisk zindeksowałby też audio lektora (to samo audio/)."""
    python = [sys.executable, "-X", "utf8", "-u", "-m"]
    db = str(project.db_path)
    plan = []
    if project.has_dubbing:
        plan.append(StagePlan("fingerprint", "Uczenie się nagrań z gry",
                              python + ["studio.fingerprint", str(project.audio_dir), "--db", db,
                                        "--require-text", "--prune-popular-hashes"],
                              C.WIZARD_EST_FINGERPRINT_S))
    plan.append(StagePlan("translate", "Tłumaczenie na polski",
                          python + ["studio.translate", db, "--backend", "ollama",
                                    "--glossary", str(project.work_dir / "glossary.json"),
                                    "--characters", str(project.work_dir / "characters.json")],
                          C.WIZARD_EST_TRANSLATE_S))
    if not project.has_dubbing:
        plan.append(StagePlan("ocr_index", "Przygotowanie czytania napisów",
                              python + ["studio.ocr_index.build_index", db], C.WIZARD_EST_OCR_INDEX_S))
    plan.append(StagePlan("synthesize", "Nagrywanie lektora",
                          python + ["studio.synthesize", "--db", db, "--backend", C.WIZARD_TTS_BACKEND,
                                    "--voice", project.voice_path or ""],
                          C.WIZARD_EST_SYNTH_S))
    return plan


def stage_counts(key: str, summary: GameSummary, clips: int) -> tuple[int, int]:
    """(zrobione, wszystkich) dla etapu - z bazy, więc po wznowieniu od razu widać stan."""
    if key == "fingerprint":
        return min(summary.fingerprinted, clips), clips
    if key == "translate":
        return summary.translated, summary.translatable
    if key == "ocr_index":
        return int(summary.ocr_indexed), 1
    # Przed końcem tłumaczenia nie wiadomo, ile wyjdzie niepustych - szacujemy wszystkie do tłumaczenia.
    if summary.translated < summary.translatable:
        total = summary.translatable - summary.synth_failed
    else:
        total = summary.synth_total
    return min(summary.with_audio, total), total


def parse_translate_progress(line: str) -> tuple[int, int] | None:
    """`studio.translate` wypisuje "N/M (x%) | ..." po każdej linii; baza dostaje commit rzadziej."""
    match = _TRANSLATE_PROGRESS.match(line)
    return (int(match.group(1)), int(match.group(2))) if match else None


def format_duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return f"ok. {minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"ok. {hours} h {rest} min" if rest else f"ok. {hours} h"


@dataclass
class BuildProgress:
    """Jeden pasek dla wszystkich etapów: postęp ważony szacowanym czasem etapów."""

    plan: list[StagePlan]
    counts: dict[str, tuple[int, int]] = field(default_factory=dict)
    _rates: dict[str, deque[float]] = field(default_factory=dict)
    _last: dict[str, tuple[float, int]] = field(default_factory=dict)

    def rate(self, key: str) -> float:
        samples = self._rates.get(key)
        if samples:
            return sum(samples) / len(samples)
        return next(stage.est_s_per_item for stage in self.plan if stage.key == key)

    def update(self, key: str, done: int, total: int, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        previous = self._last.get(key)
        if previous is not None and done > previous[1]:
            per_item = (now - previous[0]) / (done - previous[1])
            self._rates.setdefault(key, deque(maxlen=C.WIZARD_SPEED_WINDOW)).append(per_item)
        if previous is None or done != previous[1]:
            self._last[key] = (now, done)
        self.counts[key] = (done, total)

    def remaining_s(self) -> float:
        return sum(max(0, total - done) * self.rate(key) for key, (done, total) in self.counts.items())

    def fraction(self) -> float:
        work = sum(total * self.rate(key) for key, (_, total) in self.counts.items())
        if work <= 0:
            return 1.0
        return min(1.0, sum(min(done, total) * self.rate(key)
                            for key, (done, total) in self.counts.items()) / work)

    def stage_done(self, key: str) -> bool:
        done, total = self.counts.get(key, (0, 1))
        return done >= total
