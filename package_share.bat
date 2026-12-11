@echo off
rem Builds SaveFinder and packages a clean, share-ready ZIP (no personal token/settings/caches).
setlocal

taskkill /F /IM SaveFinder.exe >nul 2>&1

if exist .venv\Scripts\activate (
    call .venv\Scripts\activate
)

echo [1/3] Building SaveFinder with PyInstaller...
pyinstaller --noconfirm SaveFinder.spec
if errorlevel 1 (
    echo Build failed!
    pause
    exit /b 1
)

set "SRC=dist\SaveFinder"
set "STAGE=dist\SaveFinder_Share"
set "ZIP=dist\SaveFinder_Share.zip"

echo [2/3] Creating clean share copy (stripping personal token, settings, and caches)...
if exist "%STAGE%" rmdir /S /Q "%STAGE%"
if exist "%ZIP%" del /F /Q "%ZIP%"
mkdir "%STAGE%"

copy /Y "%SRC%\SaveFinder.exe" "%STAGE%\" >nul
xcopy /E /I /Q /Y "%SRC%\_internal" "%STAGE%\_internal" >nul

rem Remove any personal runtime files if they somehow exist
for %%F in (
    "%STAGE%\token.json"
    "%STAGE%\_internal\token.json"
    "%STAGE%\save_finder.ini"
    "%STAGE%\save_finder.log"
    "%STAGE%\save_finder_debug.log"
    "%STAGE%\emu_id_cache.json"
    "%STAGE%\ludusavi_index.json"
    "%STAGE%\seen_games.json"
) do (
    if exist %%F del /F /Q %%F >nul 2>&1
)
for %%D in ("%STAGE%\backups" "%STAGE%\icon_cache") do (
    if exist %%D rmdir /S /Q %%D >nul 2>&1
)

echo [3/3] Creating %ZIP%...
powershell -NoProfile -Command "Compress-Archive -Path '%STAGE%\*' -DestinationPath '%ZIP%' -Force"
if errorlevel 1 (
    echo Zip creation failed!
    pause
    exit /b 1
)

echo.
echo Done! Clean share package ready at: %ZIP%
endlocal
pause
