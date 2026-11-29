"""Wspólny cache Studio/LIVE, atomowy zapis Opus i checkpoint per linia."""
from __future__ import annotations

from functools import lru_cache
import hashlib
from io import BytesIO
import json
import re
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import NamedTemporaryFile
from typing import Protocol

import numpy as np
from pydantic import BaseModel
import soundfile as sf

from runtime.tempo import prepare_audio
from shared import constants as C
from shared.models import VoiceConfig
from shared.pack import audio_content_hash, audio_path
from shared.proc import NO_WINDOW
from shared.dialog_timing import dialogue_budget_ms

# Silniki z próbką głosu - ich klucz cache zależy też od samej próbki.
CLONING_BACKENDS = ('omnivoice', 'voxcpm2')


def validate_request(text: str, voice: VoiceConfig, backend: str) -> None:
    """Wspólna kontrola przed syntezą (dawniej w shared/piper.py, usuniętym 2026-10-23
    razem z Piperem, XTTS i Chatterboksem - zostały OmniVoice, VoxCPM2, ElevenLabs)."""
    if not text.strip():
        raise ValueError('Tekst syntezy jest pusty')
    if not voice.voice_id.strip():
        raise ValueError('Identyfikator głosu jest pusty')
    if voice.backend != backend:
        raise ValueError('Backend nie zgadza się z konfiguracją głosu')
    if not C.TEMPO_MIN_RATIO <= voice.speed <= C.TEMPO_MAX_RATIO:
        raise ValueError('Tempo poza zakresem')
    if not voice.pitch_preserving:
        raise ValueError('Obsługiwane jest wyłącznie tempo zachowujące wysokość głosu')


class Synthesizer(Protocol):
    name: str
    def synthesize(self, text: str, voice: VoiceConfig) -> bytes: ...
    def cache_parameters(self, voice: VoiceConfig) -> dict[str, str]: ...


class SynthesisResult(BaseModel):
    content_hash: str
    path: Path
    duration_ms: int
    qa_flags: list[str]
    cached: bool


@lru_cache(maxsize=C.SYNTHESIS_DIGEST_CACHE_SIZE)
def _digest(path: str, size: int, modified: int) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        for block in iter(lambda: source.read(C.EXTRACT_MAX_BINARY_BYTES), b''):
            digest.update(block)
    return digest.hexdigest()


def file_digest(path: Path) -> str:
    stat = path.stat()
    return _digest(str(path.resolve()), stat.st_size, stat.st_mtime_ns)


def ensure_wav_reference(path: Path) -> Path:
    """Konwertuje nie-WAV referencje głosu (np. MP3) do WAV w cache'u obok
    pliku źródłowego - XTTS/Chatterbox akceptują TYLKO WAV. Real bug
    2026-09-17: user dwa razy trafił na "Referencja musi być niepustym
    plikiem WAV" (lektor2.mp3, lektorek.mp3) i ręcznie konwertował za każdym
    razem - user: "dodaj automatyczną konwersję MP3→WAV w GUI" (naprawione
    tu, nie w Qt, bo GUI i tak tylko woła ten sam backend co CLI).

    `soundfile` (libsndfile >=1.1) CZYTA mp3 mimo że go nie zapisuje - stąd
    zwykłe read+write zamiast wywoływania zewnętrznego ffmpeg. Cache
    kluczowany `file_digest()` (jak `AudioCache`) - zmiana pliku źródłowego
    tworzy nowy wpis zamiast cicho nadpisywać stary.

    Zwraca ORYGINALNĄ ścieżkę bez dotykania dysku, jeśli już jest WAV -
    to jedyna droga dla typowego przypadku (referencja już jest .wav).
    Sprawdzenie "niepusty" działa PO ewentualnej konwersji, żeby pusty/
    zepsuty plik w dowolnym formacie dawał ten sam czytelny błąd, nie
    ciche puste audio przechodzące dalej w pipeline."""
    info = sf.info(path)
    if info.format not in ('WAV', 'WAVEX'):
        cache_dir = path.parent / '.synthesis_cache'
        cache_dir.mkdir(exist_ok=True)
        converted = cache_dir / f'{file_digest(path)}.wav'
        if not converted.is_file():
            data, rate = sf.read(path)
            sf.write(converted, data, rate)
        path, info = converted, sf.info(converted)
    if info.frames <= 0:
        raise ValueError('Referencja musi być niepustym plikiem WAV')
    return path


