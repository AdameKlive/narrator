"""QA automatyczne: placeholdery, liczby, terminy z glosariusza, limit długości.

Odrzucone linie idą do kolejki ręcznej (sekcja 6.3) - tu tylko wykrywanie,
kolejka ręczna to `reviewed=0` + niepuste `qa_flags` w tabeli `lines`.
"""
from __future__ import annotations

import re

from shared import constants as C
from studio.translate.glossary import Glossary

_PLACEHOLDER_RE = re.compile("|".join(C.PLACEHOLDER_PATTERNS))
_NUMBER_RE = re.compile(r"\d+")


def _placeholders(text: str) -> list[str]:
    return _PLACEHOLDER_RE.findall(text)


# Komentarz modelu zamiast przekładu - lektor przeczytałby go na głos.
COMMENTARY_RE = re.compile(
    r"\s*(got it\b|okay, let|let's tackle|dobra, przeanaliz|przeanalizuj|wygląda na to, że (tekst|wiadomość)"
    r"|przepraszam, ale nie mogę|i'm sorry|it seems like the text|ten tekst jest)", re.IGNORECASE)
# Wstęp, po którym często stoi dobry przekład - zdejmujemy, nie odrzucamy.
PREAMBLE_RE = re.compile(
    r"\s*(oto\s+(polskie\s+)?(przetłumaczony\s+tekst|tłumaczenie|przekład)[^:\n]*:|tłumaczenie:|przekład:"
    r"|polish:|pl:)\s*", re.IGNORECASE)


def _letters(text: str) -> str:
    return re.sub(r"[\W\d_]+", "", _PLACEHOLDER_RE.sub(" ", text)).casefold()


def is_untranslated(source_text: str, translation: str) -> bool:
    """Oryginał zamiast przekładu. Odgłosy "[grunt]" i same znaki nie mają czego tłumaczyć."""
    if re.fullmatch(r"\s*\[[^\]]*\]\s*", source_text):
        return False
    letters = _letters(source_text)
    return bool(letters) and letters == _letters(translation)


def check_line(
    source_text: str,
    translation: str,
    *,
    original_ms: int | None,
    glossary: Glossary | None = None,
) -> list[str]:
    """Zwraca listę flag QA (puste = bez zastrzeżeń). Nie rzuca wyjątków."""
    flags: list[str] = []
    if not translation.strip():
        return [C.QA_FLAG_EMPTY]

    if is_untranslated(source_text, translation):
        flags.append(C.QA_FLAG_UNTRANSLATED)

    if sorted(_placeholders(source_text)) != sorted(_placeholders(translation)):
        flags.append(C.QA_FLAG_PLACEHOLDER)

    source_numbers = sorted(_NUMBER_RE.findall(source_text))
    translation_numbers = sorted(_NUMBER_RE.findall(translation))
    if source_numbers != translation_numbers:
        flags.append(C.QA_FLAG_NUMBER)

    if glossary is not None:
        lowered_translation = translation.casefold()
        for term, expected in glossary.approved_terms().items():
            if term.casefold() in source_text.casefold() and expected.casefold() not in lowered_translation:
                flags.append(C.QA_FLAG_GLOSSARY)
                break

    if original_ms is not None and original_ms > 0:
        limit_chars = original_ms / C.MS_PER_SECOND * C.LEKTOR_CHARS_PER_SECOND
        if len(translation) > limit_chars:
            flags.append(C.QA_FLAG_LENGTH)
    elif (len(translation) > C.QA_RATIO_MIN_CHARS
         and len(translation) > len(source_text) * C.QA_RATIO_MAX_MULTIPLIER):
        # Brak original_ms (gra bez dubbingu) - qa:length się nie liczy, ale
        # nieproporcjonalnie długie tłumaczenie krótkiego tekstu to zwykle
        # model "odpowiadający" na tekst zamiast go tłumaczyć, nie prawdziwy
        # przekład (patrz komentarz przy stałych w shared/constants.py).
        flags.append(C.QA_FLAG_RATIO)

    return flags
