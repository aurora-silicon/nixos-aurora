"""The NixOS Edge channel ref (aurora-distributions docs/edge-train.md)."""
import importlib.util
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import edgelib  # noqa: E402
import updatelib  # noqa: E402


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


channels = module('edge_cache_channels', 'scripts/cache-channels.py')
follow = module('edge_follow_channel', 'scripts/follow-channel.py')
image_proof = module('edge_image_proof', 'scripts/edge-image-proof.py')
COMMIT = 'b' * 40
LINUX = {'repository': 'aurora-silicon/linux', 'branch': 'aurora-edge', 'revision': '1' * 40, 'tree': '2' * 40}
MESA = {'repository': 'aurora-silicon/mesa', 'branch': 'aurora-edge', 'revision': '3' * 40, 'tree': '4' * 40}


class GateTests(unittest.TestCase):
    def record(self, commit=COMMIT, pair=None, version=1):
        result = {
            'schema_version': version, 'release': 'alpha.4',
            'distributions': {'nixos': {'repository': 'aurora-silicon/nixos-aurora', 'snapshot': commit}},
        }
        if pair is None:
            result['pair'] = {'linux': LINUX, 'mesa': MESA}
        elif pair is not False:
            result['pair'] = pair
        return result

    def sources(self, linux='1' * 40, mesa='3' * 40):
        return {'kernel-aurora-edge': {'commit': linux, 'repository': 'https://github.com/aurora-silicon/linux'},
                'mesa-aurora-edge': {'commit': mesa, 'repository': 'https://github.com/aurora-silicon/mesa'}}

    def test_channel_edge_is_a_ref_like_the_others(self):
        self.assertEqual(channels.REFS['edge'], 'channel-edge')
        updatelib.record_channel(updatelib.empty_channels('aurora-silicon/nixos-aurora'), 'edge', {'commit': COMMIT})

    def test_only_the_adopted_train_commit_with_the_train_pair_moves_channel_edge(self):
        for version in (1, 2, 3):
            with self.subTest(version=version):
                edgelib.edge_gate(self.record(version=version), COMMIT, self.sources())
                with self.assertRaisesRegex(ValueError, 'pair'):
                    edgelib.edge_gate(self.record(version=version), COMMIT, self.sources(mesa='5' * 40))
        cases = (
            ('future schema', self.record(version=4), self.sources(), 'adopted Edge train'),
            ('boolean schema', self.record(version=True), self.sources(), 'adopted Edge train'),
            ('wrong repo', {'schema_version': 3, 'distributions': {'nixos': {
                'repository': 'other/nixos-aurora', 'snapshot': COMMIT}}}, self.sources(), 'adopted Edge train'),
            ('wrong commit', self.record('c' * 40), self.sources(), 'adopted Edge train'),
            ('missing record', None, self.sources(), 'adopted Edge train'),
            ('mismatched pair', self.record(), self.sources(mesa='5' * 40), 'pair'),
            ('missing edge pins', self.record(), {}, 'Edge Linux/Mesa pins'),
            ('missing one edge pin', self.record(),
             {'kernel-aurora-edge': {'commit': '1' * 40}}, 'Edge Linux/Mesa pins'),
            ('short commit edge pin', self.record(),
             self.sources(linux='1' * 12), 'Edge Linux/Mesa pins'),
            ('missing train pair fails closed even with empty sources',
             self.record(pair=False), {}, 'valid Linux/Mesa pair'),
            ('empty train pair fails closed even with empty sources',
             self.record(pair={'linux': {}, 'mesa': {}}), {}, 'valid Linux/Mesa pair'),
            ('missing train mesa revision fails closed',
             self.record(pair={'linux': LINUX, 'mesa': {}}), self.sources(), 'valid Linux/Mesa pair'),
            ('non-hex train revision fails closed',
             self.record(pair={'linux': {**LINUX, 'revision': 'not-a-sha'}, 'mesa': MESA}),
             self.sources(linux='not-a-sha'), 'valid Linux/Mesa pair'),
        )
        for label, record, sources, message in cases:
            with self.subTest(case=label), self.assertRaisesRegex(ValueError, message):
                edgelib.edge_gate(record, COMMIT, sources)


class FollowTests(unittest.TestCase):
    def test_an_edge_image_follows_channel_edge(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'flake.nix').write_text(f'{{ inputs.aurora.url = "github:aurora-silicon/nixos-aurora/{COMMIT}"; }}\n')
            (directory / 'flake.lock').write_text(json.dumps({'root': 'root', 'nodes': {
                'root': {'inputs': {'aurora': 'aurora'}},
                'aurora': {'locked': {'type': 'github', 'owner': 'aurora-silicon', 'repo': 'nixos-aurora',
                                      'rev': COMMIT}}}}))
            follow.follow(directory, COMMIT, 'edge')
            self.assertIn('github:aurora-silicon/nixos-aurora/channel-edge', (directory / 'flake.nix').read_text())
            self.assertIn('Aurora edge channel', (directory / 'README').read_text())


