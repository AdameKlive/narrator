"""Uruchamianie zewnętrznych programów (ffmpeg, PowerShell, umodel, vgmstream) bez okien.

Real bug 2026-10-23 (user, tryb filmu): Studio startuje przez pythonw (bez konsoli),
więc każdy program konsolowy uruchomiony bez CREATE_NO_WINDOW otwierał własne
okno cmd - przy filmie dziesiątki migających okien. Każde subprocess w Studio/
shared przekazuje `creationflags=NO_WINDOW`.
"""
from __future__ import annotations

import subprocess
import sys

NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
