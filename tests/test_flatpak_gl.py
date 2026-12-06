import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

manager = load('gl_manager', ROOT / 'flatpak-gl/manage.py')
repository = manager.repository
COMMIT = '1' * 40
OLD_ICD = 'asahi_icd.aarch64.json'
NEW_ICD = 'aurora_icd.aarch64.json'


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_validation_precedes_every_host_mutation(self):
        with patch.object(manager.repository, 'validate', side_effect=ValueError('stale')):
            with patch.object(manager, 'flatpak') as flatpak:
                with self.assertRaises(ValueError):
                    manager.enable(self.root, COMMIT)
                flatpak.assert_not_called()

    def test_both_branches_are_installed_and_pinned_before_overrides(self):
        calls = []
        def flatpak(*args):
            calls.append(args)
            return ''
        with patch.object(manager.repository, 'validate'), patch.object(manager, 'flatpak', side_effect=flatpak):
            manager.enable(self.root, COMMIT)
        self.assertEqual([args[-1] for args in calls if args[0] == 'pin'],
                         [f'runtime/{repository.ID}/aarch64/{branch}' for branch in repository.supported_branches()])
        self.assertEqual(calls[-1][0], 'override')
        self.assertTrue(all('--no-deps' in args and '--no-related' in args
                            for args in calls if args[0] == 'install'))

    def test_override_selects_the_icd_the_payload_ships(self):
        for icd in (OLD_ICD, NEW_ICD):
            calls = []
            def flatpak(*args):
                calls.append(args)
                return ''
            with self.subTest(icd=icd):
                with patch.object(manager.repository, 'validate', return_value=icd), \
                        patch.object(manager, 'flatpak', side_effect=flatpak):
                    manager.enable(self.root, COMMIT)
                self.assertIn(f'--env=VK_DRIVER_FILES={manager.GL}/vulkan/icd.d/{icd}:'
                              f'{manager.GL}/vulkan/icd.d/lvp_icd.aarch64.json', calls[-1])

    def test_a_host_without_remotes_adds_ours(self):
        # A fresh install has no remotes; flatpak then prints one empty line.
        for listing, action in (('\n', 'remote-add'), ('aurora-gl\tfile:///old\n\n', 'remote-modify')):
            calls = []
            def flatpak(*args):
                calls.append(args)
                return listing if args[0] == 'remotes' else ''
            with self.subTest(listing=listing):
                with patch.object(manager.repository, 'validate'), patch.object(manager, 'flatpak', side_effect=flatpak):
                    manager.enable(self.root, COMMIT)
                self.assertEqual([args[0] for args in calls][:2], ['remotes', action])


class CleanupTests(unittest.TestCase):
    def test_an_administrators_replacement_remote_keeps_its_runtimes(self):
        calls = []
        def flatpak(*args):
            calls.append(args)
            return 'aurora-gl\thttps://admin.example/repo\n'
        with patch.object(manager, 'remove_owned_overrides'), patch.object(manager, 'flatpak', side_effect=flatpak):
            manager.disable('/nix/store/our-repository')
        self.assertEqual(calls, [('remotes', '--columns=name,url')])

    def test_an_administrators_managed_override_symlink_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'managed'
            target.write_text('[Environment]\n' + '\n'.join(f'{key}={value}' for key, value in manager.environment(OLD_ICD).items()) + '\n')
            path = Path(directory) / 'global'
            path.symlink_to(target)
            manager.remove_owned_overrides(path)
            self.assertTrue(path.is_symlink())
            self.assertIn('VK_DRIVER_FILES=', target.read_text())

    def test_removing_owned_keys_preserves_admin_values_and_other_groups(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'global'
            path.write_text('[Context]\nshared=network;\n[Environment]\n'
                            + '\n'.join(f'{key}={value}' for key, value in manager.environment(OLD_ICD).items()
                                        if key != 'VK_DRIVER_FILES')
                            + '\nVK_DRIVER_FILES=/admin/driver.json\nOTHER=value\n')
            manager.remove_owned_overrides(path)
            self.assertEqual(path.read_text(), '[Context]\nshared=network;\n[Environment]\n'
                             'VK_DRIVER_FILES=/admin/driver.json\nOTHER=value\n')
            manager.remove_owned_overrides(path)
            self.assertTrue(path.exists())

    def test_overrides_from_either_mesa_naming_are_removed(self):
        for icd in (OLD_ICD, NEW_ICD):
            with self.subTest(icd=icd), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'global'
                path.write_text('[Environment]\n' + '\n'.join(
                    f'{key}={value}' for key, value in manager.environment(icd).items()) + '\nOTHER=value\n')
                manager.remove_owned_overrides(path)
                self.assertEqual(path.read_text(), '[Environment]\nOTHER=value\n')

    def test_an_empty_override_is_removed_and_cleanup_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'global'
            path.write_text('[Environment]\n' + '\n'.join(f'{key}={value}' for key, value in manager.environment(OLD_ICD).items()) + '\n')
            manager.remove_owned_overrides(path)
            self.assertFalse(path.exists())
            manager.remove_owned_overrides(path)


if __name__ == '__main__':
    unittest.main()
