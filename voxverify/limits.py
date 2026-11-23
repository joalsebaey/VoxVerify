"""Instance processing limits, configured before API/worker startup."""
import os


def integer(name, default, minimum, maximum):
    value = int(os.environ.get(name, default))
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


MIB = 1024*1024
CASES = integer("VX_MAX_CASES", 10000, 1, 100000)
UPLOAD = integer("VX_UPLOAD_MIB", 256, 1, 8192)*MIB
MANIFEST = integer("VX_MANIFEST_MIB", 32, 1, 256)*MIB
AUDIO = integer("VX_AUDIO_MIB", 64, 1, 1024)*MIB
SECONDS = integer("VX_AUDIO_SECONDS", 600, 1, 3600)
