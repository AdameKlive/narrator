from shared.db import connect
from shared.models import Manifest, VoiceConfig
from shared.pack import (
    audio_content_hash, audio_path, check_pack, pack_layout, read_manifest, write_manifest,
)


def test_audio_content_hash_stable():
    voice = VoiceConfig(backend="omnivoice", voice_id="pl_darkman")
    h1 = audio_content_hash("Uważaj!", voice)
    h2 = audio_content_hash("Uważaj!", voice)
    assert h1 == h2


def test_audio_content_hash_changes_with_voice():
    h1 = audio_content_hash("Uważaj!", VoiceConfig(backend="omnivoice", voice_id="pl_darkman"))
    h2 = audio_content_hash("Uważaj!", VoiceConfig(backend="omnivoice", voice_id="pl_maja"))
    assert h1 != h2


def test_audio_path_uses_two_char_prefix(tmp_path):
    voice = VoiceConfig(backend="omnivoice", voice_id="pl_darkman")
    h = audio_content_hash("Uważaj!", voice)
    p = audio_path(tmp_path, h)
    assert p.parent.name == h[:2]
    assert p.name == f"{h}.opus"


def test_pack_layout_has_expected_keys(tmp_path):
    layout = pack_layout(tmp_path)
    assert set(layout) == {"manifest", "db", "glossary", "characters", "audio_dir"}


def test_manifest_roundtrip(tmp_path):
    manifest = Manifest(
        game_id="test-game",
        game_files_hash="deadbeef",
        active_sources=["fingerprint"],
        voice=VoiceConfig(backend="omnivoice", voice_id="pl_darkman"),
        schema_version=1,
    )
    write_manifest(tmp_path, manifest)
    restored = read_manifest(tmp_path)
    assert restored == manifest


def test_check_pack_missing_db_is_error(tmp_path):
    result = check_pack(tmp_path)
    assert not result.ready
    assert any("Brak bazy" in e for e in result.errors)


def test_check_pack_ready_when_audio_present_on_disk(tmp_path):
    conn = connect(tmp_path / "lines.db")
    voice = VoiceConfig(backend="omnivoice", voice_id="pl_darkman")
    content_hash = audio_content_hash("Uważaj!", voice)
    conn.execute(
        "INSERT INTO lines(source_text, normalized, translation, audio_hash) VALUES(?,?,?,?)",
        ("Watch out!", "watch out", "Uważaj!", content_hash),
    )
    conn.commit()
    conn.close()
    (tmp_path / "audio" / content_hash[:2]).mkdir(parents=True)
    audio_path(tmp_path, content_hash).write_bytes(b"fake-opus")

    result = check_pack(tmp_path)
    assert result.ready, result.errors
    assert result.lines_total == 1
    assert result.lines_with_audio == 1
    assert not any("brakuje na dysku" in w for w in result.warnings)


def test_check_pack_warns_when_audio_hash_file_missing(tmp_path):
    conn = connect(tmp_path / "lines.db")
    voice = VoiceConfig(backend="omnivoice", voice_id="pl_darkman")
    content_hash = audio_content_hash("Uważaj!", voice)
    conn.execute(
        "INSERT INTO lines(source_text, normalized, translation, audio_hash) VALUES(?,?,?,?)",
        ("Watch out!", "watch out", "Uważaj!", content_hash),
    )
    conn.commit()
    conn.close()
    (tmp_path / "audio").mkdir()

    result = check_pack(tmp_path)
    assert result.ready  # to ostrzeżenie, nie blokada startu
    assert any("brakuje na dysku" in w for w in result.warnings)


def test_check_pack_errors_when_no_lines_have_audio(tmp_path):
    conn = connect(tmp_path / "lines.db")
    conn.execute("INSERT INTO lines(source_text, normalized) VALUES(?,?)", ("Hi", "hi"))
    conn.commit()
    conn.close()
    (tmp_path / "audio").mkdir()

    result = check_pack(tmp_path)
    assert not result.ready
    assert any("gotowego audio" in e for e in result.errors)


def test_check_pack_verify_waveform_requires_voice_ref(tmp_path):
    conn = connect(tmp_path / "lines.db")
    voice = VoiceConfig(backend="omnivoice", voice_id="pl_darkman")
    content_hash = audio_content_hash("Uważaj!", voice)
    conn.execute(
        "INSERT INTO lines(source_text, normalized, translation, audio_hash) VALUES(?,?,?,?)",
        ("Watch out!", "watch out", "Uważaj!", content_hash),
    )
    conn.commit()
    conn.close()
    (tmp_path / "audio" / content_hash[:2]).mkdir(parents=True)
    audio_path(tmp_path, content_hash).write_bytes(b"fake-opus")

    result = check_pack(tmp_path, verify_waveform=True)
    assert not result.ready
    assert any("voice_ref" in e for e in result.errors)


def test_check_pack_prefix_index_missing_file_is_error(tmp_path):
    conn = connect(tmp_path / "lines.db")
    voice = VoiceConfig(backend="omnivoice", voice_id="pl_darkman")
    content_hash = audio_content_hash("Uważaj!", voice)
    conn.execute(
        "INSERT INTO lines(source_text, normalized, translation, audio_hash, voice_ref) VALUES(?,?,?,?,?)",
        ("Watch out!", "watch out", "Uważaj!", content_hash, "refs/watch_out.wav"),
    )
    conn.commit()
    conn.close()
    (tmp_path / "audio" / content_hash[:2]).mkdir(parents=True)
    audio_path(tmp_path, content_hash).write_bytes(b"fake-opus")

    result = check_pack(tmp_path, verify_waveform=True, prefix_index=tmp_path / "missing.npz")
    assert not result.ready
    assert any("indeks początków" in e.lower() for e in result.errors)
