# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('user_gl', ROOT / 'flatpak-gl/user-gl.py')
gl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gl)


class UserDefaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.system = root / 'system'
        self.user = root / 'global'
        self.state = root / '.aurora-gl-defaults'
        self.system.write_text(
            '[Context]\nfilesystems=host;\n[Environment]\nUNRELATED=1\n'
            f'LD_LIBRARY_PATH={gl.PRIORITY}\n'
            f'LIBGL_DRIVERS_PATH={gl.GL}/aurora/lib/dri:{gl.GL}/lib/dri\n'
            f'__EGL_VENDOR_LIBRARY_FILENAMES={gl.GL}/glvnd/egl_vendor.d/50_mesa.json\n'
            f'VK_DRIVER_FILES={gl.GL}/vulkan/icd.d/aurora_icd.aarch64.json\n')

    def override(self, args, check):
        self.assertTrue(check)
        self.assertEqual(args[:3], ['flatpak', 'override', '--user'])
        with self.user.open('a') as stream:
            stream.write('[Environment]\n')
            for opt in args[3:]:
                self.assertTrue(opt.startswith('--env='))
                stream.write(opt[6:] + '\n')

    def start(self):
        with patch.object(gl.subprocess, 'run', side_effect=self.override):
            gl.sync(self.user, self.state, self.system)

    def test_upgrade_mirrors_fedora_fallbacks_and_removes_them_on_stop(self):
        self.start()
        old = gl.environment(self.user.read_text())
        defaults = self.system.read_text()
        for key, suffix in {
            '__EGL_VENDOR_LIBRARY_FILENAMES': ':/usr/lib64/GL/glvnd/egl_vendor.d/50_mesa.json',
            'VK_DRIVER_FILES': (':/usr/lib64/GL/vulkan/icd.d/lvp_icd.aarch64.json'
                                ':/usr/lib64/GL/vulkan/icd.d/lvp_icd.x86_64.json'),
            'LIBGL_DRIVERS_PATH': ':/usr/lib64/GL/lib/dri',
        }.items():
            defaults = defaults.replace(old[key], old[key] + suffix)
        # Migrate the intermediate AArch64-only Fedora defaults as well.
        arm_only = defaults.replace(':/usr/lib64/GL/vulkan/icd.d/lvp_icd.x86_64.json', '')
        arm_only = arm_only.replace(':/usr/lib64/GL/lib/dri', '')
        self.system.write_text(arm_only)
        self.start()
        self.assertEqual(gl.environment(self.user.read_text()), gl.environment(arm_only))
        self.system.write_text(defaults)
        self.start()
        self.start()
        self.assertEqual(gl.environment(self.user.read_text()), gl.environment(defaults))
        self.assertEqual(gl.environment(self.state_as_environment()), gl.environment(defaults))
        self.assertEqual(len(self.user.read_text().splitlines()), len(gl.KEYS) + 1)
        gl.sync(self.user, self.state, None)
        self.assertFalse(self.user.exists())
        self.assertFalse(self.state.exists())

    def test_fedora_paths_are_specific_to_each_setting(self):
        self.system.write_text(
            f'[Environment]\nLD_LIBRARY_PATH={gl.PRIORITY}\n'
            'VK_DRIVER_FILES=/usr/lib64/GL/glvnd/egl_vendor.d/50_mesa.json\n'
            '__EGL_VENDOR_LIBRARY_FILENAMES=/usr/lib64/GL/default/custom.json\n'
            'LIBGL_DRIVERS_PATH=/usr/lib64/GL/other\n')
        self.start()
        self.assertEqual(gl.environment(self.user.read_text()), {'LD_LIBRARY_PATH': gl.PRIORITY})

    def test_mirror_only_graphics_and_clean_stale_session(self):
        self.start()
        self.start()
        self.assertEqual(set(gl.environment(self.user.read_text())), set(gl.KEYS))
        self.assertEqual(len(self.user.read_text().splitlines()), 5)
        self.system.unlink()
        self.start()
        self.assertFalse(self.user.exists())
        self.assertFalse(self.state.exists())

    def test_local_settings_unsets_and_edits_survive(self):
        original = ('[Context]\nunset-environment=VK_DRIVER_FILES;\n'
                    '[Environment]\nLD_LIBRARY_PATH=/app/custom\nOTHER=keep\n')
        self.user.write_text(original)
        self.start()
        self.assertEqual(set(gl.environment(self.state_as_environment())),
                         {'LIBGL_DRIVERS_PATH', '__EGL_VENDOR_LIBRARY_FILENAMES'})
        self.user.write_text(self.user.read_text().replace(gl.GL + '/aurora/lib/dri', '/edited'))
        gl.sync(self.user, self.state, None)
        self.assertTrue(self.user.read_text().startswith(original))
        self.assertIn('LIBGL_DRIVERS_PATH=/edited:', self.user.read_text())
        self.assertNotIn('__EGL_VENDOR_LIBRARY_FILENAMES=', self.user.read_text())

    def state_as_environment(self):
        return '[Environment]\n' + self.state.read_text()

    def test_disabled_custom_or_symlinked_configuration(self):
        self.user.symlink_to(self.system)
        self.start()
        self.assertFalse(self.state.exists())
        self.user.unlink()
        self.system.write_text('[Environment]\nLD_LIBRARY_PATH=/custom\n')
        self.start()
        self.assertFalse(self.user.exists())
