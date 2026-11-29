# M5 - dodanie Chatterbox Multilingual, 2026-09-09

Dodany jako **czwarty backend syntezy** (`piper`/`xtts`/`chatterbox`/`elevenlabs`),
NIE zamiennik XTTS - pierwotny plan był usunąć XTTS, ale pomiar pokazał
odwrotny wynik niż zakładano.

## Zmierzone naprawdę (RTX 3080, realne przetłumaczone linie Borderlands)

| Backend | Krótkie linie gry | Dłuższy tekst (252 zn.) |
|---|---:|---:|
| XTTS-v2 | 25 znak/s | - |
| Chatterbox | 7,5 znak/s | 17 znak/s |
| Piper (CPU) | 355 znak/s | - |

Chatterbox jest **wolniejszy niż XTTS**, nie szybszy - odwrotnie niż
sugerowała pamięć projektu VoiceDrop ("~250 znak/s"), której nie udało się
zweryfikować jako udokumentowanego pomiaru (prawdopodobnie inny scenariusz/
model/sprzęt). Krótkie kwestie gier (Borderlands: "I bach!", "Zaraz cię
uduszę!") to gorszy przypadek dla Chatterboksa niż dla XTTS - narzut na
wywołanie dominuje przy krótkim tekście.

Realnie zaobserwowane ostrzeżenia modelu o pętlach tokenów na polskim
(`Detected 2x repetition... forcing EOS`) mimo limitu 200 znaków/chunk
(ten sam mechanizm co w VoiceDrop) - problem złagodzony, nie rozwiązany.

## Implementacja

- `studio/synthesize/chatterbox_backend.py`: `ChatterboxMultilingualTTS`,
  `language_id="pl"`, chunking po zdaniach do 200 znaków
  (`CHATTERBOX_CHUNK_CHARS`), `exaggeration=0.5, cfg_weight=0.5` - te same
  wartości co sprawdzone w VoiceDrop. Model pobiera się sam przez
  `snapshot_download` (`ResembleAI/chatterbox`), bez lokalnego `--model-dir`
  jak przy XTTS.
- Zależności: `chatterbox-tts` wymagał przeinstalowania `torchaudio`
  dopasowanego do `torch==2.6.0+cu124` (był `2.9.1`, niezgodny ABI,
  `OSError: [WinError 127]` przy `import torchaudio`) - fix:
  `pip install torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124`.
- Testy: 34 w `tests/test_synthesize.py`, w tym jeden prawdziwy E2E
  (`test_real_chatterbox_end_to_end`, ~30s, skip bez GPU/chatterbox-tts).
