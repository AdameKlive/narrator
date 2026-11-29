"""UE5 IoStore + biblioteka Wwise: mapa bloków, rekordy, parowanie po kluczu, prawdziwy Hellraiser."""
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from shared.models import LineKind, RawLine, RawVoiceClip
from studio.extract.ue_iostore import BULK_ENTRY, Container, bulk_map, library_index, packaged_file_hashes
from studio.extract.unreal import UnrealExtractor

HELLRAISER = Path(r"D:\Program Files (x86)\Steam\steamapps\common\Clive Barker's Hellraiser - Revival")


def _bulk(sizes: list[int]) -> bytes:
    out, offset = b"", 0
    for size in sizes:
        out += BULK_ENTRY.pack(offset, -1, size, 0x10501, 0)
        offset += size
    return out


def _record_prefetch(hash_: bytes) -> bytes:
    return b"\x80\x11\x46\x03\x01" + struct.pack("<I", 3646) + b"\x10\x00\x00\x00" + hash_


def _record_plain(hash_: bytes) -> bytes:
    return b"\x80\x11\x5e\x03\x10\x00\x00\x00" + hash_


def test_bulk_map_finds_contiguous_map_covering_whole_ubulk() -> None:
    data = b"naglowek" + _bulk([100, 3646, 17071, 50]) + b"reszta"
    assert bulk_map(data, 100 + 3646 + 17071 + 50) == [(0, 100), (100, 3646), (3746, 17071), (20817, 50)]


def test_bulk_map_refuses_partial_coverage() -> None:
    with pytest.raises(ValueError, match="mapy bloków"):
        bulk_map(_bulk([100, 200]), 999)


def test_packaged_file_hashes_prefetch_records_take_two_blocks() -> None:
    data = b"xx" + _record_plain(b"AAAA") + _record_prefetch(b"BBBB") + b"\x80\x11\x5a\x03" + b"\0" * 8 \
        + b"\x10\x00\x00\x00CCCC"
    assert packaged_file_hashes(data) == [(b"AAAA", 1), (b"BBBB", 2), (b"CCCC", 1)]


def test_library_index_uses_full_file_not_prefetch() -> None:
    data = _bulk([100, 3646, 17071]) + _record_plain(b"AAAA") + _record_prefetch(b"BBBB")
    container = Container(Path("x.utoc"), offlens=[(0, len(data)), (0, 100 + 3646 + 17071)],
                          files={"Lib/AssetLibrary.uasset": 0, "Lib/AssetLibrary.ubulk": 1})
    container.read = lambda path, start=0, length=None: data  # type: ignore[method-assign]
    index = library_index(container, "Lib/AssetLibrary.uasset")
    assert (index[b"AAAA"].offset, index[b"AAAA"].size) == (0, 100)
    assert (index[b"BBBB"].offset, index[b"BBBB"].size) == (3746, 17071)  # pełny plik, nie prefetch


def test_library_index_detects_unknown_record_layout() -> None:
    data = _bulk([100, 200, 300]) + _record_plain(b"AAAA")  # 1 rekord na 3 bloki
    container = Container(Path("x.utoc"), offlens=[(0, len(data)), (0, 600)],
                          files={"L/AssetLibrary.uasset": 0, "L/AssetLibrary.ubulk": 1})
    container.read = lambda path, start=0, length=None: data  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="inna wersja Wwise"):
        library_index(container, "L/AssetLibrary.uasset")


def test_unreal_link_pairs_clip_with_subtitle_by_key(tmp_path: Path) -> None:
    line = RawLine(text="Ahh, a wise question.", kind=LineKind.DIALOG,
                   source_ref="ST_VO_Mission01/VX_Mission01_01Prison_CellAwake_Kv1I_Marlowe")
    other = RawLine(text="Accept", kind=LineKind.UI, source_ref="ST_UI_Common/Accept")
    clip = RawVoiceClip(path=tmp_path / "a.wav", line_ref="VX_Mission01_01Prison_CellAwake_Kv1I_Marlowe")
    stray = RawVoiceClip(path=tmp_path / "b.wav", line_ref="VX_Brak")
    assert list(UnrealExtractor().link(iter([line, other]), iter([clip, stray]))) == [(line, clip)]


def test_speaker_from_dialog_key() -> None:
    if not HELLRAISER.is_dir():
        pytest.skip("Hellraiser: Revival nie jest zainstalowany")
    pytest.importorskip("ooz")
    lines = {line.source_ref: line for line in UnrealExtractor().extract_text(HELLRAISER)}
    assert lines["ST_VO_Mission01/VX_Mission01_01Prison_CellAwake_Kv1I_Marlowe"].speaker == "Marlowe"


@pytest.mark.skipif(not HELLRAISER.is_dir(), reason="Hellraiser: Revival nie jest zainstalowany")
def test_real_hellraiser_voice_library() -> None:
    """Indeks biblioteki Wwise na prawdziwej grze: wpis kwestii Marlowe'a to plik .wem."""
    pytest.importorskip("ooz")
    container = Container.open(HELLRAISER / "Hellraiser" / "Content" / "Paks" / "pakchunk0-Windows.utoc")
    library = library_index(container, next(p for p in container.files if p.endswith("AssetLibrary.uasset")))
    voice = next(p for p in container.files if p.endswith("VX_Mission01_01Prison_CellAwake_Kv1I_Marlowe.uasset"))
    media = [library[h] for h, _ in packaged_file_hashes(container.read(voice)) if h in library]
    assert media and container.read(media[0].ubulk, media[0].offset, 4) == b"RIFF"
