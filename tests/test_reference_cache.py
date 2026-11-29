from pathlib import Path
import numpy as np
import soundfile as sf
from shared import constants as C
from shared.reference_cache import export_reference, load_reference, cache_path


def test_cache_exact_and_stale_or_corrupt_fallback(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / 'voice.wav'
    source = np.random.default_rng(74).normal(size=16000).astype(np.float32)
    sf.write(path, source, C.FINGERPRINT_SAMPLE_RATE_HZ, subtype='FLOAT')
    expected = load_reference(path)
    export_reference(path)
    import shared.reference_cache as module
    decoder = module.read_audio
    def forbidden(*args):
        raise AssertionError('Poprawny cache nie dekoduje audio')
    monkeypatch.setattr(module, 'read_audio', forbidden)
    np.testing.assert_array_equal(load_reference(path), expected)
    monkeypatch.setattr(module, 'read_audio', decoder)
    cache_path(path).write_bytes(b'broken')
    np.testing.assert_array_equal(load_reference(path), expected)
    export_reference(path)
    sf.write(path, source * 0, C.FINGERPRINT_SAMPLE_RATE_HZ, subtype='FLOAT')
    np.testing.assert_array_equal(load_reference(path), np.zeros_like(expected))
