"""The AVD/AVE VA-API driver builds from Aurora's fork of libva-v4l2_request."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
FORK = 'https://github.com/aurora-silicon/libva-v4l2_request'


class LibvaPinTests(unittest.TestCase):
    def test_avd_vaapi_driver_builds_from_the_aurora_fork(self):
        pin = json.loads((ROOT / 'sources.json').read_text())['libva-v4l2-request-avd']
        self.assertEqual(pin['repository'], FORK)
        self.assertTrue(
            pin['source_url'].startswith('https://codeload.github.com/aurora-silicon/libva-v4l2_request/')
        )
        nix = (ROOT / 'libva-v4l2-request-avd.nix').read_text()
        self.assertIn(FORK, nix)
        self.assertNotIn('github.com/omacom/', nix)


if __name__ == '__main__':
    unittest.main()
