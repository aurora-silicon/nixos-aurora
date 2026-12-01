"""The NixOS Edge channel ref (aurora-distributions docs/edge-train.md)."""
import importlib.util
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
COMMIT = 'b' * 40
LINUX = {'repository': 'aurora-silicon/linux', 'branch': 'aurora-edge', 'revision': '1' * 40, 'tree': '2' * 40}
MESA = {'repository': 'aurora-silicon/mesa', 'branch': 'aurora-edge', 'revision': '3' * 40, 'tree': '4' * 40}


class GateTests(unittest.TestCase):
    def record(self, commit=COMMIT, pair=None):
        result = {
            'schema_version': 1, 'release': 'alpha.4',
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
        edgelib.edge_gate(self.record(), COMMIT, self.sources())
        cases = (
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
    def test_deploys_know_edge_and_images_hold_edge_until_packages_land(self):
        deploy = (ROOT / '.github/workflows/deploy-cache.yml').read_text()
        self.assertIn('advance-edge:', deploy)
        self.assertIn("options: [auto, 'true', 'false']", deploy)
        self.assertIn('default: auto', deploy)
        self.assertIn('site/installer/edge-train.json', deploy)
        images = (ROOT / '.github/workflows/images.yml').read_text()
        self.assertIn('options: [testing, stable, pinned]', images)
        self.assertNotIn('options: [testing, stable, edge', images)


if __name__ == '__main__':
    unittest.main()