def ffmpeg_binary() -> str:
    binary = shutil.which('ffmpeg')
    if binary:
        return binary
    try:
        import imageio_ffmpeg
        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except ImportError as exc:
        raise RuntimeError('Normalizacja wymaga FFmpeg lub imageio-ffmpeg') from exc


def _ffmpeg(wav: bytes, audio_filter: str, *, measure: bool = False) -> subprocess.CompletedProcess[bytes]:
    command = [ffmpeg_binary(), '-hide_banner', '-nostdin', '-i', 'pipe:0', '-af', audio_filter]
    command += (['-f', 'null', '-'] if measure else
                ['-ar', str(C.PACK_AUDIO_SAMPLE_RATE_HZ), '-ac', str(C.PACK_AUDIO_CHANNELS),
                 '-c:a', 'libopus', '-b:a', C.SYNTHESIS_OPUS_BITRATE, '-f', 'opus', 'pipe:1'])
    result = subprocess.run(command, input=wav, capture_output=True, timeout=C.SYNTHESIS_TIMEOUT_S,
                            creationflags=NO_WINDOW)
    if result.returncode:
        raise RuntimeError('FFmpeg: ' + result.stderr.decode('utf-8', errors='replace'))
    return result


def postprocess(wav: bytes, voice: VoiceConfig, original_ms: int | None) -> tuple[bytes, list[str]]:
    data, rate = sf.read(BytesIO(wav), dtype='float32', always_2d=True)
    if not len(data) or not np.isfinite(data).all():
        raise ValueError('Puste lub niepoprawne audio syntezy')
    if original_ms is not None and original_ms <= 0:
        raise ValueError('Czas oryginału musi być dodatni')
    data = data.mean(axis=1)
    budget_ms = dialogue_budget_ms(original_ms)
    # Krótszej kwestii nie rozciągamy do końca oryginału: zachowujemy zapas.
    desired = (max(1.0, len(data) * C.MS_PER_SECOND / rate / budget_ms)
               if budget_ms is not None else voice.speed)
    ratio = min(C.TEMPO_MAX_RATIO, max(C.TEMPO_MIN_RATIO, desired))
    flags = ['synthesis_tempo_out_of_range'] if desired != ratio else []
    if budget_ms is not None and desired > C.TEMPO_MAX_RATIO:
        flags.append('synthesis_dialogue_too_long')
    # M3 bez limitu obcinającego: cała wypowiedź pozostaje do korekty w Studio.
    data = prepare_audio(data, rate, tempo=ratio)
    stream = BytesIO()
    sf.write(stream, data, rate, format='WAV', subtype='FLOAT')
    raw = stream.getvalue()
    base = (f'loudnorm=I={C.TARGET_LOUDNESS_LUFS}:TP={C.SYNTHESIS_TRUE_PEAK_DB}'
            f':LRA={C.SYNTHESIS_LOUDNESS_RANGE}')
    measurement = _ffmpeg(raw, base + ':print_format=json', measure=True).stderr.decode('utf-8')
    values = json.loads(measurement[measurement.rfind('{'):measurement.rfind('}')+1])
    if not np.isfinite(float(values['input_i'])):
        raise ValueError('Audio jest nieme lub zbyt krótkie do pomiaru LUFS')
    filters = base + ''.join(f':{target}={values[source]}' for target, source in (
        ('measured_I', 'input_i'), ('measured_TP', 'input_tp'), ('measured_LRA', 'input_lra'),
        ('measured_thresh', 'input_thresh'), ('offset', 'target_offset')))
    return _ffmpeg(raw, filters + ':linear=true').stdout, flags


