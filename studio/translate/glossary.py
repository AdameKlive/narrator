"""Glosariusz - nazwy własne, przedmioty, lokacje (sekcja 6.3).

LLM proponuje kandydatów, człowiek zatwierdza, potem wymuszane w każdym
prompcie. Bez tego "Ashen One" byłoby pięcioma różnymi rzeczami.
"""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, RootModel


class GlossaryEntry(BaseModel):
    """Jeden wpis - termin źródłowy i wymuszone tłumaczenie."""

    translation: str
    approved: bool = False
    note: str | None = None


class Glossary(RootModel[dict[str, GlossaryEntry]]):
    """`glossary.json` - klucz to termin źródłowy (case-insensitive przy dopasowaniu)."""

    def approved_terms(self) -> dict[str, str]:
        """Tylko zatwierdzone wpisy - to jest to, co wolno wymuszać w promptach."""
        return {term: entry.translation for term, entry in self.root.items() if entry.approved}

    def propose(self, term: str, translation: str, note: str | None = None) -> None:
        """LLM/człowiek dodaje kandydata - domyślnie niezatwierdzony."""
        self.root[term] = GlossaryEntry(translation=translation, approved=False, note=note)

    def approve(self, term: str) -> None:
        if term not in self.root:
            raise KeyError(f"Nieznany termin glosariusza: {term}")
        self.root[term].approved = True

    @classmethod
    def load(cls, path: Path) -> Glossary:
        if not path.is_file():
            return cls({})
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, path: Path) -> None:
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
