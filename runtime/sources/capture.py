"""Mały interfejs przechwytywania; sprzęt jest potrzebny tylko adapterowi WASAPI."""
from __future__ import annotations

from queue import Empty, Full, Queue
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field

from shared import constants as C
from runtime.sources.feedback import FeedbackGuard


class AudioFormat(BaseModel):
    sample_rate: int = Field(gt=0)
    channels: int = Field(gt=0)


class AudioCapture(Protocol):
    def start(self) -> AudioFormat: ...
    def read(self) -> NDArray[np.float32] | None:
        """Zwraca ramki x kanały; None oznacza timeout, EOF podnosi EOFError."""
        ...
    def stop(self) -> None: ...


class WasapiCapture:
    def __init__(self, guard: FeedbackGuard) -> None:
        self.guard = guard
        self._audio: Any = None
        self._stream: Any = None
        self._queue: Queue[NDArray[np.float32]] = Queue(C.LIVE_CAPTURE_QUEUE_BLOCKS)
        self._error: Exception | None = None
        self._channels = C.FINGERPRINT_CHANNELS

    def start(self) -> AudioFormat:
        import pyaudiowpatch as pa

        self._queue = Queue(C.LIVE_CAPTURE_QUEUE_BLOCKS)
        self._error = None
        self._audio = pa.PyAudio()
        try:
            host = self._audio.get_host_api_info_by_type(pa.paWASAPI)
            default = int(host['defaultOutputDevice'])
            names = {int(d['index']): str(d['name'])
                     for d in self._audio.get_device_info_generator()
                     if d['hostApi'] == host['index'] and d['maxOutputChannels'] > 0}
            self.guard.select_output(default, set(names), names)
            device = self._audio.get_wasapi_loopback_analogue_by_index(default)
            fmt = AudioFormat(sample_rate=int(device['defaultSampleRate']),
                              channels=int(device['maxInputChannels']))
            self._channels = fmt.channels
            self._stream = self._audio.open(
                format=pa.paFloat32, channels=fmt.channels, rate=fmt.sample_rate,
                input=True, input_device_index=int(device['index']),
                frames_per_buffer=round(fmt.sample_rate * C.LIVE_CAPTURE_BLOCK_MS / C.MS_PER_SECOND),
                stream_callback=self._callback)
            return fmt
        except BaseException:
            self.stop()
            raise

    def _callback(self, data: bytes, frame_count: int, time_info: dict[str, float],
                  status: int) -> tuple[None, int]:
        import pyaudiowpatch as pa

        if status:
            self._error = RuntimeError(f'Nieciągłość przechwytywania WASAPI: {status}')
            return None, pa.paAbort
        try:
            self._queue.put_nowait(np.frombuffer(data, dtype=np.float32)
                                   .reshape(-1, self._channels).copy())
        except Full:
            self._error = RuntimeError('Przepełnienie kolejki WASAPI; pomiar nieważny')
            return None, pa.paAbort
        return None, pa.paContinue

    def read(self) -> NDArray[np.float32] | None:
        if self._error is not None:
            raise self._error
        try:
            return self._queue.get(timeout=C.LIVE_POLL_S)
        except Empty:
            return None

    def stop(self) -> None:
        try:
            if self._stream is not None:
                self._stream.close()
        finally:
            self._stream = None
            if self._audio is not None:
                self._audio.terminate()
                self._audio = None
