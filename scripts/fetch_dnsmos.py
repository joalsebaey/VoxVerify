#!/usr/bin/env python3
"""Fetch the Microsoft DNSMOS P.808 weights and rebuild weights.npz.

The DNSMOS model files are not committed to this repository. This script
downloads the original ``model_v8.onnx`` from the upstream DNS-Challenge
repository, verifies its SHA-256, then rebuilds ``weights.npz`` — a lossless
rearrangement of the same initializers for NumPy inference — and verifies
that file's SHA-256 too.

Usage (from the repository root)::

    python scripts/fetch_dnsmos.py

Requires ``numpy`` and ``onnx`` (``pip install onnx`` if it is missing).
The rebuilt ``weights.npz`` is byte-identical to the one VoxVerify was
developed against, so ``voxverify/dnsmos.py`` accepts it unchanged.
"""
import hashlib
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "voxverify" / "assets" / "dnsmos"
ONNX_URL = (
    "https://raw.githubusercontent.com/microsoft/DNS-Challenge/"
    "master/DNSMOS/DNSMOS/model_v8.onnx"
)
ONNX_SHA = "9246480c58567bc6affd4200938e77eef49468c8bc7ed3776d109c07456f6e91"
NUMPY_SHA = "294f2ae4572b31beb74a94ea2ba2ec3d6811f8989ef44085e69ec61a3c871f0e"


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def main():
    import numpy as np

    try:
        import onnx
        from onnx import numpy_helper
    except ImportError:
        raise SystemExit(
            "The 'onnx' package is required to rebuild weights.npz.\n"
            "Install it with: pip install onnx\n"
            "Then run this script again."
        )

    ASSETS.mkdir(parents=True, exist_ok=True)
    onnx_path = ASSETS / "model_v8.onnx"
    print(f"Downloading {ONNX_URL} ...", flush=True)
    urllib.request.urlretrieve(ONNX_URL, onnx_path)
    if sha256(onnx_path) != ONNX_SHA:
        onnx_path.unlink(missing_ok=True)
        raise SystemExit("Downloaded model_v8.onnx failed its SHA-256 check.")

    model = onnx.load(str(onnx_path))
    mapping = {}
    for init in model.graph.initializer:
        name = init.name
        conv_w = re.match(r"conv2d_(\d+)/kernel", name)
        conv_b = re.match(r"conv2d_(\d+)/bias", name)
        dense_w = re.match(r".*dense_(\d+)/MatMul", name)
        dense_b = re.match(r".*dense_(\d+)/BiasAdd", name)
        key = None
        if conv_w:
            key = f"c{conv_w.group(1)}w"
        elif conv_b:
            key = f"c{conv_b.group(1)}b"
        elif dense_w:
            key = f"d{dense_w.group(1)}w"
        elif dense_b:
            key = f"d{dense_b.group(1)}b"
        if key:
            mapping[key] = numpy_helper.to_array(init)
    if len(mapping) != 16:
        raise SystemExit(f"Expected 16 DNSMOS weights, found {len(mapping)}.")

    npz_path = ASSETS / "weights.npz"
    np.savez_compressed(npz_path, **mapping)
    if sha256(npz_path) != NUMPY_SHA:
        raise SystemExit("Rebuilt weights.npz failed its SHA-256 check.")
    print(f"OK {onnx_path} (sha256 verified)", flush=True)
    print(f"OK {npz_path} (sha256 verified)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
