"""GStreamer's video4linux2 plugin carries the multi-planar OUTPUT offset fix."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = "0004-v4l2-preserve-mplane-output-plane-offsets.patch"


class GstV4l2Tests(unittest.TestCase):
    def test_overlay_applies_mplane_patch_without_global_override(self):
        patch_file = ROOT / "patches" / "gst-plugins-good" / PATCH
        self.assertTrue(patch_file.is_file(), f"missing {patch_file}")
        overlay = (ROOT / "overlay.nix").read_text()
        block = re.search(
            r"^  aurora-gst-plugins-good = prev\.gst_all_1\.gst-plugins-good\.overrideAttrs \(old: \{\n(.*?)^  \}\);",
            overlay,
            re.M | re.S,
        )
        self.assertIsNotNone(block, "overlay.nix does not define aurora-gst-plugins-good")
        self.assertIn(f"./patches/gst-plugins-good/{PATCH}", block.group(1))
        self.assertNotRegex(overlay, re.compile(r"^  gst_all_1 = ", re.M))

    def test_profile_exposes_only_v4l2_plugin_and_ci_exports_it(self):
        aurora = (ROOT / "modules/aurora.nix").read_text()
        flake = (ROOT / "flake.nix").read_text()
        self.assertIn("libgstvideo4linux2.so", aurora)
        self.assertIn(
            'environment.sessionVariables.GST_PLUGIN_PATH_1_0 = [ "${gstV4l2Plugin}/lib/gstreamer-1.0" ];',
            aurora,
        )
        self.assertIn("gst-plugins-good = pkgs.aurora-gst-plugins-good;", flake)


if __name__ == "__main__":
    unittest.main()