class WorkflowTests(unittest.TestCase):
    def test_deploy_keeps_edge_gate_and_images_publish_attested_proof(self):
        deploy = (ROOT / '.github/workflows/deploy-cache.yml').read_text()
        self.assertIn('advance-edge:', deploy)
        self.assertIn("options: [auto, 'true', 'false']", deploy)
        self.assertIn('default: auto', deploy)
        self.assertIn('site/installer/edge-train.json', deploy)
        images = (ROOT / '.github/workflows/images.yml').read_text()
        self.assertIn('options: [testing, stable, pinned, edge]', images)
        self.assertIn('subject-path: out/*-filesystems.tar.zst', images)
        self.assertIn('subject-path: out/*-installer/edge-image-proof.json', images)
        self.assertEqual(images.count('out/*-installer/edge-image-proof.json'), 2)


class ImageProofTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.system = '/nix/store/' + 'a' * 32 + '-nixos-system-aurora'
        self.kernel = '/nix/store/' + 'b' * 32 + '-linux-aurora'
        self.mesa = '/nix/store/' + 'c' * 32 + '-mesa'
        self.drivers = '/nix/store/' + 'd' * 32 + '-graphics-drivers'
        self.expected = {'system': self.system, 'kernel': self.kernel, 'mesa': self.mesa}
        self.closure = set(self.expected.values()) | {self.drivers}
        self.sources = {
            key: {'repository': 'https://github.com/' + source['repository'],
                  'commit': source['revision'], 'tree': source['tree'], 'branch': branch}
            for key, source, branch in (
                ('kernel-aurora-edge', LINUX, 'main'), ('mesa-aurora-edge', MESA, 'aurora-wip'))
        }
        grub_path = '/kernels/' + Path(self.kernel).name + '-Image'
        self.write('/boot/grub/grub.cfg', f'  linux {grub_path} init={self.system}/init quiet\n')
        self.boot = self.write('/boot' + grub_path, 'kernel bytes')
        self.write(self.kernel + '/Image', 'kernel bytes')
        self.write(self.kernel + '/aurora-source-commit', LINUX['revision'] + '\n')
        self.link(self.system + '/kernel', self.kernel + '/Image')
        self.link('/nix/var/nix/profiles/system-1-link', self.system)
        self.link('/nix/var/nix/profiles/system', 'system-1-link')
        self.write(self.mesa + '/.aurora-mesa-commit', MESA['revision'] + '\n')
        self.write(self.mesa + '/lib/libvulkan_asahi.so', 'mesa bytes')
        self.link(self.drivers + '/lib/libvulkan_asahi.so', self.mesa + '/lib/libvulkan_asahi.so')
        self.write(self.drivers + '/share/vulkan/icd.d/asahi_icd.aarch64.json',
                   json.dumps({'ICD': {'library_path': self.mesa + '/lib/libvulkan_asahi.so'}}))
        self.write(self.system + '/etc/tmpfiles.d/graphics-driver.conf',
                   f"'L+' '/run/opengl-driver' '-' '-' '-' '-' {self.drivers}\n")
        self.write('/etc/nixos/machine.nix', '{ aurora.edge.enable = true; }')
        self.write('/etc/nixos/flake.nix', f'{{ inputs.aurora.url = "{edgelib.FEED}"; }}')
        github = {'type': 'github', 'owner': 'aurora-silicon', 'repo': 'nixos-aurora'}
        self.write('/etc/nixos/flake.lock', json.dumps({'root': 'root', 'nodes': {
            'root': {'inputs': {'aurora': 'aurora'}},
            'aurora': {'original': {**github, 'ref': 'channel-edge'}, 'locked': {**github, 'rev': COMMIT}},
        }}))

    def write(self, name, contents):
        path = self.root / name.lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
        return path

    def link(self, name, target):
        path = self.root / name.lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        path.symlink_to(target)

    def prove(self):
        return image_proof.proof(self.root, self.system, 'nixos-gnome', COMMIT, self.expected,
                                 self.closure, self.sources)

    def test_proof_records_exact_closure_packages_and_installed_file_digests(self):
        record = self.prove()
        self.assertEqual(record, {
            'schema': 2, 'distribution': 'nixos', 'profile': 'nixos-gnome', 'channel': 'edge',
            'snapshot': COMMIT, 'feed': edgelib.FEED,
            'packaged_sources': {'linux': {**LINUX, 'branch': 'main'}, 'mesa': {**MESA, 'branch': 'aurora-wip'}},
            'packages': {'kernel': self.kernel, 'mesa': self.mesa},
            'files': {'kernelImageSHA256': 'sha256:' + hashlib.sha256(b'kernel bytes').hexdigest(),
                      'mesaDsoSHA256': 'sha256:' + hashlib.sha256(b'mesa bytes').hexdigest()},
        })

    def test_rejects_matching_mesa_bytes_from_another_store_package(self):
        other = '/nix/store/' + 'e' * 32 + '-mesa'
        self.closure.add(other)
        self.write(other + '/lib/libvulkan_asahi.so', 'mesa bytes')
        self.link(self.drivers + '/lib/libvulkan_asahi.so', other + '/lib/libvulkan_asahi.so')
        with self.assertRaisesRegex(ValueError, 'graphics driver tree does not use'):
            self.prove()

    def test_accepts_the_boot_drive_path_nixos_grub_writes(self):
        name = Path(self.kernel).name + '-Image'
        self.write('/boot/grub/grub.cfg', (
            'menuentry "NixOS - Default" --class nixos --unrestricted {\n'
            'search --no-floppy --fs-uuid --set=drive1 --hint="${aurora_disk}," 4C33-0B4D\n'
            f'  linux ($drive1)//kernels/{name} init={self.system}/init quiet\n'
            '  initrd ($drive1)//kernels/initrd\n}\n'))
        record = self.prove()
        self.assertEqual(record['files']['kernelImageSHA256'],
                         'sha256:' + hashlib.sha256(b'kernel bytes').hexdigest())

    def test_accepts_the_boot_drive_aurora_harden_grub_sets(self):
        name = Path(self.kernel).name + '-Image'
        self.write('/boot/grub/grub.cfg', (
            'menuentry "NixOS - Default" --class nixos --unrestricted {\n'
            'set drive1="$aurora_boot"\n'
            f'  linux ($drive1)//kernels/{name} init={self.system}/init quiet\n'
            '  initrd ($drive1)//kernels/initrd\n}\n'))
        record = self.prove()
        self.assertEqual(record['files']['kernelImageSHA256'],
                         'sha256:' + hashlib.sha256(b'kernel bytes').hexdigest())

    def test_rejects_a_drive_no_search_sets_or_another_kernel_on_it(self):
        name = Path(self.kernel).name + '-Image'
        for config in (f'  linux ($drive2)//kernels/{name} init={self.system}/init\n',
                       'set drive1="$aurora_esp"\n'
                       f'  linux ($drive1)//kernels/{name} init={self.system}/init\n',
                       'set drive1="$aurora_boot"\n'
                       f'  linux ($drive2)//kernels/{name} init={self.system}/init\n',
                       'search --fs-uuid --set=drive1 4C33-0B4D\n'
                       f'  linux ($drive1)//kernels/other-Image init={self.system}/init\n'):
            with self.subTest(config=config):
                self.write('/boot/grub/grub.cfg', config)
                with self.assertRaisesRegex(ValueError, 'GRUB does not boot the Edge generation'):
                    self.prove()

    def test_rejects_a_replaced_boot_kernel(self):
        self.boot.write_text('other bytes')
        with self.assertRaisesRegex(ValueError, 'kernel copied to /boot'):
            self.prove()

    def test_rejects_a_manifest_loading_another_vulkan_driver(self):
        self.write(self.drivers + '/share/vulkan/icd.d/asahi_icd.aarch64.json',
                   json.dumps({'ICD': {'library_path': '/usr/lib/libvulkan_asahi.so'}}))
        with self.assertRaisesRegex(ValueError, 'Vulkan manifest'):
            self.prove()

    def use_renamed_mesa(self):
        for path in (self.mesa + '/lib/libvulkan_asahi.so', self.drivers + '/lib/libvulkan_asahi.so',
                     self.drivers + '/share/vulkan/icd.d/asahi_icd.aarch64.json'):
            (self.root / path.lstrip('/')).unlink()
        self.write(self.mesa + '/lib/libvulkan_aurora.so', 'mesa bytes')
        self.link(self.drivers + '/lib/libvulkan_aurora.so', self.mesa + '/lib/libvulkan_aurora.so')
        self.write(self.drivers + '/share/vulkan/icd.d/aurora_icd.aarch64.json',
                   json.dumps({'ICD': {'library_path': self.mesa + '/lib/libvulkan_aurora.so'}}))

    def test_proof_accepts_the_renamed_mesa_driver(self):
        self.use_renamed_mesa()
        self.assertEqual(self.prove()['files']['mesaDsoSHA256'],
                         'sha256:' + hashlib.sha256(b'mesa bytes').hexdigest())

    def test_renamed_driver_needs_its_own_manifest(self):
        self.use_renamed_mesa()
        (self.root / (self.drivers + '/share/vulkan/icd.d/aurora_icd.aarch64.json').lstrip('/')).unlink()
        self.write(self.drivers + '/share/vulkan/icd.d/asahi_icd.aarch64.json',
                   json.dumps({'ICD': {'library_path': self.mesa + '/lib/libvulkan_aurora.so'}}))
        with self.assertRaisesRegex(ValueError, 'Vulkan manifest'):
            self.prove()

    def test_rejects_an_edge_package_outside_the_system_closure(self):
        self.closure.remove(self.mesa)
        with self.assertRaisesRegex(ValueError, 'system closure'):
            self.prove()

    def test_rejects_the_wrong_installed_channel(self):
        self.write('/etc/nixos/flake.nix', f'{{ inputs.aurora.url = "{edgelib.FEED}-other"; }}')
        with self.assertRaisesRegex(ValueError, 'installed configuration does not follow Edge'):
            self.prove()


if __name__ == '__main__':
    unittest.main()
