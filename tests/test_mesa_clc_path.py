"""Verify NixOS Mesa derivations resolve asahi_clc under either src/asahi/clc or src/aurora/clc."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MesaClcPathTests(unittest.TestCase):
    def test_nix_recipes_support_both_asahi_and_aurora_clc_layouts(self):
        mesa_nix = (ROOT / "mesa.nix").read_text()
        self.assertIn("if [ -d src/aurora/clc ]; then", mesa_nix)
        self.assertIn('"$PWD/tools/$asahi_clc"', mesa_nix)
        self.assertNotIn("tools/src/asahi/clc/asahi_clc", mesa_nix)

        tools_nix = (ROOT / "pkgs/mesa-compiler-tools.nix").read_text()
        self.assertEqual(tools_nix.count("if [ -d src/aurora/clc ]; then"), 2)
        self.assertIn('"tools/$asahi_clc" $out/bin/', tools_nix)
        self.assertNotIn("tools/src/asahi/clc/asahi_clc", tools_nix)

    def test_shell_selector_under_strict_mode(self):
        script = (
            "set -euo pipefail; "
            "if [ -d src/aurora/clc ]; then asahi_clc=src/aurora/clc/asahi_clc; "
            "else asahi_clc=src/asahi/clc/asahi_clc; fi; "
            'printf "%s" "$asahi_clc"'
        )
        for subdir, expected in [
            ("src/asahi/clc", "src/asahi/clc/asahi_clc"),
            ("src/aurora/clc", "src/aurora/clc/asahi_clc"),
        ]:
            with self.subTest(layout=subdir), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / subdir).mkdir(parents=True)
                out = subprocess.check_output(["bash", "-c", script], cwd=tmp, text=True)
                self.assertEqual(out, expected)


if __name__ == "__main__":
    unittest.main()
