@echo off
REM Startet die MediaBox-Oberflaeche (Doppelklick). Mit Argumenten: Kommandozeile.
cd /d "%~dp0"
if "%~1"=="" (
  start "" pythonw -m mediabox gui || python -m mediabox gui
) else (
  python -m mediabox %*
)
