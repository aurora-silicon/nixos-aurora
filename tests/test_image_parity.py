import gzip
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('image_parity', ROOT / 'scripts/check-parity.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
COMMIT = '1' * 40


def cpio(name, content=b'module'):
    filename = name.encode() + b'\0'
    fields = [0, 0o100644, 0, 0, 1, 0, len(content), 0, 0, 0, 0, len(filename), 0]
    header = b'070701' + ''.join(f'{field:08x}' for field in fields).encode() + filename
    return header + b'\0' * (-len(header) % 4) + content + b'\0' * (-len(content) % 4)


class ImageParityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.system = '/nix/store/system'
        self.metadata = {
            'schema': 1, 'mesaCommit': COMMIT, 'kernelCommit': COMMIT, 'audioCommit': COMMIT, 'ucmCommit': COMMIT,
            **{name: '/nix/store/' + name for name in ('kernel', 'mesa', 'alsaUtils', 'audio', 'ucm', 'fexMesa', 'flatpakGL', 'avdFirmware')},
            'defaults': {key: True for key in ('skipLockedControls', 'initrdSequencer', 'malcontentSignal', 'flatpakGL', 'fexMesa')},
        }
        for key, file in (('kernel', 'aurora-source-commit'), ('mesa', '.aurora-mesa-commit'),
                          ('audio', '.aurora-audio-commit'), ('ucm', '.aurora-ucm-commit'),
                          ('fexMesa', '.aurora-mesa-commit'), ('flatpakGL', 'aurora-mesa-commit.25.08'),
                          ('flatpakGL', 'aurora-mesa-commit.26.08')):
            self.write(self.metadata[key] + '/' + file, COMMIT + '\n')
        for arch in ('lib64', 'lib'):
            self.write(f'/nix/store/fexMesa/usr/{arch}/libvulkan_asahi.so', b'ELF')
        self.write('/nix/store/alsaUtils/bin/alsactl', b'ELF')
        self.write('/nix/store/ucm/share/alsa/ucm2/conf.d/aop_audio/3chan/HiFi.conf',
                   'Include.arraymic.File "/conf.d/aop_audio/ArrayMic.conf"\n')
        self.write('/nix/store/ucm/share/alsa/ucm2/conf.d/aop_audio/ArrayMic.conf',
                   'Include.micjack.File "/conf.d/aop_audio/MicJack.conf"\n')
        self.write('/nix/store/ucm/share/alsa/ucm2/conf.d/aop_audio/MicJack.conf',
                   'True.SectionDevice."Mic".Value.JackControl "Internal Mic Jack"\n')
        for branch in ('25.08', '26.08'):
            self.write('/nix/store/flatpakGL/refs/heads/runtime/org.freedesktop.Platform.GL.aurora/aarch64/' + branch, 'ostree-commit')
        for variant in ('v2-t0', 'v3-t0', 'v3-t1', 'v3-t2', 'v4-t0', 'v5-t0', 'v5-t1', 'v5-t2'):
            self.write(f'/nix/store/avdFirmware/lib/firmware/apple/avd-fw-{variant}.bin', b'firmware')
        self.write_initrd(module.INITRD_MODULES)
        self.save_metadata()

    def write(self, path, data):
        p = self.root / path.lstrip('/')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        return p

    def write_initrd(self, modules, tools=module.INSTALL_ID_TOOLS):
        self.write(self.system + '/initrd', b''.join(cpio(f'lib/modules/7.3.0/kernel/{name}.ko.zst') for name in modules)
                   + b''.join(cpio(f'nix/store/package/bin/{tool}') for tool in tools)
                   + cpio('TRAILER!!!', b''))

    def save_metadata(self):
        self.write(self.system + '/etc/aurora/parity.json', json.dumps(self.metadata))

    def check(self):
        module.check(module.basics.Root(self.root, self.system))

    def test_complete_root_and_compressed_initrd_are_accepted(self):
        self.check()
        data = (self.root / self.system.lstrip('/') / 'initrd').read_bytes()
        self.write(self.system + '/initrd', gzip.compress(data, mtime=0))
        self.check()

    def test_fex_mesa_driver_under_either_name(self):
        for arch in ('lib64', 'lib'):
            (self.root / f'nix/store/fexMesa/usr/{arch}/libvulkan_asahi.so').rename(
                self.root / f'nix/store/fexMesa/usr/{arch}/libvulkan_aurora.so')
        self.check()
        (self.root / 'nix/store/fexMesa/usr/lib/libvulkan_aurora.so').unlink()
        with self.assertRaisesRegex(ValueError, 'FEX Mesa lib is missing'):
            self.check()

    def test_t6040_firmware_must_be_installed(self):
        (self.root / 'nix/store/avdFirmware/lib/firmware/apple/avd-fw-v5-t2.bin').unlink()
        with self.assertRaisesRegex(ValueError, 'AVD firmware v5-t2 is missing'):
            self.check()

    def test_v3_t2_firmware_must_be_installed(self):
        (self.root / 'nix/store/avdFirmware/lib/firmware/apple/avd-fw-v3-t2.bin').unlink()
        with self.assertRaisesRegex(ValueError, 'AVD firmware v3-t2 is missing'):
            self.check()

    def test_image_with_stale_graphics_is_rejected(self):
        self.write('/nix/store/fexMesa/.aurora-mesa-commit', '2' * 40)
        with self.assertRaisesRegex(ValueError, 'stale image payload'):
            self.check()

    def test_unidentified_kernel_source_is_not_accepted_as_verified(self):
        self.metadata['kernelCommit'] = None
        self.write('/nix/store/kernel/aurora-source-commit', 'unknown\n')
        self.save_metadata()
        with self.assertRaisesRegex(ValueError, 'kernel/aurora-source-commit'):
            self.check()

    def test_the_patched_alsa_utility_must_be_installed(self):
        (self.root / 'nix/store/alsaUtils/bin/alsactl').unlink()
        with self.assertRaisesRegex(ValueError, 'patched ALSA utilities are missing'):
            self.check()

    def test_an_outer_stamp_cannot_replace_an_absent_runtime(self):
        (self.root / 'nix/store/flatpakGL/refs/heads/runtime/org.freedesktop.Platform.GL.aurora/aarch64/26.08').unlink()
        with self.assertRaisesRegex(ValueError, '26.08 is missing'):
            self.check()

    def test_per_install_id_tools_must_be_in_the_actual_initrd(self):
        for missing in ('aurora-initrd-root', 'aurora-initrd-root.sh', 'tune2fs', 'e2fsck', 'btrfstune', 'find', 'rm'):
            with self.subTest(missing=missing):
                self.write_initrd(module.INITRD_MODULES, [t for t in module.INSTALL_ID_TOOLS if t != missing])
                with self.assertRaisesRegex(ValueError, f'does not carry {missing}$'):
                    self.check()

    def test_the_sequencer_must_be_in_the_actual_initrd(self):
        self.write(self.system + '/initrd', cpio('lib/modules/kernel/snd-pcm.ko') + cpio('TRAILER!!!', b''))
        with self.assertRaisesRegex(ValueError, 'does not carry snd-seq'):
            self.check()

    def test_every_external_display_phy_must_be_in_the_actual_initrd(self):
        # The M4 mini's external DCP gave up on its DPTX PHY at the deferred
        # probe timeout while that PHY was only on the root.
        for phy in ('phy-apple-dptx', 'atc-t6050-dp', 'phy-apple-t6040-usb2'):
            with self.subTest(phy=phy):
                self.write_initrd(name for name in module.INITRD_MODULES if name != phy)
                with self.assertRaisesRegex(ValueError, f'does not carry {phy}$'):
                    self.check()

    def test_the_display_chain_must_be_in_the_actual_initrd(self):
        self.write_initrd(name for name in module.INITRD_MODULES if name not in ('appledrm', 'apple-pmp'))
        with self.assertRaisesRegex(ValueError, 'does not carry apple-pmp, appledrm$'):
            self.check()

    def test_display_audio_dma_must_be_in_the_actual_initrd(self):
        self.write_initrd(name for name in module.INITRD_MODULES if name != 'apple-admac')
        with self.assertRaisesRegex(ValueError, 'does not carry apple-admac$'):
            self.check()
        splash = (ROOT / 'modules/boot-splash.nix').read_text()
        self.assertIn('*-display-admac', splash)
        self.assertIn('*-dcp-iboot', splash)

    def test_initrd_module_files_may_spell_dashes_as_underscores(self):
        self.write_initrd(name.replace('-', '_') for name in module.INITRD_MODULES)
        self.check()

    def test_a_ucm_stamp_cannot_replace_the_actual_lid_jack_profile(self):
        self.write('/nix/store/ucm/share/alsa/ucm2/conf.d/aop_audio/3chan/HiFi.conf', '# old profiles\n')
        with self.assertRaisesRegex(ValueError, 'microphone lid jack'):
            self.check()

    def test_missing_or_disabled_defaults_are_rejected(self):
        for change in ('missing', 'disabled'):
            with self.subTest(change=change):
                self.metadata['defaults']['flatpakGL'] = False
                if change == 'missing':
                    del self.metadata['defaults']['flatpakGL']
                self.save_metadata()
                with self.assertRaisesRegex(ValueError, 'every Aurora parity default'):
                    self.check()

    def test_truncated_cpio_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'truncated initrd'):
            list(module.cpio_names(io.BytesIO(cpio('module')[:-2])))

    def test_host_mesa_ships_vulkan_device_select_layer(self):
        text = (ROOT / 'mesa.nix').read_text()
        self.assertIn('${lib.optionalString (!guest) "-Dvulkan-layers=device-select"}', text)
        self.assertIn('share/vulkan/implicit_layer.d/VkLayer_MESA_device_select.json', text)
        self.assertIn('libVkLayer_MESA_device_select.so', text)


if __name__ == '__main__':
    unittest.main()
