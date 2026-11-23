#!/usr/bin/env bash
# Start VoxVerify on Linux / macOS — the counterpart of Start-VoxVerify.cmd.
# Creates .venv (Python 3.12), installs the CPU torch build first so pip
# does not pull the large CUDA wheel, then installs requirements-services.txt,
# checks the speech runtime, and starts the API + worker with demo data.
set -euo pipefail
cd "$(dirname "$0")"

# httpx (used by the model Hub) fails to parse bracketed / bare IPv6
# entries in NO_PROXY (e.g. "[::1]") with "Invalid port: ':1]'".
# Keep only loopback / IPv4 entries so Hub downloads work in proxied
# environments; the proxy itself is left untouched.
export no_proxy="localhost,127.0.0.1"
export NO_PROXY="localhost,127.0.0.1"
# v4: everything is inside the zip. No model or dataset download, ever.
# On first start the launcher registers the bundled models for this
# computer (scripts/register_bundled_models.py) and the offline flags
# below make sure nothing is fetched from the internet afterwards.
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_HUB_DISABLE_XET=1
# CPU inference with the Hugging Face models is not safe to run in
# parallel: the worker's 4 threads share loaded models and TTS runs
# failed with NotImplementedError while the same cases succeed
# single-threaded. One worker keeps model execution serialised.
export VX_WORKERS=1

fail() { echo "Startup stopped: $*" >&2; exit 1; }

command -v ffmpeg >/dev/null 2>&1 || fail "Install FFmpeg and add it to PATH first."
if ! command -v espeak-ng >/dev/null 2>&1; then
  echo "Note: espeak-ng is not on PATH, so the Arabic eSpeak voice will be unavailable."
  echo "Install it to enable Arabic synthesis (e.g. 'sudo apt install espeak-ng')."
fi

PY="$(command -v python3.12 || command -v python3 || true)"
[ -n "$PY" ] || fail "Python 3.12 is required."
"$PY" -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" \
  || fail "Python 3.12 is required (found: $($PY --version 2>&1))."

if [ ! -x ".venv/bin/python" ]; then
  "$PY" -m venv .venv || fail "could not create .venv"
fi

# GPU: if an NVIDIA GPU is present, install the CUDA torch build so
# models run on the GPU (Whisper in fp16, see models.resolve_device);
# otherwise install the smaller CPU build. VX_DEVICE=auto is the
# default in any case — a model installed on a CPU machine switches
# to CUDA by itself when the same folder is copied to a GPU PC.
export VX_DEVICE="${VX_DEVICE:-auto}"
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  echo "NVIDIA GPU detected: $(nvidia-smi --query-gpu=name --format=csv,noheader | head -n 1)"
  echo "Installing CUDA torch (cu124) so models can use the GPU."
  TORCH_INDEX="https://download.pytorch.org/whl/cu124"
else
  echo "No NVIDIA GPU detected — installing CPU torch."
  TORCH_INDEX="https://download.pytorch.org/whl/cpu"
fi
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/python -m pip install --no-cache-dir "torch>=2.6,<3" \
  --index-url "$TORCH_INDEX" \
  || fail "could not install torch"
.venv/bin/python -m pip install --no-cache-dir -r requirements-services.txt \
  || fail "could not install requirements-services.txt"
# Register the bundled models for this computer (rewrites the stored
# snapshot paths to this folder, verifies fingerprints, no downloads).
.venv/bin/python scripts/register_bundled_models.py || fail "bundled model check failed"
.venv/bin/python -m voxverify check-runtime || fail "speech runtime check failed"

echo "Open http://127.0.0.1:8080 after startup."
exec .venv/bin/python -m voxverify start --demo "$@"
