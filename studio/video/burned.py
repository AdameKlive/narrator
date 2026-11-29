"""Napisy wypalone w obraz -> kwestie z czasami (OCR Windows, offline, przed seansem).

Przebieg: ffmpeg podaje dolny pas obrazu VIDEO_BURNED_SCAN_FPS razy na sekundę;
maska "biały tekst z czarną obwódką" wyznacza, kiedy napis się zmienia; OCR
uruchamia się raz na odcinek z tym samym napisem (nie na każdą klatkę), całą
partią przez Windows.Media.Ocr. Czasy co do klatki próbkowania (~0,04 s).

RapidOCR odpada: zmierzone 2026-10-21 na anime z polskimi napisami gubi
ogonki ("zyja" zamiast "żyją") i tnie zdania na kawałki; OCR Windows z
pakietem pl czyta je poprawnie i ~100x szybciej (~13 ms na kadr).
"""
from __future__ import annotations

from collections import Counter, deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import numpy as np

from shared import constants as C
from shared.proc import NO_WINDOW
from shared.synthesis import ffmpeg_binary
from studio.video.subtitles import Cue, clean_text

_SCRIPT = Path(__file__).with_name('winocr.ps1')
_LETTER_RE = re.compile(r'[^\W\d_]', re.UNICODE)
_CLEAN_WORD_RE = re.compile(r'^[„"«(\'-]*[^\W\d_]+(?:-[^\W\d_]+)*[.,!?…:;”"»)\'-]*$')

# Kolejne próby OCR dla odcinka, który dał pusty/śmieciowy wynik: czysty biały
# tekst (najlepszy na ruchliwym tle), surowy kadr (łapie krótkie słowa, które
# maska gubi, np. samo "Desir?"), maska powiększona 1,5x.
OCR_VARIANTS = ('white', 'raw', 'white_up')


@dataclass
class Segment:
    """Odcinek klatek z tym samym napisem (albo bez napisu)."""
    first: int
    last: int
    has_text: bool
    # Kilka kadrów tego samego napisu (początek po rozjaśnieniu, środek, koniec) -
    # błąd OCR rzadko powtarza się na każdym, więc wybór najczystszego odczytu.
    samples: list[np.ndarray] = field(default_factory=list, repr=False)

    def frames(self) -> int:
        return self.last - self.first + 1


def white_mask(band: np.ndarray) -> np.ndarray:
    """Jasne, prawie bezbarwne piksele - typowy biały napis.

    Na kanałach OpenCV, nie numpy min/max(axis=2) - zmierzone 2026-10-21: numpy
    zjadało ~75% czasu przeglądu (~8 ms/klatkę), film szedł 3x wolniej niż ffmpeg."""
    import cv2

    blue, green, red = cv2.split(np.ascontiguousarray(band))
    low = cv2.min(cv2.min(blue, green), red)
    high = cv2.max(cv2.max(blue, green), red)
    return (low > C.VIDEO_BURNED_WHITE_MIN) & (cv2.subtract(high, low) < C.VIDEO_BURNED_WHITE_MAX_SPREAD)


def text_mask(band: np.ndarray) -> np.ndarray:
    """Biały z ciemną obwódką w pobliżu - odróżnia napis od jasnego tła (śnieg, światło)."""
    import cv2

    blue, green, red = cv2.split(np.ascontiguousarray(band))
    dark = (cv2.max(cv2.max(blue, green), red) < C.VIDEO_BURNED_OUTLINE_MAX).astype(np.uint8)
    size = C.VIDEO_BURNED_OUTLINE_RADIUS + 1  # promień w ćwiartce rozdzielczości
    near_dark = cv2.dilate(dark, np.ones((size, size), np.uint8)).astype(bool)
    return white_mask(band) & near_dark


