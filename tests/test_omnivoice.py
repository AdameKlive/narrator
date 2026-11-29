"""OmniVoice: przygotowanie próbki, kontrakt silnika i prawdziwa synteza na GPU."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from shared import constants as C
from shared.models import VoiceConfig
from tests.voice_fixture import windows_speech_wav
from studio.synthesize import omnivoice_backend as ob
from studio.synthesize.omnivoice_backend import OmniVoiceBackend, OmniVoiceConfig, prepare_reference


def _write_reference(path: Path, seconds: float = 20.0, rate: int = 24000) -> Path:
    time = np.arange(int(seconds * rate)) / rate
    sf.write(path, .1 * np.sin(2 * np.pi * 180 * time), rate)
    return path


def test_prepare_reference_cuts_at_sentence_boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _write_reference(tmp_path / 'glos.wav')
    monkeypatch.setattr(ob, '_transcribe_segments', lambda _: [
        (0.0, 4.0, 'Pierwsze zdanie.'), (4.0, 9.5, 'Drugie zdanie.'), (9.5, 15.0, 'Za długie.')])
    clip, text = prepare_reference(reference)
    assert text == 'Pierwsze zdanie. Drugie zdanie.'
    assert sf.info(clip).duration == pytest.approx(9.5, abs=.01)
    assert sf.info(clip).channels == 1


def test_prepare_reference_keeps_first_segment_even_if_long(tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _write_reference(tmp_path / 'glos.wav')
    monkeypatch.setattr(ob, '_transcribe_segments', lambda _: [(0.0, 16.0, 'Jedno długie zdanie.')])
    clip, text = prepare_reference(reference)
    assert text == 'Jedno długie zdanie.'
    assert sf.info(clip).duration == pytest.approx(16.0, abs=.01)


def test_prepare_reference_caches_transcription(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _write_reference(tmp_path / 'glos.wav')
    transcribe = Mock(return_value=[(0.0, 3.0, 'Raz.')])
    monkeypatch.setattr(ob, '_transcribe_segments', transcribe)
    assert prepare_reference(reference) == prepare_reference(reference)
    transcribe.assert_called_once()


def test_prepare_reference_sidecar_text_skips_asr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _write_reference(tmp_path / 'glos.wav')
    reference.with_suffix('.txt').write_text('Mój własny tekst próbki.', 'utf-8')
    monkeypatch.setattr(ob, '_transcribe_segments', Mock(side_effect=AssertionError('ASR nie powinien ruszyć')))
    clip, text = prepare_reference(reference)
    assert (clip, text) == (reference, 'Mój własny tekst próbki.')


def test_prepare_reference_no_speech_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _write_reference(tmp_path / 'glos.wav')
    monkeypatch.setattr(ob, '_transcribe_segments', lambda _: [])
    with pytest.raises(ValueError, match='Nie rozpoznano mowy'):
        prepare_reference(reference)


def test_omnivoice_synthesize_reuses_prompt_per_reference(tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _write_reference(tmp_path / 'glos.wav', seconds=3)
    monkeypatch.setattr(ob, '_transcribe_segments', lambda _: [(0.0, 3.0, 'Raz.')])
    engine = Mock(sampling_rate=24000)
    engine.generate.return_value = [np.full(24000, .1, dtype=np.float32)]
    backend = OmniVoiceBackend(OmniVoiceConfig(model_dir=tmp_path))
    backend._engine = engine
    voice = VoiceConfig(backend='omnivoice', voice_id=str(reference))
    for text in ('Witaj.', 'Do zobaczenia.'):
        info = sf.info(BytesIO(backend.synthesize(text, voice)))
        assert info.format == 'WAV' and info.samplerate == 24000
    engine.create_voice_clone_prompt.assert_called_once()
    kwargs = engine.generate.call_args.kwargs
    assert kwargs['language'] == C.SYNTHESIS_LANGUAGE and kwargs['num_step'] == C.OMNIVOICE_NUM_STEP


def test_omnivoice_rejects_wrong_backend_and_missing_reference(tmp_path: Path) -> None:
    backend = OmniVoiceBackend(OmniVoiceConfig(model_dir=tmp_path))
    with pytest.raises(ValueError, match='Backend'):
        backend.synthesize('Tekst.', VoiceConfig(backend='voxcpm2', voice_id='x.wav'))
    with pytest.raises(FileNotFoundError, match='Brak próbki'):
        backend.synthesize('Tekst.', VoiceConfig(backend='omnivoice', voice_id=str(tmp_path / 'brak.wav')))


def test_omnivoice_missing_model_dir_is_clear_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match='Brak lokalnego OmniVoice'):
        OmniVoiceBackend(OmniVoiceConfig(model_dir=tmp_path))._load_engine()


def test_omnivoice_cli_backend_choice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from studio.synthesize.__main__ import main
    created = []
    monkeypatch.setattr('studio.synthesize.__main__.OmniVoiceBackend',
                        lambda config: created.append(config) or SimpleNamespace())
    db = tmp_path / 'lines.db'
    import sqlite3
    sqlite3.connect(db).execute('CREATE TABLE lines (id INTEGER, translation TEXT, original_ms INTEGER)')
    main(['--db', str(db), '--backend', 'omnivoice', '--voice', 'glos.wav', '--device', 'cpu'])
    assert created[0].device == 'cpu' and created[0].model_dir == Path(C.OMNIVOICE_MODEL_DIR)


def test_real_omnivoice_end_to_end(tmp_path: Path) -> None:
    """Naprawdę uruchamia OmniVoice na GPU (sekcja 11 briefu). Próbka z mowy Windows,
    z plikiem .txt obok - test nie zależy od modelu ASR."""
    import importlib.util
    import os
    import torch

    if importlib.util.find_spec('omnivoice') is None:
        pytest.skip('Brak pakietu omnivoice')
    if not torch.cuda.is_available():
        pytest.skip('Brak CUDA/GPU')
    if not (Path(C.OMNIVOICE_MODEL_DIR) / 'model.safetensors').is_file():
        pytest.skip(f'Brak modelu OmniVoice w {C.OMNIVOICE_MODEL_DIR}')
    text = 'Przykładowe zdanie referencyjne o odpowiedniej długości do sklonowania głosu.'
    reference = windows_speech_wav(tmp_path / 'reference.wav', text)
    reference.with_suffix('.txt').write_text(text, 'utf-8')

    output = OmniVoiceBackend().synthesize('Witaj podróżniku.', VoiceConfig(backend='omnivoice',
                                                                             voice_id=str(reference)))
    info = sf.info(BytesIO(output))
    assert info.format == 'WAV' and info.channels == 1
    assert .3 < info.duration < 10
    assert np.max(np.abs(sf.read(BytesIO(output))[0])) > .001
