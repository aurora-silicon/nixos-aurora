"""Render-only Apple GPU udev rule in modules/platform.nix."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'


class GpuRenderOnlyUdevTests(unittest.TestCase):
    def test_mutter_leaves_the_render_only_gpu_card_alone(self):
        rules = [
            line for line in (MODULES / '62-aurora-gpu-render-only.rules').read_text().splitlines()
            if line and not line.startswith('#')
        ]
        self.assertEqual(rules, [
            'SUBSYSTEM=="drm", KERNEL=="card[0-9]*", '
            'DRIVERS=="aurora|aurora-g15|aurora-g16|aurora-g18|drm_aurora", '
            'TAG+="mutter-device-ignore"',
        ])
        platform = (MODULES / 'platform.nix').read_text()
        self.assertIn('destination = "/lib/udev/rules.d/62-aurora-gpu-render-only.rules";', platform)
        self.assertIn('text = builtins.readFile ./62-aurora-gpu-render-only.rules;', platform)


if __name__ == '__main__':
    unittest.main()
