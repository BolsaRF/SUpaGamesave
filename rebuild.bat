@echo off
rem Quick rebuild script using existing PyInstaller spec for faster builds
rem Usage: run from repo root. Requires the venv to exist (optional: activates it).
taskkill /F /IM SaveFinder.exe >nul 2>&1
if exist .venv\Scripts\activate (
  call .venv\Scripts\activate
)
pyinstaller --noconfirm SaveFinder.spec
echo Rebuild finished. See dist\SaveFinder\
pause
