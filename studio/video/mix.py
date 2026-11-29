"""Kwestie filmu w lines.db, ścieżka lektora, ściszanie oryginału i mux do .mkv.

Obraz i oryginalne ścieżki przechodzą bez rekompresji (`-c copy`); kodowana
jest tylko nowa ścieżka "Polski - lektor" (oryginał ściszony pod lektorem).
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import sqlite3

import numpy as np
import soundfile as sf

from shared import constants as C
from shared.pack import audio_path
from shared.synthesis import ffmpeg_binary
from studio.video.subtitles import Cue, MediaInfo, Stream, _run

SOURCE_REF_PREFIX = 'video:'


def slot_ms(cues: list[Cue], position: int) -> int:
    """Czas na kwestię lektora: od startu napisu do następnego napisu, najwyżej
    VIDEO_SLOT_EXTEND_MS ciszy po końcu własnego napisu."""
    cue = cues[position]
    limit = cue.end_ms + C.VIDEO_SLOT_EXTEND_MS
    if position + 1 < len(cues):
        limit = min(limit, max(cues[position + 1].start_ms, cue.end_ms))
    return max(C.VIDEO_MIN_SLOT_MS, limit - cue.start_ms)


def import_cues(conn: sqlite3.Connection, cues: list[Cue], *, already_polish: bool) -> int:
    """Kwestie do lines.db; ponowny import tych samych napisów nic nie dubluje
    (klucz source_ref = numer kwestii). Polskie napisy od razu jako tłumaczenie."""
    scene = 0
    previous_end: int | None = None
    added = 0
    for position, cue in enumerate(cues):
        if previous_end is not None and cue.start_ms - previous_end > C.VIDEO_SCENE_GAP_MS:
            scene += 1
        previous_end = cue.end_ms
        source_ref = f'{SOURCE_REF_PREFIX}{cue.index}'
        if conn.execute('SELECT 1 FROM lines WHERE source_ref=?', (source_ref,)).fetchone():
            continue
        conn.execute(
            'INSERT INTO lines(source_text, normalized, translation, context_id, kind, original_ms, '
            'source_ref, start_ms) VALUES(?,?,?,?,?,?,?,?)',
            (cue.text, cue.text, cue.text if already_polish else None, f'{SOURCE_REF_PREFIX}scene{scene:04d}',
             'dialog', slot_ms(cues, position), source_ref, cue.start_ms))
        added += 1
    conn.commit()
    return added


@dataclass(frozen=True)
class Placement:
    line_id: int
    path: Path
    start_ms: int
    planned_ms: int
    duration_ms: int

    @property
    def delay_ms(self) -> int:
        return self.start_ms - self.planned_ms


def plan_placements(conn: sqlite3.Connection, root: Path) -> tuple[list[Placement], list[int]]:
    """Kwestie lektora na osi czasu, bez nakładania: za długa kwestia przesuwa
    następną (a nie gra na niej). Zwraca też linie bez audio."""
    rows = conn.execute('SELECT id, start_ms, audio_hash, duration_ms FROM lines '
                        'WHERE start_ms IS NOT NULL ORDER BY start_ms, id').fetchall()
    placements: list[Placement] = []
    missing: list[int] = []
    cursor = 0
    for line_id, start_ms, audio_hash, duration_ms in rows:
        path = audio_path(root, audio_hash) if audio_hash else None
        if path is None or not path.is_file() or not duration_ms:
            missing.append(line_id)
            continue
        start = max(start_ms, cursor)
        placements.append(Placement(line_id, path, start, start_ms, duration_ms))
        cursor = start + duration_ms + C.VIDEO_LINE_GAP_MS
    return placements, missing


def write_lektor_track(placements: list[Placement], output: Path) -> None:
    """Mono WAV z samym lektorem, zapisywany strumieniowo (film 2 h nie trafia
    w całości do pamięci) - kwestie nie nachodzą na siebie po plan_placements."""
    rate = C.PACK_AUDIO_SAMPLE_RATE_HZ
    written = 0
    with sf.SoundFile(output, 'w', samplerate=rate, channels=1, subtype='PCM_16') as track:
        for placement in placements:
            data, clip_rate = sf.read(placement.path, dtype='float32', always_2d=True)
            if clip_rate != rate:
                raise ValueError(f'Klip {placement.path} ma {clip_rate} Hz zamiast {rate} Hz')
            start = round(placement.start_ms * rate / C.MS_PER_SECOND)
            if start > written:
                track.write(np.zeros(start - written, dtype='float32'))
                written = start
            track.write(data.mean(axis=1))
            written += len(data)


def duck_envelope(placements: list[Placement], total_ms: int) -> np.ndarray:
    """Głośność oryginału w czasie: VIDEO_DUCK_LEVEL pod lektorem, 1.0 poza nim,
    z łagodnym zjazdem i powrotem. Krótka przerwa między kwestiami nie podnosi
    oryginału (zjazd i powrót by się nałożyły - słychać "pompowanie")."""
    rate = C.VIDEO_ENVELOPE_RATE_HZ
    gain = np.ones(math.ceil(total_ms * rate / C.MS_PER_SECOND) + 1, dtype='float32')
    fade = max(1, round(C.VIDEO_DUCK_FADE_MS * rate / C.MS_PER_SECOND))
    level = C.VIDEO_DUCK_LEVEL
    for placement in placements:
        start = round(placement.start_ms * rate / C.MS_PER_SECOND)
        end = round((placement.start_ms + placement.duration_ms + C.VIDEO_DUCK_HOLD_MS) * rate / C.MS_PER_SECOND)
        ramp = np.linspace(1, level, fade, dtype='float32')
        head = max(0, start - fade)
        if start > head:
            gain[head:start] = np.minimum(gain[head:start], ramp[fade - (start - head):])
        gain[start:end] = np.minimum(gain[start:end], level)
        tail = gain[end:end + fade]
        gain[end:end + fade] = np.minimum(tail, np.linspace(level, 1, fade, dtype='float32')[:len(tail)])
    return gain


def write_envelope(envelope: np.ndarray, output: Path) -> None:
    sf.write(output, envelope, C.VIDEO_ENVELOPE_RATE_HZ, subtype='FLOAT')


def mux(video: Path, info: MediaInfo, audio: Stream | None, lektor: Path, envelope: Path, output: Path,
        *, make_default: bool) -> None:
    """Nowy .mkv: wszystkie strumienie oryginału bez rekompresji + ścieżka lektora.
    Bez ścieżki oryginału (audio=None, np. obraz z CDA bez dźwięku) - sam lektor."""
    gain = 10 ** (C.VIDEO_LEKTOR_GAIN_DB / 20)
    rate = C.VIDEO_MIX_SAMPLE_RATE_HZ
    stereo = f'aformat=sample_fmts=fltp:sample_rates={rate}:channel_layouts=stereo'
    # Mono -> stereo przez pan, nie aformat: aformat dzieli przez sqrt(2), co
    # zmierzone 2026-10-20 dawało ściszenie 0.21 zamiast 0.3 i oryginał -3 dB poza lektorem.
    mono_to_stereo = f'aresample={rate},aformat=sample_fmts=fltp,pan=stereo|c0=c0|c1=c0'
    # level=disabled: domyślnie alimiter sam "wyrównuje" poziom całości - zmierzone
    # 2026-10-20, oryginał poza lektorem wychodził ~25% ciszej niż w źródle.
    limiter = f'alimiter=limit={C.VIDEO_MIX_LIMIT}:level=disabled'
    inputs = ['-i', str(video), '-i', str(lektor)]
    if audio is None:
        graph = f'[1:a]{mono_to_stereo},volume={gain:.4f},{limiter}[mix]'
    else:
        inputs += ['-i', str(envelope)]
        graph = (f'[0:{audio.index}]{stereo}[orig];'
                 f'[2:a]{mono_to_stereo}[gain];'
                 f'[orig][gain]amultiply[ducked];'
                 f'[1:a]{mono_to_stereo},volume={gain:.4f}[voice];'
                 f'[ducked][voice]amix=inputs=2:duration=first:normalize=0,{limiter}[mix]')
    audio_count = len(info.of_kind('audio'))
    command = [ffmpeg_binary(), '-hide_banner', '-nostdin', '-loglevel', 'error', '-y', *inputs,
               '-filter_complex', graph, '-map', '0', '-map', '-0:d', '-map', '[mix]', '-c', 'copy']
    for position, stream in enumerate(info.of_kind('subtitle')):
        if stream.codec in C.VIDEO_SUBTITLE_TO_SRT_CODECS:
            command += [f'-c:s:{position}', 'srt']
    command += [f'-c:a:{audio_count}', C.VIDEO_TRACK_CODEC, f'-b:a:{audio_count}', C.VIDEO_TRACK_BITRATE,
                f'-metadata:s:a:{audio_count}', f'title={C.VIDEO_TRACK_TITLE}',
                f'-metadata:s:a:{audio_count}', f'language={C.VIDEO_TRACK_LANGUAGE}']
    if make_default:
        for position in range(audio_count):
            command += [f'-disposition:a:{position}', '0']
        command += [f'-disposition:a:{audio_count}', 'default']
    command.append(str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    _run(command)


def summary(placements: list[Placement], missing: list[int]) -> dict[str, int]:
    delays = [placement.delay_ms for placement in placements]
    return {'kwestie_z_lektorem': len(placements), 'kwestie_bez_audio': len(missing),
            'przesuniete_kwestie': sum(delay > 0 for delay in delays),
            'max_przesuniecie_ms': max(delays, default=0)}


def dump_summary(data: dict[str, int]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)
