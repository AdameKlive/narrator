"""Lista wyjść WASAPI do wyboru w GUI (M2/M3) - te same indeksy, co
`FeedbackConfig.narrator_device_index`, bo pochodzą z tego samego backendu
(PyAudioWPatch), w odróżnieniu od indeksów sounddevice używanych przez
`runtime.player.Player` (patrz `runtime.player.map_output` - dopasowanie
robi się po nazwie, nie po indeksie). Tylko odczyt: otwiera i natychmiast
zamyka PyAudio, bez strumienia.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OutputDevice:
    index: int
    name: str
    is_default: bool


def list_wasapi_outputs() -> list[OutputDevice]:
    """Wymaga zainstalowanego PyAudioWPatch (grupa opcjonalna `playback`)."""
    import pyaudiowpatch as pa

    audio = pa.PyAudio()
    try:
        host = audio.get_host_api_info_by_type(pa.paWASAPI)
        default = int(host["defaultOutputDevice"])
        return [
            OutputDevice(int(d["index"]), str(d["name"]), int(d["index"]) == default)
            for d in audio.get_device_info_generator()
            if d["hostApi"] == host["index"] and d["maxOutputChannels"] > 0
        ]
    finally:
        audio.terminate()
