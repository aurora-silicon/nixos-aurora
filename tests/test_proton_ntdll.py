from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_PROTON_PATCHES = [
    'wine-win32u-vulkan-vr-ext-null-guard.patch',
    'wine-win32u-message-poll-yield.patch',
    'wine-share-unaligned-image-sections.patch',
    'wine-arm64-yield-spin-backoff.patch',
    'wine-arm64-alert-futex.patch',
    'wine-arm64-alert-adaptive-spin.patch',
    'wine-arm64-slim-syscall-dispatcher.patch',
    'wine-ntdll-virtual-query-seqlock.patch',
    'wine-uninterrupted-section-abort.patch',
    'wine-arm64-el0-qpc.patch',
    'ge-proton11-9/wine-arm64-futex-queue-fast-wake.patch',
    'wine-ntdll-unwind-seqlock-cache.patch',
]


def parse_proton_patches(text):
    match = re.search(r'protonPatches\s*=\s*\[(.*?)\];', text, re.DOTALL)
    if not match:
        raise AssertionError('protonPatches list not found in pkgs/proton/ntdll.nix')
    body = re.sub(r'#[^\n]*', '', match.group(1))
    return re.findall(r'"([^"]+)"', body)


class ProtonNtdllRecipeTests(unittest.TestCase):
    def setUp(self):
        self.ntdll = (ROOT / 'pkgs/proton/ntdll.nix').read_text()
        self.default = (ROOT / 'pkgs/proton/default.nix').read_text()
        self.packaging = (ROOT / 'checks/steam-packaging.nix').read_text()
        self.readme = (ROOT / 'pkgs/proton/README.md').read_text()

    def test_exact_ge11_9_patch_order_and_exclusions(self):
        patches = parse_proton_patches(self.ntdll)
        self.assertEqual(patches, EXPECTED_PROTON_PATCHES)
        self.assertLess(
            patches.index('wine-arm64-alert-futex.patch'),
            patches.index('wine-arm64-alert-adaptive-spin.patch'),
        )
        self.assertIn('ge-proton11-9/wine-arm64-futex-queue-fast-wake.patch', patches)
        self.assertNotIn('wine-arm64-futex-queue-fast-wake.patch', patches)
        self.assertNotIn('wine-arm64ec-exception-record.patch', patches)
        self.assertNotIn('wine-arm64-fast-emulation-return.patch', patches)
        self.assertIn('wine-arm64ec-exception-record.patch is omitted on GE-Proton11-9', self.ntdll)

    def test_arm64x_pe_ntdll_build_and_toolchain_hygiene(self):
        self.assertIn('llvmMingw = source "llvm-mingw";', self.ntdll)
        self.assertIn('autoPatchelfHook', self.ntdll)
        self.assertIn('stdenv.cc.cc.lib', self.ntdll)
        self.assertIn('dontAutoPatchelf = true;', self.ntdll)
        self.assertIn('dontStrip = true;', self.ntdll)
        self.assertIn('autoPatchelf --no-recurse "$mingw/bin" "$mingw/lib"', self.ntdll)
        # Append llvm-mingw so Nix's stdenv compiles Unix libraries while Wine finds *-w64-mingw32-clang.
        self.assertIn('export PATH="$PATH:$mingw/bin"', self.ntdll)
        self.assertNotIn('export PATH="$mingw/bin:$PATH"', self.ntdll)
        self.assertIn('--enable-archs=arm64ec,aarch64', self.ntdll)
        self.assertIn('dlls/ntdll/aarch64-windows/ntdll.dll', self.ntdll)
        self.assertIn('cp dlls/ntdll/aarch64-windows/ntdll.dll "$out/lib/ntdll.dll"', self.ntdll)
        self.assertIn('ge-proton11-9/verify-ntdll.py', self.ntdll)
        self.assertIn('"$out/share/aurora/verify-ntdll.py"', self.ntdll)
        self.assertIn('"$out/share/doc/$(basename "$p")"', self.ntdll)
        self.assertIn('passthru = { inherit protonPatches; };', self.ntdll)
        # Never run patchelf on the PE binary ntdll.dll.
        patchelf_lines = [line for line in self.ntdll.splitlines() if 'patchelf ' in line]
        self.assertTrue(patchelf_lines)
        for line in patchelf_lines:
            self.assertNotIn('ntdll.dll', line)
        # Preserve caller LLVM toolchain override checked by checks/package-overrides.nix.
        for tool in ('clang-unwrapped', 'lld', 'llvm'):
            self.assertIn(tool, self.ntdll)

    def test_default_package_verifies_and_installs_ntdll_dll_and_lgpl_patches(self):
        self.assertIn('originalDll=files/lib/wine/aarch64-windows/ntdll.dll', self.default)
        self.assertIn('python3 ${patchedNtdll}/share/aurora/verify-ntdll.py', self.default)
        self.assertIn('${patchedNtdll}/lib/ntdll.dll', self.default)
        self.assertIn('install -m755 ${patchedNtdll}/lib/ntdll.dll "$out/$originalDll"', self.default)
        self.assertIn('map builtins.baseNameOf patchedNtdll.protonPatches', self.default)
        self.assertIn('install -m644 "${patchedNtdll}/share/doc/$patchName" "$out/aurora-$patchName"', self.default)

    def test_steam_packaging_check_compares_rebuilt_ntdll_dll(self):
        self.assertIn('cmp ${pkgs.aurora-proton.patchedNtdll}/lib/ntdll.dll', self.packaging)
        self.assertIn('${pkgs.aurora-proton}/files/lib/wine/aarch64-windows/ntdll.dll', self.packaging)
        self.assertIn('cmp ${pkgs.aurora-proton.patchedNtdll}/lib/win32u.so', self.packaging)
        self.assertIn('cmp ${pkgs.aurora-proton.patchedNtdll}/bin/wineserver', self.packaging)

    def test_readme_documents_unix_and_pe_ntdll_patches_and_omission(self):
        for token in (
            'ntdll.dll',
            '--enable-archs=arm64ec,aarch64',
            'verify-ntdll.py',
            'wine-arm64-alert-futex.patch',
            'wine-arm64-alert-adaptive-spin.patch',
            'wine-arm64-slim-syscall-dispatcher.patch',
            'wine-ntdll-virtual-query-seqlock.patch',
            'wine-uninterrupted-section-abort.patch',
            'wine-arm64-el0-qpc.patch',
            'ge-proton11-9/wine-arm64-futex-queue-fast-wake.patch',
            'wine-ntdll-unwind-seqlock-cache.patch',
            'wine-arm64ec-exception-record.patch',
        ):
            self.assertIn(token, self.readme)


if __name__ == '__main__':
    unittest.main()
