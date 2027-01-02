"""scripts/check-boot-pins.py: an image must carry the pinned U-Boot and kernel.

On 20 Dec Debian images were built from a snapshot that still served the
previous uboot-aurora (U-Boot g2b7cca5b) after the pin moved to e03891d1;
nothing failed. A NixOS system builds U-Boot and the kernel from this
checkout's sources.json, so what can differ here is the system closure
handed to scripts/build-image and the Stage 2 on the ESP.
"""
from pathlib import Path
import gzip
import importlib.util
import json
import re
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/check-boot-pins.py'


def load():
    spec = importlib.util.spec_from_file_location('check_boot_pins', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pins = load()
SOURCES = json.loads((ROOT / 'sources.json').read_text())
COMMIT = pins.pinned_uboot_commit()
KERNEL = pins.pinned_kernel_release()
EDGE_KERNEL = pins.pinned_kernel_release(edge=True)


def stage2(*members, trees=2):
    """aura, then FDTs, then gzip members: the shape the system's Stage 2 has."""
    fdt = b'\xd0\x0d\xfe\xed' + (64).to_bytes(4, 'big') + bytes(56)
    return b'aura' + bytes(60) + fdt * trees + b''.join(gzip.compress(m) for m in members)


def banner(commit):
    # overlay.nix's .scmversion: -aurora-src.<commit time>-g<12 hex>.
    return (b'\0junk\0U-Boot 2026.07-aurora-src.20261220091928-g' + commit[:12].encode() +
            b' (Dec 20 2026 - 09:19:28 +0000) 2026.07-2-asahi\0more')


class System(unittest.TestCase):
    def system(self, *releases):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        modules = Path(tmp.name) / 'kernel-modules/lib/modules'
        modules.mkdir(parents=True)
        for release in releases:
            (modules / release / 'kernel').mkdir(parents=True)
        return tmp.name

    def test_pinned_kernel_passes(self):
        self.assertEqual(KERNEL, f"{SOURCES['kernel-aurora']['version']}-{SOURCES['kernel-aurora']['commit'][:12]}")
        system = self.system(KERNEL)
        self.assertEqual(pins.check_system(system), KERNEL)
        self.assertEqual(pins.main(['--system', system]), 0)

    def test_older_kernel_fails(self):
        system = self.system('7.3.0-2b7cca5bb0c8')
        with self.assertRaisesRegex(pins.Mismatch, 'carries kernel 7.3.0-2b7cca5bb0c8, but sources.json pins kernel-aurora'):
            pins.check_system(system)
        self.assertEqual(pins.main(['--system', system]), 1)

    def test_edge_system_carries_the_edge_kernel(self):
        system = self.system(EDGE_KERNEL)
        self.assertEqual(pins.check_system(system, edge=True), EDGE_KERNEL)
        if EDGE_KERNEL != KERNEL:
            with self.assertRaisesRegex(pins.Mismatch, 'kernel-aurora '):
                pins.check_system(system)
            with self.assertRaisesRegex(pins.Mismatch, 'kernel-aurora-edge'):
                pins.check_system(self.system(KERNEL), edge=True)

    def test_a_second_or_missing_kernel_fails(self):
        with self.assertRaisesRegex(pins.Mismatch, 'carries kernel 7.3.0-000000000000, '):
            pins.check_system(self.system(KERNEL, '7.3.0-000000000000'))
        with self.assertRaisesRegex(pins.Mismatch, 'carries kernel none'):
            pins.check_system(self.system())
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaisesRegex(pins.Mismatch, 'has no kernel modules'):
                pins.check_system(empty)


class BootBin(unittest.TestCase):
    def path(self, data):
        tmp = tempfile.NamedTemporaryFile(delete=False)
        self.addCleanup(Path(tmp.name).unlink)
        tmp.write(data)
        tmp.close()
        return tmp.name

    def test_pinned_commit_passes(self):
        path = self.path(stage2(banner(COMMIT)))
        self.assertIn('-g' + COMMIT[:12], pins.check_boot_bin(path))
        self.assertEqual(pins.main(['--boot-bin', path]), 0)

    def test_banner_in_a_later_member(self):
        path = self.path(stage2(b'no banner here', banner(COMMIT)))
        self.assertIn(COMMIT[:12], pins.check_boot_bin(path))

    def test_old_uboot_fails(self):
        path = self.path(stage2(banner('2b7cca5bb0c80000000000000000000000000000')))
        with self.assertRaisesRegex(pins.Mismatch, 'built from 2b7cca5bb0c8'):
            pins.check_boot_bin(path)
        self.assertEqual(pins.main(['--boot-bin', path]), 1)

    def test_every_stage2_is_checked(self):
        good = self.path(stage2(banner(COMMIT)))
        old = self.path(stage2(banner('2b7cca5bb0c80000000000000000000000000000')))
        self.assertEqual(pins.main(['--boot-bin', good, '--boot-bin', old]), 1)

    def test_no_uboot_fails(self):
        with self.assertRaisesRegex(pins.Mismatch, 'no U-Boot banner'):
            pins.check_boot_bin(self.path(stage2(b'not u-boot')))
        with self.assertRaisesRegex(pins.Mismatch, 'no U-Boot banner'):
            pins.check_boot_bin(self.path(b'aura without trees'))

    def test_banner_without_commit_fails(self):
        # What U-Boot built from an archive says without .scmversion.
        data = stage2(b'U-Boot 2026.07 (Jan 01 1980 - 00:00:00 +0000) 2026.07-2-asahi')
        with self.assertRaisesRegex(pins.Mismatch, 'names no source commit'):
            pins.check_boot_bin(self.path(data))


class Wiring(unittest.TestCase):
    def test_build_image_runs_both_checks(self):
        text = (ROOT / 'scripts/build-image').read_text()
        self.assertIn('check-boot-pins.py" --system "$system" "${pin_args[@]}" \\\n'
                      '  --boot-bin "$target/boot/efi/m1n1/boot.bin"', text)
        self.assertIn('[[ $channel != edge ]] || pin_args=(--edge)', text)
        final = 'check-boot-pins.py" --boot-bin "$out/esp/m1n1/boot.bin" "${boot_bins[@]}"'
        self.assertIn(final, text)
        # The installed Stage 2 is checked before anything else reads the
        # image, and the shipped ESP after the CTXR copies are written.
        self.assertLess(text.index('--boot-bin "$target/boot/efi/m1n1/boot.bin"'), text.index('check-basics.py'))
        self.assertLess(text.index('prepare-ctxr-stage2.py'), text.index(final))

    def test_image_workflow_checks_the_built_stage2(self):
        text = (ROOT / '.github/workflows/images.yml').read_text()
        self.assertIn('python3 scripts/check-boot-pins.py --boot-bin result-stage2/boot.bin', text)

    def test_uboot_version_names_the_pinned_commit(self):
        text = (ROOT / 'overlay.nix').read_text()
        uboot = text[text.index('uboot-asahi = prev.uboot-asahi.overrideAttrs'):]
        uboot = uboot[:uboot.index('\n  });\n')]
        self.assertIn('src = source "uboot-aurora";', uboot)
        self.assertRegex(uboot, re.escape("printf -- '-aurora-src.%s-g%.12s\\n'") +
                         r'.*\$\{pins\.uboot-aurora\.commit\} > \.scmversion')
        self.assertIn('export SOURCE_DATE_EPOCH=$src_epoch', uboot)
        self.assertRegex(COMMIT, r'^[0-9a-f]{40}$')


if __name__ == '__main__':
    unittest.main()
