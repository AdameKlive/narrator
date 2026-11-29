from pathlib import Path

from shared.models import (
    LineHit,
    LineKind,
    Manifest,
    RawLine,
    RawVoiceClip,
    SyncSourceConfig,
    VoiceConfig,
)


def test_raw_line_defaults():
    line = RawLine(text="Uważaj!")
    assert line.speaker is None
    assert line.kind is None


def test_raw_line_kind_enum():
    line = RawLine(text="Ekwipunek", kind=LineKind.UI)
    assert line.kind == LineKind.UI


def test_raw_voice_clip_path():
    clip = RawVoiceClip(path=Path("voice/001.wav"), duration_ms=1200)
    assert clip.path.name == "001.wav"


def test_line_hit_is_frozen():
    hit = LineHit(
        line_id=1,
        confidence=0.98,
        detected_at=123.456,
        source="fingerprint",
        original_duration_ms=1800,
        speaker="Geralt",
    )
    try:
        hit.confidence = 0.5  # type: ignore[misc]
    except Exception:
        pass
    else:
        raise AssertionError("LineHit powinien być niemutowalny (frozen dataclass)")


def test_voice_config_speed_default():
    voice = VoiceConfig(backend="omnivoice", voice_id="pl_darkman")
    assert voice.speed == 1.0
    assert voice.pitch_preserving is True


def test_sync_source_config_enabled_default():
    cfg = SyncSourceConfig(name="fingerprint", priority=10)
    assert cfg.enabled is True
    assert cfg.options == {}


def test_manifest_roundtrip_json():
    manifest = Manifest(
        game_id="test-game",
        game_version="1.0.0",
        game_files_hash="deadbeef",
        active_sources=["fingerprint"],
        voice=VoiceConfig(backend="omnivoice", voice_id="pl_darkman"),
        schema_version=1,
    )
    dumped = manifest.model_dump_json()
    restored = Manifest.model_validate_json(dumped)
    assert restored == manifest
