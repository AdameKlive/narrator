"""VoxCPM2: kontrakt silnika (bez GPU) i prawdziwa synteza na GPU."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from shared import constants as C
from shared.models import VoiceConfig
from tests.voice_fixture import windows_speech_wav
from studio.synthesize import omnivoice_backend as ob
from studio.synthesize.voxcpm_backend import VoxCPMBackend, VoxCPMConfig


def _reference(path: Path, seconds: float = 3.0) -> Path:
    time = np.arange(int(seconds * 24000)) / 24000
    sf.write(path, .1 * np.sin(2 * np.pi * 180 * time), 24000)
    return path


def test_voxcpm_uses_prepared_clip_and_test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _reference(tmp_path / 'glos.wav')
    monkeypatch.setattr(ob, '_transcribe_segments', lambda _: [(0.0, 3.0, 'Raz.')])
    engine = Mock()
    engine.tts_model.sample_rate = 48000
    engine.generate.return_value = np.full(4800, .1, dtype=np.float32)
    backend = VoxCPMBackend(VoxCPMConfig(model_dir=tmp_path))
    backend._engine = engine
    info = sf.info(BytesIO(backend.synthesize('Witaj.', VoiceConfig(backend='voxcpm2', voice_id=str(reference)))))
    assert info.format == 'WAV' and info.samplerate == 48000
    kwargs = engine.generate.call_args.kwargs
    assert kwargs['text'] == 'Witaj.'  # bez opisu stylu - ten zmieniał głos (test emocji 2026-10-13)
    assert Path(kwargs['reference_wav_path']).parent.name == '.synthesis_cache'
    assert kwargs['cfg_value'] == C.VOXCPM_CFG_VALUE and kwargs['inference_timesteps'] == C.VOXCPM_INFERENCE_TIMESTEPS


def test_voxcpm_rejects_bad_audio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _reference(tmp_path / 'glos.wav')
    monkeypatch.setattr(ob, '_transcribe_segments', lambda _: [(0.0, 3.0, 'Raz.')])
    backend = VoxCPMBackend(VoxCPMConfig(model_dir=tmp_path))
    backend._engine = Mock(generate=Mock(return_value=np.array([np.nan], dtype=np.float32)))
    with pytest.raises(ValueError, match='niepoprawne audio'):
        backend.synthesize('Witaj.', VoiceConfig(backend='voxcpm2', voice_id=str(reference)))


def test_voxcpm_missing_model_and_reference(tmp_path: Path) -> None:
    backend = VoxCPMBackend(VoxCPMConfig(model_dir=tmp_path))
    with pytest.raises(FileNotFoundError, match='Brak lokalnego VoxCPM2'):
        backend._load_engine()
    with pytest.raises(FileNotFoundError, match='Brak próbki'):
        backend.synthesize('Tekst.', VoiceConfig(backend='voxcpm2', voice_id=str(tmp_path / 'brak.wav')))


def test_real_voxcpm_end_to_end(tmp_path: Path) -> None:
    """Prawdziwa synteza na GPU (sekcja 11 briefu); próbka z mowy Windows + .txt, bez ASR."""
    import importlib.util
    import os
    import torch

    if importlib.util.find_spec('voxcpm') is None:
        pytest.skip('Brak pakietu voxcpm')
    if not torch.cuda.is_available():
        pytest.skip('Brak CUDA/GPU')
    if not (Path(C.VOXCPM_MODEL_DIR) / 'model.safetensors').is_file():
        pytest.skip(f'Brak modelu VoxCPM2 w {C.VOXCPM_MODEL_DIR}')
    text = 'Przykładowe zdanie referencyjne o odpowiedniej długości do sklonowania głosu.'
    reference = windows_speech_wav(tmp_path / 'reference.wav', text)
    reference.with_suffix('.txt').write_text(text, 'utf-8')
    output = VoxCPMBackend().synthesize('Witaj podróżniku.', VoiceConfig(backend='voxcpm2', voice_id=str(reference)))
    info = sf.info(BytesIO(output))
    assert info.format == 'WAV' and info.channels == 1 and .3 < info.duration < 10
