from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
import uuid


class BootUUIDTests(unittest.TestCase):
    def test_boot_keeps_its_checksum_seed_when_personalized(self):
        builder = Path(__file__).resolve().parents[1] / 'scripts/build-image'
        command, = (shlex.split(line) for line in builder.read_text().splitlines()
                    if line.startswith('mkfs.ext4 '))
        self.assertIn('-O', command)
        self.assertIn('metadata_csum_seed', command[command.index('-O') + 1].split(','))
        if not all(shutil.which(name) for name in ('mkfs.ext4', 'tune2fs', 'e2fsck')):
            self.skipTest('requires e2fsprogs')

        with tempfile.TemporaryDirectory() as directory:
            boot = Path(directory) / 'boot.img'
            with boot.open('wb') as stream:
                stream.truncate(64 << 20)
            original, installed = uuid.UUID(int=1), uuid.UUID(int=2)
            self.assertEqual(command[-1], '${loop}p2')
            command[-1] = str(boot)
            command[command.index('$boot_uuid')] = str(original)
            subprocess.run(command, check=True, capture_output=True)

            def identity():
                with boot.open('rb') as stream:
                    stream.seek(1024)
                    sb = stream.read(1024)
                # ext4_super_block.s_uuid and s_checksum_seed
                return uuid.UUID(bytes=sb[0x68:0x78]), sb[0x270:0x274]

            current, seed = identity()
            self.assertEqual(current, original)
            self.assertNotEqual(seed, bytes(4))
            subprocess.run(['e2fsck', '-fp', boot], check=True, capture_output=True)
            subprocess.run(['tune2fs', '-U', str(installed), boot], check=True, capture_output=True)
            self.assertEqual(identity(), (installed, seed))
            subprocess.run(['e2fsck', '-fn', boot], check=True, capture_output=True)
