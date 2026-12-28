"""Verify NixOS Mesa derivations select canonical aurora/asahi driver options and asahi_clc paths."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MesaClcPathTests(unittest.TestCase):
    def test_nix_recipes_support_both_asahi_and_aurora_clc_layouts(self):
        common_nix = (ROOT / "pkgs/mesa-common.nix").read_text()
        self.assertIn("if [ -d src/aurora/clc ]; then", common_nix)
        self.assertIn("agx_driver=aurora", common_nix)
        self.assertIn("agx_driver=asahi", common_nix)
        self.assertIn("#-Dgallium-drivers=asahi,/-Dgallium-drivers=aurora,", common_nix)
        self.assertIn("#-Dvulkan-drivers=asahi,/-Dvulkan-drivers=aurora,", common_nix)

        mesa_nix = (ROOT / "mesa.nix").read_text()
        self.assertIn("if [ -d src/aurora/clc ]; then", mesa_nix)
        self.assertIn('"$PWD/tools/$asahi_clc"', mesa_nix)
        self.assertNotIn("tools/src/asahi/clc/asahi_clc", mesa_nix)
        self.assertIn('-Dgallium-drivers="$agx_driver",zink,softpipe', mesa_nix)
        self.assertIn('-Dvulkan-drivers="$agx_driver"', mesa_nix)
        self.assertNotIn("-Dgallium-drivers=asahi,zink,softpipe", mesa_nix)
        self.assertNotIn("-Dvulkan-drivers=asahi", mesa_nix)

        tools_nix = (ROOT / "pkgs/mesa-compiler-tools.nix").read_text()
        self.assertEqual(tools_nix.count("if [ -d src/aurora/clc ]; then"), 2)
        self.assertIn('"tools/$asahi_clc" $out/bin/', tools_nix)
        self.assertNotIn("tools/src/asahi/clc/asahi_clc", tools_nix)
        self.assertIn('-Dgallium-drivers="$agx_driver",zink,softpipe', tools_nix)
        self.assertIn('-Dvulkan-drivers="$agx_driver"', tools_nix)
        self.assertNotIn("-Dgallium-drivers=asahi,zink,softpipe", tools_nix)
        self.assertNotIn("-Dvulkan-drivers=asahi", tools_nix)

        rusticl_nix = (ROOT / "rusticl.nix").read_text()
        self.assertIn('-Dgallium-drivers="$agx_driver",zink,softpipe', rusticl_nix)
        self.assertIn('-Dvulkan-drivers="$agx_driver"', rusticl_nix)
        self.assertNotIn("-Dgallium-drivers=asahi,zink,softpipe", rusticl_nix)
        self.assertNotIn("-Dvulkan-drivers=asahi", rusticl_nix)

    def test_shell_selector_under_strict_mode(self):
        script = (
            "set -euo pipefail; "
            'mesonFlags=("-Dplatforms=x11,wayland" "-Dgallium-drivers=asahi,radeonsi" "-Dvulkan-drivers=asahi,amd"); '
            "if [ -d src/aurora/clc ]; then "
            "agx_driver=aurora; "
            'mesonFlags=("${mesonFlags[@]/#-Dgallium-drivers=asahi,/-Dgallium-drivers=aurora,}"); '
            'mesonFlags=("${mesonFlags[@]/#-Dvulkan-drivers=asahi,/-Dvulkan-drivers=aurora,}"); '
            "asahi_clc=src/aurora/clc/asahi_clc; "
            "else agx_driver=asahi; asahi_clc=src/asahi/clc/asahi_clc; fi; "
            'printf "%s\\n" "$agx_driver" "$asahi_clc" "${mesonFlags[@]}"'
        )
        for subdir, drv, clc in [
            ("src/asahi/clc", "asahi", "src/asahi/clc/asahi_clc"),
            ("src/aurora/clc", "aurora", "src/aurora/clc/asahi_clc"),
        ]:
            with self.subTest(layout=subdir), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / subdir).mkdir(parents=True)
                out = subprocess.check_output(["bash", "-c", script], cwd=tmp, text=True).splitlines()
                self.assertEqual(
                    out,
                    [
                        drv,
                        clc,
                        "-Dplatforms=x11,wayland",
                        f"-Dgallium-drivers={drv},radeonsi",
                        f"-Dvulkan-drivers={drv},amd",
                    ],
                )


if __name__ == "__main__":
    unittest.main()