class AudioCache:
    def __init__(self, root: Path) -> None:
        self.root = root

    def key(self, text: str, voice: VoiceConfig, backend: Synthesizer,
            original_ms: int | None = None) -> str:
        validate_request(text, voice, backend.name)
        parameters: dict[str, str | int | float | None] = dict(backend.cache_parameters(voice))
        parameters.update(version=C.SYNTHESIS_VERSION, original_ms=original_ms,
                          dialogue_budget_ms=dialogue_budget_ms(original_ms),
                          loudness=C.TARGET_LOUDNESS_LUFS, sample_rate=C.PACK_AUDIO_SAMPLE_RATE_HZ)
        if voice.backend in CLONING_BACKENDS:
            parameters['reference_sha256'] = file_digest(Path(voice.voice_id))
        return audio_content_hash(text, voice, parameters=parameters)

    def lookup(self, key: str) -> SynthesisResult | None:
        path = audio_path(self.root, key)
        try:
            info = sf.info(path)
            metadata = SynthesisResult.model_validate_json(path.with_suffix('.json').read_text('utf-8'))
            if (info.frames <= 0 or info.channels != C.PACK_AUDIO_CHANNELS
                    or info.subtype != 'OPUS' or metadata.content_hash != key
                    or metadata.duration_ms != round(info.duration * C.MS_PER_SECOND)):
                return None
            return metadata.model_copy(update={'path': path, 'cached': True})
        except (OSError, ValueError, RuntimeError):
            return None

    def generate(self, text: str, voice: VoiceConfig, backend: Synthesizer,
                 original_ms: int | None = None) -> SynthesisResult:
        key = self.key(text, voice, backend, original_ms)
        cached = self.lookup(key)
        if cached:
            return cached
        encoded, flags = postprocess(backend.synthesize(text, voice), voice, original_ms)
        info = sf.info(BytesIO(encoded))
        path = audio_path(self.root, key)
        result = SynthesisResult(content_hash=key, path=path,
                                 duration_ms=round(info.duration * C.MS_PER_SECOND),
                                 qa_flags=flags, cached=False)
        atomic_write(path, encoded)
        atomic_write(path.with_suffix('.json'), result.model_dump_json().encode('utf-8'))
        return result


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as output:
        temporary = Path(output.name)
        output.write(data)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def spoken_text(text: str) -> str:
    """Bez znaczników gry (`<Highlight>...</>`) - silnik mowy przeczytałby je na głos."""
    return re.sub(r"</?\w*(?:=[^<>]*)?>", " ", text).strip()


def synthesize_line(conn: sqlite3.Connection, line_id: int, cache: AudioCache,
                    backend: Synthesizer, voice: VoiceConfig) -> SynthesisResult:
    row = conn.execute('SELECT translation, original_ms, qa_flags FROM lines WHERE id=?',
                       (line_id,)).fetchone()
    if row is None:
        raise KeyError(line_id)
    text, original_ms, previous_flags = row
    if not text or not text.strip():
        raise ValueError(f'Linia {line_id} nie ma tłumaczenia')
    flags = json.loads(previous_flags) if previous_flags else []
    if not isinstance(flags, list) or any(not isinstance(flag, str) for flag in flags):
        raise ValueError('qa_flags musi być tablicą JSON napisów')
    result = cache.generate(spoken_text(text), voice, backend, original_ms)
    flags = [flag for flag in flags if not flag.startswith('synthesis_')]
    flags = list(dict.fromkeys(flags + result.qa_flags))
    conn.execute('UPDATE lines SET audio_hash=?, duration_ms=?, qa_flags=? WHERE id=?',
                 (result.content_hash, result.duration_ms, json.dumps(flags), line_id))
    conn.commit()
    return result