def _changed(previous: np.ndarray, current: np.ndarray) -> bool:
    differing = int(np.count_nonzero(previous != current))
    reference = max(int(previous.sum()), int(current.sum()), C.VIDEO_BURNED_MIN_TEXT_PIXELS)
    return differing > C.VIDEO_BURNED_CHANGE_SHARE * reference


def segment_frames(bands: Iterator[np.ndarray]) -> Iterator[Segment]:
    """Dzieli strumień pasów na odcinki stałego napisu. Do OCR zostają najwyżej
    trzy kadry odcinka - VIDEO_BURNED_SAMPLE_OFFSET klatek po początku (po
    rozjaśnieniu napisu), kolejny co VIDEO_BURNED_SAMPLE_SPACING i tyle samo
    przed końcem (przed wygaszeniem) - a nie cały odcinek (4 s napisu to ~175 MB pikseli)."""
    import cv2

    offset, spacing = C.VIDEO_BURNED_SAMPLE_OFFSET, C.VIDEO_BURNED_SAMPLE_SPACING
    current: Segment | None = None
    previous_mask: np.ndarray | None = None
    recent: deque[np.ndarray] = deque(maxlen=offset + 1)

    def finished(segment: Segment) -> Segment:
        if segment.has_text and recent:
            tail = recent[0]  # `offset` klatek przed końcem - przed wygaszeniem napisu
            if not segment.samples:
                segment.samples.append(recent[-1])  # krótki napis - jedyny kadr, jaki jest
            elif segment.frames() > 2 * offset + spacing and all(tail is not s for s in segment.samples):
                segment.samples.append(tail)
        return segment

    for index, band in enumerate(bands):
        # Wykrywanie zmian w ćwiartce rozdzielczości - 4x mniej pracy na klatkę,
        # a napis i tak zajmuje setki pikseli maski.
        mask = text_mask(cv2.resize(band, None, fx=.5, fy=.5, interpolation=cv2.INTER_NEAREST))
        has_text = int(mask.sum()) >= C.VIDEO_BURNED_MIN_TEXT_PIXELS
        if current is None or previous_mask is None or has_text != current.has_text or (
                has_text and _changed(previous_mask, mask)):
            if current is not None:
                yield finished(current)
            current = Segment(first=index, last=index, has_text=has_text)
            recent.clear()
        current.last = index
        recent.append(band)
        count = current.frames()
        if has_text and count > offset and (count - offset - 1) % spacing == 0 and \
                len(current.samples) < C.VIDEO_BURNED_MAX_SAMPLES - 1:
            current.samples.append(band)
        previous_mask = mask
    if current is not None:
        yield finished(current)


def scan_bands(video: Path, band_top: float) -> tuple[Iterator[np.ndarray], tuple[int, int]]:
    """Dolny pas obrazu klatka po klatce (stała liczba klatek/s - czas = numer/fps)."""
    from studio.video.subtitles import _run

    probe = _run([ffmpeg_binary(), '-hide_banner', '-nostdin', '-i', str(video)], check=False)
    match = re.search(r'Video: .*?, (\d{2,5})x(\d{2,5})', probe.stderr.decode('utf-8', errors='replace'))
    if not match:
        raise ValueError(f'Nie rozpoznano rozmiaru obrazu: {video}')
    width, height = int(match.group(1)), int(match.group(2))
    top = int(height * band_top) // 2 * 2  # yuv420: ffmpeg zaokrągla przycięcie do parzystych
    band_height = height - top
    command = [ffmpeg_binary(), '-hide_banner', '-nostdin', '-loglevel', 'error', '-i', str(video),
               '-map', '0:v:0', '-vf', f'fps={C.VIDEO_BURNED_SCAN_FPS},crop={width}:{band_height}:0:{top}',
               '-f', 'rawvideo', '-pix_fmt', 'bgr24', 'pipe:1']

    def frames() -> Iterator[np.ndarray]:
        size = width * band_height * 3
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        assert process.stdout is not None
        try:
            while chunk := process.stdout.read(size):
                if len(chunk) < size:
                    break
                yield np.frombuffer(chunk, np.uint8).reshape(band_height, width, 3)
        finally:
            process.stdout.close()
            error = process.stderr.read().decode('utf-8', errors='replace') if process.stderr else ''
            if process.wait() and error:
                raise RuntimeError('FFmpeg: ' + error[-2000:])

    return frames(), (width, band_height)


