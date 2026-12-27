import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prefetch_sources', ROOT / 'scripts/prefetch-sources.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PrefetchSourcesTests(unittest.TestCase):
    def setUp(self):
        self.archives = module.archives()
        self.pins = json.loads((ROOT / 'sources.json').read_text())

    def test_vendored_helpers_and_patched_nixpkgs_packages_need_no_aurora_archives(self):
        self.assertEqual(module.select_sources(['sep', 'plymouth', 'docker', 'power-profiles-daemon'], self.archives), [])
        self.assertEqual(module.select_sources(['fwupd', 'gnome-control-center'], self.archives), [])
        with self.assertRaisesRegex(ValueError, 'Unknown flake packages: typo'):
            module.select_sources(['typo'], self.archives)

    def test_memory_pager_uses_its_own_platform_pin(self):
        key = 'aurora-memory-pager'
        self.assertEqual(module.select_sources(['memory-pager'], self.archives), [key])
        name, urls, digest = self.archives[key]
        pin = self.pins[key]
        self.assertEqual(name, f'{key}-{pin["commit"]}.tar.gz')
        self.assertEqual(urls[-1], pin['source_url'])
        self.assertEqual(module.lib.sri_from_hex(digest), pin['nix_hash'])

    def test_camera_variants_share_one_pinned_archive(self):
        for packages in (['camera-denoise'], ['camera-denoise-framing'],
                         ['camera-denoise', 'camera-denoise-framing']):
            with self.subTest(packages=packages):
                self.assertEqual(module.select_sources(packages, self.archives), ['camera-denoise'])

    def test_libinput_fetches_its_sources_directly_in_the_overlay(self):
        self.assertEqual(module.select_sources(['libinput'], self.archives), [])

    def test_userpages_and_steam_fetch_only_their_pinned_sources(self):
        self.assertEqual(module.select_sources(['userpages'], self.archives), ['kernel-aurora'])
        self.assertEqual(module.select_sources(['steam'], self.archives), ['aurora-steam-native'])

    def test_speaker_preview_and_upgrade_fetch_distinct_pinned_archives(self):
        self.assertEqual(module.select_sources(['speakerguardd-v2'], self.archives), ['speakerguardd-v2'])
        selected = module.select_sources(['speaker-upgrade'], self.archives)
        self.assertEqual(selected, ['aurora-speaker-upgrade', 'speakerguardd-v2'])
        names = set()
        for key in selected:
            pin = self.pins[key]
            name, urls, digest = self.archives[key]
            self.assertEqual(name, f'{key}-{pin["commit"]}.tar.gz')
            self.assertEqual(urls[0].rsplit('/', 1)[-1], name)
            self.assertEqual(urls[-1], pin['source_url'])
            self.assertEqual(digest, pin['sha256'])
            self.assertEqual(module.lib.sri_from_hex(digest), pin['nix_hash'])
            names.add(name)
        self.assertEqual(len(names), len(selected))

    def test_fex_prefetches_every_gitlink_under_the_exact_fetchurl_names(self):
        keys = module.select_sources(['fex'], self.archives)
        expected = ['fex-emu'] + ['fex-emu/' + name for name in self.pins['fex-emu']['extra_sources']]
        self.assertEqual(keys, sorted(expected))
        pin = self.pins['fex-emu']
        name, urls, digest = self.archives['fex-emu']
        self.assertEqual(name, f'fex-{pin["commit"]}.tar.gz')
        self.assertEqual(urls[-1], pin['source_url'])
        self.assertEqual(urls[0].rsplit('/', 1)[-1], f'fex-emu-{pin["commit"]}.tar.gz')
        self.assertEqual(digest, pin['sha256'])
        for dependency, record in pin['extra_sources'].items():
            name, urls, digest = self.archives['fex-emu/' + dependency]
            self.assertEqual(name, f'{dependency}-{record["commit"]}.tar.gz')
            self.assertEqual(urls[-1], record['source_url'])
            self.assertEqual(digest, record['sha256'])

    def test_companion_sources_expand_without_prefetching_unrelated_archives(self):
        self.assertEqual(module.select_sources(['mil-hwx-compiler'], self.archives),
                         ['mil-hwx-compiler', 'mil-hwx-compiler/gnustep-base'])
        for key in ('mil-hwx-compiler', 'omarchy-ane-tools'):
            self.assertEqual(self.archives[key][1], [self.pins[key]['source_url']])

    def test_aura_prefetches_stage2_and_pinned_stage1_archives(self):
        self.assertEqual(module.select_sources(['aura'], self.archives), ['aura', 'aura/aura-stage1', 'aura/aura-stage1-release'])
        aura = self.pins['aura']
        stage1 = aura['extra_sources']['aura-stage1']
        name, urls, digest = self.archives['aura']
        self.assertEqual(name, f'aura-{aura["commit"]}.tar.gz')
        self.assertEqual(urls[-1], aura['source_url'])
        self.assertEqual(digest, aura['sha256'])
        self.assertEqual(module.lib.sri_from_hex(digest), aura['nix_hash'])
        s1_name, s1_urls, s1_digest = self.archives['aura/aura-stage1']
        self.assertEqual(s1_name, f'aura-stage1-{stage1["commit"]}.tar.gz')
        self.assertEqual(s1_urls, [stage1['source_url']])
        self.assertEqual(s1_digest, stage1['sha256'])
        self.assertEqual(module.lib.sri_from_hex(s1_digest), stage1['nix_hash'])
        rel = aura['extra_sources']['aura-stage1-release']
        r_name, r_urls, r_digest = self.archives['aura/aura-stage1-release']
        self.assertEqual(r_name, rel['archive_file'])
        self.assertEqual(r_urls, [rel['source_url']])
        self.assertEqual(r_digest, rel['sha256'])
        self.assertEqual(module.lib.sri_from_hex(r_digest), rel['nix_hash'])

    def test_proton_build_uses_host_fex_source(self):
        recipe = (ROOT / 'pkgs/proton/fex-wine.nix').read_text()
        self.assertIn('builtins.readFile ../../sources.json)).fex-emu', recipe)
        self.assertIn('inherit (fex) src;', recipe)
        self.assertIn('fex.commit == pin.commit', recipe)
        self.assertNotIn(self.pins['fex-emu']['commit'], recipe)

    def test_proton_vkd3d_uses_root_steam_native_and_fex_vulkan_headers(self):
        recipe = (ROOT / 'pkgs/proton/vkd3d-proton.nix').read_text()
        self.assertIn('builtins.readFile ../../sources.json', recipe)
        self.assertIn('rootPins.aurora-steam-native', recipe)
        self.assertIn('rootPins.fex-emu.extra_sources.Vulkan-Headers', recipe)
        self.assertNotIn(self.pins['aurora-steam-native']['commit'], recipe)
        ntdll = (ROOT / 'pkgs/proton/ntdll.nix').read_text()
        self.assertIn('builtins.readFile ../../sources.json', ntdll)
        self.assertIn('rootPins.aurora-steam-native', ntdll)
        self.assertNotIn(self.pins['aurora-steam-native']['commit'], ntdll)

    def test_proton_prefetches_exact_manifest_archives_and_host_fex(self):
        manifest = json.loads((ROOT / 'pkgs/proton/sources.json').read_text())
        selected = module.select_sources(['proton'], self.archives)
        expected = {'proton/' + key for key in manifest['archives']}
        expected.add('fex-emu')
        expected.add('aurora-steam-native')
        expected.update('fex-emu/' + key for key in self.pins['fex-emu']['extra_sources'])
        self.assertEqual(selected, sorted(expected))
        self.assertEqual({key for key in manifest['archives'] if key.startswith('fex-')},
                         {'fex-fmt', 'fex-xxhash'})
        self.assertEqual(
            {key for key in manifest['archives'] if key.startswith('vkd3d-')},
            {
                'vkd3d-proton',
                'vkd3d-spirv-headers',
                'vkd3d-dxil-spirv',
                'vkd3d-dxil-spirv-headers',
                'vkd3d-dxbc-spirv',
                'vkd3d-dxbc-spirv-headers',
            },
        )
        self.assertIn('llvm-mingw', manifest['archives'])
        for key, record in manifest['archives'].items():
            name, urls, digest = self.archives['proton/' + key]
            self.assertEqual((name, urls), (record['name'], [record['url']]))
            self.assertEqual(module.lib.sri_from_hex(digest), record['hash'])

    def test_valid_fixed_output_skips_the_download(self):
        archive = self.archives['kernel-aurora']
        store = '/nix/store/example-kernel.tar.gz'
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(module.subprocess, 'check_output', return_value=store + '\n') as command, \
                patch.object(module.subprocess, 'run') as validity, \
                patch.object(module.lib, 'download') as download:
            validity.return_value.returncode = 0
            result = module.prefetch('kernel-aurora', archive, temporary, None)
        name, _, digest = archive
        command.assert_called_once_with(
            ['nix-store', '--print-fixed-path', 'sha256', digest, name], text=True,
        )
        self.assertIn('already in the Nix store', result)
        download.assert_not_called()

    def test_import_must_match_the_expected_fixed_output(self):
        archive = self.archives['kernel-aurora']
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(module.subprocess, 'check_output', side_effect=['/nix/store/expected', '/nix/store/actual']), \
                patch.object(module.subprocess, 'run') as validity, \
                patch.object(module.lib, 'download') as download:
            validity.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, 'expected /nix/store/expected, imported /nix/store/actual'):
                module.prefetch('kernel-aurora', archive, temporary, None)
            _, urls, digest = archive
            self.assertEqual(download.call_args.args[0], urls)
            self.assertEqual(download.call_args.kwargs['sha256'], digest)
            self.assertEqual(list(Path(temporary).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
