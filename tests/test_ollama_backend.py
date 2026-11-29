"""OllamaTranslator: tlumaczy linia po linii (prosty tekst, bez JSON sceny) -
patrz naglowek studio/translate/ollama_backend.py po co. Ollama nie jest
zawsze zainstalowana - mockujemy urlopen, logike prompt/parsing testujemy
naprawde (bez mocka: manualnie w tej sesji, przeciw prawdziwej Ollamie +
Bielik-11B-v3.0, work/bielik_eval/).
"""
from __future__ import annotations

from shared import constants as C

import json
from unittest.mock import MagicMock, patch

from shared.models import RawLine, LineKind
from studio.translate.ollama_backend import OllamaTranslator


def _fake_response(text: str) -> MagicMock:
    response = MagicMock()
    response.read.return_value = json.dumps({"response": text}).encode("utf-8")
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


def test_translate_scene_calls_once_per_line_not_as_json_batch():
    # parallel_requests=1: ta asercja czyta call_args_list[0] zakladajac
    # kolejnosc wywolan - z wiatkami rownoleglymi kolejnosc wejscia do
    # urlopen nie jest gwarantowana, testuje sie osobno (test ponizej).
    translator = OllamaTranslator(model="test-model", parallel_requests=1)
    lines = [RawLine(text="Hi there.", kind=LineKind.DIALOG),
              RawLine(text="Bye.", kind=LineKind.DIALOG)]
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response("Cześć."), _fake_response("Pa.")]
        results = translator.translate_scene(lines, glossary={}, characters={})

    assert [r.translation for r in results] == ["Cześć.", "Pa."]
    assert mock_urlopen.call_count == 2
    # Prompt to tekst linii owinięty znacznikami (nie zserializowany JSON
    # sceny - to był pierwotny bug), NIE goły tekst - patrz ollama_backend.py.
    first_request = mock_urlopen.call_args_list[0].args[0]
    body = json.loads(first_request.data)
    assert body["prompt"] == "<<<TEKST>>>\nHi there.\n<<<KONIEC>>>"
    assert "json" not in body  # brak format=json - Ollama zwraca zwykly tekst


def test_translate_scene_appends_glossary_note_to_system_prompt():
    translator = OllamaTranslator(model="test-model")
    lines = [RawLine(text="The Vault is near.", kind=LineKind.DIALOG)]
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response("Skarbiec jest blisko.")]
        translator.translate_scene(lines, glossary={"Vault": "Skarbiec"}, characters={})

    body = json.loads(mock_urlopen.call_args_list[0].args[0].data)
    assert '"Vault" -> "Skarbiec"' in body["system"]


def test_translate_scene_appends_character_note_for_matching_speaker():
    translator = OllamaTranslator(model="test-model")
    lines = [RawLine(text="Watch it!", speaker="Claptrap", kind=LineKind.DIALOG)]
    characters = {"Claptrap": {"address_form": "ty", "curses": False, "tic": "sam se dogaduje"}}
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response("Uważaj!")]
        translator.translate_scene(lines, glossary={}, characters=characters)

    body = json.loads(mock_urlopen.call_args_list[0].args[0].data)
    assert "sam se dogaduje" in body["system"]


def test_translate_scene_strips_wrapping_quotes_and_prefix():
    translator = OllamaTranslator(model="test-model")
    lines = [RawLine(text="Hi.", kind=LineKind.DIALOG)]
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response('Tłumaczenie: "Cześć."')]
        results = translator.translate_scene(lines, glossary={}, characters={})

    assert results[0].translation == "Cześć."


def test_translate_scene_empty_input_makes_no_requests():
    translator = OllamaTranslator(model="test-model")
    with patch("urllib.request.urlopen") as mock_urlopen:
        results = translator.translate_scene([], glossary={}, characters={})

    assert results == []
    mock_urlopen.assert_not_called()


