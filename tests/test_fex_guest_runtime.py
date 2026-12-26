"""Exercise the guest layer with real i686 and x86-64 ELF dependencies."""
import sys
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "pkgs/fex-guest-runtime.sh"


@unittest.skipUnless(all(shutil.which(t) for t in ("gcc", "patchelf", "readelf")),
                     "needs the ELF build tools")
class GuestRuntime(unittest.TestCase):
    def check_guest(self, bits):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            libs = base / "inputs"
            layer = base / "layer"
            libs.mkdir()
            layer.mkdir()
            (layer / "dri").mkdir()

            def build(path, code, *args):
                subprocess.run(["gcc", f"-m{bits}", "-nostdlib", "-shared", "-fPIC",
                                "-x", "c", "-", "-x", "none", *args, "-o", path],
                               input=code, text=True, check=True)

            for name, symbol in [("libexpat.so.1", "XML_GetCurrentByteIndex64"),
                                 ("libdisplay-info.so.4", "di_info_parse_edid")]:
                build(libs / name, f"int {symbol}(void) {{ return 42; }}",
                      f"-Wl,-soname,{name}", "-Wl,-rpath,/nix/store/fake-input/lib")
                build(layer / (symbol + ".so"),
                      f"extern int {symbol}(void); int probe(void) {{ return {symbol}(); }}",
                      str(libs / name))
            nested = layer / "dri" / "probe.so"
            build(nested,
                  "extern int XML_GetCurrentByteIndex64(void), di_info_parse_edid(void);"
                  "int probe(void) { return XML_GetCurrentByteIndex64() + di_info_parse_edid(); }",
                  libs / "libexpat.so.1", libs / "libdisplay-info.so.4")
            subprocess.run(["bash", SCRIPT, layer, libs, libs, str(bits)], check=True)
            for name in ("libexpat.so.1", "libdisplay-info.so.4"):
                self.assertFalse((layer / name).exists())
                private = "libaurora-fex-" + name[3:]
                path = layer / private
                self.assertTrue(path.is_file(), private)
                self.assertNotIn(b"/nix/store/", path.read_bytes())
                self.assertEqual(path.read_bytes()[4], 2 if bits == 64 else 1)

            for symbol in ("XML_GetCurrentByteIndex64", "di_info_parse_edid"):
                driver = layer / (symbol + ".so")
                needed = subprocess.check_output(["patchelf", "--print-needed", driver], text=True)
                expected = "expat.so.1" if symbol.startswith("XML_") else "display-info.so.4"
                self.assertEqual(needed.strip(), "libaurora-fex-" + expected)
                runpath = subprocess.check_output(["patchelf", "--print-rpath", driver], text=True)
                self.assertEqual(runpath.strip(), "$ORIGIN")

            needed = subprocess.check_output(["patchelf", "--print-needed", nested], text=True)
            self.assertCountEqual(needed.splitlines(), [
                "libaurora-fex-expat.so.1", "libaurora-fex-display-info.so.4",
            ])
            runpath = subprocess.check_output(["patchelf", "--print-rpath", nested], text=True)
            self.assertEqual(runpath.strip(), "$ORIGIN/..")
            for driver in layer.rglob("*.so"):
                # The Vulkan loader can open the ICD by absolute path even
                # when the guest does not search the layer's lib64 directory.
                if bits == 64 and os.uname().machine == "x86_64":
                    subprocess.run(
                        [sys.executable, "-c",
                         "import ctypes,sys; assert ctypes.CDLL(sys.argv[1]).probe() == int(sys.argv[2])",
                         driver, "84" if driver == nested else "42"], env={}, check=True)

    @unittest.skipUnless(os.uname().machine == "x86_64", "requires x86 multilib compiler")
    def test_64(self):
        self.check_guest(64)

    @unittest.skipUnless(os.uname().machine == "x86_64", "requires x86 multilib compiler")
    def test_32(self):
        self.check_guest(32)
