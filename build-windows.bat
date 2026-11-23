@echo off
REM VoxVerify 0.4.0 — one-command Windows build of the portable app.
REM Run this ONCE on a Windows PC. It builds dist\VoxVerify\ (the app
REM as an .exe folder, no Python needed to run it) and assembles
REM VoxVerify-Portable\ next to it: the exe folder + var\ (all models
REM and data, copied from this folder) + Run-VoxVerify.bat.
REM
REM Needs: Python 3.12, FFmpeg on PATH, ~15 GB free disk, internet
REM for the one-time pip install. Takes roughly 10-20 minutes
REM (most of it is torch + copying the 4.7 GB of models).
setlocal
cd /d "%~dp0" || goto fail

where py >nul 2>nul || (echo Install Python 3.12 from python.org first. & goto fail)
where ffmpeg >nul 2>nul || (echo Install FFmpeg and add it to PATH first. & goto fail)
if not exist "var\models\hub" (echo var\models\hub is missing - extract the full v4 zip first. & goto fail)

if not exist ".venv-build\Scripts\python.exe" (
  py -3.12 -m venv .venv-build || goto fail
)
set PY=.venv-build\Scripts\python.exe

REM CPU torch on CPU-only build PCs, CUDA torch when an NVIDIA GPU is
REM present, so the built exe can use the GPU on the target PC.
where nvidia-smi >nul 2>nul
if errorlevel 1 goto cputorch
nvidia-smi -L >nul 2>nul
if errorlevel 1 goto cputorch
echo NVIDIA GPU detected - building with CUDA torch.
%PY% -m pip install --no-cache-dir "torch>=2.6,<3" --index-url https://download.pytorch.org/whl/cu124 || goto fail
goto reqs
:cputorch
echo No NVIDIA GPU detected - building with CPU torch.
%PY% -m pip install --no-cache-dir "torch>=2.6,<3" --index-url https://download.pytorch.org/whl/cpu || goto fail
:reqs
%PY% -m pip install --no-cache-dir -r requirements-services.txt || goto fail
%PY% -m pip install --no-cache-dir pyinstaller || goto fail

echo Building the exe (this takes a few minutes)...
%PY% -m PyInstaller --noconfirm --clean voxverify.spec || goto fail
if not exist "dist\VoxVerify\VoxVerify.exe" (echo Build failed - VoxVerify.exe not found. & goto fail)

echo Assembling the portable folder (copying models, ~4.7 GB)...
if exist "VoxVerify-Portable" rmdir /s /q "VoxVerify-Portable"
mkdir "VoxVerify-Portable"
xcopy /e /i /q "dist\VoxVerify" "VoxVerify-Portable\VoxVerify" || goto fail
xcopy /e /i /q "var" "VoxVerify-Portable\var" || goto fail
copy /y "Run-VoxVerify.bat" "VoxVerify-Portable\Run-VoxVerify.bat" >nul || goto fail
copy /y "V4_README.md" "VoxVerify-Portable\V4_README.md" >nul
copy /y "REAL_ARABIC_REPORT.md" "VoxVerify-Portable\REAL_ARABIC_REPORT.md" >nul
copy /y "real_arabic_dataset\run_local_eval.py" "VoxVerify-Portable\run_local_eval.py" >nul 2>nul

echo.
echo Done. Open VoxVerify-Portable and double-click Run-VoxVerify.bat.
echo Then open http://127.0.0.1:8080 and log in as admin with your first-run password.
exit /b 0
:fail
echo Build stopped. See the error above.
pause
exit /b 1