def test_translate_scene_calls_on_translated_after_each_line_not_after_whole_scene():
    """CLI liczy z tego postep na zywo (po kazdym wywolaniu HTTP), nie dopiero
    po calej scenie do 30 linii - inaczej cisza trwa kilka minut na start."""
    seen: list[tuple[str, str]] = []
    translator = OllamaTranslator(model="test-model", parallel_requests=1,
                                  on_translated=lambda line, t: seen.append((line.text, t)))
    lines = [RawLine(text="Hi there.", kind=LineKind.DIALOG),
              RawLine(text="Bye.", kind=LineKind.DIALOG)]
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response("Cześć."), _fake_response("Pa.")]
        translator.translate_scene(lines, glossary={}, characters={})

    assert seen == [("Hi there.", "Cześć."), ("Bye.", "Pa.")]


def test_translate_scene_includes_previous_lines_as_context():
    """User (2026-09-12, po pełnym przejściu gry): "gubiło wątek/osobę" -
    każda linia tłumaczyła się kompletnie osobno. Druga i trzecia linia
    powinny dostać poprzednie linie SCENY jako kontekst w promptcie (sam
    oryginał, nie tłumaczenie - patrz komentarz w ollama_backend.py)."""
    translator = OllamaTranslator(model="test-model", parallel_requests=1)
    lines = [
        RawLine(text="He walked in.", speaker="Narrator", kind=LineKind.DIALOG),
        RawLine(text="Hi, Anna.", speaker="Marcus", kind=LineKind.DIALOG),
        RawLine(text="Hi.", speaker="Anna", kind=LineKind.DIALOG),
    ]
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response("Wszedł."), _fake_response("Cześć, Anna."),
                                    _fake_response("Cześć.")]
        translator.translate_scene(lines, glossary={}, characters={})

    first_prompt = json.loads(mock_urlopen.call_args_list[0].args[0].data)["prompt"]
    assert "Poprzednie kwestie" not in first_prompt  # pierwsza linia sceny - brak kontekstu

    third_prompt = json.loads(mock_urlopen.call_args_list[2].args[0].data)["prompt"]
    assert "Narrator: He walked in." in third_prompt
    assert "Marcus: Hi, Anna." in third_prompt
    assert "<<<TEKST>>>\nHi.\n<<<KONIEC>>>" in third_prompt  # tłumaczona linia dalej jasno oddzielona


def test_translate_scene_parallel_preserves_order_despite_finishing_out_of_order():
    # Linia 0 "spi" dluzej niz linia 1 - jesli watek 1 skonczy pierwszy,
    # wynik musi mimo to wyladowac na pozycji 0 (pipeline.py zippuje
    # pozycyjnie z wierszami bazy - przemieszanie zepsuloby zapis).
    import time

    def slow_urlopen(request, timeout=None):
        body = json.loads(request.data)
        # "Slow" w treści do PRZETŁUMACZENIA, nie samo wystąpienie gdziekolwiek
        # w promptcie - linia "Fast" ma teraz "Slow" w kontekście (poprzednia
        # linia sceny), więc luźny substring złapałby obie.
        if "<<<TEKST>>>\nSlow\n<<<KONIEC>>>" in body["prompt"]:
            time.sleep(0.15)
            return _fake_response("Wolno.")
        return _fake_response("Szybko.")

    translator = OllamaTranslator(model="test-model", parallel_requests=2)
    lines = [RawLine(text="Slow", kind=LineKind.DIALOG), RawLine(text="Fast", kind=LineKind.DIALOG)]
    with patch("urllib.request.urlopen", side_effect=slow_urlopen):
        results = translator.translate_scene(lines, glossary={}, characters={})

    assert [r.translation for r in results] == ["Wolno.", "Szybko."]


def test_translate_scene_parallel_is_faster_than_sequential():
    import time

    def delayed_urlopen(request, timeout=None):
        time.sleep(0.1)
        return _fake_response("X")

    lines = [RawLine(text=f"L{i}", kind=LineKind.DIALOG) for i in range(4)]

    translator_seq = OllamaTranslator(model="test-model", parallel_requests=1)
    with patch("urllib.request.urlopen", side_effect=delayed_urlopen):
        t0 = time.time()
        translator_seq.translate_scene(lines, glossary={}, characters={})
        sequential_time = time.time() - t0

    translator_par = OllamaTranslator(model="test-model", parallel_requests=4)
    with patch("urllib.request.urlopen", side_effect=delayed_urlopen):
        t0 = time.time()
        translator_par.translate_scene(lines, glossary={}, characters={})
        parallel_time = time.time() - t0

    assert parallel_time < sequential_time / 2


