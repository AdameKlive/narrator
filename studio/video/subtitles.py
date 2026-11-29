"""Napisy filmu: odczyt strumieni (ffmpeg), wybór ścieżki, parsowanie, czyszczenie.

Każdy format tekstowy (SRT, ASS/SSA, mov_text z MP4, WebVTT) przechodzi przez
ffmpeg do SRT - jeden parser zamiast osobnego na każdy format. Napisy-obrazki
(PGS/VobSub) wymagają OCR i są poza MVP.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess

from shared import constants as C
from shared.proc import NO_WINDOW
from shared.synthesis import ffmpeg_binary


@dataclass(frozen=True)
class Stream:
    index: int          # indeks w pliku (0:N)
    kind: str           # video | audio | subtitle | data | attachment
    codec: str
    language: str | None
    title: str | None = None


@dataclass(frozen=True)
class MediaInfo:
    streams: tuple[Stream, ...]
    duration_ms: int | None

    def of_kind(self, kind: str) -> list[Stream]:
        return [stream for stream in self.streams if stream.kind == kind]


@dataclass(frozen=True)
class Cue:
    index: int
    start_ms: int
    end_ms: int
    text: str


_STREAM_RE = re.compile(r'^\s*Stream #0:(\d+)(?:\[0x[0-9a-fA-F]+\])?(?:\((\w+)\))?: '
                        r'(Video|Audio|Subtitle|Data|Attachment): (\w+)')
_TITLE_RE = re.compile(r'^\s+title\s*:\s*(.+)$')
_DURATION_RE = re.compile(r'Duration: (\d+):(\d+):(\d+)\.(\d+)')
_SRT_TIME_RE = re.compile(r'(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)')
_TAG_RE = re.compile(r'<[^>]*>|\{[^}]*\}')
# Opisy dźwięków z napisów dla niesłyszących: [DRZWI TRZASKAJĄ], (śmiech), ♪ ... ♪
_SOUND_RE = re.compile(r'\[[^\]]*\]|\([^)]*\)|♪[^♪]*♪?|#')
# "JOHN: Hello" - etykieta mówiącego w napisach SDH (same wielkie litery).
_SPEAKER_RE = re.compile(r'^[A-ZĄĆĘŁŃÓŚŹŻ][A-ZĄĆĘŁŃÓŚŹŻ0-9 .\'-]{1,30}:\s+')
_POLISH_RE = re.compile(r'[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]')


def _run(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    result = subprocess.run(command, capture_output=True, timeout=C.VIDEO_FFMPEG_TIMEOUT_S, creationflags=NO_WINDOW)
    if check and result.returncode:
        raise RuntimeError('FFmpeg: ' + result.stderr.decode('utf-8', errors='replace')[-2000:])
    return result


def probe(path: Path) -> MediaInfo:
    """Strumienie pliku z wyjścia `ffmpeg -i` - imageio-ffmpeg nie ma ffprobe."""
    output = _run([ffmpeg_binary(), '-hide_banner', '-nostdin', '-i', str(path)], check=False)
    lines = output.stderr.decode('utf-8', errors='replace').splitlines()
    streams: list[Stream] = []
    duration_ms = None
    for number, line in enumerate(lines):
        if (match := _DURATION_RE.search(line)) and duration_ms is None:
            hours, minutes, seconds, fraction = match.groups()
            duration_ms = ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * C.MS_PER_SECOND \
                + round(int(fraction) * C.MS_PER_SECOND / 10 ** len(fraction))
        match = _STREAM_RE.match(line)
        if not match:
            continue
        title = None
        # Metadane strumienia stoją w kolejnych wcięciach, aż do następnego "Stream".
        for following in lines[number + 1:number + 8]:
            if 'Stream #' in following:
                break
            if title_match := _TITLE_RE.match(following):
                title = title_match.group(1).strip()
                break
        language = match.group(2)
        streams.append(Stream(index=int(match.group(1)), kind=match.group(3).lower(), codec=match.group(4),
                              language=None if language in (None, 'und') else language.lower(), title=title))
    if not streams:
        raise ValueError(f'Nie rozpoznano strumieni w pliku: {path}')
    return MediaInfo(streams=tuple(streams), duration_ms=duration_ms)


def is_bitmap(stream: Stream) -> bool:
    return stream.codec in C.VIDEO_BITMAP_SUBTITLE_CODECS


def pick_subtitle_stream(info: MediaInfo, position: int | None = None) -> Stream:
    """Wybór ścieżki napisów: jawny numer (wśród napisów, od 0), inaczej polskie
    (bez tłumaczenia), potem angielskie, potem pierwsze tekstowe."""
    subtitles = info.of_kind('subtitle')
    if not subtitles:
        raise ValueError('Plik nie ma wbudowanych napisów - podaj osobny plik --subs')
    if position is not None:
        if not 0 <= position < len(subtitles):
            raise ValueError(f'Nie ma ścieżki napisów nr {position} (jest {len(subtitles)})')
        chosen = subtitles[position]
    else:
        text = [stream for stream in subtitles if not is_bitmap(stream)]
        if not text:
            chosen = subtitles[0]
        else:
            chosen = next((stream for tags in (C.VIDEO_POLISH_LANGUAGE_TAGS, C.VIDEO_PREFERRED_LANGUAGE_TAGS)
                           for stream in text if stream.language in tags), text[0])
    if is_bitmap(chosen):
        raise ValueError(f'Napisy {chosen.codec} są obrazkami - wymagają OCR, poza obecnym trybem wideo')
    return chosen


def read_cues(source: Path, stream: Stream | None = None) -> list[Cue]:
    """Napisy jako kwestie: z osobnego pliku (stream=None) albo ze ścieżki filmu."""
    command = [ffmpeg_binary(), '-hide_banner', '-nostdin', '-loglevel', 'error', '-i', str(source)]
    if stream is not None:
        command += ['-map', f'0:{stream.index}']
    command += ['-c:s', 'srt', '-f', 'srt', 'pipe:1']
    return parse_srt(_run(command).stdout.decode('utf-8', errors='replace'))


def _ms(hours: str, minutes: str, seconds: str, fraction: str) -> int:
    return (((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * C.MS_PER_SECOND
            + round(int(fraction) * C.MS_PER_SECOND / 10 ** len(fraction)))


def clean_text(text: str) -> str:
    """Tekst do czytania: bez tagów, opisów dźwięków, etykiet mówiących i
    myślników dialogowych; linie napisu sklejone spacją."""
    parts = []
    for line in text.replace('\\N', '\n').replace('\\n', '\n').splitlines():
        line = _SOUND_RE.sub(' ', _TAG_RE.sub('', line))
        line = re.sub(r'^[-–—]\s*', '', line.strip())
        line = _SPEAKER_RE.sub('', line).strip()
        if line:
            parts.append(line)
    return re.sub(r'\s+', ' ', ' '.join(parts)).strip()


def parse_srt(content: str) -> list[Cue]:
    """Kwestie w kolejności czasu; puste po czyszczeniu (same opisy dźwięków) odpadają."""
    cues: list[Cue] = []
    for block in re.split(r'\n\s*\n', content.replace('\r\n', '\n').replace('﻿', '')):
        lines = block.strip().split('\n')
        for number, line in enumerate(lines):
            if match := _SRT_TIME_RE.search(line):
                start, end = _ms(*match.groups()[:4]), _ms(*match.groups()[4:])
                text = clean_text('\n'.join(lines[number + 1:]))
                if text and end > start:
                    cues.append(Cue(index=len(cues), start_ms=start, end_ms=end, text=text))
                break
    cues.sort(key=lambda cue: (cue.start_ms, cue.index))
    return [Cue(index=number, start_ms=cue.start_ms, end_ms=cue.end_ms, text=cue.text)
            for number, cue in enumerate(cues)]


def looks_polish(cues: list[Cue]) -> bool:
    if not cues:
        return False
    with_diacritics = sum(bool(_POLISH_RE.search(cue.text)) for cue in cues)
    return with_diacritics / len(cues) >= C.VIDEO_POLISH_DIACRITIC_SHARE
