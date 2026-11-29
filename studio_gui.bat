@echo off
REM Odpala Narrator Studio (GUI). Uzycie: studio_gui.bat [sciezka\do\lines.db]
REM Baza jest opcjonalna - bez niej znika tylko zakladka "Korekta".
REM pythonw (nie python) + start - bez okna konsoli, .bat wraca od razu
REM zamiast wisiec caly czas dzialania GUI (user, 2026-09-11: "bez konsoli").

cd /d "%~dp0"
start "" pythonw -m studio.ui %1