def test_marker_wrapped_response_is_unwrapped_and_rambling_retried():
    # Real bug 2026-10-23 (BL2): tłumaczenie owinięte w znaczniki promptu albo wywód
    # modelu o poleceniu trafiały do bazy - lektor czytałby je na głos.
    translator = OllamaTranslator(model="test-model", parallel_requests=1)
    lines = [RawLine(text="'Kay.", kind=LineKind.DIALOG), RawLine(text="-IGNORESOUNDCUE", kind=LineKind.DIALOG),
             RawLine(text="Go.", kind=LineKind.DIALOG)]
    ramble = "Otrzymałem tekst:\n<<<TEKST>>>\n-IGNORESOUNDCUE\n<<<KONIEC>>>\nOdpowiedź: ignoruj"
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response("<<<TEKST>>>\n'Kej.\n<<<KONIEC>>>"),
                                    _fake_response(ramble), _fake_response(ramble), _fake_response(ramble),
                                    _fake_response("Wywód\n<<<KONIEC>>> jeszcze"), _fake_response("Idź.")]
        results = translator.translate_scene(lines, glossary={}, characters={})
    assert [result.translation for result in results] == ["'Kej.", "-IGNORESOUNDCUE", "Idź."]


def test_model_invented_marker_is_stripped():
    from studio.translate.ollama_backend import _clean_response
    assert _clean_response('<<<ODPOWIEDŹ>>>\n"Powstań z grobu."') == "Powstań z grobu."


def test_translation_inside_markers_is_kept_and_preamble_removed():
    """Real bug 2026-11-06 (Hellraiser): dobry przekład notatki w znacznikach kończył jako angielski."""
    from studio.translate.ollama_backend import _clean_response
    raw = "Oto polskie tłumaczenie tekstu:\n\n<<<TEKST>>>\nRozdział 2: Konfiguracje\n<<<KONIEC>>>\nGotowe."
    assert _clean_response(raw, "Chapter 2: Configurations") == "Rozdział 2: Konfiguracje"
    assert _clean_response("Oto przetłumaczony tekst:\n\nTutaj jesteś.") == "Tutaj jesteś."


def test_echo_and_commentary_are_retried_then_flagged_by_qa():
    from studio.translate.qa import check_line
    translator = OllamaTranslator(model="test-model", parallel_requests=1)
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response("We'll embrace your pain!"),
                                    _fake_response("Got it, let's tackle this."),
                                    _fake_response("Przyjmiemy twój ból!")]
        assert translator._translate_one("We'll embrace your pain!", "s") == "Przyjmiemy twój ból!"
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = [_fake_response("Aidan!") for _ in range(3)]
        assert translator._translate_one("Aidan!", "s") == "Aidan!"
    assert C.QA_FLAG_UNTRANSLATED in check_line("Aidan!", "Aidan!", original_ms=None)
    assert C.QA_FLAG_UNTRANSLATED not in check_line("[grunt]", "[grunt]", original_ms=None)


def test_repair_resets_broken_lines_keeps_flagged_and_reviewed(tmp_path):
    from shared.db import connect
    from studio.translate.memory import lookup, remember
    from studio.translate.pipeline import repair_translations
    conn = connect(tmp_path / "lines.db")
    rows = [("Pain!", "pain", "Pain!", None, 0), ("Hello", "hello", "Oto przetłumaczony tekst:\n\nCześć", None, 0),
            ("Aidan!", "aidan", "Aidan!", '["qa:untranslated"]', 0), ("Yes", "yes", "Yes", None, 1),
            ("[grunt]", "grunt", "[grunt]", None, 0), ("No", "no", "Nie", None, 0)]
    for source, normalized, translation, flags, reviewed in rows:
        conn.execute("INSERT INTO lines(source_text, normalized, translation, qa_flags, reviewed, audio_hash) "
                     "VALUES(?,?,?,?,?,'h')", (source, normalized, translation, flags, reviewed))
    remember(conn, "pain", "Pain!")
    assert repair_translations(conn) == 2
    assert [r[0] for r in conn.execute("SELECT id FROM lines WHERE translation IS NULL AND audio_hash IS NULL")] == [1, 2]
    assert lookup(conn, "pain") is None
    conn.close()
