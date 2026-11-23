@echo off
REM VoxVerify v4 — offline bundle launcher for Windows.
REM All models and data are inside this folder; nothing is downloaded
REM from Hugging Face. On first start this only installs the Python
REM packages once (pip), then registers the bundled models for this PC.
setlocal
cd /d "%~dp0" || goto fail
set HF_HUB_OFFLINE=1
set TRANSFORMERS_OFFLINE=1
set HF_HUB_DISABLE_XET=1
set VX_WORKERS=1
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
REM CPU torch on CPU-only PCs, CUDA torch when an NVIDIA GPU is present,
REM so the download stays small and models can use the GPU (see
REM models.resolve_device: device="auto" switches by itself).
where nvidia-smi >nul 2>nul
if errorlevel 1 goto cputorch
nvidia-smi -L >nul 2>nul
if errorlevel 1 goto cputorch
echo NVIDIA GPU detected - installing CUDA torch.
".venv\Scripts\python.exe" -m pip install --no-cache-dir "torch>=2.6,<3" --index-url https://download.pytorch.org/whl/cu124 || goto fail
goto reqs
:cputorch
echo No NVIDIA GPU detected - installing CPU torch.
".venv\Scripts\python.exe" -m pip install --no-cache-dir "torch>=2.6,<3" --index-url https://download.pytorch.org/whl/cpu || goto fail
:reqs
".venv\Scripts\python.exe" -m pip install --no-cache-dir -r requirements-services.txt || goto fail
".venv\Scripts\python.exe" scripts\register_bundled_models.py || goto fail
".venv\Scripts\python.exe" -m voxverify check-runtime || goto fail
echo Open http://127.0.0.1:8080 after startup.
".venv\Scripts\python.exe" -m voxverify start --demo
if errorlevel 1 goto fail
exit /b 0
:fail
echo Startup stopped. See the error above.
pause
exit /b 1
