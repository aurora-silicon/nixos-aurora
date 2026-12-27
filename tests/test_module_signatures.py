"""Exercise boot image verification without compiling a kernel."""
import gzip
import importlib.util
import lzma
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('verify_modules', ROOT / 'kernel/verify-modules.py')
verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verifier)


class ModuleSignatures(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.image = self.root / 'Image'
        self.module = self.root / 'driver.ko'
        self.extra = self.root / 'external.ko'
        self.bundle = self.root / 'modules.cer'
        self.order = self.root / 'modules.order'
        self.dep = self.root / 'modules.dep'
        self.order.write_text('driver.ko\n')
        self.dep.write_text('driver.ko:\nexternal.ko: driver.ko\n')
        self.first = self.sign(self.module)
        self.second = self.sign(self.extra)
        self.embed(self.first + self.second)

    def embed(self, bundle):
        self.bundle.write_bytes(bundle)
        self.image.write_bytes(b'Image prefix' + bundle + bytes(100))

    def sign(self, path):
        body = path.name.encode()
        key, cert = self.root / 'key.pem', self.root / 'cert.pem'
        subprocess.run(['openssl', 'req', '-new', '-x509', '-nodes', '-newkey', 'ec',
                        '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-subj', '/CN=' + path.name,
                        '-keyout', key, '-out', cert], check=True, stderr=subprocess.PIPE)
        sig = subprocess.check_output(['openssl', 'cms', '-sign', '-binary', '-noattr', '-nocerts',
                                       '-md', 'sha256', '-signer', cert, '-inkey', key,
                                       '-outform', 'DER'], input=body)
        path.write_bytes(body + sig + struct.pack('>BBBBBxxxI', 0, 0, 2, 0, 0, len(sig)) + verifier.MARKER)
        return subprocess.check_output(['openssl', 'x509', '-in', cert, '-outform', 'DER'])

    def verify(self):
        verifier.verify(self.image, self.root, 'openssl')

    def test_in_tree_and_external(self):
        self.verify()

    def test_one_certificate_covers_only_modules_signed_with_its_key(self):
        # The kernel built once for every distribution signs with one key.
        self.dep.write_text('driver.ko:\n')
        self.extra.unlink()
        self.embed(self.first)
        verifier.verify(self.image, self.root, 'openssl', True)
        self.order.write_text('driver.ko\nother.ko\n')
        self.dep.write_text('driver.ko:\nother.ko:\n')
        self.sign(self.root / 'other.ko')
        with self.assertRaisesRegex(ValueError, 'other.ko: signature verification failed'):
            verifier.verify(self.image, self.root, 'openssl', True)

    def test_compressed_module_in_symlinked_directory(self):
        source = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / 'kernel').symlink_to(source, target_is_directory=True)
        data = self.module.read_bytes()
        self.module.unlink()
        self.order.write_text('kernel/driver.ko\n')
        formats = {'xz': lzma.compress, 'gz': gzip.compress}
        if shutil.which('zstd'):
            formats['zst'] = lambda b: subprocess.check_output(['zstd', '-c'], input=b)
        for suffix, compress in formats.items():
            with self.subTest(suffix=suffix):
                name = f'driver.ko.{suffix}'
                (source / name).write_bytes(compress(data))
                self.dep.write_text(f'kernel/{name}:\nexternal.ko: kernel/{name}\n')
                self.verify()
                (source / name).unlink()

    def test_wrong_or_incomplete_certificate_list(self):
        for bundle in (b'', self.first, self.second + self.first, self.first + self.second[:-1],
                       self.first + self.second + self.first):
            with self.subTest(size=len(bundle)), self.assertRaises(ValueError):
                self.embed(bundle)
                self.verify()

    def test_image_must_contain_aggregate(self):
        self.image.write_bytes(self.first)
        with self.assertRaisesRegex(ValueError, 'missing from kernel image'):
            self.verify()

    def test_damaged_external_module(self):
        original = self.extra.read_bytes()
        for data in (original[:-1], b'X' + original[1:], original[:-32] + bytes(4) + original[-28:],
                     original[:-40] + bytes(8) + original[-32:]):
            with self.subTest(size=len(data)), self.assertRaisesRegex(ValueError, 'external.ko'):
                self.extra.write_bytes(data)
                self.verify()

    def test_unindexed_module_is_not_skipped(self):
        (self.root / 'unlisted.ko').write_bytes(b'unsigned')
        with self.assertRaisesRegex(ValueError, 'modules.dep'):
            self.verify()

    def test_nixos_signing_requirements(self):
        lines = (ROOT / 'kernel/nixos.config').read_text().splitlines()
        for option in ('MODULE_SIG=y', 'MODULE_SIG_ALL=y', 'MODULE_SIG_KEY=""', 'CRYPTO_ECDSA=y',
                       'SYSTEM_EXTRA_CERTIFICATE=y', f'SYSTEM_EXTRA_CERTIFICATE_SIZE={12000 * 260}'):
            self.assertIn('CONFIG_' + option, lines)
