"""Chromium: nixpkgs' Chromium with aarch64 VA-API enabled and default flags."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ChromiumTests(unittest.TestCase):
    def test_overlay_flips_aarch64_gn_flags_and_wraps_vaapi_features(self):
        overlay = (ROOT / 'overlay.nix').read_text()
        self.assertIn('chromium-browser-aurora =', overlay)
        self.assertIn('[ "use_vaapi=false" "use_v4l2_codec=true" ]', overlay)
        self.assertIn('[ "use_vaapi=true" "use_v4l2_codec=false" ]', overlay)
        self.assertIn(
            'vaapiFeatures = "AcceleratedVideoEncoder,AcceleratedVideoDecodeLinuxGL,'
            'ChromeOSHWVBREncoding,VaapiIgnoreDriverChecks";',
            overlay,
        )
        self.assertIn('WaylandWindowDecorations,', overlay)

    def test_ci_builds_and_caches_chromium_on_large_arm64_runners(self):
        self.assertRegex(
            (ROOT / 'flake.nix').read_text(),
            r'(?m)^\s+chromium = pkgs\.chromium-browser-aurora;$',
        )
        self.assertIn("'chromium': []", (ROOT / 'scripts' / 'prefetch-sources.py').read_text())
        cache_inputs = (ROOT / 'scripts' / 'cache_inputs.py').read_text()
        self.assertRegex(cache_inputs, r"LARGE_PACKAGES = frozenset\(\{[^}]*'chromium'")
        self.assertRegex(cache_inputs, r"GCP_PACKAGES = frozenset\(\{[^}]*'chromium'")
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        self.assertIn('"chromium","kernel","kernel-edge","mesa","mesa-edge"', workflow)
        self.assertIn("matrix.package == 'chromium'", workflow)


if __name__ == '__main__':
    unittest.main()
