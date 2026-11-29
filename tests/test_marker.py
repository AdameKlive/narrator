"""Znacznik kwestii: ma przetrwać drogę przez grę, a nie reagować na samą grę (2026-11-06)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

from shared import constants as C
from shared.marker import MarkerDetector, add_marker, encode
from studio.mod_build.fsb5 import Stream, read_bank, write_bank

RATE = 48000


def speech_like(seconds: float, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    noise = rng.normal(0, 0.1, round(RATE * seconds)).astype(np.float32)
    return sosfilt(butter(4, 5000, fs=RATE, output="sos"), noise).astype(np.float32)


def detect(signal: np.ndarray, block: int = 1024) -> list[int]:
    detector = MarkerDetector(RATE)
    found = []
    for start in range(0, len(signal), block):
        found += detector.feed(signal[start:start + block].astype(np.float32))
    return found


def test_roundtrip_all_digit_values_in_blocks() -> None:
    for line_id in (1, 15, 16, 255, 256, 1657, 2512, 4095):
        assert detect(np.concatenate([np.zeros(777), encode(line_id, RATE), np.zeros(RATE // 2)])) == [line_id]


def test_marker_survives_speech_distance_and_reverb() -> None:
    clip = add_marker(speech_like(2.0), 1657, RATE)
    decay = np.exp(-np.arange(RATE // 2) / (RATE * 0.12)) * np.random.default_rng(3).normal(0, 1, RATE // 2)
    wet = clip + 0.3 * fftconvolve(clip, decay / np.abs(decay).sum())[:len(clip)] * 8
    for gain in (1.0, 0.3, 0.1):
        music = speech_like(2.0, seed=9) * 2 + np.random.default_rng(4).normal(0, 0.002, len(clip))
        assert detect(np.concatenate([np.zeros(500), wet * gain + music, np.zeros(9600)])) == [1657], gain


def test_game_noise_alone_gives_no_false_markers() -> None:
    rng = np.random.default_rng(5)
    assert detect(rng.normal(0, 0.2, RATE * 30)) == []
    assert detect(speech_like(30.0, seed=2)) == []
    assert detect(np.zeros(RATE)) == []


def test_marker_keeps_clip_length_and_stereo() -> None:
    clip = np.ones((RATE, 2), dtype=np.float32) * 0.1
    marked = add_marker(clip, 7, RATE)
    assert marked.shape == clip.shape and not np.array_equal(marked[:100], clip[:100])
    assert np.array_equal(marked[-100:], clip[-100:])
    assert len(add_marker(np.zeros(100, dtype=np.float32), 7, RATE)) == len(encode(7, RATE))


def test_fsb5_pcm_roundtrip(tmp_path: Path) -> None:
    header = bytearray(0x3C)
    header[:4] = b"FSB5"
    header[4] = 1
    streams = [Stream("v210400100", 9, 480, None), Stream("music", 9, 240, b"\0" * 8)]
    audio = [np.full(480, 0.25, dtype=np.float32), np.full((240, 2), -0.5, dtype=np.float32)]
    path = tmp_path / "bank.fsb"
    write_bank(path, bytes(header), streams, audio)
    _head, read = read_bank(path)
    assert [(s.name, s.frequency_code, s.frames, s.loop) for s in read] == [
        ("v210400100", 9, 480, None), ("music", 9, 240, b"\0" * 8)]
