import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


MT7932_FIRMWARE = (
    'mediatek/mt7932/IZUBA_WIFI_MT7932_patch_mcu_1_2_hdr.bin', 'mediatek/mt7932/IZUBA_W7932_2.bin',
    'mediatek/mt7932/ppr.bin', 'mediatek/mt7932/oca2.bin', 'mediatek/mt7932/wcal.bin',
    'mediatek/mt7932/config-original.bin', 'mediatek/MT7932B0_OS_TypeB_0.1.44.0_241001003711.bin',
    'mediatek/MT7932B1_OS_TypeB_0.1.133.0_260128190103.bin',
    'mediatek/MT7932_PTB_IzubaA_0.1.0.0_20251021141303.ptx', 'mediatek/j700-mt7932-btcal.bin',
    'mediatek/j700-mt7932-bdaddr.bin', 'mediatek/mt7932/policy/world-XZ.bin',
)


NEO = 'apple,j700\0apple,t8140\0'
M2 = 'apple,j413\0apple,t8112\0'


def device_tree(root, compatible, radio='pci14e4,4433', als_calibration=None, trackpad=True,
                trackpad_firmware=None):
    """A device tree in the shape of the live one: the parts the admission reads."""
    dt = root / 'dt'
    dt.mkdir(parents=True, exist_ok=True)

    def node(path, compatible, **properties):
        directory = dt / path
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'compatible').write_bytes(compatible.encode())
        for name, value in properties.items():
            (directory / name.replace('_', '-')).write_bytes(value.encode())
        return directory

    (dt / 'compatible').write_bytes(compatible.encode())
    soc = compatible.split('\0')[1].removeprefix('apple,')
    node('soc', 'simple-bus\0')
    wifi = '/soc/pcie@1cb0000000/pci@0,0/wifi@0,0'
    node(wifi.lstrip('/'), radio + '\0')
    (dt / 'aliases').mkdir(exist_ok=True)
    (dt / 'aliases/wifi0').write_bytes(wifi.encode() + b'\0')
    node('soc/aop@310c00000', f'apple,{soc}-aop\0')
    als = {} if als_calibration is None else {'firmware_name': als_calibration + '\0'}
    node('soc/aop@310c00000/als', f'apple,{soc}-aop-als\0apple,aop-als\0', **als)
    if trackpad:
        hid = node('soc/fifo@314b14000/input@8000', 'apple,dockchannel-hid\0')
        (hid / 'multi-touch').mkdir()
        if trackpad_firmware is not None:
            (hid / 'multi-touch/firmware-name').write_bytes(trackpad_firmware.encode() + b'\0')
    return dt


