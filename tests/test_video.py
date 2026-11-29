"""Tryb wideo: napisy, kwestie w bazie, plan osi czasu, ściszanie i prawdziwy mux ffmpeg."""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from shared import constants as C
from shared.db import connect
from shared.models import VoiceConfig
from shared.synthesis import AudioCache, ffmpeg_binary, synthesize_line
from studio.video import mix
from studio.video.subtitles import (Cue, MediaInfo, Stream, clean_text, looks_polish, parse_srt,
                                    pick_subtitle_stream, probe, read_cues)
import studio.video.__main__ as video_cli

SRT = """1
00:00:01,000 --> 00:00:02,500
<i>Hello there.</i>

2
00:00:03,000 --> 00:00:03,800
[DOOR SLAMS]

3
00:00:04,000 --> 00:00:05,500
- Where is it?
- JOHN: In the truck.
"""

POLISH_SRT = """1
00:00:00,500 --> 00:00:02,000
Musimy iść.

2
00:00:02,600 --> 00:00:04,000
Gdzie jest mapa?
"""

def _voice_sample(movie: Path) -> str:
    """Próbka głosu dla CLI (sprawdza tylko, że plik istnieje - synteza jest atrapą)."""
    path = movie.with_name('glos.wav')
    if not path.is_file():
        sf.write(path, np.zeros(2400), 24000)
    return str(path)



def _ffmpeg(*args: str) -> None:
    subprocess.run([ffmpeg_binary(), '-hide_banner', '-loglevel', 'error', '-y', *args], check=True,
                   capture_output=True)


def _tone_wav(seconds: float, frequency: float, rate: int = 24000, amplitude: float = .2) -> bytes:
    time = np.arange(int(seconds * rate)) / rate
    stream = BytesIO()
    sf.write(stream, amplitude * np.sin(2 * np.pi * frequency * time), rate, format='WAV', subtype='PCM_16')
    return stream.getvalue()


@pytest.fixture
def movie(tmp_path: Path) -> Path:
    """6 s filmu: obraz testowy + ton 1 kHz jako "oryginał" + angielskie napisy."""
    subs = tmp_path / 'en.srt'
    subs.write_text(SRT, 'utf-8')
    path = tmp_path / 'film.mkv'
    _ffmpeg('-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=6',
            '-f', 'lavfi', '-i', 'sine=frequency=1000:duration=6,volume=0.5', '-i', str(subs),
            '-map', '0:v', '-map', '1:a', '-map', '2', '-c:v', 'libx264', '-preset', 'ultrafast',
            '-c:a', 'aac', '-ac', '2', '-c:s', 'srt', '-metadata:s:s:0', 'language=eng', str(path))
    return path


def _band(signal: np.ndarray, rate: int, frequency: float) -> float:
    """Amplituda składowej o danej częstotliwości (lektor i oryginał to różne tony)."""
    spectrum = np.abs(np.fft.rfft(signal * np.hanning(len(signal))))
    bins = np.fft.rfftfreq(len(signal), 1 / rate)
    return float(spectrum[np.abs(bins - frequency) < 20].max())


def test_clean_text_strips_tags_sound_descriptions_speakers_and_dashes() -> None:
    assert clean_text('<i>Hello</i> {\\an8}there') == 'Hello there'
    assert clean_text('- Where?\n- JOHN: Here.') == 'Where? Here.'
    assert clean_text('[MUSIC PLAYING]') == ''
    assert clean_text('♪ la la ♪') == ''
    assert clean_text('Line one\\Nline two') == 'Line one line two'


def test_parse_srt_drops_empty_cues_and_reindexes() -> None:
    cues = parse_srt('﻿' + SRT.replace('\n', '\r\n'))
    assert [(cue.index, cue.start_ms, cue.end_ms, cue.text) for cue in cues] == [
        (0, 1000, 2500, 'Hello there.'), (1, 4000, 5500, 'Where is it? In the truck.')]


def test_looks_polish() -> None:
    assert looks_polish(parse_srt(POLISH_SRT))
    assert not looks_polish(parse_srt(SRT))
    assert not looks_polish([])


def test_pick_subtitle_stream_prefers_polish_then_english_and_rejects_bitmaps() -> None:
    def info(*streams: Stream) -> MediaInfo:
        return MediaInfo(streams=streams, duration_ms=1000)

    eng, pol = Stream(2, 'subtitle', 'subrip', 'eng'), Stream(3, 'subtitle', 'ass', 'pol')
    pgs = Stream(4, 'subtitle', 'hdmv_pgs_subtitle', 'pol')
    assert pick_subtitle_stream(info(pgs, eng, pol)) == pol
    assert pick_subtitle_stream(info(Stream(1, 'subtitle', 'ass', 'jpn'), eng)) == eng
    assert pick_subtitle_stream(info(eng, pol), 0) == eng
    with pytest.raises(ValueError, match='OCR'):
        pick_subtitle_stream(info(pgs))
    with pytest.raises(ValueError, match='--subs'):
        pick_subtitle_stream(info(Stream(0, 'video', 'h264', None)))


