"""Próbka głosu do prawdziwych testów silników z klonowaniem: wbudowana mowa
Windows (SAPI, polski głos Paulina). Zastępuje Pipera usuniętego 2026-10-23 -
test nie może zależeć od osobistych nagrań z katalogu projektu."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


def windows_speech_wav(path: Path, text: str) -> Path:
    if sys.platform != 'win32':
        pytest.skip('Próbka głosu z mowy Windows - tylko Windows')
    script = ("Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$pl = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'pl-PL' } | "
              "Select-Object -First 1; if ($pl) { $s.SelectVoice($pl.VoiceInfo.Name) }; "
              f"$s.SetOutputToWaveFile('{path}'); $s.Speak($env:NARRATOR_TEST_TEXT); $s.Dispose()")
    result = subprocess.run(['powershell', '-NoProfile', '-Command', script], capture_output=True,
                            env={**__import__('os').environ, 'NARRATOR_TEST_TEXT': text}, timeout=60)
    if result.returncode or not path.is_file():
        pytest.skip(f'Mowa Windows niedostępna: {result.stderr.decode(errors="replace")[:200]}')
    path.with_suffix('.txt').write_text(text, 'utf-8')
    return path
