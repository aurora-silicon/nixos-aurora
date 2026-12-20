import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('verify_fex_wine', ROOT / 'pkgs/proton/verify-fex-wine.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

EXPORT = """Export {
  Ordinal: 1
  Name: BTCpuGetContext
}
"""
IMPORT = """Import {
  Name: NTDLL.dll
  Symbol: NtCreateEvent (0)
}
"""
ELF = """Class: ELF64
Data: 2's complement, little endian
Machine: AArch64
  1: 0000000000000000  0 FUNC   GLOBAL DEFAULT UND shm_open@GLIBC_2.34 (2)
  2: 000000000001fd68 88 OBJECT GLOBAL DEFAULT  19 __wine_unix_call_funcs
  0x0000000000000001 (NEEDED) Shared library: [libc.so.6]
  0x0010: Name: GLIBC_2.34 Flags: none Version: 2
"""


class FexWineAbiTests(unittest.TestCase):
    def setUp(self):
        self.original = Path('ge')
        self.replacement = Path('aurora')
        self.dll = self.replacement / 'aarch64-windows/libwow64fex.dll'
        self.so = self.replacement / 'aarch64-unix/libarm64ecfex.so'
        self.pulse = Path('winepulse.so')
        self.win32u = Path('win32u.so')
        self.outputs = {
            (self.original / 'aarch64-unix/winepulse.so', '--wide'): ELF,
            (self.pulse, '--wide'): ELF,
            (self.original / 'aarch64-unix/win32u.so', '--wide'): ELF,
            (self.win32u, '--wide'): ELF,
        }
        for root in (self.original, self.replacement):
            for name in ('libarm64ecfex', 'libwow64fex'):
                dll = root / 'aarch64-windows' / (name + '.dll')
                self.outputs[dll, '--coff-exports'] = EXPORT
                self.outputs[dll, '--coff-imports'] = IMPORT
                self.outputs[root / 'aarch64-unix' / (name + '.so'), '--wide'] = ELF
        provider = self.original / 'aarch64-windows/ntdll.dll'
        self.outputs[provider, '--coff-exports'] = EXPORT.replace('BTCpuGetContext', 'NtCreateEvent') * 2
        self.enterContext(patch.object(Path, 'is_file', lambda path: path == provider))
        self.enterContext(patch.object(module, 'output', side_effect=lambda *args: self.outputs[args[-1], args[1]]))

    def verify(self):
        module.verify(self.original, self.replacement, self.pulse, win32u=self.win32u)

    def test_winepulse_must_match_ge_runtime(self):
        self.outputs[self.pulse, '--wide'] = ELF + '(NEEDED) Shared library: [extra.so]\n'
        with self.assertRaisesRegex(ValueError, 'NEEDED'):
            self.verify()

    def test_win32u_must_match_ge_runtime(self):
        self.outputs[self.win32u, '--wide'] = ELF + '(NEEDED) Shared library: [extra.so]\n'
        with self.assertRaisesRegex(ValueError, 'NEEDED'):
            self.verify()

    def test_matching_pairs_and_imports_resolved_by_ge(self):
        self.verify()
        # The new FEX can use a different symbol from the same GE provider.
        original = self.original / self.dll.relative_to(self.replacement)
        self.outputs[original, '--coff-imports'] = IMPORT.replace('NtCreateEvent', 'NtClose')
        self.verify()

    def test_missing_pe_export_or_changed_ordinal(self):
        for data in ('', EXPORT.replace('Ordinal: 1', 'Ordinal: 2')):
            self.outputs[self.dll, '--coff-exports'] = data
            with self.assertRaisesRegex(ValueError, 'PE exports'):
                self.verify()

    def test_unknown_provider_or_unresolved_symbol(self):
        for data in (IMPORT.replace('NTDLL', 'OTHER'), IMPORT.replace('NtCreateEvent', 'NtMissing')):
            self.outputs[self.dll, '--coff-imports'] = data
            with self.assertRaisesRegex(ValueError, 'import'):
                self.verify()

    def test_unix_interface_mismatch(self):
        for reason, data in (
            ('GLOBAL exports', ELF.replace('__wine_unix_call_funcs', 'different')),
            ('NEEDED', ELF + '(NEEDED) Shared library: [extra.so]\n'),
            ('symbol versions', ELF.replace('GLIBC_2.34', 'GLIBC_2.35')),
            ('runtime paths', ELF + '(RUNPATH) Library runpath: [/nix/store/lib]\n'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.outputs[self.so, '--wide'] = data
                self.verify()


class DxvkAbiTests(unittest.TestCase):
    def test_ordinal_only_exports_and_empty_slots(self):
        exports = ('Ordinal: 1\n  Name: Function\n  RVA: 0x1200\n'
                   'Ordinal: 2\n  Name: \n  RVA: 0x0\n'
                   'Ordinal: 3\n  Name: \n  RVA: 0x1204\n')
        with patch.object(module, 'output', return_value=exports):
            self.assertEqual(module.dxvk_exports('d3d9.dll'), {('1', 'Function'), ('3', '')})

    def test_dxvk_rejects_missing_ordinal(self):
        with patch.object(module, 'pe_machine', return_value='ARM64'), \
             patch.object(module, 'dxvk_exports', side_effect=[{('1', 'Function'), ('3', '')}, {('1', 'Function')}]):
            with self.assertRaisesRegex(ValueError, 'PE exports differ'):
                module.verify_graphics(Path('ge'), Path('built'), Path('wine'), module.DXVK_DLLS)


class Vkd3dProtonAbiTests(unittest.TestCase):
    def setUp(self):
        self.orig = Path('ge/vkd3d-proton/aarch64-windows')
        self.repl = Path('aurora/vkd3d-proton/aarch64-windows')
        self.wine = Path('ge/aarch64-windows')
        self.outputs = {}
        for root in (self.orig, self.repl):
            for name in ('d3d12', 'd3d12core'):
                dll = root / f'{name}.dll'
                self.outputs[dll, '--file-headers'] = 'Machine: IMAGE_FILE_MACHINE_ARM64 (0xAA64)\n'
                self.outputs[dll, '--coff-exports'] = (
                    f'Export {{\n  Ordinal: 1\n  Name: {name}_entry\n}}\n'
                )
        self.outputs[self.repl / 'd3d12.dll', '--coff-imports'] = (
            'Import {\n  Name: d3d12core.dll\n  Symbol: d3d12core_entry (0)\n}\n'
            'Import {\n  Name: api-ms-win-crt-runtime-l1-1-0.dll\n  Symbol: _initterm (0)\n}\n'
        )
        self.outputs[self.repl / 'd3d12core.dll', '--coff-imports'] = (
            'Import {\n  Name: api-ms-win-core-synch-l1-1-0.dll\n  Symbol: WaitForSingleObject (0)\n}\n'
        )
        self.ucrt = self.wine / 'ucrtbase.dll'
        self.kbase = self.wine / 'kernelbase.dll'
        self.outputs[self.ucrt, '--coff-exports'] = 'Export {\n  Ordinal: 1\n  Name: _initterm\n}\n'
        self.outputs[self.kbase, '--coff-exports'] = 'Export {\n  Ordinal: 1\n  Name: WaitForSingleObject\n}\n'
        self.existing = {self.repl / 'd3d12core.dll', self.ucrt, self.kbase}
        self.enterContext(patch.object(Path, 'is_file', lambda path: path in self.existing))
        self.enterContext(patch.object(module, 'output', side_effect=lambda *args: self.outputs[args[-1], args[1]]))

    def test_matching_vkd3d_dlls_and_api_set_imports_pass(self):
        module.verify_vkd3d(self.orig, self.repl, self.wine)

    def test_machine_export_and_import_mismatches_fail(self):
        self.outputs[self.repl / 'd3d12.dll', '--file-headers'] = 'Machine: IMAGE_FILE_MACHINE_AMD64 (0x8664)\n'
        with self.assertRaisesRegex(ValueError, 'PE machine'):
            module.verify_vkd3d(self.orig, self.repl, self.wine)
        self.outputs[self.repl / 'd3d12.dll', '--file-headers'] = 'Machine: IMAGE_FILE_MACHINE_ARM64 (0xAA64)\n'

        self.outputs[self.repl / 'd3d12.dll', '--coff-exports'] = 'Export {\n  Ordinal: 1\n  Name: wrong\n}\n'
        with self.assertRaisesRegex(ValueError, 'PE exports'):
            module.verify_vkd3d(self.orig, self.repl, self.wine)
        self.outputs[self.repl / 'd3d12.dll', '--coff-exports'] = (
            'Export {\n  Ordinal: 1\n  Name: d3d12_entry\n}\n'
        )

        self.outputs[self.repl / 'd3d12core.dll', '--coff-imports'] = (
            'Import {\n  Name: api-ms-win-core-synch-l1-1-0.dll\n  Symbol: MissingSymbol (0)\n}\n'
        )
        with self.assertRaisesRegex(ValueError, 'unresolved imports'):
            module.verify_vkd3d(self.orig, self.repl, self.wine)

        self.outputs[self.repl / 'd3d12core.dll', '--coff-imports'] = (
            'Import {\n  Name: missing.dll\n  Symbol: Foo (0)\n}\n'
        )
        with self.assertRaisesRegex(ValueError, 'unexpected import provider'):
            module.verify_vkd3d(self.orig, self.repl, self.wine)


if __name__ == '__main__':
    unittest.main()