def test_probe_and_read_embedded_and_external_subtitles(movie: Path, tmp_path: Path) -> None:
    info = probe(movie)
    assert [stream.kind for stream in info.streams] == ['video', 'audio', 'subtitle']
    assert info.duration_ms == pytest.approx(6000, abs=100)
    stream = pick_subtitle_stream(info)
    assert stream.language == 'eng'
    assert [cue.text for cue in read_cues(movie, stream)] == ['Hello there.', 'Where is it? In the truck.']
    ass = tmp_path / 'subs.ass'
    _ffmpeg('-i', str(tmp_path / 'en.srt'), str(ass))  # ASS przez tę samą drogę co SRT
    assert [cue.start_ms for cue in read_cues(ass)] == [1000, 4000]


def test_slot_uses_silence_after_cue_but_not_next_cue() -> None:
    cues = [Cue(0, 1000, 2000, 'a'), Cue(1, 2300, 2500, 'b'), Cue(2, 9000, 10000, 'c')]
    assert mix.slot_ms(cues, 0) == 1300                                  # do startu następnej
    assert mix.slot_ms(cues, 1) == 200 + C.VIDEO_SLOT_EXTEND_MS          # cisza po napisie, z limitem
    assert mix.slot_ms(cues, 2) == 1000 + C.VIDEO_SLOT_EXTEND_MS
    assert mix.slot_ms([Cue(0, 0, 100, 'x')], 0) >= C.VIDEO_MIN_SLOT_MS


def test_import_cues_is_idempotent_splits_scenes_and_keeps_polish_as_translation(tmp_path: Path) -> None:
    conn = connect(tmp_path / 'lines.db')
    cues = [Cue(0, 0, 1000, 'Musimy iść.'), Cue(1, 1500, 2000, 'Już.'),
            Cue(2, 2000 + C.VIDEO_SCENE_GAP_MS + 1, 9000, 'Dalej.')]
    assert mix.import_cues(conn, cues, already_polish=True) == 3
    assert mix.import_cues(conn, cues, already_polish=True) == 0
    rows = conn.execute('SELECT translation, context_id, start_ms, source_ref FROM lines ORDER BY id').fetchall()
    assert [row[0] for row in rows] == ['Musimy iść.', 'Już.', 'Dalej.']
    assert rows[0][1] == rows[1][1] != rows[2][1]
    assert [row[2] for row in rows] == [0, 1500, 2000 + C.VIDEO_SCENE_GAP_MS + 1]
    conn.close()


def _line_with_audio(conn, root: Path, start_ms: int, duration_ms: int | None) -> int:
    audio_hash = None
    if duration_ms:
        audio_hash = f'{start_ms:064d}'
        path = mix.audio_path(root, audio_hash)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x')
    cursor = conn.execute('INSERT INTO lines(source_text, normalized, start_ms, audio_hash, duration_ms) '
                          'VALUES("a","a",?,?,?)', (start_ms, audio_hash, duration_ms))
    return cursor.lastrowid


def test_plan_placements_pushes_overlapping_line_and_reports_missing(tmp_path: Path) -> None:
    conn = connect(tmp_path / 'lines.db')
    _line_with_audio(conn, tmp_path, 1000, 3000)
    _line_with_audio(conn, tmp_path, 2000, 500)
    missing = _line_with_audio(conn, tmp_path, 3000, None)
    _line_with_audio(conn, tmp_path, 9000, 500)
    placements, absent = mix.plan_placements(conn, tmp_path)
    assert [p.start_ms for p in placements] == [1000, 4000 + C.VIDEO_LINE_GAP_MS, 9000]
    assert absent == [missing]
    assert mix.summary(placements, absent) == {'kwestie_z_lektorem': 3, 'kwestie_bez_audio': 1,
                                               'przesuniete_kwestie': 1,
                                               'max_przesuniecie_ms': 2000 + C.VIDEO_LINE_GAP_MS}
    conn.close()


def test_duck_envelope_levels_and_fades() -> None:
    placement = mix.Placement(1, Path('x'), 1000, 1000, 1000)
    gain = mix.duck_envelope([placement], 4000)
    rate = C.VIDEO_ENVELOPE_RATE_HZ / C.MS_PER_SECOND
    assert gain[int(500 * rate)] == 1.0
    assert gain[int(1500 * rate)] == pytest.approx(C.VIDEO_DUCK_LEVEL)
    assert gain[int((2000 + C.VIDEO_DUCK_HOLD_MS - 10) * rate)] == pytest.approx(C.VIDEO_DUCK_LEVEL)
    assert gain[int(3500 * rate)] == 1.0
    fade_in = gain[int((1000 - C.VIDEO_DUCK_FADE_MS) * rate):int(1000 * rate)]
    assert np.all(np.diff(fade_in) <= 0) and fade_in[0] > fade_in[-1]
    # Lektor od zera: brak zjazdu przed początkiem, od razu ściszony.
    assert mix.duck_envelope([mix.Placement(1, Path('x'), 0, 0, 500)], 1000)[0] == pytest.approx(C.VIDEO_DUCK_LEVEL)


