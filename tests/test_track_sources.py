import datetime
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('track_sources', ROOT / 'scripts/track-sources.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
NEW = 'c' * 40
TODAY = datetime.date(2026, 10, 23)
ARCHIVE = {'source_url': 'https://example.invalid/new.tar.gz', 'archive_root': 'new',
           'sha256': 'e' * 64, 'nix_hash': 'sha256-' + 'A' * 43 + '=', 'tree_verified': True}


class PairedSourceTests(unittest.TestCase):
    def test_aura_update_preserves_identical_stage1_source(self):
        source = {'commit': 'a' * 40, 'sha256': 'b' * 64}
        nested = {'extra_sources': {'aura-stage1': source}}
        for pair in ({**source, **nested}, {**nested, **source}):
            text = json.dumps({'aura': pair}, indent=2) + '\n'
            pins = json.loads(text)
            pins['aura'].update(commit='c' * 40, sha256='d' * 64)
            updated = module.tl.edit_pins_text(text, pins)
            self.assertEqual(updated, json.dumps(pins, indent=2) + '\n')
            self.assertEqual(json.loads(updated)['aura']['extra_sources']['aura-stage1'], source)


class NixPinTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ('kernel', 'locks'):
            shutil.copytree(ROOT / name, self.root / name)
        for name in ('overlay.nix', 'mesa.nix', 'sources.json'):
            shutil.copyfile(ROOT / name, self.root / name)
        self.pins = json.loads((ROOT / 'sources.json').read_text())

    def archive(self, files):
        path = self.root / 'source.tar.gz'
        with tarfile.open(path, 'w:gz') as tar:
            for name, data in files.items():
                info = tarfile.TarInfo('aura-x/' + name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return str(path)

    def item(self, key, **extra):
        return {'key': key, 'old': self.pins[key]['commit'], 'new': NEW,
                'previous_version': self.pins[key].get('version'), **extra}

    def kernel_files(self):
        return [(self.root / name).read_bytes() for name in ('sources.json', 'kernel/provenance.json', 'kernel/config')]

    def kernel_update(self, apfs, error=None):
        build = Path(self.archive({'config': b'CONFIG_MODULES=y\n'})).rename(self.root / 'build')
        payload = {'payload_release': '7.9.0-aurora2', 'payload_url': 'https://example.org/kernel.tar.xz',
                   'payload_sha256': hashlib.sha256(build.read_bytes()).hexdigest()}
        source = self.archive({} if apfs is None else {'.github/kernel-dist/apfs.json': json.dumps(apfs).encode()})
        item = self.kernel_item = self.item('kernel-aurora', version='7.9.0', version_changed=True, payload=payload,
                                            archive_path=source)
        with patch.object(module.lib, 'download', side_effect=error or (lambda urls, path, **_: shutil.copyfile(build, path))):
            return item, module.update_recipe(self.root, item, TODAY)

    def test_apfs_moves_to_the_commit_the_shared_kernel_was_built_with(self):
        with patch.object(module.tl, 'prepare_source', return_value=ARCHIVE):
            item, notes = self.kernel_update({'commit': 'd' * 40, 'sha256': ARCHIVE['sha256']})
            pin = module.tl.load_pins(self.root)['apfs']
            self.assertEqual((pin['commit'], pin['sha256'], pin['nix_hash']),
                             ('d' * 40, ARCHIVE['sha256'], ARCHIVE['nix_hash']))
            self.assertTrue(any('apfs' in note for note in notes))
            self.assertFalse(item.get('needs_review'))

    def assert_record_is_refused(self, record):
        before = self.kernel_files()
        with patch.object(module.tl, 'prepare_source', return_value=ARCHIVE | {'tree_verified': False}) as prepare:
            with self.assertRaisesRegex(ValueError, 'apfs'):
                self.kernel_update(record)
        self.assertEqual(self.kernel_files(), before)
        self.assertNotIn('needs_review', self.kernel_item)
        return prepare

    def test_a_kernel_record_with_another_apfs_checksum_changes_nothing(self):
        for commit in ('f' * 40, self.pins['apfs']['commit']):
            with self.subTest(commit):
                self.assert_record_is_refused({'commit': commit, 'sha256': '0' * 64})

    def test_a_malformed_kernel_record_stops_before_the_apfs_download(self):
        good = {'commit': 'f' * 40, 'sha256': ARCHIVE['sha256']}
        for record in (None, [], {'commit': good['commit']}, good | {'commit': 'main'}, good | {'commit': 7},
                       good | {'sha256': 'e' * 63}, good | {'sha256': None}):
            with self.subTest(record=record):
                self.assert_record_is_refused(record).assert_not_called()

    def test_a_failed_kernel_configuration_keeps_the_apfs_pin(self):
        before = self.kernel_files()
        with patch.object(module.tl, 'prepare_source', return_value=ARCHIVE), self.assertRaises(OSError):
            self.kernel_update({'commit': 'd' * 40, 'sha256': ARCHIVE['sha256']}, error=OSError('no network'))
        self.assertEqual(self.kernel_files(), before)

    def test_apfs_archive_without_a_verified_tree_needs_review(self):
        with patch.object(module.tl, 'prepare_source', return_value=ARCHIVE | {'tree_verified': False}):
            item, _ = self.kernel_update({'commit': 'd' * 40, 'sha256': ARCHIVE['sha256']})
        self.assertEqual(item['needs_review'], ['apfs: archive tree mismatch'])

    def test_kernel_follows_the_shared_build_and_its_configuration(self):
        recipes = {name: (self.root / name).read_text() for name in ('overlay.nix', 'mesa.nix')}
        with patch.object(module.tl, 'write_pins') as write:
            item, notes = self.kernel_update(self.pins['apfs'])
        write.assert_not_called()
        self.assertEqual((self.root / 'kernel/config').read_text(), 'CONFIG_MODULES=y\n')
        provenance = json.loads((self.root / 'kernel/provenance.json').read_text())
        self.assertEqual(provenance['kernel_commit'], NEW)
        self.assertEqual(provenance['config_upstream']['kernel_commit'], NEW)
        self.assertEqual(provenance['config_upstream']['release'], 'dist-7.9.0-aurora2')
        self.assertEqual(provenance['config_upstream']['config_sha256'],
                         hashlib.sha256(b'CONFIG_MODULES=y\n').hexdigest())
        self.assertTrue(notes)
        for name, original in recipes.items():
            self.assertEqual((self.root / name).read_text(), original)
        self.assertFalse(item.get('needs_review'))

    def test_aura_lock_is_taken_from_the_archive_and_git_dependency_changes_need_review(self):
        current = (ROOT / 'locks/aura.Cargo.lock').read_text()
        item = self.item('aura', archive_path=self.archive({'rust/Cargo.lock': current.encode()}))
        self.assertEqual(module.update_recipe(self.root, item, TODAY), [])
        changed = current + '\n[[package]]\nname = "x"\nsource = "git+https://example.org/x?rev=1#1"\n'
        item = self.item('aura', archive_path=self.archive({'rust/Cargo.lock': changed.encode()}))
        module.update_recipe(self.root, item, TODAY)
        self.assertEqual((self.root / 'locks/aura.Cargo.lock').read_text(), changed)
        self.assertTrue(item.get('needs_review'))

    def test_a_release_label_is_dropped_when_aura_moves(self):
        # The planner also tests checkouts whose live pin has no release tag.
        pins = json.loads((self.root / 'sources.json').read_text())
        pins['aura']['release_tag'] = '1.0.0b1'
        (self.root / 'sources.json').write_text(json.dumps(pins, indent=2) + '\n')
        recipe = (self.root / 'overlay.nix').read_text()
        current = (ROOT / 'locks/aura.Cargo.lock').read_text().encode()
        item = self.item('aura', archive_path=self.archive({'rust/Cargo.lock': current}))
        module.update_recipe(self.root, item, TODAY)
        updated = json.loads((self.root / 'sources.json').read_text())
        self.assertNotIn('release_tag', updated['aura'])
        del pins['aura']['release_tag']
        self.assertEqual(updated, pins)
        self.assertEqual((self.root / 'overlay.nix').read_text(), recipe)
        text = (self.root / 'sources.json').read_text()
        module.update_recipe(self.root, item, TODAY)
        self.assertEqual((self.root / 'sources.json').read_text(), text)

    def test_mesa_version_change_needs_no_recipe_edit(self):
        original = (self.root / 'mesa.nix').read_text()
        item = self.item('mesa-aurora', version='26.9.0', version_changed=True)
        notes = module.update_recipe(self.root, item, TODAY)
        self.assertEqual((self.root / 'mesa.nix').read_text(), original)
        self.assertTrue(notes)
        self.assertFalse(item.get('needs_review'))

    def test_mesa_ci_includes_both_runtime_graphics_payloads(self):
        selected = module.ci_inputs(['kernel', 'mesa'])['checks.yml']['packages'].split()
        self.assertEqual(set(selected), {'kernel', 'mesa', 'fex-mesa', 'flatpak-gl', 'rusticl', 'lavapipe', 'graphics'})
        self.assertEqual(module.ci_inputs(['aura']), {'checks.yml': {'packages': 'aura'}})

    def fex_update(self):
        pins = json.loads((self.root / 'sources.json').read_text())
        item = self.item('fex-emu')
        pins['fex-emu']['commit'] = NEW
        (self.root / 'sources.json').write_text(json.dumps(pins, indent=2) + '\n')
        extras = pins['fex-emu']['extra_sources']
        modules = ''.join(f'[submodule "{name}"]\npath = {pin["path"]}\nurl = {pin["repository"]}\n'
                          for name, pin in extras.items())
        item['archive_path'] = self.archive({'.gitmodules': modules.encode()})
        tree = {'tree': [{'path': pin['path'], 'sha': pin['commit'], 'mode': '160000', 'type': 'commit'}
                         for pin in extras.values()]}
        return item, tree

    def test_fex_parent_pin_can_be_written_before_the_nested_sources(self):
        pins = json.loads((self.root / 'sources.json').read_text())
        pins['fex-emu'].update(commit=NEW, nix_hash='sha256-' + 'A' * 43 + '=')
        module.tl.write_pins(self.root, pins)
        self.assertEqual(json.loads((self.root / 'sources.json').read_text()), pins)

    def test_fex_changed_gitlink_refreshes_archive_identity_and_parent_marker(self):
        item, tree = self.fex_update()
        old = self.pins['fex-emu']['extra_sources']['cpp-optparse']
        next(entry for entry in tree['tree'] if entry['path'] == old['path'])['sha'] = 'd' * 40
        with patch.object(module.lib, 'gh_api', return_value=tree), \
             patch.object(module.tl, 'prepare_source', return_value=ARCHIVE) as prepare:
            notes = module.update_recipe(self.root, item, TODAY)
        updated = json.loads((self.root / 'sources.json').read_text())['fex-emu']
        self.assertEqual(updated['submodules_commit'], NEW)
        self.assertEqual(updated['extra_sources']['cpp-optparse']['commit'], 'd' * 40)
        self.assertEqual(updated['extra_sources']['cpp-optparse']['sha256'], ARCHIVE['sha256'])
        self.assertEqual(updated['extra_sources']['cpp-optparse']['path'], old['path'])
        self.assertEqual(prepare.call_count, 1)
        self.assertTrue(notes)
        self.assertFalse(item.get('needs_review'))

    def test_unverifiable_fex_gitlinks_leave_a_stale_marker_and_require_review(self):
        item, tree = self.fex_update()
        tree['truncated'] = True
        with patch.object(module.lib, 'gh_api', return_value=tree):
            module.update_recipe(self.root, item, TODAY)
        updated = json.loads((self.root / 'sources.json').read_text())['fex-emu']
        self.assertNotEqual(updated['submodules_commit'], updated['commit'])
        self.assertIn('truncated', item['needs_review'][0])

    def test_a_fex_gitlink_without_a_commit_requires_review(self):
        item, tree = self.fex_update()
        tree['tree'][0]['sha'] = None
        with patch.object(module.lib, 'gh_api', return_value=tree):
            module.update_recipe(self.root, item, TODAY)
        self.assertIn('expected a full commit SHA', item['needs_review'][0])

    def test_speakerguardd_v2_and_speaker_upgrade_track_lock_and_ci(self):
        current = (ROOT / 'locks/speakerguardd-v2.Cargo.lock').read_text()
        item = self.item('speakerguardd-v2', archive_path=self.archive({'Cargo.lock': current.encode()}))
        self.assertEqual(module.update_recipe(self.root, item, TODAY), [])
        changed = current + '\n[[package]]\nname = "y"\nversion = "0.1.0"\n'
        item = self.item('speakerguardd-v2', archive_path=self.archive({'Cargo.lock': changed.encode()}))
        notes = module.update_recipe(self.root, item, TODAY)
        self.assertEqual((self.root / 'locks/speakerguardd-v2.Cargo.lock').read_text(), changed)
        self.assertTrue(notes)
        self.assertFalse(item.get('needs_review'))
        upgrade = self.item('aurora-speaker-upgrade')
        self.assertEqual(module.update_recipe(self.root, upgrade, TODAY), [])
        self.assertEqual(
            module.ci_inputs(['speakerguardd-v2', 'speaker-upgrade']),
            {'checks.yml': {'packages': 'speaker-upgrade speakerguardd-v2'}},
        )
        tracking = json.loads((ROOT / 'tracking.json').read_text())
        self.assertEqual(tracking['sources']['speakerguardd-v2']['merge'], 'manual')
        self.assertEqual(tracking['sources']['aurora-speaker-upgrade']['merge'], 'manual')

    def test_tracked_sources_are_pinned_with_sri_hashes(self):
        tracking = json.loads((ROOT / 'tracking.json').read_text())
        for key in tracking['sources']:
            pin = self.pins[key]
            self.assertEqual(module.lib.sri_from_hex(pin['sha256']), pin['nix_hash'])

    def test_tracker_takes_the_newest_released_kernel_and_no_test_build(self):
        tags = {'release-7.3.0-aurora9': 'a', 'release-7.3.0-aurora10': 'b', '7.4.0-aurora6': 'd', 'release-7.3.9': 'e'}

        def api(route, paginate=False):
            if paginate:
                self.assertTrue(route.endswith('/tags/dist-release-'), route)
                return [[{'ref': f'refs/tags/dist-{name}', 'object': {'sha': sha * 40}} for name, sha in tags.items()]]
            if '/releases/tags/' in route:
                name = f"kernel-dist-{route.rsplit('dist-release-', 1)[1]}.tar.xz"
                return {'assets': [{'name': name, 'digest': 'sha256:' + 'e' * 64, 'browser_download_url': name}]}
            return {'sha': route.rsplit('/', 1)[1], 'commit': {'committer': {'date': 'now'}, 'message': 'subject'}}

        self.assertEqual(module.tl.published_kernel('x/linux', api=api)['payload']['payload_release'], '7.3.0-aurora10')
        tags['release-7.4.0-aurora1'] = 'f'
        self.assertEqual(module.tl.published_kernel('x/linux', api=api)['sha'], 'f' * 40)

    def test_a_person_decides_about_every_new_kernel(self):
        kernels = [entry for entry in module.tl.load_tracking(ROOT)['sources'].values() if entry.get('published')]
        self.assertEqual([entry['merge'] for entry in kernels], ['manual'])


if __name__ == '__main__':
    unittest.main()
