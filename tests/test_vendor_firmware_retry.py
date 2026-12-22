"""Run the initrd and runtime loaders with an already mounted fixture ESP."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


FIRMWARE = Path(__file__).resolve().parents[1] / 'firmware'


class VendorFirmwareRetryTests(unittest.TestCase):
    def test_missing_archive_on_retry_cannot_admit_partial_broadcom_firmware(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            esp = root / 'esp'
            archive = esp / 'vendorfw/firmware.cpio'
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b'partial')
            (root / 'property').write_text('5a1e0001-0000-4000-8000-00000000e5b0')
            (root / 'cmdline').touch()
            (root / 'system-firmware').mkdir()
            (root / 'dt').mkdir()
            pci = root / 'pci'
            (pci / 'device').mkdir(parents=True)
            (pci / 'device/modalias').write_text('pci:fixture\n')
            tools = root / 'bin'
            tools.mkdir()
            for name, body in {
                'aurora-extract-vendor-firmware': f'exec bash "{FIRMWARE}/extract-vendor-firmware.sh"',
                'aurora-peripheral-admission': f'exec sh "{FIRMWARE}/aurora-peripheral-firmware.sh"',
                'udevadm': 'exit 0',
                'findmnt': f'echo "{esp}"',
                'cpio': 'mkdir -p vendorfw/brcm; echo manifest > vendorfw/.vendorfw.manifest; '
                        'cat > vendorfw/brcm/device.bin; exit 2',
                'modprobe': 'if [ "$1" = --resolve-alias ]; then echo brcmfmac; '
                            'else echo "$1" >> "$MODULES"; fi',
            }.items():
                path = tools / name
                path.write_text(f'#!/bin/sh\n{body}\n')
                path.chmod(0o755)
            destination = root / 'destination'
            modules = root / 'modules'
            env = dict(os.environ, PATH=f'{tools}:{os.environ["PATH"]}', MODULES=str(modules),
                       AURORA_EFI_PROPERTY=str(root / 'property'), AURORA_KERNEL_CMDLINE=str(root / 'cmdline'),
                       AURORA_FIRMWARE_DESTINATION=str(destination), AURORA_DT_ROOT=str(root / 'dt'),
                       AURORA_FIRMWARE_PARAMETER=str(root / 'parameter'), AURORA_PCI_ROOT=str(pci),
                       AURORA_MODPROBE=str(tools / 'modprobe'),
                       AURORA_FIRMWARE_FALLBACK=str(root / 'fallback'),
                       AURORA_SYSTEM_FIRMWARE=str(root / 'system-firmware'))
            loader = ['bash', str(FIRMWARE / 'load-vendor-firmware.sh')]
            result = subprocess.run([*loader, 'initrd'], env=env, capture_output=True, check=True)
            self.assertIn(b'will retry', result.stderr)
            self.assertIn('dockchannel-hid', modules.read_text().splitlines())
            archive.unlink()
            result = subprocess.run([*loader, 'runtime'], env=env, capture_output=True, check=True)
            self.assertIn(b'no vendor firmware', result.stderr)
            self.assertNotIn('brcmfmac', modules.read_text().splitlines())
            self.assertFalse((destination / 'vendorfw').exists())