def _decode(path: Path, spec: str, rate: int = 16000) -> np.ndarray:
    raw = subprocess.run([ffmpeg_binary(), '-v', 'error', '-i', str(path), '-map', spec, '-ac', '1',
                          '-ar', str(rate), '-f', 'f32le', '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype='float32')


def _stream_hash(path: Path, spec: str) -> str:
    return subprocess.run([ffmpeg_binary(), '-v', 'error', '-i', str(path), '-map', spec, '-c', 'copy',
                           '-f', 'streamhash', '-hash', 'md5', '-'], capture_output=True, text=True,
                          check=True).stdout


def test_cli_end_to_end_real_ffmpeg_ducking_and_untouched_streams(movie: Path, tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Cały przebieg CLI: napisy z filmu -> baza -> (atrapa tłumacza) -> prawdziwy
    postprocess syntezy na tonie 3 kHz -> mux. Sprawdza ściszenie oryginału
    tylko pod lektorem i nietknięty obraz/oryginalne audio."""
    translator = Mock()
    translator.translate_scene.side_effect = lambda lines, *_: [
        Mock(source=line, translation='Cześć ' + line.text) for line in lines]
    monkeypatch.setattr('studio.translate.__main__._make_translator', lambda *_: translator)
    backend = Mock()
    backend.name = 'atrapa'
    backend.cache_parameters.return_value = {'model': 'tone'}
    backend.synthesize.return_value = _tone_wav(1.0, 3000)

    def fake_synthesize(args, db_path: Path, work: Path) -> None:
        conn = connect(db_path)
        for (line_id,) in conn.execute('SELECT id FROM lines ORDER BY id').fetchall():
            synthesize_line(conn, line_id, AudioCache(work), backend, VoiceConfig(backend='atrapa', voice_id='t'))
        conn.close()

    monkeypatch.setattr(video_cli, '_synthesize', fake_synthesize)
    output = tmp_path / 'wynik.mkv'
    video_cli.main([str(movie), '--backend', 'omnivoice', '--voice', _voice_sample(movie), '--output', str(output), '--default-track'])

    conn = connect(tmp_path / 'film.narrator' / 'lines.db')
    assert [row[0] for row in conn.execute('SELECT translation FROM lines ORDER BY start_ms')] == [
        'Cześć Hello there.', 'Cześć Where is it? In the truck.']
    conn.close()
    info = probe(output)
    audio = info.of_kind('audio')
    assert len(audio) == 2 and audio[1].language == 'pol' and audio[1].title == C.VIDEO_TRACK_TITLE
    assert _stream_hash(output, '0:v') == _stream_hash(movie, '0:v')
    assert _stream_hash(output, '0:a:0') == _stream_hash(movie, '0:a:0')
    assert len(info.of_kind('subtitle')) == 1

    rate = 16000
    mixed, original = _decode(output, '0:a:1', rate), _decode(movie, '0:a:0', rate)

    def window(signal: np.ndarray, start_ms: int) -> np.ndarray:
        return signal[start_ms * rate // 1000:(start_ms + 400) * rate // 1000]

    # Lektor (1 s) od 1000 ms: oryginał (1 kHz) ściszony, ton lektora (3 kHz) obecny.
    ducked = _band(window(mixed, 1300), rate, 1000) / _band(window(original, 1300), rate, 1000)
    assert ducked == pytest.approx(C.VIDEO_DUCK_LEVEL, abs=.05)
    assert _band(window(mixed, 1300), rate, 3000) > _band(window(mixed, 1300), rate, 1000)
    # Poza lektorem (przed 1 s i w ciszy 2,6-3,6 s) oryginał w pełnej głośności.
    for start_ms in (200, 3000):
        free = _band(window(mixed, start_ms), rate, 1000) / _band(window(original, start_ms), rate, 1000)
        assert free == pytest.approx(1.0, abs=.05)
        assert _band(window(mixed, start_ms), rate, 3000) < .05 * _band(window(mixed, start_ms), rate, 1000)


def test_cli_refuses_to_overwrite_source_and_non_mkv(movie: Path) -> None:
    with pytest.raises(SystemExit):
        video_cli.main([str(movie), '--backend', 'omnivoice', '--voice', _voice_sample(movie), '--output', str(movie)])
    with pytest.raises(SystemExit):
        video_cli.main([str(movie), '--backend', 'omnivoice', '--voice', _voice_sample(movie), '--output', str(movie.with_suffix('.mp4'))])


def test_cli_translator_none_stops_on_foreign_subtitles(movie: Path) -> None:
    with pytest.raises(SystemExit, match='bez tłumaczenia'):
        video_cli.main([str(movie), '--backend', 'omnivoice', '--voice', _voice_sample(movie), '--translator', 'none'])
