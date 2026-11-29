"""Tryb wideo: napisy wypalone w obraz - odcinki stałego napisu, wybór odczytu, kwestie, OCR Windows."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import numpy as np
import soundfile as sf
import pytest

from shared import constants as C
from shared.synthesis import ffmpeg_binary
from studio.video import burned
from studio.video.burned import Segment, best_reading, build_cues, quality, segment_frames
from studio.video.subtitles import Cue, probe
import studio.video.__main__ as video_cli

FONT = Path(r'C:\Windows\Fonts\arial.ttf')

def _voice_sample(movie: Path) -> str:
    """Próbka głosu dla CLI (sprawdza tylko, że plik istnieje - synteza jest atrapą)."""
    path = movie.with_name('glos.wav')
    if not path.is_file():
        sf.write(path, np.zeros(2400), 24000)
    return str(path)



def _band(text: str | None, width: int = 960, height: int = 120) -> np.ndarray:
    """Pas napisu jak w anime: biały tekst z czarną obwódką na średnio jasnym tle."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new('RGB', (width, height), (90, 110, 140))
    if text:
        font = ImageFont.truetype(str(FONT), 40)
        ImageDraw.Draw(image).text((40, 40), text, font=font, fill=(255, 255, 255),
                                   stroke_width=3, stroke_fill=(0, 0, 0))
    return np.ascontiguousarray(np.asarray(image)[:, :, ::-1])  # RGB -> BGR jak z ffmpeg


needs_font = pytest.mark.skipif(not FONT.is_file(), reason='brak czcionki Arial')


def test_quality_flags_typical_ocr_garbage() -> None:
    assert quality('Dziękuję za ochronę moich ludzi.') == 1.0
    assert quality('„Upadek Świętej Domeny Evernatten”.') == 1.0
    assert quality('Jednym z celów jest rozv0iązanie tej kwestii.') < 1.0
    assert quality('Dzięku;ję za ochronę.') < 1.0


def test_best_reading_prefers_repeated_then_cleanest() -> None:
    assert best_reading(['Dzięku;ję.', 'Dziękuję.', 'Dziękuję.']) == 'Dziękuję.'
    assert best_reading(['rozv0iązanie tej kwestii', 'rozwiązanie tej kwestii']) == 'rozwiązanie tej kwestii'
    assert best_reading(['', '-', '7']) is None


def test_build_cues_merges_split_line_and_drops_flashes() -> None:
    fps = C.VIDEO_BURNED_SCAN_FPS
    segments = [Segment(0, 24, True), Segment(25, 49, True), Segment(50, 51, True), Segment(60, 99, True)]
    texts = {0: 'Jednym z celów jest rozv0iązanie.', 1: 'Jednym z celów jest rozwiązanie.',
             2: 'Błysk', 3: 'Druga kwestia.'}
    cues = build_cues(segments, texts, fps)
    assert [(cue.start_ms, cue.end_ms, cue.text) for cue in cues] == [
        (0, 2000, 'Jednym z celów jest rozwiązanie.'), (2400, 4000, 'Druga kwestia.')]


@needs_font
def test_segment_frames_splits_on_text_change_and_keeps_few_samples() -> None:
    empty, first, second = _band(None), _band('Musimy iść.'), _band('Gdzie jest mapa?')
    # Osobne kopie - z ffmpeg każda klatka to osobny obiekt, a próbki rozróżniane są po tożsamości.
    stream = [frame.copy() for frame in [empty] * 10 + [first] * 40 + [second] * 8 + [empty] * 5]
    segments = list(segment_frames(iter(stream)))
    assert [(s.first, s.last, s.has_text) for s in segments] == [
        (0, 9, False), (10, 49, True), (50, 57, True), (58, 62, False)]
    assert not segments[0].samples and not segments[3].samples
    assert len(segments[1].samples) == C.VIDEO_BURNED_MAX_SAMPLES   # długi napis - kilka kadrów do OCR
    assert len(segments[2].samples) >= 1                          # krótki - przynajmniej jeden


@pytest.mark.skipif(sys.platform != 'win32', reason='OCR Windows')
@needs_font
def test_real_windows_ocr_reads_polish_diacritics(tmp_path: Path) -> None:
    """Prawdziwy Windows.Media.Ocr - to on, nie RapidOCR, czyta ogonki (zmierzone 2026-10-21)."""
    import cv2

    cv2.imwrite(str(tmp_path / 'a.png'), burned.variant_image(_band('Twoi ludzie dalej żyją.'), 'white'))
    try:
        found = burned.windows_ocr(tmp_path)
    except RuntimeError as exc:
        pytest.skip(f'OCR Windows niedostępny: {exc}')
    assert ' '.join(found['a.png']) == 'Twoi ludzie dalej żyją.'


def test_cli_burned_without_audio_makes_lektor_only_track(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Obraz bez dźwięku (np. z CDA) + napisy z OCR -> .mkv z samą ścieżką lektora."""
    from unittest.mock import Mock

    from shared.db import connect
    from shared.models import VoiceConfig
    from shared.synthesis import AudioCache, synthesize_line
    from tests.test_video import _tone_wav

    movie = tmp_path / 'anime.mp4'
    subprocess.run([ffmpeg_binary(), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                    'testsrc2=size=160x90:rate=10:duration=5', '-c:v', 'libx264', '-preset', 'ultrafast',
                    str(movie)], check=True)
    cues = [Cue(0, 1000, 2500, 'Musimy iść.')]
    monkeypatch.setattr('studio.video.burned.read_burned_cues', lambda *a, **k: cues)
    backend = Mock()
    backend.name = 'atrapa'
    backend.cache_parameters.return_value = {'model': 'tone'}
    backend.synthesize.return_value = _tone_wav(1.0, 3000)

    def fake_synthesize(args, db_path: Path, work: Path) -> None:
        conn = connect(db_path)
        for (line_id,) in conn.execute('SELECT id FROM lines').fetchall():
            synthesize_line(conn, line_id, AudioCache(work), backend, VoiceConfig(backend='atrapa', voice_id='t'))
        conn.close()

    monkeypatch.setattr(video_cli, '_synthesize', fake_synthesize)
    output = tmp_path / 'anime.lektor.mkv'
    video_cli.main([str(movie), '--burned', '--backend', 'omnivoice', '--voice', _voice_sample(movie), '--translator', 'none'])

    audio = probe(output).of_kind('audio')
    assert len(audio) == 1 and audio[0].title == C.VIDEO_TRACK_TITLE
    assert (tmp_path / 'anime.narrator' / 'burned_cues.json').is_file()  # wznowienie nie powtórzy OCR
    conn = connect(tmp_path / 'anime.narrator' / 'lines.db')
    assert conn.execute('SELECT translation, start_ms FROM lines').fetchall() == [('Musimy iść.', 1000)]
    conn.close()
