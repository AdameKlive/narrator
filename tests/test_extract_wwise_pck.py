"""Paczki Wwise AKPK + etykiety cue (.wem) -> nagrania BL2 powiązane z napisami po kluczu."""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from shared.models import LineKind
from studio.extract.common import ExtractConfig
from studio.extract.unreal3 import Unreal3Extractor
from studio.extract.wwise_pck import cue_labels, read_akpk

BL2 = Path(r"D:\Program Files (x86)\Steam\steamapps\common\Borderlands 2")
VGMSTREAM = Path(r"D:\ClaudeCode\vgmstream\vgmstream-cli.exe")


def _chunk(tag: bytes, body: bytes) -> bytes:
    return tag + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")


def make_wem(*labels: bytes, payload: bytes = b"audio") -> bytes:
    """RIFF jak w BL2: fmt, cue, LIST/adtl/labl (etykiety), data."""
    adtl = b"adtl" + b"".join(_chunk(b"labl", struct.pack("<I", i + 1) + label + b"\0")
                              for i, label in enumerate(labels))
    cue = struct.pack("<3I", 1, 1, 0) + b"data" + b"\0" * 12  # punkt cue jak w BL2
    body = b"WAVE" + _chunk(b"fmt ", b"\0" * 16) + _chunk(b"cue ", cue) + _chunk(b"LIST", adtl) \
        + _chunk(b"data", payload)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def make_pck(path: Path, wems: list[bytes]) -> None:
    """AKPK v1 z 5 polami rozmiaru (jak BL2): języki, banki (0), strumienie, zewnętrzne (0)."""
    languages, banks, externals = struct.pack("<I", 0), struct.pack("<I", 0), struct.pack("<I", 0)
    header_size = 20 + len(languages) + len(banks) + 4 + 20 * len(wems) + len(externals)
    offset = 8 + header_size
    streams = struct.pack("<I", len(wems))
    for index, wem in enumerate(wems):
        streams += struct.pack("<5I", 1000 + index, 1, len(wem), offset, 0)
        offset += len(wem)
    header = struct.pack("<5I", 1, len(languages), len(banks), len(streams), len(externals)) \
        + languages + banks + streams + externals
    assert len(header) == header_size
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"AKPK" + struct.pack("<I", header_size) + header + b"".join(wems))


def make_game(root: Path, sections: dict[str, str]) -> Path:
    game = root / "Borderlands 2"
    (game / "WillowGame/CookedPCConsole").mkdir(parents=True)
    localization = game / "WillowGame/Localization/INT"
    localization.mkdir(parents=True)
    (localization / "Ake_VO_Test.int").write_text("".join(
        f'[{name}]\nSubtitles[0]=(Text="{text}",Time=0)\n\n' for name, text in sections.items()), encoding="utf-16")
    return game


def fake_vgmstream(calls: list[dict[str, bytes]], broken: tuple[str, ...] = ()):
    def run(binary, args, timeout):
        pattern, files = args[2], args[3:]
        calls.append({Path(file).stem: Path(file).read_bytes() for file in files})
        if any(name in file for file in files for name in broken):
            for file in files:  # jak vgmstream: dobre pliki zapisane, kod błędu na końcu
                if not any(name in file for name in broken):
                    sf.write(pattern.replace("?f", file), np.zeros(800), 8000)
            raise RuntimeError("vgmstream: kod 1")
        for file in files:
            sf.write(pattern.replace("?f", file), np.zeros(800), 8000)
        return ""
    return run


def test_read_akpk_lists_streamed_files(tmp_path: Path) -> None:
    wems = [make_wem(b"VO_A"), make_wem(b"VO_B", payload=b"longer audio")]
    make_pck(tmp_path / "Audio_Streaming.pck", wems)
    banks, streams = read_akpk(tmp_path / "Audio_Streaming.pck")
    assert banks == [] and [entry.file_id for entry in streams] == [1000, 1001]
    assert [entry.read() for entry in streams] == wems


def test_read_akpk_refuses_unknown_header(tmp_path: Path) -> None:
    (tmp_path / "x.pck").write_bytes(b"AKPK" + struct.pack("<I", 24) + struct.pack("<6I", 1, 9, 9, 9, 9, 9))
    with pytest.raises(ValueError, match="nagłówek AKPK"):
        read_akpk(tmp_path / "x.pck")
    (tmp_path / "y.pck").write_bytes(b"RIFF" + b"\0" * 20)
    with pytest.raises(ValueError, match="AKPK"):
        read_akpk(tmp_path / "y.pck")


