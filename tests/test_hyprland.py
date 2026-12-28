"""Hyprland: nixpkgs' Hyprland with the alpha-only primary plane fallback patch."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches' / 'hyprland-alpha-format-fallback.patch'


class HyprlandTests(unittest.TestCase):
    def test_overlay_patches_hyprland_with_stable_file(self):
        overlay = (ROOT / 'overlay.nix').read_text()
        self.assertRegex(
            overlay,
            r'hyprland = prev\.hyprland\.overrideAttrs \(old: \{\n'
            r'\s+patches = \(old\.patches or \[ \]\) \+\+ map stableFile \[\n'
            r'\s+\./patches/hyprland-alpha-format-fallback\.patch\n'
            r'\s+\];\n'
            r'\s+\}\);',
        )

    def test_ci_exports_and_prefetches_hyprland(self):
        self.assertIn('hyprland', (ROOT / 'flake.nix').read_text())
        self.assertIn("'hyprland': []", (ROOT / 'scripts' / 'prefetch-sources.py').read_text())

    def test_patch_falls_back_to_alpha_formats_and_names_them(self):
        patch = PATCH.read_text()
        self.assertIn('src/output/Monitor.cpp', patch)
        self.assertIn('src/ipc/s1/Commands.cpp', patch)
        for fmt in ('DRM_FORMAT_ARGB8888', 'DRM_FORMAT_ABGR8888',
                    'DRM_FORMAT_ARGB2101010', 'DRM_FORMAT_ABGR2101010'):
            self.assertIn(fmt, patch)
        self.assertIn('m_output->getRenderFormats()', patch)


if __name__ == '__main__':
    unittest.main()
