import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONF = ROOT / "patches" / "99-aurora-speaker-irq.conf"


class AuroraAudioIrqConfTests(unittest.TestCase):
    def test_matches_speaker_pcm1_and_headphone_playback_pcm0(self):
        text = CONF.read_text()
        self.assertIn("api.alsa.disable-tsched = true", text)
        self.assertIn('api.alsa.pcm.stream = "playback"', text)

        patterns = re.findall(r'api\.alsa\.path\s*=\s*"~([^"]+)"', text)
        self.assertEqual(len(patterns), 2)
        pcm1_re, pcm0_re = (re.compile(p) for p in patterns)

        # Speakers (PCM 1): MCA Macs + J614 + J616
        for board in ("274", "313", "316", "413", "614", "616"):
            self.assertRegex(f"hw:AppleJ{board},1", pcm1_re)
            self.assertNotRegex(f"hw:AppleJ{board},0", pcm1_re)

        # Headphone playback (PCM 0): MCA Macs + J616 + proven J813/J873 + AppleJack
        for board in ("274", "313", "316", "413", "616", "813", "873"):
            self.assertRegex(f"hw:AppleJ{board},0", pcm0_re)
            self.assertNotRegex(f"hw:AppleJ{board},1", pcm0_re)
        self.assertRegex("hw:AppleJack,0", pcm0_re)
        self.assertNotRegex("hw:AppleJack,1", pcm0_re)
        self.assertNotRegex("hw:AppleJack,0", pcm1_re)
        self.assertNotRegex("hw:AppleJack,1", pcm1_re)

        # Unprobed AOP/mic cards stay excluded
        for path in ("hw:AppleJ700,0", "hw:AppleJ700,1", "hw:AppleJ313Mic,0", "hw:AppleJ614Mic,0", "hw:AppleJ813Mic,0"):
            self.assertNotRegex(path, pcm1_re)
            self.assertNotRegex(path, pcm0_re)


if __name__ == "__main__":
    unittest.main()
