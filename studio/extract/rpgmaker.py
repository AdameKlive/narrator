"""RPG Maker MV/MZ: komunikaty zdarzeń; bez interpretowania skryptów pluginów."""
from __future__ import annotations
from pathlib import Path
from typing import Iterator
from pydantic import BaseModel, Field
from shared.constants import (EXTRACT_CONFIDENT, EXTRACT_ABSENT, RPG_SHOW_TEXT, RPG_TEXT_LINE,
    RPG_CHOICES, RPG_SCROLL_TEXT, RPG_SCROLL_LINE, RPG_SPEAKER_INDEX)
from shared.models import RawLine, RawVoiceClip, LineKind
from studio.extract.common import LinkedExtractor, loose_audio

class Command(BaseModel):
    code: int
    indent: int = 0
    parameters: list[object] = Field(default_factory=list)

class Page(BaseModel):
    commands: list[Command] = Field(default_factory=list, alias="list")

class Event(BaseModel):
    id: int
    name: str = ""
    pages: list[Page] = Field(default_factory=list)
    commands: list[Command] = Field(default_factory=list, alias="list")

class MapData(BaseModel):
    events: list[Event | None]

class RpgMakerExtractor(LinkedExtractor):
    name = "rpgmaker"

    @staticmethod
    def root(game_path: Path) -> Path:
        return game_path / "www" if (game_path / "www" / "data").is_dir() else game_path

    def detect(self, game_path: Path) -> float:
        data = self.root(game_path) / "data"
        return EXTRACT_CONFIDENT if (data / "System.json").is_file() and any(data.glob("Map[0-9]*.json")) else EXTRACT_ABSENT

    def _commands(self, commands: list[Command], context: str) -> Iterator[RawLine]:
        index = 0
        while index < len(commands):
            command = commands[index]
            ref = f"{context}/command/{index}"
            if command.code in (RPG_SHOW_TEXT, RPG_SCROLL_TEXT):
                speaker = None
                if command.code == RPG_SHOW_TEXT and len(command.parameters) > RPG_SPEAKER_INDEX:
                    value = command.parameters[RPG_SPEAKER_INDEX]
                    speaker = str(value) if value else None
                continuation = RPG_TEXT_LINE if command.code == RPG_SHOW_TEXT else RPG_SCROLL_LINE
                text: list[str] = []
                index += 1
                while index < len(commands) and commands[index].code == continuation:
                    params = commands[index].parameters
                    if params and isinstance(params[0], str):
                        text.append(params[0])
                    index += 1
                if text:
                    yield RawLine(text="\n".join(text), speaker=speaker, context_id=context,
                                  source_ref=ref, kind=LineKind.DIALOG)
                continue
            if command.code == RPG_CHOICES and command.parameters and isinstance(command.parameters[0], list):
                for choice_index, choice in enumerate(command.parameters[0]):
                    if isinstance(choice, str) and choice:
                        yield RawLine(text=choice, context_id=context, source_ref=f"{ref}/choice/{choice_index}", kind=LineKind.UI)
            index += 1

    def extract_text(self, game_path: Path) -> Iterator[RawLine]:
        import json
        data = self.root(game_path) / "data"
        for path in sorted(data.glob("Map[0-9]*.json")):
            document = MapData.model_validate_json(path.read_text(encoding="utf-8-sig"))
            for event in document.events:
                if event is not None:
                    for page_index, page in enumerate(event.pages):
                        yield from self._commands(page.commands, f"{path.stem}/event/{event.id}/page/{page_index}")
        common = data / "CommonEvents.json"
        if common.exists():
            for value in json.loads(common.read_text(encoding="utf-8-sig")):
                if value is not None:
                    event = Event.model_validate(value)
                    yield from self._commands(event.commands, f"CommonEvents/event/{event.id}")

    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]:
        # MV/MZ nie definiuje standardowego voice-over. ID = ścieżka względem audio.
        # SE/BGM nie jest automatycznie uznawane za kwestię; link wymaga dokładnego ID.
        yield from loose_audio(self.root(game_path) / "audio")
