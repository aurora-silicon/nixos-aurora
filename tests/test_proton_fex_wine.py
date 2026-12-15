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
        self.outputs = {
            (self.original / 'aarch64-unix/winepulse.so', '--wide'): ELF,
            (self.pulse, '--wide'): ELF,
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
        module.verify(self.original, self.replacement, self.pulse)

    def test_winepulse_must_match_ge_runtime(self):
        self.outputs[self.pulse, '--wide'] = ELF + '(NEEDED) Shared library: [extra.so]\n'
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


if __name__ == '__main__':
    unittest.main()
