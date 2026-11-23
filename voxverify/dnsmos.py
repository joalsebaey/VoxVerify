"""Offline inference for Microsoft's DNSMOS P.808 signal-quality model."""
from functools import lru_cache
import hashlib
from pathlib import Path

import numpy as np

ASSETS = Path(__file__).parent / "assets" / "dnsmos"
ONNX_SHA = "9246480c58567bc6affd4200938e77eef49468c8bc7ed3776d109c07456f6e91"
NUMPY_SHA = "294f2ae4572b31beb74a94ea2ba2ec3d6811f8989ef44085e69ec61a3c871f0e"
RATE = 16000
SEGMENT = 144160


def checked_file(name, expected):
    path = ASSETS / name
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError("DNSMOS weights differ from the frozen model")
    return path


@lru_cache(maxsize=1)
def frontend():
    # Slaney mel scale and area normalization, matching the published frontend.
    log_step = np.log(6.4) / 27
    upper = 15 + np.log(8000 / 1000) / log_step
    mel = np.linspace(0, upper, 122)
    edges = np.where(mel < 15, mel * (200 / 3), 1000 * np.exp(log_step * (mel - 15)))
    freqs = np.fft.rfftfreq(321, d=1 / RATE)
    rising = (freqs - edges[:-2, None]) / np.diff(edges)[:-1, None]
    falling = (edges[2:, None] - freqs) / np.diff(edges)[1:, None]
    filters = np.maximum(0, np.minimum(rising, falling)) * (2 / (edges[2:] - edges[:-2]))[:, None]
    return np.hanning(322)[:-1], filters


def features(clip):
    window, filters = frontend()
    padded = np.pad(np.asarray(clip, dtype=np.float64), 160)
    frames = np.lib.stride_tricks.sliding_window_view(padded, 321)[::160]
    powers = np.abs(np.fft.rfft(frames * window, n=321)) ** 2
    mel = np.einsum("tf,mf->tm", powers, filters, optimize=False)
    db = 10 * np.log10(np.maximum(mel, 1e-10))
    return ((np.maximum(db - db.max(), -80) + 40) / 40).astype(np.float32)


@lru_cache(maxsize=1)
def numpy_weights():
    path = checked_file("weights.npz", NUMPY_SHA)
    with np.load(path, allow_pickle=False) as source:
        params = dict(source)
    for n in range(5, 10):
        key = f"c{n}w"
        w = params[key]
        params[key] = np.ascontiguousarray(w.transpose(2, 3, 1, 0).reshape(-1, w.shape[0]))
    return params


def numpy_predict(mel):
    """Run the same five convolution and three dense layers on a CPU with NumPy."""
    p = numpy_weights()
    x = mel[:, :, None]
    for layer in range(5, 10):
        h, w, channels = x.shape
        kernel = p[f"c{layer}w"]
        padded = np.pad(x, ((1, 1), (1, 1), (0, 0)))
        windows = np.lib.stride_tricks.sliding_window_view(padded, (3, 3), axis=(0, 1))
        out = np.empty((h, w, kernel.shape[-1]), dtype=np.float32)
        for start in range(0, h, 32):
            tiles = windows[start:start + 32].transpose(0, 1, 3, 4, 2)
            dots = tiles.reshape(-1, 9 * channels) @ kernel
            out[start:start + len(tiles)] = dots.reshape(len(tiles), w, -1)
        x = np.maximum(out + p[f"c{layer}b"], 0)
        if layer in (5, 6, 8):
            x = x[:2 * (h // 2), :2 * (w // 2)]
            x = x.reshape(h // 2, 2, w // 2, 2, -1).max(axis=(1, 3))
    x = x.max(axis=(0, 1))
    for layer in (3, 4, 5):
        x = x @ p[f"d{layer}w"] + p[f"d{layer}b"]
        if layer != 5:
            x = np.maximum(x, 0)
    return float(x.item())


@lru_cache(maxsize=1)
def runtime():
    try:
        import onnxruntime as ort
    except ImportError:
        return numpy_predict
    config = ort.SessionOptions()
    config.intra_op_num_threads = 1
    config.inter_op_num_threads = 1
    model = checked_file("model_v8.onnx", ONNX_SHA)
    session = ort.InferenceSession(str(model), sess_options=config, providers=["CPUExecutionProvider"])
    return lambda mel: float(session.run(None, {"input_1": mel[None]})[0].item())


def score(signal):
    signal = np.asarray(signal, dtype=np.float32)
    if signal.ndim != 1 or not len(signal):
        raise ValueError("Expected nonempty mono audio")
    while len(signal) < SEGMENT:
        signal = np.tile(signal, 2)
    # Upstream uses the integer part after subtracting its 9.01-second window.
    windows = int(len(signal) // RATE - 9.01) + 1
    predict = runtime()
    values = [predict(features(signal[i * RATE:i * RATE + SEGMENT - 160]))
              for i in range(windows) if i * RATE + SEGMENT <= len(signal)]
    return float(np.mean(values))
