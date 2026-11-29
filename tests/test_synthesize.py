"""M5: wspólny cache/post-processing syntezy i ElevenLabs. Silniki lokalne: test_omnivoice.py,
test_voxcpm.py (Piper/XTTS/Chatterbox usunięte 2026-10-23)."""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError

import numpy as np
import pytest
import soundfile as sf

from shared import constants as C
from shared.db import connect
from shared.models import VoiceConfig, LineHit
from shared.pack import audio_content_hash, audio_path
from shared.synthesis import AudioCache, ensure_wav_reference, postprocess, synthesize_line, _ffmpeg
from studio.synthesize.elevenlabs import ElevenLabsBackend, CostConfirmationRequired, estimate_cost
from studio.synthesize.__main__ import main
from runtime.playback import play_hit


@pytest.fixture
def wav() -> bytes:
    # Zmienny sygnał testowy, nie udaje mowy silnika TTS.
    time = np.arange(48000) / 24000
    data = .08 * np.sin(2 * np.pi * 220 * time) * (.7 + .3 * np.sin(2*np.pi*3*time))
    stream = BytesIO()
    sf.write(stream, data, 24000, format='WAV', subtype='PCM_16')
    return stream.getvalue()


@pytest.fixture
def voice() -> VoiceConfig:
    return VoiceConfig(backend='atrapa', voice_id='test')


@pytest.fixture
def backend(wav: bytes) -> Mock:
    result = Mock()
    result.name = 'atrapa'
    result.cache_parameters.return_value = {'model': 'test-v1'}
    result.synthesize.return_value = wav
    return result


def test_postprocess_real_opus_loudness_and_no_truncation(wav: bytes, voice: VoiceConfig) -> None:
    encoded, flags = postprocess(wav, voice, 500)
    info = sf.info(BytesIO(encoded))
    assert info.subtype == 'OPUS' and info.channels == 1
    assert info.duration == pytest.approx(2 / C.TEMPO_MAX_RATIO, abs=.02)
    assert flags == ['synthesis_tempo_out_of_range', 'synthesis_dialogue_too_long']
    measured = _ffmpeg(encoded, 'loudnorm=print_format=json', measure=True).stderr.decode()
    values = json.loads(measured[measured.rfind('{'):measured.rfind('}')+1])
    assert float(values['input_i']) == pytest.approx(C.TARGET_LOUDNESS_LUFS, abs=.5)


def test_tempo_within_range(wav: bytes, voice: VoiceConfig) -> None:
    encoded, flags = postprocess(wav, voice, 2200)
    assert sf.info(BytesIO(encoded)).duration == pytest.approx(1.98, abs=.02)
    assert not flags


def test_cache_reuse_corruption_and_parameters(tmp_path: Path, voice: VoiceConfig, backend: Mock) -> None:
    cache = AudioCache(tmp_path)
    first = cache.generate('Ala ma kota.', voice, backend)
    assert cache.generate('Ala ma kota.', voice, backend).cached
    assert backend.synthesize.call_count == 1
    assert first.content_hash != cache.key('Ala ma kota.', voice, backend, 1000)
    assert first.content_hash != cache.key('Inny tekst.', voice, backend)
    first.path.write_bytes(b'broken')
    assert not cache.generate('Ala ma kota.', voice, backend).cached
    assert backend.synthesize.call_count == 2
    backend.cache_parameters.return_value = {'model': 'test-v2'}
    assert first.content_hash != cache.key('Ala ma kota.', voice, backend)
    assert audio_content_hash('x', voice) == audio_content_hash('x', voice, parameters=None)


def test_failure_does_not_checkpoint(tmp_path: Path, voice: VoiceConfig, backend: Mock) -> None:
    with closing(connect(tmp_path / 'lines.db')) as conn:
        conn.execute("INSERT INTO lines(id,source_text,normalized,translation) VALUES (1,'a','a','Kot.')")
        conn.commit()
        backend.synthesize.side_effect = RuntimeError('failed')
        with pytest.raises(RuntimeError):
            synthesize_line(conn, 1, AudioCache(tmp_path), backend, voice)
        assert conn.execute('SELECT audio_hash FROM lines').fetchone() == (None,)
        assert not list(tmp_path.rglob('*.opus'))


