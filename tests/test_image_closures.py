import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

spec = importlib.util.spec_from_file_location(
    'image_closures',
    Path(__file__).resolve().parents[1] / 'scripts/image_closures.py',
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

COMMIT = 'a' * 40
P_SIGNED = '/nix/store/' + '1' * 32 + '-glibc'
P_BASE = '/nix/store/' + '2' * 32 + '-aurora-base'
P_TOP = '/nix/store/' + '3' * 32 + '-nixos-system'
H_SIGNED = 'sha256-' + 'A' * 43 + '='
H_BASE = 'sha256-' + 'B' * 43 + '='
H_TOP = 'sha256-' + 'C' * 43 + '='


class ImageClosuresTests(unittest.TestCase):
    def test_topo_sort_splits_trusted_signed_and_orders_unsigned_dependencies_first(self):
        info = {
            P_TOP: {
                'narHash': H_TOP,
                'signatures': ['unknown-key:abc'],
                'references': [P_BASE, P_SIGNED, P_TOP],
            },
            P_BASE: {
                'narHash': H_BASE,
                'signatures': [],
                'references': [P_SIGNED],
            },
            P_SIGNED: {
                'narHash': H_SIGNED,
                'signatures': ['cache.nixos.org-1:sig'],
                'references': [],
            },
        }
        signed, unsigned = module.topo_sort_unsigned(info)
        self.assertEqual(signed, [P_SIGNED])
        self.assertEqual(unsigned, [P_BASE, P_TOP])

    def test_closures_job_invocations_enforces_gcp_group_and_label(self):
        gcp_job = {
            'id': 501, 'run_id': 99, 'run_attempt': 1, 'name': 'closures',
            'status': 'completed', 'conclusion': 'success',
            'runner_group_name': 'aurora-gcp-arm64', 'labels': ['aurora-gcp-arm64'],
        }
        hosted_job = {
            'id': 502, 'run_id': 99, 'run_attempt': 2, 'name': 'closures',
            'status': 'completed', 'conclusion': 'success',
            'runner_group_name': 'GitHub Actions', 'labels': ['ubuntu-24.04-arm'],
        }
        wrong_group = {**gcp_job, 'id': 503, 'runner_group_name': 'Default'}
        uri1 = f'https://github.com/{module.REPOSITORY}/actions/runs/99/attempts/1'
        uri2 = f'https://github.com/{module.REPOSITORY}/actions/runs/99/attempts/2'
        self.assertEqual(
            module.closures_job_invocations(99, use_gcp=True, jobs=[gcp_job, hosted_job, wrong_group]),
            {uri1: 501},
        )
        self.assertEqual(
            module.closures_job_invocations(99, use_gcp=False, jobs=[gcp_job, hosted_job, wrong_group]),
            {uri2: 502},
        )

    def test_import_closures_verifies_gcp_attestation_and_merges_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / 'artifact.zip'
            manifest = {
                'schema': 1, 'commit': COMMIT, 'desktop': 'kde',
                'roots': {'system': P_TOP},
                'signedPaths': [P_SIGNED],
                'unsignedOrder': [P_BASE, P_TOP],
                'narHashes': {P_BASE: H_BASE, P_TOP: H_TOP},
            }
            proof = {'schema': 1, 'commit': COMMIT, 'inputs': [], 'narHashes': {P_BASE: H_BASE}}
            with zipfile.ZipFile(archive, 'w') as zf:
                zf.writestr('closure-manifest.json', json.dumps(manifest))
                zf.writestr('build-import.json', json.dumps(proof))
                zf.writestr('closure-cache/nix-cache-info', 'StoreDir: /nix/store\n')
            digest = 'sha256:' + hashlib.sha256(archive.read_bytes()).hexdigest()
            uri = f'https://github.com/{module.REPOSITORY}/actions/runs/77/attempts/1'

            def fake_api(route, *, paginate=False):
                if route.endswith('/actions/artifacts/88'):
                    return {
                        'id': 88, 'name': 'nixos-kde-closures', 'expired': False,
                        'digest': digest, 'size_in_bytes': archive.stat().st_size,
                        'workflow_run': {'id': 77},
                    }
                if '/jobs?' in route:
                    return [{'jobs': [{
                        'id': 901, 'run_id': 77, 'run_attempt': 1, 'name': 'closures',
                        'status': 'completed', 'conclusion': 'success',
                        'runner_group_name': 'aurora-gcp-arm64', 'labels': ['aurora-gcp-arm64'],
                    }]}]
                raise AssertionError(route)

            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                if cmd[:2] == ['gh', 'api'] and '/zip' in cmd[2]:
                    kwargs['stdout'].write(archive.read_bytes())
                return SimpleNamespace(returncode=0)

            def fake_check_output(cmd, **_kwargs):
                if cmd[:3] == ['gh', 'attestation', 'verify']:
                    self.assertIn('--source-ref', cmd)
                    return json.dumps([{
                        'verificationResult': {'signature': {'certificate': {
                            'runnerEnvironment': 'self-hosted',
                            'runInvocationURI': uri,
                        }}}
                    }])
                if cmd[:2] == ['nix', 'path-info']:
                    return json.dumps({
                        P_BASE: {'narHash': H_BASE},
                        P_TOP: {'narHash': H_TOP},
                    })
                raise AssertionError(cmd)

            out_proof = root / 'merged-proof.json'
            with patch.object(module.subprocess, 'run', side_effect=fake_run), \
                 patch.object(module.subprocess, 'check_output', side_effect=fake_check_output):
                merged = module.import_closures(
                    77, 88, digest, 'kde', use_gcp=True, output_path=out_proof,
                    commit=COMMIT, api=fake_api,
                )

            self.assertEqual(merged['narHashes'], {P_BASE: H_BASE, P_TOP: H_TOP})
            self.assertEqual(merged['closures_import']['job_id'], 901)
            self.assertEqual(merged['closures_import']['runner_environment'], 'self-hosted')
            self.assertTrue(any(c[:4] == ['nix-store', '--realise', '--max-jobs', '0'] for c in calls))
            copy_cmds = [c for c in calls if c[:4] == ['nix', 'copy', '--no-check-sigs', '--no-recursive']]
            self.assertEqual(len(copy_cmds), 1)
            self.assertEqual(copy_cmds[0][-2:], [P_BASE, P_TOP])

    def test_images_build_closures_and_assemble_in_one_hosted_job(self):
        workflow = (module.ROOT / '.github/workflows/images.yml').read_text()
        self.assertNotIn('aurora-gcp-arm64', workflow)
        # One image job: hosted arm64, or Ubicloud arm64 under AURORA_UBICLOUD_IMAGES (main only).
        self.assertEqual(workflow.count("'ubicloud-standard-16-arm' || 'ubuntu-24.04-arm' }}"), 1)
        self.assertEqual(workflow.count('ubuntu-24.04-arm'), 1)
        # No unsigned closure export: it cannot reference the signed paths it omits.
        self.assertNotIn('image_closures.py', workflow)
        self.assertNotIn('  closures:', workflow)
        job = workflow.split('  image:\n', 1)[1]
        importer = job.split('Import this commit', 1)[1].split('      - name:', 1)[0]
        self.assertIn('DESKTOP: ${{ inputs.desktop }}', importer)
        self.assertIn('--image-channel "$IMAGE_CHANNEL" --desktop "$DESKTOP"', importer)
        steps = [job.index(marker) for marker in (
            'scripts/import-build-cache.py --output build-import.json --image-channel',
            'scripts/verify-image-closure.py --proof build-import.json',
            'nix flake check --no-build',
            'bash scripts/build-image',
            'subject-path: out/*-filesystems.tar.zst')]
        self.assertEqual(steps, sorted(steps))

    def test_auto_chain_rollout_is_opt_in_and_guards_edge_runs(self):
        workflow = (module.ROOT / '.github/workflows/auto-chain-rollout.yml').read_text()
        self.assertIn("vars.AUTO_BUILD_IMAGES == 'true'", workflow)
        self.assertIn('Publish current native Nix cache snapshot', workflow)
        self.assertIn('Native Aurora NixOS images', workflow)
        self.assertIn('Attest Edge image proof', workflow)

if __name__ == '__main__':
    unittest.main()
