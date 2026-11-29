from pathlib import Path
from types import SimpleNamespace as NS
import json
import subprocess
import sys
import numpy as np
import pytest
import soundfile as sf
from studio.extract.common import ExtractConfig, run_tool
from studio.extract.unreal3 import Unreal3Extractor
from studio.extract.unity import UnityExtractor
from studio.extract.wwise_fmod import WwiseFmodExtractor
from studio.extract.generic import GenericExtractor

@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-8", "cp1252"])
def test_int_parser(tmp_path, encoding):
    folder = tmp_path / "WillowGame/Localization/INT"
    folder.mkdir(parents=True)
    (tmp_path / "WillowGame/CookedPC").mkdir()
    (folder / "voice.INT").write_bytes(('[group.Hello SoundNodeWave]\nSubtitles[1]=(Text="Second",Time=1)\n'
        'Subtitles[0]=(Text="Café = 100%",Time=0)\n[Other Thing]\nName="Item"\n').encode(encoding))
    extractor = Unreal3Extractor()
    lines = list(extractor.extract_text(tmp_path))
    assert extractor.detect(tmp_path) == 1
    assert lines[0].source_ref == "Hello"
    assert lines[0].text == "Café = 100%\nSecond"
    assert lines[1].text == "Item"

def test_ue3_export_checkpoint(tmp_path, monkeypatch):
    game = tmp_path / "game"
    folder = game / "WillowGame/CookedPC/Packages/Audio/VO"
    folder.mkdir(parents=True)
    source = folder / "Test_WAV.upk"
    source.write_bytes(b"package")
    calls = []
    def export(binary, args, timeout):
        calls.append(args)
        output = Path(next(arg.removeprefix("-out=") for arg in args if arg.startswith("-out=")))
        sf.write(output / "Hello.ogg", np.zeros(800), 8000)
        return ""
    monkeypatch.setattr("studio.extract.unreal3.run_tool", export)
    extractor = Unreal3Extractor(ExtractConfig(output=tmp_path / "out"))
    first = list(extractor.extract_audio(game))
    assert first[0].line_ref == "Hello"
    assert list(extractor.extract_audio(game)) == first
    assert len(calls) == 1
    first[0].path.unlink()
    assert list(extractor.extract_audio(game)) == first
    assert len(calls) == 2
    source.write_bytes(b"updated")
    assert list(extractor.extract_audio(game))[0].path != first[0].path

def test_ue3_empty_package_is_skipped_not_fatal(tmp_path, monkeypatch):
    # Regresja: pakiet bez eksportowalnych dźwięków (umodel zwraca 0/0 obiektów,
    # zdarza się naprawdę - np. VO_Missions_Settler_01_WAV.upk w Borderlands)
    # wywalał CAŁĄ partię wyjątkiem, mimo że to nie błąd narzędzia.
    game = tmp_path / "game"
    folder = game / "WillowGame/CookedPC/Packages/Audio/VO"
    folder.mkdir(parents=True)
    (folder / "Empty_WAV.upk").write_bytes(b"package")
    (folder / "Full_WAV.upk").write_bytes(b"package2")

    def export(binary, args, timeout):
        output = Path(next(arg.removeprefix("-out=") for arg in args if arg.startswith("-out=")))
        if "Full_WAV.upk" in args[-1]:
            sf.write(output / "Hello.ogg", np.zeros(800), 8000)
        return ""  # Empty_WAV.upk: umodel "się udał", ale nic nie eksportuje

    monkeypatch.setattr("studio.extract.unreal3.run_tool", export)
    extractor = Unreal3Extractor(ExtractConfig(output=tmp_path / "out"))
    with pytest.warns(UserWarning, match="Empty_WAV"):
        clips = list(extractor.extract_audio(game))
    assert [clip.line_ref for clip in clips] == ["Hello"]  # tylko z pakietu, który coś miał

    # Ponowne wywołanie nie powtarza umodel dla znanego pustego pakietu (checkpoint).
    calls_before = []
    monkeypatch.setattr("studio.extract.unreal3.run_tool",
                        lambda *a, **k: calls_before.append(a) or export(*a, **k))
    list(extractor.extract_audio(game))
    assert not any("Empty_WAV.upk" in str(call) for call in calls_before)


def test_missing_tool_and_error(tmp_path, monkeypatch):
    with pytest.raises(FileNotFoundError, match="narz"):
        run_tool(tmp_path / "missing.exe", [], 1)
    binary = tmp_path / "tool.exe"
    binary.touch()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: NS(returncode=7, stdout="bad", stderr="format"))
    with pytest.raises(RuntimeError, match="7"):
        run_tool(binary, [], 1)

def test_generic(tmp_path):
    (tmp_path / "sample.bin").write_bytes(b"\x00Hello traveler!\x00" + "Another message".encode("utf-16-le") + b"\x00\x00")
    lines = list(GenericExtractor().extract_text(tmp_path))
    assert {line.text for line in lines} == {"Hello traveler!", "Another message"}
    assert len({line.source_ref for line in lines}) == 2

