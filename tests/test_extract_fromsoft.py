"""Bloodborne: formaty FromSoftware na małych plikach zbudowanych w teście (2026-11-06)."""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

from shared import constants as C
from studio.extract.common import ExtractConfig
from studio.extract.fromsoft import (FromSoftExtractor, bnd4_files, fsb_stream_names, read_fmg, talk_pairs,
                                     unpack_dcx)


def make_fmg(entries: dict[int, str]) -> bytes:
    ids = sorted(entries)
    groups = len(ids)
    table = 0x28 + groups * 16
    text_start = table + 8 * len(ids)
    body, offsets = b"", []
    for line_id in ids:
        offsets.append(text_start + len(body))
        body += entries[line_id].encode("utf-16-le") + b"\0\0"
    head = bytearray(0x28)
    head[2] = 2
    struct.pack_into("<I", head, 0x0C, groups)
    struct.pack_into("<I", head, 0x10, len(ids))
    struct.pack_into("<Q", head, 0x18, table)
    data = bytes(head)
    for index, line_id in enumerate(ids):
        data += struct.pack("<iiii", index, line_id, line_id, 0)
    return data + b"".join(struct.pack("<Q", o) for o in offsets) + body


def make_bnd(files: list[tuple[int, str, bytes]]) -> bytes:
    size = 36
    names_at = 0x40 + size * len(files)
    names, entries = b"", []
    data_at = names_at + sum(len(n.encode("utf-16-le")) + 2 for _, n, _ in files)
    body = b""
    for file_id, name, blob in files:
        name_offset = names_at + len(names)
        names += name.encode("utf-16-le") + b"\0\0"
        entries.append(struct.pack("<iiQQIiI", 0x40, -1, len(blob), len(blob), data_at + len(body), file_id, name_offset))
        body += blob
    head = bytearray(0x40)
    head[:4] = b"BND4"
    struct.pack_into("<I", head, 0x0C, len(files))
    struct.pack_into("<Q", head, 0x20, size)
    return bytes(head) + b"".join(entries) + names + body


def make_dcx(raw: bytes) -> bytes:
    return b"DCX\0" + b"\0" * 8 + b"DCA\0" + struct.pack(">I", 8) + zlib.compress(raw)


def make_param(rows: list[tuple[int, int]]) -> bytes:
    size = 68
    start = 0x40 + 24 * len(rows)
    head = bytearray(0x40)
    struct.pack_into("<H", head, 0x0A, len(rows))
    table = b"".join(struct.pack("<QQQ", i, start + i * size, 0) for i in range(len(rows)))
    body = b"".join(struct.pack("<17i", message, voice, *([-1] * 15)) for message, voice in rows)
    return bytes(head) + table + body


def make_fsb(names: list[str]) -> bytes:
    table_offsets = b"".join(b"\0" * 4 for _ in names)
    blob, offsets = b"", []
    start = 4 * len(names)
    for name in names:
        offsets.append(start + len(blob))
        blob += name.encode() + b"\0"
    table = struct.pack(f"<{len(offsets)}I", *offsets) + blob
    head = bytearray(0x3C)
    head[:4] = b"FSB5"
    struct.pack_into("<III", head, 8, len(names), 0, len(table))
    return bytes(head) + table


def make_game(root: Path) -> Path:
    data = root / "CUSA03173" / "dvdroot_ps4"
    for language, talk in ((C.EXTRACT_FROMSOFT_ENGLISH, {400100: "Good hunter.", 400101: "Oh.", 400102: " "}),
                           (C.EXTRACT_FROMSOFT_POLISH, {400100: "Łaskawy tropicielu.", 400102: " "})):
        (data / "msg" / language).mkdir(parents=True)
        (data / "msg" / language / "menu.msgbnd.dcx").write_bytes(
            make_dcx(make_bnd([(30, "inne.fmg", make_fmg({1: "x"})), (1, "N:\\msg\\talk.fmg", make_fmg(talk))])))
    (data / "param" / "gameparam").mkdir(parents=True)
    (data / "param" / "gameparam" / "gameparam.parambnd.dcx").write_bytes(
        make_dcx(make_bnd([(1, "TalkParam.param", make_param([(400100, 210400100), (400101, 210400101)]))])))
    (data / "sound").mkdir()
    (data / "sound" / f"sprj_sm24{C.EXTRACT_FROMSOFT_VOICE_SUFFIX}").write_bytes(make_fsb(["v210400100", "c1234"]))
    return root


def test_formats_roundtrip() -> None:
    fmg = make_fmg({5: "Zażółć", 9: "gęślą"})
    assert read_fmg(fmg) == {5: "Zażółć", 9: "gęślą"}
    assert bnd4_files(unpack_dcx(make_dcx(make_bnd([(7, "a\\b.fmg", b"abc")])))) == [("b.fmg", 7, b"abc")]
    param = make_param([(1, 100), (2, 200), (3, 999)])
    assert talk_pairs(param, {1, 2, 3}, {100, 200}) == {100: 1, 200: 2}


def test_fsb_names(tmp_path: Path) -> None:
    path = tmp_path / "x.fsb"
    path.write_bytes(make_fsb(["v1", "abc"]))
    assert fsb_stream_names(path) == ["v1", "abc"]


def test_extract_text_has_official_polish_and_skips_empty(tmp_path: Path) -> None:
    game = make_game(tmp_path)
    extractor = FromSoftExtractor(ExtractConfig(output=tmp_path / "out"))
    assert extractor.detect(game) == C.EXTRACT_CONFIDENT and extractor.detect(tmp_path / "CUSA03173") == C.EXTRACT_CONFIDENT
    lines = list(extractor.extract_text(game))
    assert [(line.source_ref, line.translation) for line in lines] == [
        ("talk_400100", "Łaskawy tropicielu."), ("talk_400101", None)]  # brak PL idzie do tłumacza


def test_extract_audio_keeps_only_dialogue_and_links(tmp_path: Path, monkeypatch) -> None:
    game = make_game(tmp_path)
    extractor = FromSoftExtractor(ExtractConfig(output=tmp_path / "out"))

    def fake_tool(binary, arguments, timeout):
        folder = Path(arguments[arguments.index("-o") + 1]).parent
        (folder / "v210400100.wav").write_bytes(b"x")
        (folder / "c1234.wav").write_bytes(b"x")
        return ""

    monkeypatch.setattr("studio.extract.fromsoft.run_tool", fake_tool)
    clips = list(extractor.extract_audio(game))
    assert [clip.line_ref for clip in clips] == ["talk_400100"]
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["v210400100.wav"]
    links = list(extractor.link(extractor.extract_text(game), iter(clips)))
    assert [line.source_ref for line, _ in links] == ["talk_400100"]
