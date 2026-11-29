"""Unreal Engine 4/5: parser .locres, rodzaj linii, prawdziwy Hellraiser (jeśli zainstalowany)."""
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from shared.models import LineKind
from studio.extract.ue_pak import LOCRES_MAGIC, list_pak, parse_locres, read_entry
from studio.extract.unreal import UnrealExtractor, line_kind

HELLRAISER = Path(r"D:\Program Files (x86)\Steam\steamapps\common\Clive Barker's Hellraiser - Revival")


def _fstring(text: str) -> bytes:
    if text.isascii():
        raw = text.encode() + b"\0"
        return struct.pack("<i", len(raw)) + raw
    raw = text.encode("utf-16-le") + b"\0\0"
    return struct.pack("<i", -(len(raw) // 2)) + raw


def _locres(entries: dict[str, dict[str, str]], version: int = 3) -> bytes:
    strings = sorted({text for keys in entries.values() for text in keys.values()})
    body = b""
    if version >= 2:
        body += struct.pack("<I", sum(len(k) for k in entries.values()))
    body += struct.pack("<I", len(entries))
    for namespace, keys in entries.items():
        body += (struct.pack("<I", 0) if version >= 2 else b"") + _fstring(namespace) + struct.pack("<I", len(keys))
        for key, text in keys.items():
            body += (struct.pack("<I", 0) if version >= 2 else b"") + _fstring(key)
            body += struct.pack("<Ii", 0, strings.index(text))
    header = LOCRES_MAGIC + bytes([version])
    table = struct.pack("<i", len(strings)) + b"".join(
        _fstring(s) + (struct.pack("<i", 1) if version >= 2 else b"") for s in strings)
    offset = len(header) + 8 + len(body)
    return header + struct.pack("<q", offset) + body + table


@pytest.mark.parametrize("version", [1, 2, 3])
def test_parse_locres_all_versions(version: int) -> None:
    data = _locres({"ST_VO_Mission01": {"Line1": "Where is the box?", "Line2": "Zażółć gęślą"},
                    "Item.Name": {"Key": "Access Card"}}, version)
    rows = parse_locres(data)
    assert ("ST_VO_Mission01", "Line1", "Where is the box?") in rows
    assert ("ST_VO_Mission01", "Line2", "Zażółć gęślą") in rows  # UTF-16 w tabeli
    assert ("Item.Name", "Key", "Access Card") in rows and len(rows) == 3


def test_parse_locres_rejects_unknown_file() -> None:
    with pytest.raises(ValueError, match="magic"):
        parse_locres(b"\0" * 64)


@pytest.mark.parametrize("namespace,key,kind", [
    ("ST_VO_Mission04", "x", LineKind.DIALOG), ("ST_VO_Generic", "x", LineKind.DIALOG),
    ("LoreInfo", "x", LineKind.DESC), ("Item.Description", "x", LineKind.DESC),
    ("Item.Name", "x", LineKind.ITEM), ("ST_UI_Common", "x", LineKind.UI),
])
def test_line_kind(namespace: str, key: str, kind: LineKind) -> None:
    assert line_kind(namespace, key) == kind


def test_detect_only_with_content_paks(tmp_path: Path) -> None:
    assert UnrealExtractor().detect(tmp_path) == 0
    (tmp_path / "Gra" / "Content" / "Paks").mkdir(parents=True)
    (tmp_path / "Gra" / "Content" / "Paks" / "pakchunk0-Windows.pak").write_bytes(b"")
    assert UnrealExtractor().detect(tmp_path) == 1


@pytest.mark.skipif(not HELLRAISER.is_dir(), reason="Hellraiser: Revival nie jest zainstalowany")
def test_real_hellraiser_locres() -> None:
    """Prawdziwe archiwum UE5 (Oodle, pak v11) - pierwsza gra tego silnika w Narratorze."""
    pytest.importorskip("ooz")
    pak = HELLRAISER / "Hellraiser" / "Content" / "Paks" / "pakchunk0-Windows.pak"
    entry = next(e for e in list_pak(pak) if e.path.endswith("Localization/Game/en/Game.locres"))
    assert entry.method == "Oodle" and not entry.encrypted
    rows = parse_locres(read_entry(pak, entry))
    assert len(rows) > 5000
    lines = list(UnrealExtractor().extract_text(HELLRAISER))
    dialog = [line for line in lines if line.kind == LineKind.DIALOG]
    assert len(dialog) > 4000
    assert all(line.source_ref and not (line.context_id or "").startswith("Engine") for line in lines)
