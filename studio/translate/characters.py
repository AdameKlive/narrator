"""Karty postaci - rejestr, wiek, przekleństwa, tik językowy (sekcja 6.3).

To robi największą różnicę między "maszynowym" a "ludzkim" tłumaczeniem.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, RootModel


class CharacterCard(BaseModel):
    """Jeden wpis w `characters.json`, klucz słownika to `speaker` z RawLine."""

    address_form: Literal["ty", "pan"] = "ty"  # rejestr: "per ty" / "per pan"
    age: int | None = None
    curses: bool = False
    tic: str | None = None
    note: str | None = None


class CharacterBook(RootModel[dict[str, CharacterCard]]):
    """`characters.json` - słownik speaker -> CharacterCard."""

    def get(self, speaker: str | None) -> CharacterCard:
        """Domyślna karta dla postaci bez wpisu (albo bez `speaker` w ogóle)."""
        if speaker is None:
            return CharacterCard()
        return self.root.get(speaker, CharacterCard())

    @classmethod
    def load(cls, path: Path) -> CharacterBook:
        if not path.is_file():
            return cls({})
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, path: Path) -> None:
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
