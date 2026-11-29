"""OmniVoice (k2-fsa): lokalny model, GPU, klonowanie głosu z krótkiej próbki.

Wybrany lektor po ślepym odsłuchu 2026-10-06 (porównanie Codexa z XTTS i
Chatterboksem): najlepsza barwa i dykcja, ~1,5 s na kwestię. Słabsze: emocje
ledwo słyszalne, w długich tekstach słychać syntetyczność.

Klonowanie wymaga transkrypcji próbki. Kolejność: plik `<próbka>.txt` obok
próbki (wtedy cała próbka, bez cięcia) albo automatycznie faster-whisper -
próbka przycięta na granicy zdania do OMNIVOICE_REFERENCE_MAX_S, bo model
zaleca 3-10 s. Wynik przygotowania trafia do `.synthesis_cache/` obok próbki.
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any, Literal

import numpy as np
import soundfile as sf
from pydantic import BaseModel

from shared import constants as C
from shared.models import VoiceConfig
from shared.synthesis import validate_request, ensure_wav_reference, file_digest


class OmniVoiceConfig(BaseModel):
    model_dir: Path = Path(C.OMNIVOICE_MODEL_DIR)
    device: Literal['cpu', 'cuda'] = 'cuda'
    num_step: int = C.OMNIVOICE_NUM_STEP


def _transcribe_segments(path: Path) -> list[tuple[float, float, str]]:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError('Brak faster-whisper do transkrypcji próbki; dodaj plik '
                           f'{path.with_suffix(".txt").name} z jej tekstem') from exc
    model = WhisperModel(C.OMNIVOICE_ASR_MODEL, device='cpu', compute_type='int8')
    segments, _ = model.transcribe(str(path), language=C.SYNTHESIS_LANGUAGE, beam_size=3)
    return [(s.start, s.end, s.text.strip()) for s in segments if s.text.strip()]


def prepare_reference(path: Path) -> tuple[Path, str]:
    """Zwraca (WAV referencji, jej transkrypcja) gotowe dla OmniVoice."""
    reference = ensure_wav_reference(path)
    sidecar = path.with_suffix('.txt')
    if sidecar.is_file() and sidecar.read_text('utf-8').strip():
        return reference, sidecar.read_text('utf-8').strip()
    cache_dir = path.parent / '.synthesis_cache'
    stem = f'{file_digest(path)}.omnivoice'
    clip, text_file = cache_dir / f'{stem}.wav', cache_dir / f'{stem}.txt'
    if clip.is_file() and text_file.is_file():
        return clip, text_file.read_text('utf-8')
    segments = _transcribe_segments(reference)
    if not segments:
        raise ValueError(f'Nie rozpoznano mowy w próbce: {path}')
    # Zawsze co najmniej pierwszy segment, potem kolejne aż do limitu - ciągiem,
    # bo audio tniemy od początku i tekst musi się z nim zgadzać.
    kept = [segments[0]]
    for segment in segments[1:]:
        if segment[1] > C.OMNIVOICE_REFERENCE_MAX_S:
            break
        kept.append(segment)
    end_s = kept[-1][1]
    data, rate = sf.read(reference, always_2d=True)
    cache_dir.mkdir(exist_ok=True)
    sf.write(clip, data[:int(end_s * rate)].mean(axis=1), rate)
    text = ' '.join(s[2] for s in kept)
    text_file.write_text(text, 'utf-8')
    return clip, text


class OmniVoiceBackend:
    name = 'omnivoice'

    def __init__(self, config: OmniVoiceConfig | None = None) -> None:
        self.config = config or OmniVoiceConfig()
        self._engine: Any = None
        self._prompts: dict[str, Any] = {}

    def cache_parameters(self, voice: VoiceConfig) -> dict[str, str]:
        return {name: file_digest(self.config.model_dir / name)
                for name in ('config.json', 'model.safetensors')} | {
                    'language': C.SYNTHESIS_LANGUAGE, 'device': self.config.device,
                    'num_step': str(self.config.num_step)}

    def _load_engine(self) -> Any:
        for name in ('config.json', 'model.safetensors', 'audio_tokenizer'):
            if not (self.config.model_dir / name).exists():
                raise FileNotFoundError(f'Brak lokalnego OmniVoice: {self.config.model_dir / name}')
        try:
            import torch
            from omnivoice import OmniVoice
        except ImportError as exc:
            raise RuntimeError('OmniVoice wymaga pakietu omnivoice (pip install omnivoice --no-deps) '
                               'i transformers>=5.3') from exc
        if self.config.device == 'cuda' and not torch.cuda.is_available():
            raise RuntimeError('Brak CUDA/GPU w PyTorch; wybierz jawnie device=cpu')
        dtype = torch.float16 if self.config.device == 'cuda' else torch.float32
        return OmniVoice.from_pretrained(str(self.config.model_dir),
                                         device_map=self.config.device, dtype=dtype)

    def _prompt(self, reference: Path) -> Any:
        key = file_digest(reference)
        if key not in self._prompts:
            clip, text = prepare_reference(reference)
            self._prompts[key] = self._engine.create_voice_clone_prompt(
                ref_audio=str(clip), ref_text=text)
        return self._prompts[key]

    def synthesize(self, text: str, voice: VoiceConfig) -> bytes:
        validate_request(text, voice, self.name)
        reference = Path(voice.voice_id)
        if not reference.is_file():
            raise FileNotFoundError(f'Brak próbki głosu: {reference}')
        if self._engine is None:
            self._engine = self._load_engine()
        # Długie teksty OmniVoice dzieli sam (audio_chunk_duration), stąd
        # brak naszego chunk_text jak w XTTS/Chatterbox.
        data = np.asarray(self._engine.generate(
            text=text, language=C.SYNTHESIS_LANGUAGE, voice_clone_prompt=self._prompt(reference),
            num_step=self.config.num_step)[0], dtype=np.float32).squeeze()
        if data.ndim != 1 or not data.size or not np.isfinite(data).all():
            raise ValueError('OmniVoice zwrócił niepoprawne audio')
        output = BytesIO()
        sf.write(output, data, self._engine.sampling_rate, format='WAV', subtype='PCM_16')
        return output.getvalue()

    def supports_streaming(self) -> bool:
        return False
