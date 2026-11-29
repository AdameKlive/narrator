"""VoxCPM2 (OpenBMB): lokalny model, GPU, klonowanie głosu z próbki.

Remis z OmniVoice w ślepym teście 2026-10-13 (4,83 vs 4,67, zero anomalii w obu),
ale ~3x wolniejszy (4-8 s na kwestię). Tryb "tylko próbka" (reference_wav_path) -
ten oceniany w teście. Bez opisu stylu w nawiasie: ze stylem model potrafił
zmienić głos albo przeczytać instrukcję na głos (test emocji 2026-10-13).
Próbka przygotowana tak samo jak dla OmniVoice (przycięta na granicy zdania).
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from pydantic import BaseModel

from shared import constants as C
from shared.models import VoiceConfig
from shared.synthesis import validate_request, file_digest
from studio.synthesize.omnivoice_backend import prepare_reference


class VoxCPMConfig(BaseModel):
    model_dir: Path = Path(C.VOXCPM_MODEL_DIR)
    cfg_value: float = C.VOXCPM_CFG_VALUE
    inference_timesteps: int = C.VOXCPM_INFERENCE_TIMESTEPS


class VoxCPMBackend:
    name = 'voxcpm2'

    def __init__(self, config: VoxCPMConfig | None = None) -> None:
        self.config = config or VoxCPMConfig()
        self._engine: Any = None

    def cache_parameters(self, voice: VoiceConfig) -> dict[str, str]:
        return {name: file_digest(self.config.model_dir / name)
                for name in ('config.json', 'model.safetensors', 'audiovae.pth')} | {
                    'cfg_value': str(self.config.cfg_value),
                    'inference_timesteps': str(self.config.inference_timesteps)}

    def _load_engine(self) -> Any:
        for name in ('config.json', 'model.safetensors', 'audiovae.pth'):
            if not (self.config.model_dir / name).is_file():
                raise FileNotFoundError(f'Brak lokalnego VoxCPM2: {self.config.model_dir / name}')
        try:
            import torch
            from voxcpm import VoxCPM
        except ImportError as exc:
            raise RuntimeError('VoxCPM2 wymaga pakietu voxcpm (pip install voxcpm==2.0.3 --no-deps)') from exc
        if not torch.cuda.is_available():
            raise RuntimeError('VoxCPM2 wymaga CUDA/GPU')
        return VoxCPM.from_pretrained(str(self.config.model_dir), load_denoiser=False, optimize=False,
                                      device='cuda')

    def synthesize(self, text: str, voice: VoiceConfig) -> bytes:
        validate_request(text, voice, self.name)
        reference = Path(voice.voice_id)
        if not reference.is_file():
            raise FileNotFoundError(f'Brak próbki głosu: {reference}')
        clip, _ = prepare_reference(reference)
        if self._engine is None:
            self._engine = self._load_engine()
        data = np.asarray(self._engine.generate(
            text=text, reference_wav_path=str(clip), cfg_value=self.config.cfg_value,
            inference_timesteps=self.config.inference_timesteps, max_len=C.VOXCPM_MAX_LEN,
            normalize=False, denoise=False, retry_badcase=False), dtype=np.float32).squeeze()
        if data.ndim != 1 or not data.size or not np.isfinite(data).all():
            raise ValueError('VoxCPM2 zwrócił niepoprawne audio')
        output = BytesIO()
        sf.write(output, data, self._engine.tts_model.sample_rate, format='WAV', subtype='PCM_16')
        return output.getvalue()

    def supports_streaming(self) -> bool:
        return False
