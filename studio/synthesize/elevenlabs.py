"""Płatna synteza HTTP; domyślnie zablokowana do jawnego potwierdzenia kosztu."""
from __future__ import annotations

from decimal import Decimal
from io import BytesIO
import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
import wave

from shared import constants as C
from shared.models import VoiceConfig
from shared.synthesis import validate_request


def estimate_cost(text: str) -> Decimal:
    return Decimal(len(text)) * Decimal(C.ELEVENLABS_USD_PER_1000_CHARS) / C.ELEVENLABS_BILLING_UNIT


class CostConfirmationRequired(ValueError):
    pass


class ElevenLabsBackend:
    name = 'elevenlabs'

    def __init__(self, api_key: str, *, confirmed: bool = False) -> None:
        self._api_key = api_key
        self.confirmed = confirmed

    def cache_parameters(self, voice: VoiceConfig) -> dict[str, str]:
        return {'model': C.ELEVENLABS_MODEL}

    def synthesize(self, text: str, voice: VoiceConfig) -> bytes:
        validate_request(text, voice, self.name)
        if not self.confirmed:
            raise CostConfirmationRequired(f'Szacowany koszt: {estimate_cost(text):.6f} USD; '
                                           'wymagane confirmed=True')
        if not self._api_key:
            raise ValueError('Brak klucza ELEVENLABS_API_KEY')
        url = C.ELEVENLABS_URL + quote(voice.voice_id, safe='') + '?output_format=pcm_24000'
        request = Request(url, data=json.dumps({'text': text, 'model_id': C.ELEVENLABS_MODEL,
                                               'language_code': C.SYNTHESIS_LANGUAGE}).encode('utf-8'),
                          headers={'xi-api-key': self._api_key, 'Content-Type': 'application/json',
                                   'Accept': 'application/octet-stream'}, method='POST')
        try:
            with urlopen(request, timeout=C.SYNTHESIS_TIMEOUT_S) as response:
                pcm = response.read()
        except HTTPError as exc:
            raise RuntimeError(f'ElevenLabs HTTP {exc.code}; brak automatycznego ponowienia') from None
        except URLError:
            raise RuntimeError('Błąd połączenia ElevenLabs; brak automatycznego ponowienia') from None
        if not pcm or len(pcm) % C.PCM_SAMPLE_BYTES:
            raise ValueError('ElevenLabs zwrócił niepoprawne PCM')
        output = BytesIO()
        with wave.open(output, 'wb') as wav:
            wav.setnchannels(C.PACK_AUDIO_CHANNELS)
            wav.setsampwidth(C.PCM_SAMPLE_BYTES)
            wav.setframerate(C.PACK_AUDIO_SAMPLE_RATE_HZ)
            wav.writeframes(pcm)
        return output.getvalue()

    def supports_streaming(self) -> bool:
        return False