def test_cue_labels_skip_gearbox_binary_marker_and_truncated_header() -> None:
    wem = make_wem(b"GBX\x010?", b"VO_Ep1_Pt1_01a_live_Marcus")
    assert cue_labels(wem) == ["VO_Ep1_Pt1_01a_live_Marcus"]
    cut = wem.index(b"VO_Ep1") + 6  # etykieta ucięta w połowie nie może dać fałszywego klucza
    assert cue_labels(wem[:cut]) is None  # za mało bajtów - wywołujący doczyta całość
    assert cue_labels(wem[:wem.index(b"data", wem.index(b"VO_Ep1"))]) is None
    assert cue_labels(b"OggS" + wem[4:]) == []
    # Punkt cue zawiera bajty "data" (jak w BL2) - to jeszcze nie koniec nagłówka.
    head = wem[:wem.index(b"LIST")]
    assert b"data" in head and cue_labels(head) is None


def test_bl2_audio_linked_by_cue_label(tmp_path: Path, monkeypatch) -> None:
    game = make_game(tmp_path, {"vo_a_echox_claptrap": "Sorry about the mess!", "vo_b": "Second.",
                                "vo_c": "Third.", "vo_d": "Fourth.", "vo_both": "Shared file."})
    cooked = game / "WillowGame/CookedPCConsole"
    make_pck(cooked / "English(US)/Audio_Streaming.pck", [
        make_wem(b"GBX\x01P\n", b"VO_A_echoX_Claptrap"),  # inna wielkość liter niż sekcja
        make_wem(b"VO_B"), make_wem(b"VO_B", payload=b"duplikat"),
        make_wem(b"VO_C", b"VO_D"),  # jeden plik na dwie kwestie - nie przypisujemy
        make_wem(b"Effect_Explosion"),  # brak napisu
    ])
    make_pck(cooked / "Audio_Streaming.pck", [make_wem(b"VO_A_echoX_Claptrap", payload=b"wspolny"),
                                              make_wem(b"vo_both")])
    calls: list[dict[str, bytes]] = []
    monkeypatch.setattr("studio.extract.unreal3.run_tool", fake_vgmstream(calls))
    extractor = Unreal3Extractor(ExtractConfig(output=tmp_path / "audio"))
    clips = list(extractor.extract_audio(game))
    assert sorted(clip.line_ref for clip in clips) == ["vo_a_echox_claptrap", "vo_b", "vo_both"]
    assert len(calls) == 1  # jedna partia vgmstream
    converted = calls[0]
    assert b"wspolny" not in converted["vo_a_echox_claptrap"]  # folder językowy przed wspólnym
    assert b"duplikat" not in converted["vo_b"]  # pierwszy plik wygrywa
    links = list(extractor.link(extractor.extract_text(game), iter(clips)))
    assert {line.text for line, _ in links} == {"Sorry about the mess!", "Second.", "Shared file."}
    assert all(line.kind == LineKind.DIALOG for line, _ in links)
    assert sorted(path.name for path in (tmp_path / "audio").iterdir()) == \
        ["vo_a_echox_claptrap.wav", "vo_b.wav", "vo_both.wav"]  # bez śmieci po partii

    # Checkpoint: gotowe WAV-y nie idą drugi raz przez vgmstream.
    assert sorted(clip.line_ref for clip in extractor.extract_audio(game)) == sorted(c.line_ref for c in clips)
    assert len(calls) == 1


def test_bl2_one_broken_wem_does_not_stop_batch(tmp_path: Path, monkeypatch) -> None:
    game = make_game(tmp_path, {"vo_ok": "Fine.", "vo_bad": "Broken.", "vo_ok2": "Also fine."})
    make_pck(game / "WillowGame/CookedPCConsole/English(US)/Audio_Streaming.pck",
             [make_wem(b"VO_ok"), make_wem(b"VO_bad"), make_wem(b"VO_ok2")])
    calls: list[dict[str, bytes]] = []
    monkeypatch.setattr("studio.extract.unreal3.run_tool", fake_vgmstream(calls, broken=("vo_bad",)))
    extractor = Unreal3Extractor(ExtractConfig(output=tmp_path / "audio"))
    with pytest.warns(UserWarning, match="vo_bad"):
        clips = list(extractor.extract_audio(game))
    assert sorted(clip.line_ref for clip in clips) == ["vo_ok", "vo_ok2"]


