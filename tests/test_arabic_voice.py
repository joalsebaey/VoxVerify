import shutil
import unittest
from voxverify import media, models


@unittest.skipUnless(shutil.which("espeak-ng"), "Install eSpeak NG to run the Arabic voice acceptance check")
class ArabicVoice(unittest.TestCase):
    def test_live_arabic_audio(self):
        voice = models.registry()["espeak"]
        output = models.call(
            voice, {"language": "ar", "reference_text": "السعر خمسة عشر جنيها"}, "speech-lab", "native-voice-check")
        signal = media.signals(output)
        self.assertGreater(signal["duration_s"], 0.2)
        self.assertGreater(signal["peak"], 0.01)
        self.assertLess(signal["silence_fraction"], 0.98)
