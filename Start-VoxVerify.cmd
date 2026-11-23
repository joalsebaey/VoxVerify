@echo off
setlocal
cd /d "%~dp0" || goto fail
where ffmpeg >nul 2>nul || (echo Install FFmpeg and add it to PATH first. & goto fail)
if exist ".venv\Scripts\python.exe" goto setup
where py >nul 2>nul
if errorlevel 1 goto usepython
py -3.12 -m venv .venv
if not errorlevel 1 goto setup
:usepython
python -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" || (echo Python 3.12 is required. & goto fail)
python -m venv .venv || goto fail
:setup
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto fail
".venv\Scripts\python.exe" -m voxverify check-runtime || goto fail
echo Open http://127.0.0.1:8080 after startup.
".venv\Scripts\python.exe" -m voxverify start --demo
if errorlevel 1 goto fail
exit /b 0
:fail
echo Startup stopped. See the error above.
pause
exit /b 1