def variant_image(band: np.ndarray, variant: str) -> np.ndarray:
    import cv2

    if variant == 'raw':
        return band
    black_on_white = np.where(white_mask(band), 0, 255).astype(np.uint8)
    if variant == 'white_up':
        return cv2.resize(black_on_white, None, fx=C.VIDEO_BURNED_UPSCALE, fy=C.VIDEO_BURNED_UPSCALE,
                          interpolation=cv2.INTER_CUBIC)
    return black_on_white


def windows_ocr(folder: Path, language: str = C.VIDEO_BURNED_OCR_LANGUAGE) -> dict[str, list[str]]:
    """Nazwa pliku -> linie tekstu, całą partią przez Windows.Media.Ocr."""
    if sys.platform != 'win32':
        raise RuntimeError('Odczyt wypalonych napisów używa OCR Windows - tylko na Windows')
    result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                             '-File', str(_SCRIPT), str(folder), language],
                            capture_output=True, timeout=C.VIDEO_FFMPEG_TIMEOUT_S, creationflags=NO_WINDOW)
    if result.returncode:
        raise RuntimeError('OCR Windows: ' + result.stderr.decode('utf-8', errors='replace')[-2000:])
    found: dict[str, list[str]] = {}
    for line in result.stdout.decode('utf-8-sig', errors='replace').splitlines():
        if line.strip():
            entry = json.loads(line)
            lines = entry.get('lines') or []
            found[entry['name']] = [lines] if isinstance(lines, str) else list(lines)
    return found


def plausible(text: str) -> bool:
    letters = len(_LETTER_RE.findall(text))
    return letters >= C.VIDEO_BURNED_MIN_LETTERS and letters >= C.VIDEO_BURNED_MIN_LETTER_SHARE * len(
        text.replace(' ', ''))


def quality(text: str) -> float:
    """Udział słów wyglądających na prawdziwe: same litery (z łącznikiem), interpunkcja
    tylko na brzegach. Typowe błędy OCR - "rozv0iązanie", "Dzięku;ję", "t." - odpadają."""
    words = text.split()
    return sum(bool(_CLEAN_WORD_RE.match(word)) for word in words) / len(words) if words else 0.0


def best_reading(readings: list[str]) -> str | None:
    """Ten sam odczyt z co najmniej dwóch kadrów wygrywa; inaczej najczystszy, przy remisie najdłuższy."""
    valid = [text for text in readings if text and plausible(text)]
    if not valid:
        return None
    counts = Counter(_key(text) for text in valid)
    return max(valid, key=lambda text: (counts[_key(text)] > 1, quality(text), len(text)))


def recognize(frames: dict[int, list[bytes]], ocr: Callable[[Path], dict[str, list[str]]] = windows_ocr
              ) -> dict[int, str]:
    """Tekst dla każdego odcinka z napisem (kadry jako PNG - ~100 kB zamiast
    1,75 MB surowych pikseli na kadr); kolejne warianty kadru tylko dla
    odcinków, które poprzedni wariant zostawił bez sensownego tekstu."""
    import cv2

    texts: dict[int, str] = {}
    pending = sorted(frames)
    for variant in OCR_VARIANTS:
        if not pending:
            break
        with tempfile.TemporaryDirectory(prefix='narrator_ocr_') as folder:
            for number in pending:
                for sample, png in enumerate(frames[number]):
                    band = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
                    cv2.imwrite(str(Path(folder) / f'{number:06d}_{sample}.png'), variant_image(band, variant))
            found = ocr(Path(folder))
        still: list[int] = []
        for number in pending:
            readings = [clean_text('\n'.join(found.get(f'{number:06d}_{sample}.png', [])))
                        for sample in range(len(frames[number]))]
            text = best_reading(readings)
            if text is None:
                still.append(number)
            else:
                texts[number] = text
        pending = still
    return texts


