"""Backend Translator: Claude API (sekcja 6.3). Wymaga pakietu `anthropic` i klucza.

Nigdy nie wywoływany bez jawnego klucza - brak `ANTHROPIC_API_KEY` (albo
przekazanego wprost) kończy się czytelnym błędem, nie cichą awarią.
"""
from __future__ import annotations

import json
from os import environ

from shared import constants as C
from shared.models import RawLine
from studio.translate.pipeline import TranslatedLineResult

_SYSTEM_PROMPT = (
    "Jesteś redaktorem tłumaczeń gier na polski. Tłumaczysz sceną, nie linia "
    "po linii - zachowaj spójność między liniami. Styl lektorski: neutralny, "
    "kondensujący, bez gry aktorskiej w tekście. Zachowaj dosłownie wszystkie "
    "placeholdery (np. {PLAYER}, %s, <color=...>, [KEY]) na tych samych "
    "miejscach względem treści. Wymuszaj podane tłumaczenia terminów z "
    "glosariusza. Zwróć WYŁĄCZNIE tablicę JSON stringów, jedna pozycja na "
    "linię wejściową, w tej samej kolejności, bez komentarza."
)


class ClaudeTranslator:
    name = "claude"

    def __init__(self, api_key: str | None = None, model: str = C.ANTHROPIC_TRANSLATE_MODEL) -> None:
        self.api_key = api_key or environ.get("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise ValueError("Brak ANTHROPIC_API_KEY - podaj klucz albo ustaw zmienną środowiskową")
        self.model = model
        self._client = None

    def _get_client(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as exc:
                raise ImportError('Zainstaluj: pip install "anthropic"') from exc
            self._client = anthropic.Anthropic(api_key=self.api_key)
        return self._client

    def translate_scene(
        self,
        lines: list[RawLine],
        glossary: dict[str, str],
        characters: dict[str, dict],
    ) -> list[TranslatedLineResult]:
        if not lines:
            return []
        payload = {
            "glossary": glossary,
            "characters": characters,
            "lines": [
                {"text": line.text, "speaker": line.speaker, "kind": line.kind.value if line.kind else None}
                for line in lines
            ],
        }
        client = self._get_client()
        response = client.messages.create(
            model=self.model,
            max_tokens=C.TRANSLATE_HTTP_TIMEOUT_S * 8,  # zgrubny limit proporcjonalny do sceny
            system=_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        translations = json.loads(text)
        if not isinstance(translations, list) or len(translations) != len(lines):
            raise ValueError("Claude nie zwrócił tablicy JSON o długości sceny")
        return [TranslatedLineResult(source=line, translation=str(item))
                for line, item in zip(lines, translations)]
