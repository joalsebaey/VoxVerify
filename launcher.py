"""Entry point for the PyInstaller build (and plain ``python launcher.py``).

Why a shim instead of running ``voxverify/__main__.py`` directly?
Two frozen-app problems:

1. The app spawns its worker as ``[sys.executable, "-m", "voxverify",
   "worker"]`` (see voxverify/__main__.py). In a frozen app
   ``sys.executable`` is VoxVerify.exe itself, which does not
   understand ``-m``. This shim strips a leading ``-m voxverify``
   from argv, so the exe can spawn its own worker exactly the way
   the unfrozen app does.
2. The bundled models are registered for the computer the app runs
   on (their stored paths point at the machine that built the zip).
   In frozen mode this shim runs
   ``voxverify.offline_bundle.ensure_bundled_models()`` first, which
   rewrites those paths to the portable folder and verifies every
   snapshot fingerprint — no Python interpreter needed on the PC.
"""
import sys


def main():
    argv = sys.argv[1:]
    if getattr(sys, "frozen", False) and argv[:2] == ["-m", "voxverify"]:
        argv = argv[2:]
    sys.argv = [sys.argv[0], *argv]
    if getattr(sys, "frozen", False):
        from voxverify.offline_bundle import ensure_bundled_models
        results = ensure_bundled_models()
        for name, task, ok, note in results:
            status = "OK  " if ok else "BAD "
            print(f"Bundled model {status} {name} ({task}) {note}")
        if results and not all(ok for _, _, ok, _ in results):
            print("A bundled model failed verification. Re-extract the portable folder.")
            raise SystemExit(1)
    from voxverify.__main__ import main as voxverify_main
    voxverify_main()


if __name__ == "__main__":
    main()
