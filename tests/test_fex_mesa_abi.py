"""Verify FEX guest Mesa stays ABI-compatible with stock Fedora 44 rootfses.

Guards against rolling nixpkgs introducing guest library requirements that the
stock Fedora 44 FEX EroFS rootfs does not provide (#827):
- libdisplay-info.so.4 (Fedora 44 ships libdisplay-info.so.3), avoided by
  disabling Meson's optional display-info feature and removing libdisplay-info
  from guest buildInputs.
- Expat >= 2.9 XML_GetCurrent{LineNumber,ColumnNumber,ByteIndex}64 symbols,
  avoided by redirecting Mesa's three Expat call sites to the classic
  libexpat.so.1 functions in guest builds only.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMMON_NIX = ROOT / "pkgs/mesa-common.nix"
MESA_NIX = ROOT / "mesa.nix"
FEX_MESA_NIX = ROOT / "pkgs/fex-mesa.nix"
EXPAT_PATCH = ROOT / "patches/mesa-guest-expat-compat.patch"

NEEDED_REGEX = (
    r'\(NEEDED\).*(libLLVM|libSPIRV-Tools|libdisplay-info|libsensors|libunwind|/nix/store)'
    r'|\((RPATH|RUNPATH)\).*/nix/store'
)
EXPAT64_REGEX = r'[[:space:]]UND[[:space:]]+XML_GetCurrent(LineNumber|ColumnNumber|ByteIndex)64($|@|[[:space:]])'


class FexMesaAbiTests(unittest.TestCase):
    def test_guest_mesa_disables_display_info_and_patches_expat(self):
        common = COMMON_NIX.read_text()
        self.assertIn('[ "libdisplay-info" ]', common)
        self.assertIn('"-Ddisplay-info=disabled"', common)
        self.assertIn("patches/mesa-guest-expat-compat.patch", common)
        # Guest-only: neither the Expat compat patch nor display-info=disabled
        # may alter host (guest = false) Mesa derivations.
        guest_patch_block = re.search(
            r'lib\.optionalString guest \'\'(.*?)\'\'', common, re.S
        )
        self.assertIsNotNone(guest_patch_block)
        self.assertIn("mesa-guest-expat-compat.patch", guest_patch_block.group(1))
        guest_flags_block = re.search(
            r'lib\.optionals guest \[(.*?)\];', common, re.S
        )
        self.assertIsNotNone(guest_flags_block)
        self.assertIn('"-Ddisplay-info=disabled"', guest_flags_block.group(1))

    def test_expat_compat_patch_covers_all_three_mesa_call_sites(self):
        patch = EXPAT_PATCH.read_text()
        for path in (
            "a/src/broadcom/cle/v3d_decoder.c",
            "a/src/intel/decoder/intel_decoder.c",
            "a/src/util/xmlconfig.c",
        ):
            self.assertIn(f"--- {path}\n", patch)
        self.assertIn("#define XML_GetCurrentLineNumber64(p) (uint64_t) XML_GetCurrentLineNumber(p)", patch)
        self.assertIn("#define XML_GetCurrentColumnNumber64(p) (uint64_t) XML_GetCurrentColumnNumber(p)", patch)
        self.assertIn("#define XML_GetCurrentByteIndex64(p) (int64_t) XML_GetCurrentByteIndex(p)", patch)

    def test_build_checks_reject_display_info_and_expat64_symbols(self):
        for nix_path in (MESA_NIX, FEX_MESA_NIX):
            with self.subTest(file=nix_path.name):
                text = nix_path.read_text()
                self.assertIn(NEEDED_REGEX, text)
                self.assertIn(EXPAT64_REGEX, text)

    @unittest.skipUnless(
        shutil.which("cc") and shutil.which("readelf") and shutil.which("grep"),
        "needs cc, readelf, and grep to exercise ELF ABI checks",
    )
    def test_elf_guards_catch_display_info_and_expat64_and_pass_clean_so(self):
        def grep_matches(pattern, text):
            return subprocess.run(
                ["grep", "-Eq", pattern], input=text, text=True
            ).returncode == 0
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            expat_h = root / "expat.h"
            expat_h.write_text(
                "#include <stdint.h>\n"
                "#define XML_MAJOR_VERSION 2\n"
                "#define XML_MINOR_VERSION 11\n"
                "typedef void *XML_Parser;\n"
                "unsigned long XML_GetCurrentLineNumber(XML_Parser p);\n"
                "unsigned long XML_GetCurrentColumnNumber(XML_Parser p);\n"
                "long XML_GetCurrentByteIndex(XML_Parser p);\n"
                "uint64_t XML_GetCurrentLineNumber64(XML_Parser p);\n"
                "uint64_t XML_GetCurrentColumnNumber64(XML_Parser p);\n"
                "int64_t XML_GetCurrentByteIndex64(XML_Parser p);\n"
            )

            # 1. Unpatched Expat 2.11 consumer emits UND XML_GetCurrent*64 and
            #    must be caught by EXPAT64_REGEX.
            bad_expat_c = root / "bad_expat.c"
            bad_expat_c.write_text(
                '#include "expat.h"\n'
                "#if XML_MAJOR_VERSION == 2 && XML_MINOR_VERSION < 9\n"
                "#  define XML_GetCurrentLineNumber64(p) (uint64_t) XML_GetCurrentLineNumber(p)\n"
                "#  define XML_GetCurrentColumnNumber64(p) (uint64_t) XML_GetCurrentColumnNumber(p)\n"
                "#  define XML_GetCurrentByteIndex64(p) (int64_t) XML_GetCurrentByteIndex(p)\n"
                "#endif\n"
                "uint64_t pos(XML_Parser p) {\n"
                "    return XML_GetCurrentLineNumber64(p) + XML_GetCurrentColumnNumber64(p)\n"
                "         + (uint64_t)XML_GetCurrentByteIndex64(p);\n"
                "}\n"
            )
            bad_expat_so = root / "libbad_expat.so"
            subprocess.run(
                ["cc", "-shared", "-fPIC", "-O2", str(bad_expat_c), "-o", str(bad_expat_so)],
                check=True,
            )
            dynsyms = subprocess.check_output(
                ["readelf", "--dyn-syms", "-W", str(bad_expat_so)], text=True
            )
            self.assertTrue(grep_matches(EXPAT64_REGEX, dynsyms), dynsyms)

            # 2. Patched consumer redirects *64 macros to classic symbols and
            #    passes both ELF guards cleanly.
            good_expat_c = root / "good_expat.c"
            good_expat_c.write_text(
                '#include "expat.h"\n'
                "#undef XML_GetCurrentLineNumber64\n"
                "#undef XML_GetCurrentColumnNumber64\n"
                "#undef XML_GetCurrentByteIndex64\n"
                "#define XML_GetCurrentLineNumber64(p) (uint64_t) XML_GetCurrentLineNumber(p)\n"
                "#define XML_GetCurrentColumnNumber64(p) (uint64_t) XML_GetCurrentColumnNumber(p)\n"
                "#define XML_GetCurrentByteIndex64(p) (int64_t) XML_GetCurrentByteIndex(p)\n"
                "uint64_t pos(XML_Parser p) {\n"
                "    return XML_GetCurrentLineNumber64(p) + XML_GetCurrentColumnNumber64(p)\n"
                "         + (uint64_t)XML_GetCurrentByteIndex64(p);\n"
                "}\n"
            )
            good_expat_so = root / "libgood_expat.so"
            subprocess.run(
                ["cc", "-shared", "-fPIC", "-O2", str(good_expat_c), "-o", str(good_expat_so)],
                check=True,
            )
            good_dynsyms = subprocess.check_output(
                ["readelf", "--dyn-syms", "-W", str(good_expat_so)], text=True
            )
            self.assertFalse(grep_matches(EXPAT64_REGEX, good_dynsyms), good_dynsyms)
            self.assertIn("XML_GetCurrentByteIndex", good_dynsyms)
            good_dyn = subprocess.check_output(
                ["readelf", "-d", str(good_expat_so)], text=True
            )
            self.assertFalse(grep_matches(NEEDED_REGEX, good_dyn), good_dyn)

            # 3. Shared object linking libdisplay-info.so.4 must be caught by
            #    NEEDED_REGEX.
            di_c = root / "di.c"
            di_c.write_text("int di_stub(void) { return 0; }\n")
            di_so = root / "libdisplay-info.so.4"
            subprocess.run(
                [
                    "cc", "-shared", "-fPIC", "-Wl,-soname,libdisplay-info.so.4",
                    str(di_c), "-o", str(di_so),
                ],
                check=True,
            )
            vk_c = root / "vk.c"
            vk_c.write_text("extern int di_stub(void); int vk_entry(void) { return di_stub(); }\n")
            vk_so = root / "libvulkan_bad.so"
            subprocess.run(
                [
                    "cc", "-shared", "-fPIC", str(vk_c), str(di_so),
                    "-Wl,--no-as-needed", "-o", str(vk_so),
                ],
                check=True,
            )
            vk_dyn = subprocess.check_output(["readelf", "-d", str(vk_so)], text=True)
            self.assertTrue(grep_matches(NEEDED_REGEX, vk_dyn), vk_dyn)


if __name__ == "__main__":
    unittest.main()
