from pathlib import Path
import json
import subprocess
import tempfile
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import cache_inputs as module


class NativeCacheInputsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.metadata = {
            'head_sha': 'a' * 40, 'head_branch': 'main', 'conclusion': 'success',
            'head_repository': {'full_name': module.REPOSITORY}, 'event': 'push',
            'path': '.github/workflows/checks.yml',
        }

    def test_native_build_requires_successful_merged_main_and_our_workflow(self):
        module.validate_build(self.metadata, lambda _: True)
        for key, bad in [('head_branch', 'feature'), ('conclusion', 'failure'),
                         ('event', 'pull_request'), ('path', '.github/workflows/other.yml'),
                         ('head_sha', 'short'), ('head_repository', {'full_name': 'other/fork'})]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                module.validate_build({**self.metadata, key: bad}, lambda _: True)
        with self.assertRaises(ValueError):
            module.validate_build(self.metadata, lambda _: False)

    def test_derivation_and_every_output_must_match_the_current_flake(self):
        expected = {'drvPath': '/nix/store/current.drv', 'outputs': ['out', 'dev']}
        record = [{'drvPath': expected['drvPath'], 'outputs': {'out': 'out', 'dev': 'dev'}}]
        self.assertTrue(module.current_build(record, expected))
        self.assertFalse(module.current_build(record, {**expected, 'drvPath': 'old.drv'}))
        self.assertFalse(module.current_build(record, {**expected, 'outputs': ['out']}))
        self.assertFalse(module.current_build(record * 2, expected))

    def test_manual_branch_build_requires_merged_source(self):
        manual = {**self.metadata, 'head_branch': 'update/kernel', 'event': 'workflow_dispatch'}
        module.validate_build(manual, lambda _: True)
        with self.assertRaises(ValueError):
            module.validate_build(manual, lambda _: False)
        with self.assertRaises(ValueError):
            module.validate_build({**manual, 'head_repository': {'full_name': 'other/fork'}}, lambda _: True)

    def archive(self, name, mode=0o100600):
        archive = self.root / 'input.zip'
        with zipfile.ZipFile(archive, 'w') as stream:
            entry = zipfile.ZipInfo(name)
            entry.external_attr = mode << 16
            stream.writestr(entry, b'fixture')
        return archive

    def test_zip_rejects_traversal_absolute_paths_symlinks_and_unexpected_files(self):
        for name, mode in [('cache/../../escape', 0o100600), ('/escape', 0o100600),
                           ('cache/link', 0o120777), ('unrelated.txt', 0o100600),
                           ('cache\\escape', 0o100600)]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                module.unpack(self.archive(name, mode), self.root / 'unpacked')
        self.assertFalse((self.root / 'unpacked').exists())

    def test_graphics_generation_evidence_is_accepted_and_nothing_else_beside_it(self):
        for name in ['graphics-generation/', 'graphics-generation/switch.txt',
                     'graphics-generation/layer.sha256']:
            with self.subTest(name=name):
                mode = 0o040755 if name.endswith('/') else 0o100644
                with patch.object(module.shutil, 'disk_usage') as usage:
                    usage.return_value.free = 64 * 1024**3
                    module.unpack(self.archive(name, mode), self.root / name.replace('/', '_'))
        for name in ['graphics-generation/run.sh', 'graphics-generation/nested/a.txt',
                     'graphics-generation-other/a.txt']:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Unexpected cache artifact path'):
                module.unpack(self.archive(name), self.root / 'rejected')

    def test_zip_rejects_duplicate_members_and_insufficient_peak_space(self):
        archive = self.archive('cache/nix-cache-info')
        with patch.object(module.shutil, 'disk_usage') as usage:
            usage.return_value.free = 10 * 1024**3
            with self.assertRaisesRegex(ValueError, 'Insufficient space'):
                module.unpack(archive, self.root / 'unpacked')
        with zipfile.ZipFile(archive, 'a') as stream:
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                stream.writestr('cache/nix-cache-info', b'duplicate')
        with self.assertRaisesRegex(ValueError, 'Unsafe cache artifact'):
            module.unpack(archive, self.root / 'unpacked')

    def test_cache_transport_collision_is_never_silently_overwritten(self):
        a, b = self.root / 'input.nar.zst', self.root / 'output.nar.zst'
        a.write_bytes(b'one')
        module.merge_file(a, b)
        module.merge_file(a, b)
        a.write_bytes(b'two')
        with self.assertRaisesRegex(ValueError, 'Conflicting cache transport'):
            module.merge_file(a, b)
        self.assertEqual(b.read_bytes(), b'one')

    def test_only_verified_signature_sets_can_differ_between_duplicate_metadata(self):
        a, b = self.root / 'input.narinfo', self.root / 'output.narinfo'
        a.write_text('StorePath: /nix/store/current\nNarHash: hash\nSig: signer:first\n')
        module.merge_file(a, b)
        a.write_text(a.read_text().replace('signer:first', 'signer:second'))
        module.merge_file(a, b)
        a.write_text(a.read_text().replace('NarHash: hash', 'NarHash: other'))
        with self.assertRaisesRegex(ValueError, 'Conflicting cache identity'):
            module.merge_file(a, b)

    def test_previous_metadata_cannot_claim_another_store_path_or_ambiguous_identity(self):
        p = self.root / ('a' * 32 + '.narinfo')
        p.write_text('StorePath: /nix/store/' + 'a' * 32 + '-fixture\n')
        self.assertEqual(module.store_paths(self.root), {'/nix/store/' + 'a' * 32 + '-fixture'})
        p.write_text(p.read_text().replace('a' * 32, 'b' * 32))
        with self.assertRaisesRegex(ValueError, 'does not match'):
            module.store_paths(self.root)
        p.write_text(('StorePath: /nix/store/' + 'a' * 32 + '-fixture\n') * 2)
        with self.assertRaises(ValueError):
            module.store_paths(self.root)

    def test_artifact_digest_and_attestation_failures_stop_before_extraction(self):
        artifact = {'id': 1, 'expired': False, 'size_in_bytes': 16, 'digest': 'sha256:expected'}
        for digest, provenance_error in [('wrong', None), ('expected', RuntimeError('bad attestation'))]:
            with self.subTest(digest=digest), \
                 patch.object(module.shutil, 'disk_usage') as usage, \
                 patch.object(module.subprocess, 'run'), \
                 patch.object(module, 'digest', return_value=digest), \
                 patch.object(module, 'verify_attestation', side_effect=provenance_error) as attest, \
                 patch.object(module, 'unpack') as unpack:
                usage.return_value.free = 64 * 1024**3
                with self.assertRaises((ValueError, RuntimeError)):
                    with module.authenticated_artifact(artifact, 'a' * 40, parent=self.root):
                        self.fail('untrusted artifact was yielded')
                unpack.assert_not_called()
                if digest == 'wrong':
                    attest.assert_not_called()
                else:
                    attest.assert_called_once()

    def test_matching_derivation_with_an_incomplete_verified_cache_is_rejected(self):
        path = '/nix/store/' + 'a' * 32 + '-fixture'
        cache = self.root / 'cache'
        cache.mkdir()
        expected = {'drvPath': '/nix/store/current.drv', 'outputs': [path]}
        import json
        (self.root / 'build.json').write_text(json.dumps([
            {'drvPath': expected['drvPath'], 'outputs': {'out': path}}]))
        with patch.object(module.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'omits a declared output'):
                module.verified_cache(self.root, expected)
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ['nix', 'store', 'verify'])
        self.assertEqual(command[command.index('--store') + 1], cache.as_uri())
        self.assertTrue({'--all', '--no-trust'}.issubset(command))
        self.assertTrue(run.call_args.kwargs['check'])

    def test_collect_skips_already_published_dependencies_and_avoids_rebuild_conflict(self):
        from contextlib import contextmanager
        import importlib.util

        scripts = Path(__file__).resolve().parents[1] / 'scripts'

        def load(name, filename):
            spec = importlib.util.spec_from_file_location(name, scripts / filename)
            loaded = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(loaded)
            return loaded

        collector = load('collect_cache_inputs_test', 'collect-cache-inputs.py')
        publication = load('prepare_cache_publication_test', 'prepare-cache-publication.py')

        dep_hash = 'a' * 32
        new_hash = 'b' * 32
        dep_path = f'/nix/store/{dep_hash}-steam-fhsenv-rootfs'
        new_path = f'/nix/store/{new_hash}-steam'
        base = 'https://github.com/aurora-silicon/nixos-aurora/releases/download/cache-testing-previous'

        previous = self.root / 'previous'
        previous.mkdir()
        (previous / 'nix-cache-info').write_text('StoreDir: /nix/store\n')
        (previous / f'{dep_hash}.narinfo').write_text(
            f'StorePath: {dep_path}\nURL: {base}/prevdep.nar.zst\n'
            'Compression: zstd\nFileHash: sha256:prevfile\nFileSize: 12\n'
            'NarHash: sha256:prevnar\nNarSize: 100\nReferences: \nSig: test:prev-sig\n')

        unpacked = self.root / 'unpacked'
        cache = unpacked / 'cache'
        (cache / 'nar').mkdir(parents=True)
        (cache / 'nix-cache-info').write_text('StoreDir: /nix/store\n')
        (cache / 'nar/rebuiltdep.nar.zst').write_bytes(b'non-deterministic rebuild')
        (cache / 'nar/newpkg.nar.zst').write_bytes(b'new steam wrapper')
        # Rebuilt dependency has a different NarHash/NarSize than previous.
        (cache / f'{dep_hash}.narinfo').write_text(
            f'StorePath: {dep_path}\nURL: nar/rebuiltdep.nar.zst\n'
            'Compression: zstd\nFileHash: sha256:rebuiltfile\nFileSize: 25\n'
            'NarHash: sha256:rebuiltnar\nNarSize: 200\nReferences: \n')
        (cache / f'{new_hash}.narinfo').write_text(
            f'StorePath: {new_path}\nURL: nar/newpkg.nar.zst\n'
            'Compression: zstd\nFileHash: sha256:newfile\nFileSize: 17\n'
            f'NarHash: sha256:newnar\nNarSize: 50\nReferences: {dep_hash}-steam-fhsenv-rootfs\n')

        expected = {'steam': {'drvPath': '/nix/store/steam.drv', 'outputs': [new_path]}}
        artifact = {'id': 42, 'name': 'nix-steam-closure', 'expired': False, 'digest': 'sha256:art'}
        build = [{'drvPath': '/nix/store/steam.drv', 'outputs': {'out': new_path}}]

        @contextmanager
        def fake_artifact(*_args, **_kwargs):
            yield unpacked

        def fake_gh(route):
            if route.endswith('/actions/runs/99'):
                return self.metadata
            if route.endswith('/actions/runs/99/artifacts?per_page=100'):
                return {'total_count': 1, 'artifacts': [artifact]}
            raise AssertionError('unexpected route: ' + route)

        candidate = self.root / 'candidate'
        with patch.object(collector, 'expected_outputs', return_value=expected), \
             patch.object(collector, 'gh_json', side_effect=fake_gh), \
             patch.object(collector, 'attests', return_value=False), \
             patch.object(collector, 'authenticated_artifact', side_effect=fake_artifact), \
             patch.object(collector, 'verified_cache', return_value=(build, cache, {dep_path, new_path})), \
             patch.object(collector.subprocess, 'run') as git_run, \
             patch.object(collector.subprocess, 'check_output', return_value='c' * 40):
            git_run.return_value.returncode = 0
            proof = collector.collect(['99'], candidate, previous)

        self.assertEqual(len(proof['native_inputs']), 1)
        self.assertTrue((candidate / f'{new_hash}.narinfo').is_file())
        self.assertTrue((candidate / 'nar/newpkg.nar.zst').is_file())
        self.assertFalse((candidate / f'{dep_hash}.narinfo').exists())
        self.assertFalse((candidate / 'nar/rebuiltdep.nar.zst').exists())

        # Preparing the publication merges the new output with previous's
        # immutable signed dependency without raising a signed-identity conflict.
        (candidate / f'{new_hash}.narinfo').write_text(
            (candidate / f'{new_hash}.narinfo').read_text() + 'Sig: test:new-sig\n')
        pub_out = self.root / 'publication'
        records = publication.prepare(
            candidate, pub_out, base.replace('previous', 'next'), previous,
            commit='c' * 40, expected=expected)
        self.assertEqual([r['store_path'] for r in records], [new_path])
        self.assertEqual((pub_out / 'site/cache' / f'{dep_hash}.narinfo').read_bytes(),
                         (previous / f'{dep_hash}.narinfo').read_bytes())

    def test_gcp_build_invocations_admits_only_exact_successful_main_package_jobs(self):
        sha = 'a' * 40
        uri = f'https://github.com/{module.REPOSITORY}/actions/runs/42/attempts/2'
        meta = {
            'id': 42, 'head_sha': sha, 'head_branch': 'main', 'status': 'completed',
            'conclusion': 'success', 'event': 'push', 'path': module.WORKFLOW,
            'workflow_id': module.WORKFLOW_ID, 'head_repository': {'full_name': module.REPOSITORY},
        }
        job = {
            'id': 73, 'run_id': 42, 'run_attempt': 2, 'name': 'hardware (kernel)',
            'status': 'completed', 'conclusion': 'success',
            'runner_group_name': 'aurora-gcp-arm64', 'labels': ['aurora-gcp-arm64'],
        }
        self.assertEqual(module.gcp_build_invocations(meta, 'kernel', jobs=[job]), {uri: 73})

        def verify(**kwargs):
            return module.gcp_build_invocations(meta, 'kernel', **kwargs)

        managed = job | {
            'runner_group_name': 'Default', 'runner_group_id': 1, 'runner_name': 'nsc-runner-example',
            'labels': ['namespace-profile-linux-arm64-8x16'],
        }
        # The kernel may also come from the 32-core size, lavapipe may not.
        large = managed | {'labels': [module.NAMESPACE_LARGE_LABEL]}
        self.assertEqual(verify(jobs=[large]), {uri: 73})
        self.assertFalse(verify(jobs=[large | {'runner_name': 'unrecognized'}]))
        self.assertFalse(module.gcp_build_invocations(
            meta, 'lavapipe', jobs=[large | {'name': 'hardware (lavapipe)'}]))
        self.assertTrue(verify(jobs=[managed]))
        for delta in ({'labels': ['self-hosted']}, {'runner_group_id': 2}, {'runner_group_name': 'other'},
                      {'runner_name': 'unrecognized'}, {'conclusion': 'failure'}, {'run_id': 0}):
            self.assertFalse(verify(jobs=[managed | delta]))

        ubicloud = job | {
            'runner_group_name': 'Default', 'runner_group_id': 1,
            'runner_name': 'gr' + 'a1b2c3d4e5f6g7h8i9j0k1l2', 'labels': ['ubicloud-standard-30-arm'],
        }
        self.assertEqual(verify(jobs=[ubicloud]), {uri: 73})
        small = {**ubicloud, 'name': 'hardware (kde-desktop)', 'labels': ['ubicloud-standard-16-arm']}
        self.assertEqual(module.gcp_build_invocations(meta, 'kde-desktop', jobs=[small]), {uri: 73})
        firefox = {**ubicloud, 'name': 'hardware (firefox)', 'labels': ['ubicloud-standard-16-arm']}
        self.assertEqual(module.gcp_build_invocations(meta, 'firefox', jobs=[firefox]), {})
        for delta in ({'labels': ['ubicloud-standard-16-arm']}, {'labels': ['ubicloud-standard-30-arm', 'self-hosted']},
                      {'labels': ['namespace-profile-linux-arm64-8x16']}, {'runner_group_id': 2},
                      {'runner_group_name': 'GitHub Actions'}, {'runner_name': 'nsc-runner-example'},
                      {'runner_name': 'gr' + 'A1b2c3d4e5f6g7h8i9j0k1l2'}, {'runner_name': 'gr' + 'a1b2c3d4e5f6g7h8i9j0k1l'},
                      {'runner_name': 'gr' + 'a1b2c3d4e5f6g7h8i9j0k1l2x'}, {'runner_name': None},
                      {'conclusion': 'failure'}, {'run_id': 41}):
            with self.subTest(ubicloud_delta=delta):
                self.assertFalse(verify(jobs=[ubicloud | delta]))

        guest = {**managed, 'name': 'hardware (fex-mesa)', 'labels': ['namespace-profile-linux-amd64-build']}
        self.assertEqual(module.gcp_build_invocations(meta, 'fex-mesa', jobs=[guest]), {uri: 73})
        for delta in ({'labels': ['namespace-profile-linux-arm64-8x16']}, {'labels': ['ubuntu-24.04']},
                      {'labels': ['namespace-profile-linux-amd64-build', 'self-hosted']},
                      {'runner_group_name': 'aurora-gcp-arm64', 'labels': ['aurora-gcp-arm64']},
                      {'runner_group_id': 2}, {'runner_name': 'unrecognized'}, {'conclusion': 'failure'}):
            with self.subTest(guest_delta=delta):
                self.assertFalse(module.gcp_build_invocations(meta, 'fex-mesa', jobs=[guest | delta]))
        # The x86 label counts only for the guest Mesa.
        self.assertFalse(verify(jobs=[{**guest, 'name': 'hardware (kernel)'}]))
        self.assertFalse(module.GCP_PACKAGES & module.X86_PACKAGES)

        self.assertEqual(
            module.gcp_build_invocations({**meta, 'event': 'workflow_dispatch'}, 'kernel', jobs=[job]),
            {uri: 73},
        )
        for pkg in ('mesa', 'aura', 'rusticl', 'kde-desktop', 'firefox'):
            self.assertEqual(
                module.gcp_build_invocations(meta, pkg, jobs=[{**job, 'name': f'hardware ({pkg})'}]),
                {uri: 73},
            )
        self.assertEqual(module.gcp_build_invocations(meta, 'mesa', jobs=[job]), {})
        self.assertEqual(module.gcp_build_invocations(meta, 'audio', jobs=[{**job, 'name': 'hardware (audio)'}]), {})
        self.assertEqual(module.gcp_build_invocations(meta, 'flatpak-gl', jobs=[{**job, 'name': 'hardware (flatpak-gl)'}]), {})
        self.assertEqual(
            module.gcp_build_invocations(meta, 'kernel', repository='other/nixos-aurora', jobs=[job]),
            {},
        )
        for delta in (
            {'id': 0}, {'id': '42'}, {'head_branch': 'wip/candidate'}, {'workflow_id': 100},
            {'path': '.github/workflows/images.yml'}, {'event': 'pull_request'},
            {'status': 'in_progress'}, {'conclusion': 'failure'},
            {'head_repository': {'full_name': 'other/fork'}},
        ):
            with self.subTest(meta_delta=delta):
                self.assertEqual(module.gcp_build_invocations({**meta, **delta}, 'kernel', jobs=[job]), {})
        for delta in (
            {'runner_group_name': 'GitHub Actions'}, {'runner_group_name': 'Default'},
            {'labels': []}, {'labels': ['ubuntu-24.04-arm']}, {'run_id': 41},
            {'status': 'in_progress'}, {'conclusion': 'failure'},
            {'run_attempt': 0}, {'run_attempt': '2'}, {'id': 0}, {'id': True},
        ):
            with self.subTest(job_delta=delta):
                self.assertEqual(module.gcp_build_invocations(meta, 'kernel', jobs=[{**job, **delta}]), {})
        # Paginated job fetch via api callback.
        pages = [{'jobs': [{**job, 'id': 70, 'name': 'evaluate'}]}, {'jobs': [job]}]
        seen = []

        def api(route, *, paginate=False):
            seen.append((route, paginate))
            return pages

        self.assertEqual(module.gcp_build_invocations(meta, 'kernel', api=api), {uri: 73})
        self.assertEqual(seen, [(f'repos/{module.REPOSITORY}/actions/runs/42/jobs?filter=all&per_page=100', True)])

    def test_verify_attestation_enforces_gcp_certificate_or_hosted_only(self):
        sha = 'a' * 40
        uri = f'https://github.com/{module.REPOSITORY}/actions/runs/42/attempts/2'
        archive = self.root / 'nix-kernel-closure.zip'
        for invocation, env in ((uri, 'self-hosted'), (uri, 'github-hosted'), (uri[:-1] + '1', 'self-hosted')):
            cert = {'runnerEnvironment': env, 'runInvocationURI': invocation}
            result = [{'verificationResult': {'signature': {'certificate': cert}}}]
            with self.subTest(invocation=invocation, env=env), \
                 patch.object(module.subprocess, 'check_output', return_value=json.dumps(result)) as verify:
                if invocation == uri and env == 'self-hosted':
                    self.assertEqual(module.verify_attestation(archive, sha, {uri: 73}), uri)
                    cmd = verify.call_args.args[0]
                    self.assertIn('--source-ref', cmd)
                    self.assertIn('refs/heads/main', cmd)
                    self.assertIn('--signer-digest', cmd)
                    self.assertIn(sha, cmd)
                    self.assertNotIn('--deny-self-hosted-runners', cmd)
                else:
                    with self.assertRaisesRegex(ValueError, 'expected Aurora GCP runner job'):
                        module.verify_attestation(archive, sha, {uri: 73})
        with patch.object(module.subprocess, 'run') as verify:
            self.assertIsNone(module.verify_attestation(archive, sha, {}))
            self.assertIn('--deny-self-hosted-runners', verify.call_args.args[0])
        with patch.object(module.subprocess, 'run') as verify:
            self.assertIsNone(module.verify_attestation(archive, sha))
            self.assertIn('--deny-self-hosted-runners', verify.call_args.args[0])

    def test_authenticated_artifact_records_gcp_provenance_and_never_skips_attestation(self):
        sha = 'a' * 40
        uri = f'https://github.com/{module.REPOSITORY}/actions/runs/42/attempts/2'
        artifact = {'id': 1, 'expired': False, 'size_in_bytes': 16, 'digest': 'sha256:expected'}
        with self.assertRaisesRegex(ValueError, 'always require build provenance'):
            with module.authenticated_artifact(artifact, sha, require_attestation=False,
                                               gcp_invocations={uri: 73}, parent=self.root):
                self.fail('GCP artifact without attestation was yielded')
        provenance = {}
        with patch.object(module.shutil, 'disk_usage') as usage, \
             patch.object(module.subprocess, 'run'), \
             patch.object(module, 'digest', return_value='expected'), \
             patch.object(module, 'verify_attestation', return_value=uri) as attest, \
             patch.object(module, 'unpack') as unpack:
            usage.return_value.free = 64 * 1024**3
            with module.authenticated_artifact(artifact, sha, gcp_invocations={uri: 73},
                                               provenance=provenance, parent=self.root):
                pass
        attest.assert_called_once()
        self.assertEqual(attest.call_args.args[2], {uri: 73})
        unpack.assert_called_once()
        self.assertEqual(provenance, {'schema': 1, 'source_sha': sha, 'invocation_uri': uri, 'job_id': 73})

    def test_collect_cache_inputs_verifies_gcp_and_hosted_artifacts(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'collect_cache_inputs', module.ROOT / 'scripts/collect-cache-inputs.py')
        collector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(collector)

        sha = 'a' * 40
        uri = f'https://github.com/{module.REPOSITORY}/actions/runs/42/attempts/1'
        k_path = '/nix/store/' + '1' * 32 + '-kernel'
        a_path = '/nix/store/' + '2' * 32 + '-audio'
        expected = {
            'kernel': {'drvPath': '/nix/store/k.drv', 'outputs': [k_path]},
            'audio': {'drvPath': '/nix/store/a.drv', 'outputs': [a_path]},
        }
        meta = {
            'id': 42, 'head_sha': sha, 'head_branch': 'main', 'status': 'completed',
            'conclusion': 'success', 'event': 'push', 'path': module.WORKFLOW,
            'workflow_id': module.WORKFLOW_ID, 'head_repository': {'full_name': module.REPOSITORY},
        }
        artifacts = [
            {'id': 11, 'name': 'nix-kernel-closure', 'expired': False, 'size_in_bytes': 10, 'digest': 'sha256:k'},
            {'id': 12, 'name': 'nix-audio-closure', 'expired': False, 'size_in_bytes': 10, 'digest': 'sha256:a'},
        ]
        jobs = [{
            'id': 73, 'run_id': 42, 'run_attempt': 1, 'name': 'hardware (kernel)',
            'status': 'completed', 'conclusion': 'success',
            'runner_group_name': 'aurora-gcp-arm64', 'labels': ['aurora-gcp-arm64'],
        }]
        jobs_calls = []

        def api(route, *, paginate=False):
            if route == f'repos/{module.REPOSITORY}/actions/runs/42':
                return meta
            if route == f'repos/{module.REPOSITORY}/actions/runs/42/artifacts?per_page=100':
                return {'total_count': 2, 'artifacts': artifacts}
            if route == f'repos/{module.REPOSITORY}/actions/runs/42/jobs?filter=all&per_page=100':
                self.assertTrue(paginate)
                jobs_calls.append(route)
                return [{'jobs': jobs}]
            raise AssertionError(f'unexpected route: {route}')

        k_cache = self.root / 'src-k' / 'cache'
        a_cache = self.root / 'src-a' / 'cache'
        (k_cache / 'nar').mkdir(parents=True)
        (a_cache / 'nar').mkdir(parents=True)
        (k_cache / 'nix-cache-info').write_text('StoreDir: /nix/store\n')
        (a_cache / 'nix-cache-info').write_text('StoreDir: /nix/store\n')
        (k_cache / 'nar/k.nar.zst').write_bytes(b'kernel')
        (a_cache / 'nar/a.nar.zst').write_bytes(b'audio')
        (k_cache / ('1' * 32 + '.narinfo')).write_text(f'StorePath: {k_path}\nURL: nar/k.nar.zst\n')
        (a_cache / ('2' * 32 + '.narinfo')).write_text(f'StorePath: {a_path}\nURL: nar/a.nar.zst\n')
        seen_auth = {}

        from contextlib import contextmanager

        @contextmanager
        def fake_auth(art, commit, *, require_attestation=True, gcp_invocations=None, provenance=None, parent=None):
            seen_auth[art['name']] = gcp_invocations
            if provenance is not None and gcp_invocations:
                provenance.update({'schema': 1, 'source_sha': commit,
                                   'invocation_uri': uri, 'job_id': gcp_invocations[uri]})
            yield (k_cache.parent if art['id'] == 11 else a_cache.parent)

        def fake_verified(source, exp):
            if source == k_cache.parent:
                return ([{'drvPath': exp['drvPath']}], k_cache, {k_path})
            return ([{'drvPath': exp['drvPath']}], a_cache, {a_path})

        with patch.object(collector, 'expected_outputs', return_value=expected), \
             patch.object(collector, 'gh_json', side_effect=api), \
             patch.object(collector, 'attests', return_value=True), \
             patch.object(collector, 'authenticated_artifact', side_effect=fake_auth), \
             patch.object(collector, 'verified_cache', side_effect=fake_verified), \
             patch.object(collector.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)), \
             patch.object(collector.subprocess, 'check_output', return_value=sha + '\n'):
            proof = collector.collect(['42'], self.root / 'out-cache', None)

        self.assertEqual(len(jobs_calls), 1)
        self.assertEqual(seen_auth, {'nix-kernel-closure': {uri: 73}, 'nix-audio-closure': {}})
        by_pkg = {item['package']: item for item in proof['native_inputs']}
        self.assertEqual(by_pkg['kernel']['gcp_provenance'], {
            'schema': 1, 'source_sha': sha, 'run_id': 42, 'invocation_uri': uri, 'job_id': 73,
        })
        self.assertNotIn('gcp_provenance', by_pkg['audio'])

    def collect_rebuilt_copies(self, packages, order):
        """Collect run 46792078850's shape: each job exports its own rebuild of shared paths."""
        from contextlib import contextmanager
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'collect_cache_inputs_copies', module.ROOT / 'scripts/collect-cache-inputs.py')
        collector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(collector)
        expected = {name: {'drvPath': f'/nix/store/{name}.drv', 'outputs': item['outputs']}
                    for name, item in packages.items()}
        artifacts = [{'id': index, 'name': f'nix-{name}-closure', 'expired': False,
                      'size_in_bytes': 10, 'digest': f'sha256:{name}'} for index, name in enumerate(order)]
        caches = {}
        for name, item in packages.items():
            cache = self.root / f'src-{name}' / 'cache'
            (cache / 'nar').mkdir(parents=True)
            (cache / 'nix-cache-info').write_text('StoreDir: /nix/store\n')
            for path, nar in item['exports'].items():
                (cache / 'nar' / f'{nar}.nar.zst').write_bytes(nar.encode())
                (cache / (Path(path).name[:32] + '.narinfo')).write_text(
                    f'StorePath: {path}\nURL: nar/{nar}.nar.zst\nNarHash: sha256:{nar}\n')
            caches[name] = cache

        def api(route, *, paginate=False):
            if route.endswith('/actions/runs/42'):
                return self.metadata
            if route.endswith('/actions/runs/42/artifacts?per_page=100'):
                return {'total_count': len(artifacts), 'artifacts': artifacts}
            raise AssertionError(f'unexpected route: {route}')

        @contextmanager
        def fake_auth(art, *_args, **_kwargs):
            yield caches[art['name'][4:-8]].parent

        def fake_verified(source, exp):
            name = source.name.removeprefix('src-')
            return ([{'drvPath': exp['drvPath']}], caches[name], set(packages[name]['exports']))

        candidate = self.root / 'candidate'
        with patch.object(collector, 'expected_outputs', return_value=expected), \
             patch.object(collector, 'gh_json', side_effect=api), \
             patch.object(collector, 'gcp_build_invocations', return_value={}), \
             patch.object(collector, 'attests', return_value=True), \
             patch.object(collector, 'authenticated_artifact', side_effect=fake_auth), \
             patch.object(collector, 'verified_cache', side_effect=fake_verified), \
             patch.object(collector.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)), \
             patch.object(collector.subprocess, 'check_output', return_value='a' * 40 + '\n'):
            proof = collector.collect(['42'], candidate, None)
        served = {info.read_text().split('\n')[0].removeprefix('StorePath: '):
                  info.read_text().split('URL: nar/')[1].split('.nar.zst')[0]
                  for info in candidate.glob('*.narinfo')}
        nars = sorted(path.name.removesuffix('.nar.zst') for path in (candidate / 'nar').iterdir())
        return proof, served, nars

    def test_own_build_supplies_declared_outputs_over_rebuilt_copies(self):
        lavapipe = '/nix/store/' + 'n' * 32 + '-mesa-aurora-lavapipe-26.3.0'
        debug = '/nix/store/' + 'd' * 32 + '-mesa-aurora-lavapipe-26.3.0-debug'
        graphics = '/nix/store/' + 'g' * 32 + '-aurora-graphics'
        packages = {
            # The graphics job rebuilt lavapipe; the bytes differ from the lavapipe job's.
            'graphics': {'outputs': [graphics], 'exports': {graphics: 'graphics', lavapipe: 'copy'}},
            'lavapipe': {'outputs': [lavapipe, debug], 'exports': {lavapipe: 'own', debug: 'debug'}},
        }
        for order in (['graphics', 'lavapipe'], ['lavapipe', 'graphics']):
            with self.subTest(order=order):
                self.root = Path(tempfile.mkdtemp(dir=self.temporary.name))
                proof, served, nars = self.collect_rebuilt_copies(packages, order)
                # out and debug come from one build; the replaced copy leaves no orphan NAR.
                self.assertEqual(served, {graphics: 'graphics', lavapipe: 'own', debug: 'debug'})
                self.assertEqual(nars, ['debug', 'graphics', 'own'])
                self.assertEqual([(item['store_path'], item['kept']['package'], item['skipped']['package'])
                                  for item in proof['superseded_copies']],
                                 [(lavapipe, 'lavapipe', 'graphics')])
                self.assertEqual(sorted(item['package'] for item in proof['native_inputs']),
                                 ['graphics', 'lavapipe'])

    def test_first_authenticated_copy_of_a_shared_dependency_is_kept(self):
        shared = '/nix/store/' + 's' * 32 + '-libclc'
        rusticl = '/nix/store/' + 'r' * 32 + '-rusticl'
        mesa = '/nix/store/' + 'm' * 32 + '-mesa'
        packages = {
            'mesa': {'outputs': [mesa], 'exports': {mesa: 'mesa', shared: 'first'}},
            'rusticl': {'outputs': [rusticl], 'exports': {rusticl: 'rusticl', shared: 'second'}},
        }
        proof, served, nars = self.collect_rebuilt_copies(packages, ['mesa', 'rusticl'])
        self.assertEqual(served, {mesa: 'mesa', rusticl: 'rusticl', shared: 'first'})
        self.assertEqual(nars, ['first', 'mesa', 'rusticl'])
        self.assertEqual(proof['superseded_copies'][0]['skipped']['package'], 'rusticl')

    def test_mesa_is_taken_from_its_own_job_before_the_copy_in_graphics(self):
        mesa = '/nix/store/' + 'm' * 32 + '-mesa-27.0.0'
        graphics = '/nix/store/' + 'g' * 32 + '-aurora-graphics'
        packages = {
            'graphics': {'outputs': [graphics], 'exports': {graphics: 'graphics', mesa: 'mesa'}},
            'mesa': {'outputs': [mesa], 'exports': {mesa: 'mesa'}},
        }
        proof, served, nars = self.collect_rebuilt_copies(packages, ['graphics', 'mesa'])
        self.assertEqual([record['package'] for record in proof['native_inputs']], ['mesa', 'graphics'])
        self.assertEqual(served, {mesa: 'mesa', graphics: 'graphics'})
        self.assertEqual(nars, ['graphics', 'mesa'])

    def test_two_builds_declaring_one_output_still_conflict(self):
        path = '/nix/store/' + 'p' * 32 + '-shared-output'
        packages = {
            'one': {'outputs': [path], 'exports': {path: 'one'}},
            'two': {'outputs': [path, '/nix/store/' + 'q' * 32 + '-two'],
                    'exports': {path: 'two', '/nix/store/' + 'q' * 32 + '-two': 'extra'}},
        }
        with self.assertRaisesRegex(ValueError, 'Conflicting cache identity'):
            self.collect_rebuilt_copies(packages, ['one', 'two'])

    def test_native_pool_uses_the_same_verified_nix_steps(self):
        workflow = (module.ROOT / '.github/workflows/checks.yml').read_text()
        self.assertNotIn('aurora-gcp-arm64', workflow)
        hardware, pool = workflow.split('  hardware:\n')[1].split('  pool:\n')
        self.assertIn('namespace-profile-linux-arm64-8x16', pool)
        # Ubicloud is opt-in and uses the label the cache verifier expects per package.
        self.assertIn("vars.AURORA_UBICLOUD_ARM64 == 'on'", pool)
        # The kernel, Mesa and the KDE and GNOME sets go there; the rest build on Namespace.
        self.assertEqual(workflow.count(
            """contains(fromJSON('["kde-desktop","gnome-desktop"]'), matrix.package) && 'ubicloud-standard-16-arm'"""), 1)
        self.assertEqual(workflow.count('ubicloud-standard-16-arm'), 1)
        for package in module.LARGE_PACKAGES:
            self.assertIn(module.ubicloud_label(package), pool)
            self.assertIn(f'"{package}"', pool)
        packages = ','.join(f'"{name}"' for name in sorted(module.LARGE_PACKAGES))
        self.assertIn(f"(contains(fromJSON('[{packages}]'), matrix.package) && "
                      f"'{module.NAMESPACE_LARGE_LABEL}' || ", pool)
        self.assertIn("matrix.package != 'firefox'", pool)
        # Namespace disables the Nix sandbox, which plasma-workspace needs.
        namespace = pool.split("vars.AURORA_NAMESPACE_CI == 'on'")[1].split('namespace-profile-linux-arm64-8x16')[0]
        self.assertIn("!endsWith(matrix.package, '-desktop')", namespace)
        self.assertIn('steps: *package-steps', pool)
        self.assertIn('name: hardware (${{ matrix.package }})', pool)
        self.assertNotIn('if: runner.environment', hardware)
        self.assertIn('scripts/prefetch-sources.py --jobs 4', hardware)
        self.assertIn('nix store verify --recursive', hardware)
        import importlib.util
        spec = importlib.util.spec_from_file_location('ci_plan_wiring', module.ROOT / 'scripts/ci-plan.py')
        planner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(planner)
        self.assertEqual(planner.POOL_PACKAGES, module.GCP_PACKAGES)

    def test_collect_stops_after_all_needed_outputs_are_collected(self):
        from contextlib import contextmanager
        import importlib.util
        from unittest.mock import MagicMock

        spec = importlib.util.spec_from_file_location(
            'collect_cache_inputs_early_stop', Path(__file__).resolve().parents[1] / 'scripts/collect-cache-inputs.py')
        collector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(collector)

        output_path = '/nix/store/' + 'k' * 32 + '-aurora-demo'
        expected = {'demo': {'drvPath': '/nix/store/' + 'd' * 32 + '-demo.drv', 'outputs': [output_path]}}
        nar = 'n' * 32 + '.nar.zst'
        metadata = {
            'id': 1, 'conclusion': 'success', 'event': 'push', 'head_branch': 'main',
            'head_repository': {'full_name': module.REPOSITORY},
            'path': module.WORKFLOW, 'head_sha': 'a' * 40, 'status': 'completed',
            'workflow_id': module.WORKFLOW_ID,
        }
        queried_runs = []

        def fake_gh(route, *, paginate=False):
            if route == f'repos/{module.REPOSITORY}/actions/runs/1':
                queried_runs.append(1)
                return metadata
            if route == f'repos/{module.REPOSITORY}/actions/runs/1/artifacts?per_page=100':
                return {'total_count': 1, 'artifacts': [
                    {'id': 11, 'name': 'nix-demo-closure', 'expired': False,
                     'digest': 'sha256:0', 'created_at': '2026-12-14T00:00:00Z'}]}
            raise AssertionError('Should not query older runs once needed outputs are satisfied: ' + route)

        def fake_auth(artifact, commit, **kwargs):
            @contextmanager
            def manager():
                source = Path(tempfile.mkdtemp(dir=self.temporary.name))
                (source / 'cache/nar').mkdir(parents=True)
                (source / 'cache/nix-cache-info').write_text('StoreDir: /nix/store\n')
                (source / 'cache' / (Path(output_path).name.split('-', 1)[0] + '.narinfo')).write_text(
                    f'StorePath: {output_path}\nURL: nar/{nar}\nCompression: zstd\n'
                    'FileHash: sha256:0\nFileSize: 4\nNarHash: sha256:1\nNarSize: 4\nReferences: \n')
                (source / 'cache/nar' / nar).write_bytes(b'demo')
                (source / 'build.json').write_text(json.dumps([{
                    'drvPath': expected['demo']['drvPath'], 'outputs': {'out': output_path},
                }]))
                yield source

            return manager()

        candidate = Path(self.temporary.name) / 'early-stop-candidate'
        with patch.object(collector, 'expected_outputs', return_value=expected), \
             patch.object(collector, 'gh_json', side_effect=fake_gh), \
             patch.object(collector, 'attests', return_value=False), \
             patch.object(collector, 'authenticated_artifact', side_effect=fake_auth), \
             patch.object(collector, 'gcp_build_invocations', return_value={}), \
             patch.object(collector.subprocess, 'run', return_value=MagicMock(returncode=0)), \
             patch.object(collector.subprocess, 'check_output', return_value='a' * 40):
            proof = collector.collect(['1', '2', '3'], candidate, None)
        self.assertEqual(queried_runs, [1])
        self.assertEqual([item['package'] for item in proof['native_inputs']], ['demo'])

    def test_collect_parallel_preserves_order_and_cleans_up_on_error(self):
        from contextlib import contextmanager
        import importlib.util
        import threading
        from unittest.mock import MagicMock

        spec = importlib.util.spec_from_file_location(
            'collect_cache_inputs_parallel', Path(__file__).resolve().parents[1] / 'scripts/collect-cache-inputs.py')
        collector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(collector)

        names = ['alpha', 'beta', 'gamma']
        expected = {
            name: {'drvPath': f'/nix/store/{"d" * 31}{i}-{name}.drv',
                   'outputs': [f'/nix/store/{chr(ord("a") + i) * 32}-aurora-{name}']}
            for i, name in enumerate(names)
        }
        metadata = {
            'id': 10, 'conclusion': 'success', 'event': 'push', 'head_branch': 'main',
            'head_repository': {'full_name': module.REPOSITORY},
            'path': module.WORKFLOW, 'head_sha': 'a' * 40, 'status': 'completed',
            'workflow_id': module.WORKFLOW_ID,
        }
        artifacts = [
            {'id': 20 + i, 'name': f'nix-{name}-closure', 'expired': False,
             'digest': f'sha256:{i}', 'created_at': '2026-12-19T00:00:00Z'}
            for i, name in enumerate(reversed(names))
        ]

        def fake_gh(route, *, paginate=False):
            if route == f'repos/{module.REPOSITORY}/actions/runs/10':
                return metadata
            if route == f'repos/{module.REPOSITORY}/actions/runs/10/artifacts?per_page=100':
                return {'total_count': len(artifacts), 'artifacts': artifacts}
            raise AssertionError('Unexpected route: ' + route)

        cleaned = []
        lock = threading.Lock()

        def make_auth(fail_on=None):
            def fake_auth(artifact, commit, **kwargs):
                pkg = artifact['name'].removeprefix('nix-').removesuffix('-closure')

                @contextmanager
                def manager():
                    if pkg == fail_on:
                        raise ValueError('attestation failed for ' + pkg)
                    source = Path(tempfile.mkdtemp(dir=self.temporary.name))
                    try:
                        out_path = expected[pkg]['outputs'][0]
                        nar = f'{pkg}nar'.ljust(32, '0') + '.nar.zst'
                        (source / 'cache/nar').mkdir(parents=True)
                        (source / 'cache/nix-cache-info').write_text('StoreDir: /nix/store\n')
                        (source / 'cache' / (Path(out_path).name.split('-', 1)[0] + '.narinfo')).write_text(
                            f'StorePath: {out_path}\nURL: nar/{nar}\nCompression: zstd\n'
                            f'FileHash: sha256:0\nFileSize: {len(pkg)}\nNarHash: sha256:1\nNarSize: {len(pkg)}\nReferences: \n')
                        (source / 'cache/nar' / nar).write_bytes(pkg.encode())
                        (source / 'build.json').write_text(json.dumps([{
                            'drvPath': expected[pkg]['drvPath'], 'outputs': {'out': out_path},
                        }]))
                        yield source
                    finally:
                        with lock:
                            cleaned.append(pkg)

                return manager()
            return fake_auth

        candidate = Path(self.temporary.name) / 'parallel-candidate'
        with patch.object(collector, 'expected_outputs', return_value=expected), \
             patch.object(collector, 'gh_json', side_effect=fake_gh), \
             patch.object(collector, 'attests', return_value=False) as mock_attests, \
             patch.object(collector, 'authenticated_artifact', side_effect=make_auth()), \
             patch.object(collector, 'gcp_build_invocations', return_value={}), \
             patch.object(collector.subprocess, 'run', return_value=MagicMock(returncode=0)), \
             patch.object(collector.subprocess, 'check_output', return_value='a' * 40):
            proof = collector.collect(['10'], candidate, None, max_workers=3)
        self.assertEqual([item['package'] for item in proof['native_inputs']], ['alpha', 'beta', 'gamma'])
        self.assertEqual(sorted(cleaned), ['alpha', 'beta', 'gamma'])
        mock_attests.assert_called_once_with('a' * 40)

        cleaned.clear()
        candidate_fail = Path(self.temporary.name) / 'parallel-candidate-fail'
        with patch.object(collector, 'expected_outputs', return_value=expected), \
             patch.object(collector, 'gh_json', side_effect=fake_gh), \
             patch.object(collector, 'attests', return_value=False), \
             patch.object(collector, 'authenticated_artifact', side_effect=make_auth(fail_on='beta')), \
             patch.object(collector, 'gcp_build_invocations', return_value={}), \
             patch.object(collector.subprocess, 'run', return_value=MagicMock(returncode=0)), \
             patch.object(collector.subprocess, 'check_output', return_value='a' * 40):
            with self.assertRaisesRegex(ValueError, 'attestation failed for beta'):
                collector.collect(['10'], candidate_fail, None, max_workers=3)
        # Artifacts that entered before failure are always cleaned up.
        self.assertIn('alpha', cleaned)


if __name__ == '__main__':
    unittest.main()
