"""Guardrails for Aurora SDR-safe mpv defaults on NixOS."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'


def parse_mpv_conf(text):
    """Split an mpv.conf into (top_level_options, {profile: options}) dictionaries."""
    top = {}
    profiles = {}
    current = top
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            current = profiles.setdefault(line[1:-1], {})
            continue
        key, sep, value = line.partition('=')
        assert sep == '=', f'unexpected mpv.conf line: {raw!r}'
        current[key.strip()] = value.strip()
    return top, profiles


class MpvDefaultsTests(unittest.TestCase):
    def test_mpv_conf_avoids_sdr_rgba16f_and_async_queues_while_preserving_hdr(self):
        top, profiles = parse_mpv_conf((MODULES / 'mpv.conf').read_text())
        self.assertEqual(top.get('hwdec'), 'auto-safe')
        self.assertEqual(top.get('vulkan-async-compute'), 'no')
        self.assertEqual(top.get('vulkan-async-transfer'), 'no')
        self.assertNotIn('target-colorspace-hint', top)

        self.assertIn('aurora-sdr', profiles)
        sdr = profiles['aurora-sdr']
        self.assertEqual(sdr.get('target-colorspace-hint'), 'no')
        self.assertEqual(sdr.get('profile-restore'), 'copy')
        cond = sdr.get('profile-cond', '')
        self.assertIn('get("video-params/gamma") ~= nil', cond)
        for trc in ('pq', 'hlg', 'scrgb', 'v-log', 's-log1', 's-log2'):
            self.assertIn(f'get("video-params/gamma") ~= "{trc}"', cond)
        self.assertIn('get("video-params/colormatrix") ~= "dolbyvision"', cond)
        self.assertIn('get("video-params/sig-peak", 1) <= 1', cond)
        for prim in ('bt.709', 'bt.601-525', 'bt.601-625'):
            self.assertIn(f'get("video-params/primaries") == "{prim}"', cond)
        non_comment = [l.strip() for l in (MODULES / 'mpv.conf').read_text().splitlines()
                       if l.strip() and not l.strip().startswith('#')]
        self.assertEqual(non_comment[-1], '[default]')
        self.assertNotIn('target-colorspace-hint', cond)

    def test_default_and_hardware_modules_wire_etc_mpv_conf(self):
        expected = 'environment.etc."mpv/mpv.conf".text = lib.mkDefault (builtins.readFile ./mpv.conf);'
        for name in ('video.nix', 'hardware.nix'):
            with self.subTest(module=name):
                self.assertIn(expected, (MODULES / name).read_text())

    def test_mpv_parses_config_without_warnings(self):
        mpv = shutil.which('mpv')
        if not mpv:
            self.skipTest('mpv not installed')
        res = subprocess.run(
            [mpv, '--no-config', f'--include={MODULES / "mpv.conf"}', '--show-profile=aurora-sdr'],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(res.stderr, '')
        self.assertIn('Profile aurora-sdr:', res.stdout)
        self.assertIn('target-colorspace-hint=no', res.stdout)


if __name__ == '__main__':
    unittest.main()
