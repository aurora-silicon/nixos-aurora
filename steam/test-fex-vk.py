#!/usr/bin/env python3
"""Exercise NixOS host ICD, /nix/store library, and provider wiring in aurora-fex-vk."""
import importlib.machinery
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

TOOL = Path(sys.argv.pop(1)).resolve()
sys.dont_write_bytecode = True

loader = importlib.machinery.SourceFileLoader("aurora_fex_vk_nixos", str(TOOL))
spec = importlib.util.spec_from_loader(loader.name, loader)
MOD = importlib.util.module_from_spec(spec)
loader.exec_module(MOD)

SAMPLE_EMULATOR = {
    "emulator_v0": {
        "argv": "./usr/bin/FEX",
        "container_argv": "./usr/bin/FEX",
        "container_environment": {"FEX_ROOTFS": ""},
        "main_argv": "./FEXCompatTool",
        "server_argv": "./usr/bin/FEXServerManager",
    }
}


class NixOSFexVkIntegration(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.host_root = self.root / "host"
        self.state_dir = self.root / "state"
        self.fex_dir = self.root / "steam/steamapps/common/FEX-Emu"
        self.fex_dir.mkdir(parents=True)
        (self.fex_dir / "emulator.json").write_text(json.dumps(SAMPLE_EMULATOR, indent=2) + "\n")
        (self.fex_dir / "fex-compat-tool").write_text("#!/bin/sh\n")
        (self.fex_dir / "fex-compat-tool").chmod(0o755)

    def install_nix_icd(self, icd_dir_rel="run/opengl-driver/share/vulkan/icd.d", name="aurora"):
        lib_rel = f"/nix/store/00000000000000000000000000000000-mesa-aurora/lib/libvulkan_{name}.so"
        lib_path = self.host_root / lib_rel.lstrip("/")
        lib_path.parent.mkdir(parents=True, exist_ok=True)
        lib_path.write_bytes(b"fake-borealis-so")
        icd_dir = self.host_root / icd_dir_rel
        icd_dir.mkdir(parents=True, exist_ok=True)
        icd_file = icd_dir / f"{name}_icd.aarch64.json"
        icd_file.write_text(
            json.dumps(
                {
                    "file_format_version": "1.0.1",
                    "ICD": {
                        "api_version": "1.4.370",
                        "library_arch": "64",
                        "library_path": lib_rel,
                    },
                }
            )
            + "\n"
        )
        return icd_file, lib_rel

    def install_fex_thunks(self):
        host_lib = self.fex_dir / "usr/lib/aarch64-linux-gnu/fex-emu/HostThunks/libvulkan-host.so"
        guest_lib = self.fex_dir / "usr/share/fex-emu/GuestThunks/libvulkan-guest.so"
        host_lib.parent.mkdir(parents=True, exist_ok=True)
        guest_lib.parent.mkdir(parents=True, exist_ok=True)
        host_lib.write_bytes(b"host-thunk")
        guest_lib.write_bytes(b"guest-thunk")

    def test_discovers_run_opengl_driver_and_nix_store_library(self):
        icd_file, lib_rel = self.install_nix_icd()
        icd_path, host_lib, slr = MOD.load_host_icd({}, host_root=self.host_root)
        self.assertEqual(icd_path, icd_file)
        self.assertEqual(host_lib, self.host_root / lib_rel.lstrip("/"))
        self.assertEqual(slr["ICD"]["library_path"], lib_rel)
        self.assertEqual(slr["ICD"]["api_version"], "1.4.370")

    def test_fhs_usr_icd_with_nix_store_library_exposes_nix_store_ro(self):
        _, lib_rel = self.install_nix_icd("usr/share/vulkan/icd.d")
        self.install_fex_thunks()
        cmd = [str(self.fex_dir / "fex-compat-tool"), "waitforexitandrun", "--", "/bin/true"]
        new_env, info = MOD.prepare_launch_env(
            cmd,
            {"AURORA_FEX_VK_STATE_DIR": str(self.state_dir)},
            host_root=self.host_root,
        )
        self.assertTrue(info["active"])
        self.assertTrue(info["thunks_available"])
        self.assertTrue(info["thunks_enabled"])
        ro = new_env["PRESSURE_VESSEL_FILESYSTEMS_RO"].split(":")
        self.assertIn(str(self.state_dir), ro)
        self.assertIn("/nix/store", ro)
        slr_icd = json.loads(Path(info["slr_icd"]).read_text())
        self.assertEqual(slr_icd["ICD"]["library_path"], lib_rel)

    def test_rejects_non_usr_non_nix_store_library_path(self):
        icd_dir = self.host_root / "run/opengl-driver/share/vulkan/icd.d"
        icd_dir.mkdir(parents=True)
        bad_lib = self.host_root / "opt/evil/libvulkan_aurora.so"
        bad_lib.parent.mkdir(parents=True)
        bad_lib.write_bytes(b"evil")
        (icd_dir / "aurora_icd.aarch64.json").write_text(
            json.dumps(
                {
                    "file_format_version": "1.0.1",
                    "ICD": {"library_path": "/opt/evil/libvulkan_aurora.so"},
                }
            )
        )
        with self.assertRaisesRegex(ValueError, "not under /usr or /nix/store"):
            MOD.load_host_icd({}, host_root=self.host_root)

    def test_default_provider_dir_matches_nixos_fex_mesa(self):
        self.assertEqual(MOD.DEFAULT_AURORA_PROVIDER_DIR, "/var/lib/aurora/fex/mesa-rootfs")

    def test_run_check_reports_ready_with_run_opengl_driver_and_valve_fex(self):
        _, lib_rel = self.install_nix_icd()
        self.install_fex_thunks()
        out = io.StringIO()
        with redirect_stdout(out):
            rc = MOD.run_check(
                {"AURORA_STEAM_ROOT": str(self.root / "steam")},
                host_root=self.host_root,
            )
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("aurora_icd.aarch64.json", text)
        self.assertIn(f"slr_lib: {lib_rel}", text)
        self.assertIn("vulkan_thunks: available", text)


if __name__ == "__main__":
    unittest.main()