def _key(text: str) -> str:
    return re.sub(r'\W+', '', text.lower())


def _same_line(first: str, second: str) -> bool:
    """Ten sam napis odczytany dwa razy (np. tło przecięło odcinek) - z tolerancją na literówkę OCR."""
    return SequenceMatcher(None, _key(first), _key(second)).ratio() >= C.VIDEO_BURNED_SAME_TEXT_RATIO


def build_cues(segments: list[Segment], texts: dict[int, str], fps: float = C.VIDEO_BURNED_SCAN_FPS) -> list[Cue]:
    """Odcinki -> kwestie. Sąsiednie odcinki z tym samym tekstem (rozjaśnianie,
    drganie tła) sklejają się w jedną kwestię; zbyt krótkie błyski odpadają."""
    ms_per_frame = C.MS_PER_SECOND / fps
    merged: list[tuple[int, int, str]] = []
    for number, segment in enumerate(segments):
        text = texts.get(number)
        if text is None:
            continue
        start, end = segment.first, segment.last + 1
        if merged and _same_line(merged[-1][2], text) and \
                (start - merged[-1][1]) * ms_per_frame <= C.VIDEO_BURNED_MERGE_GAP_MS:
            previous_start, _, previous_text = merged[-1]
            # Czystszy (potem dłuższy) odczyt wygrywa - krótszy bywa z klatki w trakcie rozjaśniania.
            merged[-1] = (previous_start, end, max(previous_text, text, key=lambda t: (quality(t), len(t))))
            continue
        merged.append((start, end, text))
    cues = [(round(start * ms_per_frame), round(end * ms_per_frame), text) for start, end, text in merged]
    cues = [cue for cue in cues if cue[1] - cue[0] >= C.VIDEO_BURNED_MIN_CUE_MS]
    return [Cue(index=number, start_ms=start, end_ms=end, text=text)
            for number, (start, end, text) in enumerate(cues)]


def read_burned_cues(video: Path, band_top: float = C.VIDEO_BURNED_BAND_TOP,
                     progress: Callable[[str], None] = print) -> list[Cue]:
    import cv2
    from shared.progress import Reporter
    from studio.video.subtitles import probe

    bands, _ = scan_bands(video, band_top)
    duration_ms = probe(video).duration_ms or 0
    scanned = Reporter('napisy_obraz', duration_ms // C.MS_PER_SECOND)  # postęp w sekundach filmu
    segments: list[Segment] = []
    frames: dict[int, list[bytes]] = {}
    for segment in segment_frames(bands):
        # Za krótkie na prawdziwy napis (drganie tła) - kadr nie idzie do OCR.
        long_enough = segment.frames() * C.MS_PER_SECOND / C.VIDEO_BURNED_SCAN_FPS >= C.VIDEO_BURNED_MIN_CUE_MS
        if segment.samples and long_enough:
            frames[len(segments)] = [cv2.imencode('.png', sample)[1].tobytes() for sample in segment.samples]
        segment.samples = []
        segments.append(segment)
        scanned(int(segment.last / C.VIDEO_BURNED_SCAN_FPS))
        if len(segments) % C.VIDEO_BURNED_PROGRESS_EVERY == 0:
            seconds = segment.last / C.VIDEO_BURNED_SCAN_FPS
            progress(f'Przegląd obrazu: {int(seconds // 60)}:{int(seconds % 60):02d}')
    scanned(scanned.total)
    progress(f'OCR {len(frames)} kadrów z napisami...')
    return build_cues(segments, recognize(frames))