def test_cli_checkpoint_and_qa(tmp_path: Path, backend: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / 'lines.db'
    with closing(connect(db)) as conn:
        conn.execute("INSERT INTO lines(id,source_text,normalized,translation,original_ms,qa_flags) "
                     "VALUES (1,'a','a','Kot.',500,?)", (json.dumps(['review']),))
        conn.execute("INSERT INTO lines(id,source_text,normalized) VALUES (2,'b','b')")
        conn.commit()
    reference = tmp_path / 'glos.wav'
    sf.write(reference, np.zeros(2400), 24000)
    backend.name = 'omnivoice'
    monkeypatch.setattr('studio.synthesize.__main__.OmniVoiceBackend', lambda _: backend)
    main(['--db', str(db), '--voice', str(reference)])
    main(['--db', str(db), '--voice', str(reference)])
    assert backend.synthesize.call_count == 1
    with closing(connect(db)) as conn:
        row = conn.execute('SELECT audio_hash,duration_ms,qa_flags FROM lines WHERE id=1').fetchone()
        assert row[0] and row[1] > 500
        assert json.loads(row[2]) == ['review', 'synthesis_tempo_out_of_range', 'synthesis_dialogue_too_long']
        assert conn.execute('SELECT audio_hash FROM lines WHERE id=2').fetchone() == (None,)


def test_ensure_wav_reference_returns_wav_path_unchanged(tmp_path: Path, wav: bytes) -> None:
    reference = tmp_path / 'reference.wav'
    reference.write_bytes(wav)
    assert ensure_wav_reference(reference) == reference
    assert not (tmp_path / '.synthesis_cache').exists()  # nie tworzy cache'u, gdy niepotrzebny


def test_ensure_wav_reference_converts_mp3_to_cached_wav(tmp_path: Path) -> None:
    # Real bug 2026-09-17 (user): silniki odrzucały MP3 jako referencję
    # ("Referencja musi być niepustym plikiem WAV") - user ręcznie konwertował
    # za każdym razem. Prawdziwy MP3 (nie mock), soundfile realnie go czyta.
    source = tmp_path / 'reference.mp3'
    data = np.sin(np.linspace(0, 440 * 2 * np.pi, 24000)).astype('float32')
    sf.write(source, data, 24000, format='MP3')

    converted = ensure_wav_reference(source)

    assert converted != source
    assert converted.suffix == '.wav'
    info = sf.info(converted)
    assert info.format in ('WAV', 'WAVEX')
    assert info.frames > 0


def test_ensure_wav_reference_caches_conversion_across_calls(tmp_path: Path) -> None:
    source = tmp_path / 'reference.mp3'
    data = np.sin(np.linspace(0, 440 * 2 * np.pi, 24000)).astype('float32')
    sf.write(source, data, 24000, format='MP3')

    first = ensure_wav_reference(source)
    second = ensure_wav_reference(source)
    assert first == second  # drugie wywołanie nie tworzy nowego pliku


def test_ensure_wav_reference_empty_wav_raises(tmp_path: Path) -> None:
    reference = tmp_path / 'empty.wav'
    sf.write(reference, np.zeros(0, dtype='float32'), 24000)
    with pytest.raises(ValueError, match='niepustym'):
        ensure_wav_reference(reference)


def test_elevenlabs_confirmation_and_request(wav: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    import wave
    with wave.open(BytesIO(wav)) as stream:
        pcm = stream.readframes(stream.getnframes())
    response = Mock()
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.read.return_value = pcm
    http = Mock(return_value=response)
    monkeypatch.setattr('studio.synthesize.elevenlabs.urlopen', http)
    voice = VoiceConfig(backend='elevenlabs', voice_id='a/b')
    backend = ElevenLabsBackend('test-key')
    with pytest.raises(CostConfirmationRequired, match='USD'):
        backend.synthesize('Kot.', voice)
    http.assert_not_called()
    assert estimate_cost('x' * 1000) == Decimal('0.30')
    backend.confirmed = True
    assert sf.info(BytesIO(backend.synthesize('Kot.', voice))).duration == 2
    request = http.call_args.args[0]
    assert request.full_url.endswith('a%2Fb?output_format=pcm_24000')
    assert request.get_header('Xi-api-key') == 'test-key'
    assert json.loads(request.data)['model_id'] == C.ELEVENLABS_MODEL
    http.side_effect = HTTPError(request.full_url, 429, 'quota', {}, None)
    with pytest.raises(RuntimeError, match='429'):
        backend.synthesize('Kot.', voice)
    assert http.call_count == 2


def test_paid_cli_total_before_http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                   capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / 'lines.db'
    with closing(connect(db)) as conn:
        for text in ['Kot.', 'Kot.', 'Pies.']:
            conn.execute("INSERT INTO lines(source_text,normalized,translation) VALUES ('a','a',?)", (text,))
        conn.commit()
    http = Mock()
    monkeypatch.setattr('studio.synthesize.elevenlabs.urlopen', http)
    with pytest.raises(CostConfirmationRequired):
        main(['--db', str(db), '--backend', 'elevenlabs', '--voice', 'test'])
    http.assert_not_called()
    assert '0.002700 USD' in capsys.readouterr().out


def test_cli_api_key_flag_overrides_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / 'lines.db'
    connect(db).close()
    monkeypatch.setenv('ELEVENLABS_API_KEY', 'env-key')
    seen: list[str] = []

    class RecordingBackend:
        def __init__(self, api_key: str, *, confirmed: bool = False) -> None:
            seen.append(api_key)

    monkeypatch.setattr('studio.synthesize.__main__.ElevenLabsBackend', RecordingBackend)
    main(['--db', str(db), '--backend', 'elevenlabs', '--voice', 'test', '--api-key', 'cli-key'])
    assert seen == ['cli-key']


def test_cli_api_key_flag_falls_back_to_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / 'lines.db'
    connect(db).close()
    monkeypatch.setenv('ELEVENLABS_API_KEY', 'env-key')
    seen: list[str] = []

    class RecordingBackend:
        def __init__(self, api_key: str, *, confirmed: bool = False) -> None:
            seen.append(api_key)

    monkeypatch.setattr('studio.synthesize.__main__.ElevenLabsBackend', RecordingBackend)
    main(['--db', str(db), '--backend', 'elevenlabs', '--voice', 'test'])
    assert seen == ['env-key']


def test_runtime_never_imports_studio() -> None:
    import ast
    for path in Path('runtime').rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or '').startswith('studio')
            if isinstance(node, ast.Import):
                assert not any(alias.name.startswith('studio') for alias in node.names)


@pytest.mark.parametrize('text,speed,pitch', [('', 1, True), ('Kot.', 2, True), ('Kot.', 1, False)])
def test_invalid_request_before_http(text: str, speed: float, pitch: bool,
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    http = Mock()
    monkeypatch.setattr('studio.synthesize.elevenlabs.urlopen', http)
    with pytest.raises(ValueError):
        ElevenLabsBackend('test', confirmed=True).synthesize(
            text, VoiceConfig(backend='elevenlabs', voice_id='x', speed=speed, pitch_preserving=pitch))
    http.assert_not_called()


def test_empty_and_silent_audio_rejected(voice: VoiceConfig) -> None:
    for data in [np.array([]), np.zeros(24000)]:
        stream = BytesIO()
        sf.write(stream, data, 24000, format='WAV')
        with pytest.raises(ValueError):
            postprocess(stream.getvalue(), voice, None)


def test_play_hit_passes_original_end_to_player(tmp_path: Path) -> None:
    with closing(connect(tmp_path / 'lines.db')) as conn:
        conn.execute("INSERT INTO lines(id,source_text,normalized,translation) VALUES (1,'a','a','Kot.')")
        conn.commit()
        conn.execute("UPDATE lines SET audio_hash='abcd' WHERE id=1")
        conn.commit()
    path = audio_path(tmp_path, 'abcd')
    path.parent.mkdir(parents=True)
    path.write_bytes(b'nie-opus')  # brak metadanych cache -> odtwarzacz dostaje też czas oryginału
    player = Mock()
    event = LineHit(1, 1, 100.0, 'fingerprint', 10000, None, original_elapsed_ms=350)
    play_hit(tmp_path, player, event, fit_original=True)
    assert player.play.call_args.kwargs['finish_by'] == pytest.approx(109.65)


def test_play_hit_without_audio_is_skipped(tmp_path: Path) -> None:
    with closing(connect(tmp_path / 'lines.db')) as conn:
        conn.execute("INSERT INTO lines(id,source_text,normalized,translation) VALUES (1,'a','a','Kot.')")
        conn.commit()
    player = Mock()
    play_hit(tmp_path, player, LineHit(1, 1, 0, 'test', None, None))
    player.play.assert_not_called()


def test_shorter_speech_is_not_slowed_to_fill_dialog(wav: bytes, voice: VoiceConfig) -> None:
    encoded, flags = postprocess(wav, voice, 4000)
    assert sf.info(BytesIO(encoded)).duration == pytest.approx(2.0, abs=.02)
    assert not flags


def test_dialogue_reserve_changes_cache_identity(tmp_path: Path, voice: VoiceConfig,
                                                backend: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = AudioCache(tmp_path)
    old = cache.key('Kot.', voice, backend, 10000)
    monkeypatch.setattr(C, 'DIALOG_START_RESERVE_MS', 400)
    assert old != cache.key('Kot.', voice, backend, 10000)
