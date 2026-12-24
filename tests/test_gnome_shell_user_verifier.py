"""Verify NixOS gnome-shell 51.x carries upstream MR !4502 userVerifier fixes."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCHES = (
    'gnome-shell-userVerifier-superseded-begin.patch',
    'gnome-shell-userVerifier-mechanisms-changed.patch',
)


class GnomeShellUserVerifierTests(unittest.TestCase):
    def test_overlay_carries_mr4502_patches(self):
        overlay = (ROOT / 'overlay.nix').read_text()
        for name in PATCHES:
            with self.subTest(patch=name):
                self.assertIn(f'(stableFile ./patches/{name})', overlay)
                self.assertTrue((ROOT / 'patches' / name).is_file(), name)
        p1 = (ROOT / 'patches' / PATCHES[0]).read_text()
        p2 = (ROOT / 'patches' / PATCHES[1]).read_text()
        self.assertIn('const previousBegin = this._beginPromise;', p1)
        self.assertIn('async _waitForCurrentBegin()', p1)
        self.assertIn('this._updatingMechanisms = true;', p2)
        self.assertIn('this._updatingMechanisms = false;', p2)


if __name__ == '__main__':
    unittest.main()
