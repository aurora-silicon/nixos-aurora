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
        self.assertIn(f'--env=LD_LIBRARY_PATH={manager.GL}/aurora/lib/mesa:/app/lib', calls[-1])
        self.assertIn(f'--env=LIBGL_DRIVERS_PATH={manager.GL}/aurora/lib/dri:{manager.GL}/lib/dri', calls[-1])
        self.assertTrue(all('--no-deps' in args and '--no-related' in args
                            for args in calls if args[0] == 'install'))

    def test_preserves_admin_loader_paths(self):
        target = self.root / 'global'
        target.write_text('[Environment]\nLD_LIBRARY_PATH=/custom\nLIBGL_DRIVERS_PATH=/custom/dri\n')
        with patch.object(manager, 'OVERRIDES', target), \
                patch.object(manager.repository, 'validate', return_value=NEW_ICD), \
                patch.object(manager, 'flatpak', return_value='') as flatpak:
            manager.enable(self.root, COMMIT)
        command = flatpak.call_args.args
        self.assertEqual(command[0], 'override')
        self.assertFalse(any(arg.startswith(('--env=LD_LIBRARY_PATH=', '--env=LIBGL_DRIVERS_PATH='))
                             for arg in command))

    def test_override_selects_the_icd_the_payload_ships(self):
        for icd, expected in (
            (OLD_ICD, f'{manager.GL}/vulkan/icd.d/{OLD_ICD}:{manager.GL}/vulkan/icd.d/lvp_icd.aarch64.json'),
            (NEW_ICD, f'{manager.GL}/vulkan/icd.d/{NEW_ICD}:{manager.GL}/vulkan/icd.d/{OLD_ICD}:'
                      f'{manager.GL}/vulkan/icd.d/lvp_icd.aarch64.json'),
        ):
            calls = []
            def flatpak(*args):
                calls.append(args)
                return ''
            with self.subTest(icd=icd):
                with patch.object(manager.repository, 'validate', return_value=icd), \
                        patch.object(manager, 'flatpak', side_effect=flatpak):
                    manager.enable(self.root, COMMIT)
                self.assertIn(f'--env=VK_DRIVER_FILES={expected}', calls[-1])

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

    def write_branch(self, branch, kind):
        import json
        icd_dir = self.root / 'deploy' / branch / 'files/vulkan/icd.d'
        icd_dir.mkdir(parents=True, exist_ok=True)
        for p in icd_dir.glob('*.json'):
            p.unlink()
        if kind == 'aurora-masked':
            (icd_dir / NEW_ICD).write_text(json.dumps(
                {'file_format_version': '1.0.0', 'ICD': {'library_path': 'libvulkan_aurora.so'}}))
            (icd_dir / OLD_ICD).write_text(json.dumps({'comment': 'Masked by GL.aurora'}))
        elif kind == 'aurora-unmasked':
            (icd_dir / NEW_ICD).write_text(json.dumps(
                {'file_format_version': '1.0.0', 'ICD': {'library_path': 'libvulkan_aurora.so'}}))
        elif kind == 'asahi':
            (icd_dir / OLD_ICD).write_text(json.dumps(
                {'file_format_version': '1.0.0', 'ICD': {'library_path': 'libvulkan_asahi.so'}}))

    def test_partial_upgrade_both_orders_yield_one_hardware_icd_across_all_layouts(self):
        import json
        import subprocess
        for failed_branch, updated_branch in (('26.08', '25.08'), ('25.08', '26.08')):
            with self.subTest(failed=failed_branch, updated=updated_branch):
                self.write_branch(updated_branch, 'aurora-masked')
                self.write_branch(failed_branch, 'asahi')
                calls = []
                def flatpak(*args):
                    calls.append(args)
                    if args[0] == 'install' and args[-1].endswith('/' + failed_branch):
                        raise subprocess.CalledProcessError(1, ['flatpak', *args])
                    if args[0] == 'list':
                        return f'{repository.ID}/aarch64/25.08\n{repository.ID}/aarch64/26.08\n'
                    if args[0] == 'info':
                        branch = args[-1].rsplit('/', 1)[1]
                        return str(self.root / 'deploy' / branch) + '\n'
                    return ''
                with patch.object(manager.repository, 'validate', return_value=NEW_ICD), \
                        patch.object(manager, 'flatpak', side_effect=flatpak):
                    with self.assertRaises(subprocess.CalledProcessError):
                        manager.enable(self.root, COMMIT)
                overrides = [args for args in calls if args[0] == 'override']
                self.assertEqual(len(overrides), 1)
                expected_vk = manager.environment(NEW_ICD, masked=True)['VK_DRIVER_FILES']
                self.assertIn(f'--env=VK_DRIVER_FILES={expected_vk}', overrides[0])
                # Verify effective hardware ICDs in all three Flatpak merge layouts:
                # priority-10 GL.aurora overrides matching filenames from GL.default.
                gl_default = {OLD_ICD: {'file_format_version': '1.0.0', 'ICD': {'library_path': 'default_asahi.so'}}}
                def load_branch(branch):
                    d = self.root / 'deploy' / branch / 'files/vulkan/icd.d'
                    return {p.name: json.loads(p.read_text()) for p in d.glob('*.json')}
                def active_hw_icds(merged):
                    selected = [Path(p).name for p in expected_vk.split(':') if not p.endswith('lvp_icd.aarch64.json')]
                    return [name for name in selected if name in merged and 'ICD' in merged[name]]
                # 1. Default GL.aurora + GL.default on upgraded branch -> 1 hw ICD (Borealis)
                self.assertEqual(active_hw_icds({**gl_default, **load_branch(updated_branch)}), [NEW_ICD])
                # 2. Explicit FLATPAK_GL_DRIVERS=aurora on upgraded branch -> 1 hw ICD (Borealis)
                self.assertEqual(active_hw_icds(load_branch(updated_branch)), [NEW_ICD])
                # 3. Un-updated branch (GL.aurora + GL.default) -> 1 hw ICD (old GL.aurora)
                self.assertEqual(active_hw_icds({**gl_default, **load_branch(failed_branch)}), [OLD_ICD])
                # 4. GL.default-only older runtime (e.g. 24.08) -> 1 hw ICD (GL.default)
                self.assertEqual(active_hw_icds(gl_default), [OLD_ICD])

    def test_partial_upgrade_unmasked_mixed_fails_closed(self):
        import subprocess
        self.write_branch('25.08', 'aurora-unmasked')
        self.write_branch('26.08', 'asahi')
        calls = []
        def flatpak(*args):
            calls.append(args)
            if args[0] == 'install' and args[-1].endswith('/26.08'):
                raise subprocess.CalledProcessError(1, ['flatpak', *args])
            if args[0] == 'list':
                return f'{repository.ID}/aarch64/25.08\n{repository.ID}/aarch64/26.08\n'
            if args[0] == 'info':
                branch = args[-1].rsplit('/', 1)[1]
                return str(self.root / 'deploy' / branch) + '\n'
            return ''
        with patch.object(manager.repository, 'validate', return_value=NEW_ICD), \
                patch.object(manager, 'flatpak', side_effect=flatpak):
            with self.assertRaises(subprocess.CalledProcessError):
                manager.enable(self.root, COMMIT)
        self.assertFalse(any(args[0] == 'override' for args in calls))

    def test_partial_upgrade_location_query_failure_writes_no_override(self):
        import subprocess
        self.write_branch('25.08', 'aurora-masked')
        calls = []
        def flatpak(*args):
            calls.append(args)
            if args[0] == 'install' and args[-1].endswith('/26.08'):
                raise subprocess.CalledProcessError(1, ['flatpak', *args])
            if args[0] == 'list':
                return f'{repository.ID}/aarch64/25.08\n{repository.ID}/aarch64/26.08\n'
            if args[0] == 'info':
                if args[-1].endswith('/26.08'):
                    raise subprocess.CalledProcessError(1, ['flatpak', *args])
                return str(self.root / 'deploy' / '25.08') + '\n'
            return ''
        with patch.object(manager.repository, 'validate', return_value=NEW_ICD), \
                patch.object(manager, 'flatpak', side_effect=flatpak):
            with self.assertRaises(subprocess.CalledProcessError):
                manager.enable(self.root, COMMIT)
        self.assertFalse(any(args[0] == 'override' for args in calls))

    def test_failed_install_with_zero_installed_branches_writes_no_override(self):
        import subprocess
        calls = []
        def flatpak(*args):
            calls.append(args)
            if args[0] == 'install':
                raise subprocess.CalledProcessError(1, ['flatpak', *args])
            return ''
        with patch.object(manager.repository, 'validate', return_value=NEW_ICD), \
                patch.object(manager, 'flatpak', side_effect=flatpak):
            with self.assertRaises(subprocess.CalledProcessError):
                manager.enable(self.root, COMMIT)
        self.assertFalse(any(args[0] == 'override' for args in calls))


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
        for env in (manager.environment(OLD_ICD),
                    manager.environment(NEW_ICD, masked=True),
                    manager.environment(NEW_ICD, masked=False)):
            with self.subTest(vk=env['VK_DRIVER_FILES']), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'global'
                path.write_text('[Environment]\n' + '\n'.join(
                    f'{key}={value}' for key, value in env.items()) + '\nOTHER=value\n')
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