def test_bl2_dlc_text_and_audio(tmp_path: Path, monkeypatch) -> None:
    game = make_game(tmp_path, {"voct_poppab_01": "'Sup."})
    compat = game / "DLC/Allium/Compat/Localization/INT"
    compat.mkdir(parents=True)
    (compat / "Ake_Allium_VO.int").write_text('[vo_allium_01_live_tina]\nSubtitles[0]=(Text="Hello!",Time=0)\n'
                                              '[voct_poppab_01]\nSubtitles[0]=(Text="Sup.",Time=0)\n',
                                              encoding="utf-16")
    make_pck(game / "DLC/Allium/Lic/Audio/English(US)/Audio_Streaming_allium.pck",
             [make_wem(b"VO_Allium_01_live_Tina"), make_wem(b"VOCT_Poppab_01")])
    calls: list[dict[str, bytes]] = []
    monkeypatch.setattr("studio.extract.unreal3.run_tool", fake_vgmstream(calls))
    extractor = Unreal3Extractor(ExtractConfig(output=tmp_path / "audio"))
    lines = list(extractor.extract_text(game))
    assert [(line.source_ref, line.text) for line in lines] == \
        [("voct_poppab_01", "'Sup."), ("vo_allium_01_live_tina", "Hello!")]  # podstawka wygrywa, bez duplikatu
    clips = list(extractor.extract_audio(game))
    assert sorted(clip.line_ref for clip in clips) == ["vo_allium_01_live_tina", "voct_poppab_01"]


def test_bl2_polish_localization_is_ready_translation(tmp_path: Path) -> None:
    game = make_game(tmp_path, {"vo_a": "I'll explain.", "vo_b": "Untranslated.", "vo_c": "Only English."})
    pol = game / "WillowGame/Localization/POL"
    pol.mkdir()
    # Spolszczenie BL2: znaki zastępcze pod podmienioną czcionkę ("ô"=ś, "ÿ"=ę, "Ú"=Ł).
    (pol / "Ake_VO_Test.pol").write_text('[vo_a]\nSubtitles[0]=(Text="Wyjaôniÿ, Úowco.",Time=0)\n'
                                         '[vo_b]\nSubtitles[0]=(Text="Untranslated.",Time=0)\n', encoding="utf-16")
    # Plik z prawdziwymi polskimi literami zostaje bez zmian (tu "ö" to nie "ż").
    (pol / "Other.pol").write_text('[Menu]\nTitle="Zażółć gęślą jaźń öl"\n', encoding="utf-16")
    (game / "WillowGame/Localization/INT/Other.int").write_text('[Menu]\nTitle="Menu"\n', encoding="utf-16")
    lines = {line.source_ref: line.translation for line in Unreal3Extractor().extract_text(game)}
    assert lines == {"vo_a": "Wyjaśnię, Łowco.", "vo_b": None, "vo_c": None,
                     "Other.int/Menu/Title": "Zażółć gęślą jaźń öl"}


@pytest.mark.skipif(not (BL2 / "WillowGame/CookedPCConsole/English(US)/Audio_Streaming.pck").is_file()
                    or not VGMSTREAM.is_file(), reason="Borderlands 2 albo vgmstream niezainstalowane")
def test_real_borderlands2_marcus_intro(tmp_path: Path) -> None:
    """Prawdziwa gra: etykieta cue pierwszej kwestii fabuły i dekodowanie przez vgmstream.
    (Całość - ~6 tys. kwestii, kilka minut - sprawdzana ręcznie, patrz raport.)"""
    extractor = Unreal3Extractor(ExtractConfig(output=tmp_path, vgmstream=VGMSTREAM))
    packs = extractor.wwise_packs(BL2)
    assert packs[0].parent.name == "English(US)"
    _, streams = read_akpk(packs[0])
    assert len(streams) > 10000
    entry = next(e for e in streams
                 if "vo_ep1_pt1_01_live_marcus" in {label.casefold() for label in cue_labels(e.read()) or []})
    wem = tmp_path / "vo_ep1_pt1_01_live_marcus.wem"
    wem.write_bytes(entry.read())
    extractor._vgmstream([wem])
    info = sf.info(str(wem.with_name(wem.name + ".wav")))
    assert 5 < info.duration < 20  # "So, you want to hear another story, eh? ..." ~9 s
