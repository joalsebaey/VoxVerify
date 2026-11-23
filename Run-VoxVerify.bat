@echo off
REM Run the portable VoxVerify build (created by build-windows.bat).
REM No Python needed: VoxVerify.exe is a self-contained app folder.
REM Models and data live in var\ next to it.
setlocal
cd /d "%~dp0" || goto fail
set VX_HOME=%~dp0var
set VX_WORKERS=1
set HF_HUB_OFFLINE=1
set TRANSFORMERS_OFFLINE=1
set HF_HUB_DISABLE_XET=1
where ffmpeg >nul 2>nul || (echo Install FFmpeg and add it to PATH first. & goto fail)
if not exist "VoxVerify\VoxVerify.exe" (echo VoxVerify\VoxVerify.exe is missing - run build-windows.bat first. & goto fail)
echo Open http://127.0.0.1:8080 after startup. Log in as admin with your first-run password.
"VoxVerify\VoxVerify.exe" start --demo
if errorlevel 1 goto fail
exit /b 0
:fail
echo Startup stopped. See the error above.
pause
exit /b 1
