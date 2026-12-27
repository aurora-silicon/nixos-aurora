"""Waydroid: nixpkgs' Waydroid with Aurora Apple Silicon patches."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT / 'patches' / 'waydroid'
PATCHES = (
    '0001-gpu-map-apple-silicon-aurora-vulkan-drivers.patch',
    '0002-lxc-run-4k-containers-under-userpages.patch',
    '0003-images-support-system-vendor-overlays.patch',
    '0004-drivers-symlink-only-allocated-binderfs-nodes.patch',
)


class WaydroidTests(unittest.TestCase):
    def test_overlay_patches_waydroid_and_wires_userpages_and_tests(self):
        overlay = (ROOT / 'overlay.nix').read_text()
        self.assertRegex(
            overlay,
            r'waydroid = prev\.waydroid\.overrideAttrs \(old: \{\n'
            r'\s+patches = \(old\.patches or \[ \]\) \+\+ map stableFile \[\n'
            r'\s+\./patches/waydroid/0001-gpu-map-apple-silicon-aurora-vulkan-drivers\.patch\n'
            r'\s+\./patches/waydroid/0002-lxc-run-4k-containers-under-userpages\.patch\n'
            r'\s+\./patches/waydroid/0003-images-support-system-vendor-overlays\.patch\n'
            r'\s+\./patches/waydroid/0004-drivers-symlink-only-allocated-binderfs-nodes\.patch\n'
            r'\s+\];',
        )
        self.assertIn('${final.aurora-userpages}/bin/userpages', overlay)
        self.assertIn('/run/current-system/sw/lib/waydroid/overlay/vendor', overlay)
        self.assertIn('./patches/waydroid/test-waydroid.py', overlay)
        for name in PATCHES:
            self.assertTrue((PATCH_DIR / name).is_file(), f'missing {name}')
        self.assertTrue((PATCH_DIR / 'test-waydroid.py').is_file())

    def test_ci_exports_prefetches_and_checks_waydroid(self):
        self.assertIn('waydroid', (ROOT / 'flake.nix').read_text())
        self.assertIn("'waydroid': []", (ROOT / 'scripts' / 'prefetch-sources.py').read_text())
        overrides = (ROOT / 'checks' / 'package-overrides.nix').read_text()
        self.assertIn('pkgs.waydroid.version == "1.6.3"', overrides)
        for name in PATCHES:
            self.assertIn(f'-{name}', overrides)


if __name__ == '__main__':
    unittest.main()