def test_unity_mock(tmp_path, monkeypatch):
    import io
    output = io.BytesIO()
    sf.write(output, np.zeros(800), 8000, format="WAV")
    def obj(kind, data, index):
        return NS(type=NS(name=kind), path_id=index, read=lambda: data)
    objects = [obj("TextAsset", NS(m_Name="text", m_Script='{"greeting":"Hello"}'), 1),
               obj("TextAsset", NS(m_Name="i2", m_Script="Key,English\ngoodbye,Bye\n"), 2),
               obj("AudioClip", NS(m_Name="greeting", samples={"../../escape.wav":output.getvalue()}), 3)]
    monkeypatch.setitem(sys.modules, "UnityPy", NS(load=lambda path: NS(objects=objects)))
    extractor = UnityExtractor(ExtractConfig(output=tmp_path / "out", language="English"))
    lines = list(extractor.extract_text(tmp_path))
    clips = list(extractor.extract_audio(tmp_path))
    assert [line.text for line in lines] == ["Hello", "Bye"]
    assert clips[0].path.parent == (tmp_path / "out").resolve()
    assert len(list(extractor.link(iter(lines), iter(clips)))) == 1

def test_unity_localization_string_table_mock(tmp_path, monkeypatch):
    # Pakiet Unity Localization (Addressables .bundle), NIE I2 CSV powyżej -
    # StringTable nie jest widoczny przy zwykłym UnityPy.load(*_Data)
    # (zweryfikowane empirycznie na realnej grze), więc trzeba osobnego
    # środowiska UnityPy per plik .bundle, znalezionego pod StreamingAssets.
    bundle_dir = tmp_path / "Game_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"
    bundle_dir.mkdir(parents=True)
    en_bundle = bundle_dir / "localization-string-tables-english(en)_assets_all.bundle"
    en_bundle.write_bytes(b"fake")
    pl_bundle = bundle_dir / "localization-string-tables-polish(pl)_assets_all.bundle"
    pl_bundle.write_bytes(b"fake")

    def string_table(name: str, locale: str, entries: list[dict]) -> NS:
        tree = {"m_Name": name, "m_LocaleId": {"m_Code": locale}, "m_TableData": entries}
        return NS(type=NS(name="MonoBehaviour"), read_typetree=lambda t=tree: t)

    def not_a_table() -> NS:
        return NS(type=NS(name="MonoBehaviour"), read_typetree=lambda: {"m_Name": "x", "m_Enabled": 1})

    def load(path: str):
        if "english" in path:
            return NS(objects=[string_table("UI", "en", [
                {"m_Id": 1, "m_Localized": "Continue"},
                {"m_Id": 2, "m_Localized": ""},  # puste - pomiń
            ]), not_a_table()])
        return NS(objects=[string_table("UI", "pl", [{"m_Id": 1, "m_Localized": "Kontynuuj"}])])

    monkeypatch.setitem(sys.modules, "UnityPy", NS(load=load))
    extractor = UnityExtractor(ExtractConfig(output=tmp_path / "out", language="en"))
    lines = list(extractor.extract_text(tmp_path))
    assert [(line.text, line.source_ref, line.context_id) for line in lines] == [
        ("Continue", "1", "UI/en"),
    ]


def test_unity_localization_skips_bundles_that_fail_to_load(tmp_path, monkeypatch):
    bundle_dir = tmp_path / "Game_Data" / "StreamingAssets"
    bundle_dir.mkdir(parents=True)
    (bundle_dir / "not-localization.bundle").write_bytes(b"fake")

    def load(path: str):
        raise RuntimeError("nie da się załadować - to nie jest bundle lokalizacji")

    monkeypatch.setitem(sys.modules, "UnityPy", NS(load=load))
    extractor = UnityExtractor(ExtractConfig(output=tmp_path / "out", language="en"))
    # Wołamy bezpośrednio _localization_lines, nie extract_text() - ta druga
    # i tak woła UnityPy.load() też dla zwykłego skanu *_Data (TextAsset),
    # który tu celowo NIE jest mockowany na sukces.
    assert list(extractor._localization_lines(tmp_path)) == []  # bez wyjątku - pomija zły bundle


def test_fmod_streams(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    (game / "speech.fsb").write_bytes(b"fake")
    calls = []
    def run(binary, args, timeout):
        calls.append(args)
        if "-m" in args:
            return "stream count: 2"
        sf.write(Path(args[args.index("-o") + 1]), np.zeros(800), 8000)
        return ""
    monkeypatch.setattr("studio.extract.wwise_fmod.run_tool", run)
    extractor = WwiseFmodExtractor(ExtractConfig(output=tmp_path / "out"))
    assert extractor.detect(game) == 1
    assert list(extractor.extract_text(game)) == []
    clips = list(extractor.extract_audio(game))
    assert [clip.line_ref for clip in clips] == ["speech/1", "speech/2"]
    assert len(calls) == 3
    (game / "a.bnk").touch()
    with pytest.raises(ValueError, match="BNK"):
        list(extractor.extract_audio(game))

def test_cli(tmp_path):
    result = subprocess.run([sys.executable, "-m", "studio.extract", "--game", "tests/fixtures/rpgmaker", "--output", str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    data = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert data["extractor"] == "rpgmaker"
    assert len(data["lines"]) == 6
    assert data["unmatched_clips"] == []