class PeripheralAdmissionTests(unittest.TestCase):
    def admit(self, root, compatible, bluetooth=False, **tree):
        dt = root / 'dt'
        if not dt.exists():
            device_tree(root, compatible, **tree)
        modprobe = root / 'modprobe'
        modprobe.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$AURORA_TEST_CALLS"\n')
        modprobe.chmod(0o755)
        calls = root / 'module-calls'
        calls.unlink(missing_ok=True)
        env = dict(
            os.environ,
            AURORA_DT_ROOT=str(dt),
            AURORA_FIRMWARE_ROOT=str(root / 'firmware'),
            AURORA_MODPROBE=str(modprobe),
            AURORA_TEST_CALLS=str(calls),
            AURORA_ADMIT_BLUETOOTH='1' if bluetooth else '0',
        )
        script = ROOT / 'firmware/aurora-peripheral-firmware.sh'
        result = subprocess.run(['sh', str(script)], check=True, env=env, capture_output=True)
        return calls.read_text().splitlines(), result.stderr

    @staticmethod
    def firmware(root, *names):
        for name in names:
            path = root / 'firmware' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')

    def neo(self, root):
        device_tree(root, NEO, radio='pci14c3,7932', als_calibration='apple/j700-aop-als-cal.bin',
                    trackpad_firmware='apple/tpmtfw-j700.bin')

    def test_neo_keyboard_probe_follows_firmware_admission(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.neo(root)
            self.firmware(root, 'apple/tpmtfw-j700.bin')
            calls, stderr = self.admit(root, NEO)
            self.assertEqual(calls, ['dockchannel-hid'])
            self.assertNotIn(b'trackpad firmware', stderr)
            self.assertIn(b'ALS calibration apple/j700-aop-als-cal.bin missing', stderr)

            (root / 'firmware/apple/tpmtfw-j700.bin').unlink()
            calls, stderr = self.admit(root, NEO)
            self.assertIn(b'trackpad firmware apple/tpmtfw-j700.bin missing', stderr)
            self.assertEqual(calls, ['dockchannel-hid'])

    def test_neo_admits_25g83_26b123_and_stable_bt_firmware_names(self):
        common = (
            'apple/tpmtfw-j700.bin',
            'apple/j700-aop-als-cal.bin',
            'mediatek/mt7932/IZUBA_WIFI_MT7932_patch_mcu_1_2_hdr.bin',
            'mediatek/mt7932/IZUBA_W7932_2.bin',
            'mediatek/mt7932/ppr.bin',
            'mediatek/mt7932/oca2.bin',
            'mediatek/mt7932/wcal.bin',
            'mediatek/mt7932/config-original.bin',
            'mediatek/j700-mt7932-btcal.bin',
            'mediatek/j700-mt7932-bdaddr.bin',
            'mediatek/mt7932/policy/world-XZ.bin',
        )
        bt_sets = (
            (
                'mediatek/MT7932B0_OS_TypeB_0.1.44.0_241001003711.bin',
                'mediatek/MT7932B1_OS_TypeB_0.1.133.0_260128190103.bin',
                'mediatek/MT7932_PTB_IzubaA_0.1.0.0_20251021141303.ptx',
            ),
            (
                'mediatek/MT7932B0_OS_TypeB_0.1.44.0_241001003711.bin',
                'mediatek/MT7932B1_OS_TypeB_2.0.177.0_260706180356.bin',
                'mediatek/MT7932_PTB_IzubaA_0.1.0.0_20251021141303.ptx',
            ),
            (
                'mediatek/mt7932/bt-b0.bin',
                'mediatek/mt7932/bt-b1.bin',
                'mediatek/mt7932/bt-ptb.ptx',
            ),
        )
        for bt_files in bt_sets:
            with self.subTest(bt=bt_files[1]), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                self.neo(root)
                self.firmware(root, *common, *bt_files)
                calls, stderr = self.admit(root, NEO, bluetooth=True)
                self.assertEqual(
                    calls,
                    ['dockchannel-hid', 'aop', 'mt7932-fullmac', 'mt7932_bt_pcie'],
                    stderr,
                )
                (root / 'firmware' / bt_files[1]).unlink()
                calls, stderr = self.admit(root, NEO, bluetooth=True)
                self.assertEqual(calls, ['dockchannel-hid', 'aop'])
                self.assertIn(b'required firmware is missing: mediatek/mt7932/bt-b1.bin', stderr)

    def test_neo_admits_aop_and_radio_once_their_firmware_is_in_place(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.neo(root)
            self.firmware(root, 'apple/tpmtfw-j700.bin', 'apple/j700-aop-als-cal.bin', *MT7932_FIRMWARE)
            calls, stderr = self.admit(root, NEO)
            self.assertEqual(calls, ['dockchannel-hid', 'aop', 'mt7932-fullmac'], stderr)
            calls, stderr = self.admit(root, NEO, bluetooth=True)
            self.assertEqual(calls, ['dockchannel-hid', 'aop', 'mt7932-fullmac', 'mt7932_bt_pcie'], stderr)

            (root / 'firmware' / MT7932_FIRMWARE[0]).unlink()
            calls, stderr = self.admit(root, NEO)
            self.assertEqual(calls, ['dockchannel-hid', 'aop'])
            self.assertIn(b'required firmware is missing: ' + MT7932_FIRMWARE[0].encode(), stderr)

    def test_neo_without_als_calibration_gets_aop_after_root_extraction(self):
        # The speakers, headphone jack and microphone need aop too, so a
        # missing light sensor file holds it back in the initramfs only.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.neo(root)
            self.firmware(root, 'apple/tpmtfw-j700.bin')
            calls, stderr = self.admit(root, NEO)
            self.assertNotIn('aop', calls)
            self.assertIn(b'AOP probe deferred', stderr)
            calls, stderr = self.admit(root, NEO, bluetooth=True)
            self.assertIn('aop', calls)
            self.assertIn(b'ALS calibration apple/j700-aop-als-cal.bin missing; the ambient light sensor stays off', stderr)

    def test_selection_follows_the_device_tree_not_the_board(self):
        # The same board name with a Broadcom radio and an ALS that names no
        # calibration file: aop loads and the MT7932 drivers stay out.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            calls, stderr = self.admit(root, NEO)
            self.assertEqual(calls, ['dockchannel-hid', 'aop'], stderr)
        # An MT7932 behind wifi0 on another board is admitted as on the Neo.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.firmware(root, 'apple/tpmtfw-j413.bin', *MT7932_FIRMWARE)
            calls, stderr = self.admit(root, M2, radio='pci14c3,7932', trackpad_firmware='apple/tpmtfw-j413.bin')
            self.assertEqual(calls, ['dockchannel-hid', 'aop', 'mt7932-fullmac'], stderr)

    def test_other_macs_keep_their_keyboard_driver(self):
        # M2 and later MacBooks use the same driver; desktops only load it.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.firmware(root, 'apple/tpmtfw-j413.bin')
            calls, stderr = self.admit(root, M2, trackpad_firmware='apple/tpmtfw-j413.bin')
            self.assertEqual(calls, ['dockchannel-hid', 'aop'])
            self.assertNotIn(b'trackpad firmware', stderr)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            calls, stderr = self.admit(root, M2, trackpad_firmware='apple/tpmtfw-j413.bin')
            self.assertEqual(calls, ['dockchannel-hid', 'aop'])
            self.assertIn(b'trackpad firmware apple/tpmtfw-j413.bin missing', stderr)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            calls, stderr = self.admit(root, 'apple,j274\0apple,t8103\0', trackpad=False)
            self.assertEqual(calls, ['dockchannel-hid', 'aop'])
            self.assertNotIn(b'trackpad firmware', stderr)

    def test_trackpad_firmware_is_the_one_its_node_names(self):
        # The multi-touch node's firmware-name decides the file, not the board.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.firmware(root, 'apple/tpmtfw-j700.bin')
            calls, stderr = self.admit(root, NEO, trackpad_firmware='apple/tpmtfw-j413.bin')
            self.assertEqual(calls, ['dockchannel-hid', 'aop'])
            self.assertIn(b'trackpad firmware apple/tpmtfw-j413.bin missing', stderr)
            self.assertNotIn(b'tpmtfw-j700', stderr)

            vendor = root / 'firmware/vendor/apple/tpmtfw-j413.bin'
            vendor.parent.mkdir(parents=True)
            vendor.write_bytes(b'fixture')
            calls, stderr = self.admit(root, NEO)
            self.assertNotIn(b'trackpad firmware', stderr)
        # Without the property the driver sends no firmware: nothing to check,
        # even with no trackpad file for the board.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            calls, stderr = self.admit(root, M2)
            self.assertEqual(calls, ['dockchannel-hid', 'aop'])
            self.assertNotIn(b'trackpad firmware', stderr)

    def extract(self, root, esp, cpio_body=None, cmdline=""):
        """Runs the module's extraction script with the ESP mounted at esp."""
        (root / "property").write_bytes(b"5A1E0001-0000-4000-8000-00000000E5B0\0")
        (root / "cmdline").write_text(cmdline + "\n")
        tools = root / "bin"
        tools.mkdir(exist_ok=True)
        cpio_body = cpio_body or ('echo "cpio $*" >> "$AURORA_TEST_CALLS"; mkdir -p vendorfw; '
                                  'cat > vendorfw/.vendorfw.manifest')
        for name, body in (("udevadm", "exit 0"), ("findmnt", f'echo "{esp}"'),
                           ("mount", 'echo "mount $*" >> "$AURORA_TEST_CALLS"; exit 32'),
                           ("cpio", cpio_body)):
            (tools / name).write_text(f"#!/bin/sh\n{body}\n")
            (tools / name).chmod(0o755)
        calls = root / "calls"
        calls.touch()
        env = dict(os.environ, PATH=f'{tools}:{os.environ["PATH"]}', AURORA_TEST_CALLS=str(calls),
                   AURORA_EFI_PROPERTY=str(root / "property"),
                   AURORA_KERNEL_CMDLINE=str(root / "cmdline"),
                   AURORA_FIRMWARE_DESTINATION=str(root / "destination"),
                   AURORA_PARTUUID_ROOT=str(root / "devices"),
                   AURORA_ESP_MOUNT=str(root / "mount"))
        result = subprocess.run(["bash", str(ROOT / "firmware/extract-vendor-firmware.sh")],
                                env=env, capture_output=True)
        return result, calls.read_text().splitlines()

    def test_runtime_retry_reads_the_mounted_esp(self):
        # The installed system has the ESP mounted read-write at /boot, and a
        # second, read-only mount is refused, so the retry reads it in place.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "esp/vendorfw").mkdir(parents=True)
            (root / "esp/vendorfw/firmware.cpio").write_bytes(b"fixture")
            result, calls = self.extract(root, root / "esp")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls, ["cpio --quiet --extract --unconditional --no-absolute-filenames"])
            self.assertEqual((root / "destination/vendorfw/.vendorfw.manifest").read_bytes(), b"fixture")

    def test_chosen_aurora_esp_preferred_and_degenerate_falls_back_to_asahi(self):
        good = b"5A1E0001-0000-4000-8000-00000000E5B0\0"
        for case, aurora_val, asahi_val in (
            ("aurora only", good, None),
            ("asahi only", None, good),
            ("empty aurora", b"", good),
            ("nul aurora", b"\0", good),
            ("leading nul aurora", b"\0" + good, good),
            ("whitespace aurora", b"  \n\0", good),
            ("malformed aurora", b"not-a-uuid\0", good),
        ):
            with self.subTest(case), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "esp/vendorfw").mkdir(parents=True)
                (root / "esp/vendorfw/firmware.cpio").write_bytes(b"fixture")
                chosen = root / "chosen"
                chosen.mkdir()
                if aurora_val is not None:
                    (chosen / "aurora,efi-system-partition").write_bytes(aurora_val)
                if asahi_val is not None:
                    (chosen / "asahi,efi-system-partition").write_bytes(asahi_val)
                (root / "cmdline").write_text("root=fstab\n")
                tools = root / "bin"
                tools.mkdir()
                for name, body in (("udevadm", "exit 0"), ("findmnt", f'echo "{root / "esp"}"'),
                                   ("mount", "exit 32"),
                                   ("cpio", 'mkdir -p vendorfw; cat > vendorfw/.vendorfw.manifest')):
                    (tools / name).write_text(f"#!/bin/sh\n{body}\n")
                    (tools / name).chmod(0o755)
                env = dict(os.environ, PATH=f'{tools}:{os.environ["PATH"]}',
                           AURORA_DEVICE_TREE_CHOSEN=str(chosen),
                           AURORA_KERNEL_CMDLINE=str(root / "cmdline"),
                           AURORA_FIRMWARE_DESTINATION=str(root / "destination"),
                           AURORA_PARTUUID_ROOT=str(root / "devices"),
                           AURORA_ESP_MOUNT=str(root / "mount"))
                env.pop("AURORA_EFI_PROPERTY", None)
                result = subprocess.run(["bash", str(ROOT / "firmware/extract-vendor-firmware.sh")],
                                        env=env, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((root / "destination/vendorfw/.vendorfw.manifest").read_bytes(), b"fixture")

    def test_signed_boot_extracts_only_the_archive_it_binds(self):
        # A signed UKI's command line carries the archive's digest; the ESP is
        # outside the signature, so any other archive is refused before cpio
        # runs, and nothing reaches the firmware search path.
        digest = "sha256:" + hashlib.sha256(b"fixture").hexdigest()
        other = "sha256:" + hashlib.sha256(b"replaced").hexdigest()
        cases = {
            "matching digest": (f"root=fstab aurora.vendorfw={digest} lockdown=integrity", 0),
            "other digest": (f"aurora.vendorfw={other}", 1),
            "no archive trusted": ("aurora.vendorfw=none", 1),
            "malformed digest": ("aurora.vendorfw=sha256:XYZ", 1),
            "empty value": ("quiet aurora.vendorfw= splash", 1),
            "unsigned boot": ("root=fstab", 0),
        }
        for name, (cmdline, status) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "esp/vendorfw").mkdir(parents=True)
                (root / "esp/vendorfw/firmware.cpio").write_bytes(b"fixture")
                result, calls = self.extract(root, root / "esp", cmdline=cmdline)
                destination = root / "destination"
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertFalse((destination / ".vendorfw.cpio").exists(), "the private copy is removed")
                if status == 0:
                    self.assertEqual(len(calls), 1)
                    self.assertEqual((destination / "vendorfw/.vendorfw.manifest").read_bytes(), b"fixture")
                    self.assertTrue((destination / ".vendorfw-extracted").is_file())
                else:
                    self.assertEqual(calls, [])
                    self.assertIn(b"<3>Aurora:", result.stderr)
                    self.assertFalse((destination / "vendorfw").exists())
                    self.assertFalse((destination / ".vendorfw-extracted").exists())

    def test_esp_without_vendor_firmware_is_not_a_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "esp").mkdir()
            result, calls = self.extract(root, root / "esp")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"the ESP has no vendor firmware; admitting peripherals without it", result.stderr)
            self.assertEqual(calls, [])

    def test_partial_extraction_retries_even_after_the_archive_wrote_its_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            esp = root / "esp"
            (esp / "vendorfw").mkdir(parents=True)
            (esp / "vendorfw/firmware.cpio").write_bytes(b"fixture")
            partial = ('echo partial >> "$AURORA_TEST_CALLS"; mkdir -p vendorfw; '
                       'printf manifest > vendorfw/.vendorfw.manifest; exit 17')
            result, calls = self.extract(root, esp, partial)
            self.assertEqual(result.returncode, 17, result.stderr)
            self.assertEqual(calls, ["partial"])
            destination = root / "destination"
            self.assertTrue((destination / "vendorfw/.vendorfw.manifest").is_file())
            self.assertFalse((destination / ".vendorfw-extracted").exists())

            result, calls = self.extract(root, esp)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(calls), 2)
            self.assertEqual((destination / "vendorfw/.vendorfw.manifest").read_bytes(), b"fixture")
            self.assertTrue((destination / ".vendorfw-extracted").is_file())
            # Once complete, the next runtime invocation does not extract again.
            result, calls = self.extract(root, esp, partial)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(calls), 2)

    def load(self, root, mode, extract_status, *, reject_write=False):
        tools = root / "bin"
        tools.mkdir()
        calls = root / "calls"
        compatible = root / "compatible"
        compatible.write_bytes(b"apple,j413\0apple,t8112\0")
        commands = {
            "aurora-extract-vendor-firmware": f'echo extract >> "$AURORA_TEST_CALLS"; exit {extract_status}',
            "aurora-peripheral-admission":
                'echo "admit:$AURORA_ADMIT_BLUETOOTH:$AURORA_FIRMWARE_ROOT" >> "$AURORA_TEST_CALLS"\n'
                f'exec sh "{ROOT / "firmware/aurora-peripheral-firmware.sh"}"',
            "modprobe": 'echo "module:$1" >> "$AURORA_TEST_CALLS"',
        }
        for name, body in commands.items():
            path = tools / name
            path.write_text(f"#!/bin/sh\n{body}\n")
            path.chmod(0o755)
        (root / "system-firmware").mkdir()
        parameter = root / "parameter"
        if reject_write:
            parameter.mkdir()  # Exists, but even root cannot write it as a file.
        else:
            parameter.write_text("old-search-path")
        env = dict(os.environ, PATH=f'{tools}:{os.environ["PATH"]}',
                   AURORA_TEST_CALLS=str(calls), AURORA_DT_ROOT=str(root),
                   AURORA_FIRMWARE_DESTINATION=str(root / "destination"),
                   AURORA_FIRMWARE_FALLBACK=str(root / "fallback"),
                   AURORA_SYSTEM_FIRMWARE=str(root / "system-firmware"),
                   AURORA_FIRMWARE_PARAMETER=str(parameter))
        result = subprocess.run(["bash", str(ROOT / "firmware/load-vendor-firmware.sh"), mode],
                                env=env, capture_output=True)
        return result, calls.read_text().splitlines()

    def test_initrd_defers_extraction_failure_but_admits_keyboard(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result, calls = self.load(root, "initrd", 17)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"the installed system will retry", result.stderr)
            self.assertEqual(calls, ["extract", f"admit:0:{root}/destination/vendorfw",
                                     "module:dockchannel-hid", "module:aop"])
            # The initrd sets the search path itself: there is no kernel parameter.
            self.assertEqual((root / "parameter").read_text(), f"{root}/destination/vendorfw")
            self.assertFalse((root / "fallback").exists())

    def test_initrd_admits_keyboard_when_search_path_write_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            result, calls = self.load(Path(temporary), "initrd", 0, reject_write=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"could not set the firmware search path", result.stderr)
            self.assertIn("module:dockchannel-hid", calls)

    def test_runtime_still_requires_a_writable_search_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            result, calls = self.load(Path(temporary), "runtime", 0, reject_write=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(calls, ["extract"])

    def test_runtime_reports_extraction_failure_after_admitting_keyboard(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result, calls = self.load(root, "runtime", 17)
            self.assertEqual(result.returncode, 17, result.stderr)
            self.assertEqual(calls, ["extract", f"admit:1:{root}/destination/vendorfw",
                                     "module:dockchannel-hid", "module:aop"])
            self.assertEqual((root / "parameter").read_text(), f"{root}/destination/vendorfw")
            self.assertEqual((root / "fallback").resolve(), root / "system-firmware")

    def test_runtime_success_preserves_existing_firmware_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "fallback").mkdir()
            (root / "fallback/owner-marker").write_text("preserve")
            result, calls = self.load(root, "runtime", 0)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls[-3:], ["module:dockchannel-hid", "module:aop", "module:aop_als"])
            self.assertEqual((root / "fallback/owner-marker").read_text(), "preserve")
