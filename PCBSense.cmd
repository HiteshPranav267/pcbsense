@echo off
rem Double-click this file, or drop a .kicad_pcb file, a .zip or a folder with Gerber files on it.
cd /d "%~dp0"
where uv >nul 2>nul || (echo PCBSense needs uv. Install it with: winget install --id astral-sh.uv -e & pause & exit /b 1)
if "%~1"=="" (uv run pcbsense open) else (uv run pcbsense open "%~1")
if errorlevel 1 pause
