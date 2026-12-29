"""Verify the hotplug peripheral config gate and NixOS module defaults."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
KERNEL = ROOT / "kernel"


class HotplugPeripheralTests(unittest.TestCase):
    def test_gate_enforces_required_modules_and_keeps_xe_off(self):
        manifest = KERNEL / "hotplug.config"
        gate = KERNEL / "check-hotplug-config.py"
        self.assertTrue(manifest.is_file())
        self.assertTrue(gate.is_file())
        with tempfile.TemporaryDirectory() as td:
            bad_cfg = Path(td) / ".config"
            bad_cfg.write_text("# Linux/arm64 7.4.0 Kernel Configuration\n# CONFIG_MT7925U is not set\nCONFIG_DRM_XE=m\n")
            res = subprocess.run([sys.executable, str(gate), str(manifest), str(bad_cfg)],
                                 capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("CONFIG_MT7925U", res.stderr)
            self.assertIn("CONFIG_DRM_XE", res.stderr)

    def test_nixos_module_enables_hotplug_peripheral_userspace(self):
        module = (ROOT / "modules/aurora.nix").read_text()
        self.assertNotIn("services.ipp-usb.enable", module)
        for snippet in ("hardware.sane.enable",
                        "pkgs.sane-airscan", "services.pcscd.enable",
                        "hardware.usb-modeswitch.enable", "pkgs.dosfstools",
                        "pkgs.exfatprogs", "pkgs.ntfs3g", "pkgs.f2fs-tools",
                        "pkgs.xfsprogs", "pkgs.udftools"):
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, module)


if __name__ == "__main__":
    unittest.main()
