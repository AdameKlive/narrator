from pathlib import Path
import shutil
import numpy as np
import soundfile as sf
from studio.extract.rpgmaker import RpgMakerExtractor
from studio.extract.common import DeferredWhisperLinker
from shared.models import RawLine, RawVoiceClip
import pytest

FIXTURE = Path(__file__).parent / "fixtures/rpgmaker"

def test_full_pipeline(tmp_path):
    game = tmp_path / "www"
    shutil.copytree(FIXTURE, game)
    extractor = RpgMakerExtractor()
    assert extractor.detect(tmp_path) == 1
    lines = list(extractor.extract_text(tmp_path))
    assert len(lines) == 6
    assert lines[0].text == "Welcome, traveler.\nThe gate is open."
    assert lines[3].speaker == "Ada"
    path = game / "audio" / (lines[0].source_ref + ".wav")
    path.parent.mkdir(parents=True)
    sf.write(path, np.zeros(800), 8000)
    clips = list(extractor.extract_audio(tmp_path))
    assert clips[0].duration_ms == 100
    assert list(extractor.link(iter(lines), iter(clips))) == [(lines[0], clips[0])]
    assert list(extractor.extract_text(tmp_path)) == lines

def test_no_audio_and_no_detection(tmp_path):
    extractor = RpgMakerExtractor()
    assert extractor.detect(tmp_path) == 0
    assert list(extractor.extract_audio(FIXTURE)) == []
    assert list(extractor.link(extractor.extract_text(FIXTURE), iter([]))) == []

def test_ambiguous_and_deferred():
    lines = [RawLine(text="One", source_ref="x"), RawLine(text="Two", source_ref="x")]
    clips = [RawVoiceClip(path=Path("x.wav"), line_ref="x")]
    assert list(RpgMakerExtractor().link(iter(lines), iter(clips))) == []
    with pytest.raises(NotImplementedError, match="Whisper"):
        list(RpgMakerExtractor(fallback=DeferredWhisperLinker()).link(iter(lines), iter(clips)))
