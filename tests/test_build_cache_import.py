import importlib.util
import json
from pathlib import Path
from contextlib import contextmanager
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('build_cache',
    Path(__file__).resolve().parents[1] / 'scripts/import-build-cache.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class BuildImportTests(unittest.TestCase):
    def setUp(self):
        self.commit = '1' * 40
        self.run = {'head_sha': self.commit, 'conclusion': 'success',
                    'head_repository': {'full_name': module.REPOSITORY},
                    'path': '.github/workflows/checks.yml', 'event': 'workflow_dispatch'}
        # Most cases cover the artifact path; the signed cache holds nothing.
        self.cached = patch.object(module, 'in_signed_cache', return_value=False)
        self.in_signed_cache = self.cached.start()
        self.addCleanup(self.cached.stop)

    def test_signed_packages_skip_every_artifact_lookup(self):
        self.in_signed_cache.return_value = True
        expected = {'kernel': {'outputs': ['k']}, 'mesa': {'outputs': ['m']}}
        with patch.object(module.cache_inputs, 'expected_outputs', return_value=expected), \
             patch.object(module.cache_inputs, 'gh_json') as api:
            proof = module.import_build(self.commit, ['kernel', 'mesa'])
        api.assert_not_called()
        self.assertEqual([(i['package'], i['source']) for i in proof['inputs']],
                         [('kernel', 'signed-cache'), ('mesa', 'signed-cache')])
        # No admitted hash: the closure check then demands a signature.
        self.assertEqual(proof['narHashes'], {})

    def test_only_unsigned_packages_reach_the_artifact_import(self):
        self.in_signed_cache.side_effect = lambda outputs: outputs == ['k']
        expected = {'kernel': {'outputs': ['k']}, 'firefox': {'outputs': ['f']}}
        firefox = {'id': 42, 'name': 'nix-firefox-closure', 'expired': False}
        kernel = {'id': 43, 'name': 'nix-kernel-closure', 'expired': False}
        responses = [{'workflow_runs': [{**self.run, 'id': 1}]},
                     {'total_count': 2, 'artifacts': [firefox, kernel]}]
        with patch.object(module.cache_inputs, 'expected_outputs', return_value=expected), \
             patch.object(module.cache_inputs, 'gh_json', side_effect=responses), \
             patch.object(module.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
             patch.object(module.cache_inputs, 'authenticated_artifact') as auth, \
             patch.object(module.cache_inputs, 'verified_cache', return_value=None):
            module.import_build(self.commit, ['kernel', 'firefox'])
        auth.assert_called_once_with(firefox, self.commit)

    def test_an_unavailable_guest_still_stops_the_image(self):
        self.in_signed_cache.return_value = True
        expected = {'fex-mesa': {'outputs': ['x']}, 'kernel': {'outputs': ['k']}}
        with patch.object(module.cache_inputs, 'expected_outputs', return_value=expected), \
             patch.object(module.cache_inputs, 'gh_json', return_value={'workflow_runs': []}), \
             patch.object(module.subprocess, 'run', return_value=SimpleNamespace(returncode=1)), \
             self.assertRaisesRegex(ValueError, 'Build and attest fex-mesa'):
            module.import_build(self.commit, ['fex-mesa', 'kernel'])

    def test_images_import_each_driver_without_the_graphics_test_environment(self):
        for channel in ('testing', 'stable', 'pinned', 'edge'):
            suffix = '-edge' if channel == 'edge' else ''
            for desktop in ('minimal', 'gnome', 'kde'):
                with self.subTest(channel=channel, desktop=desktop):
                    packages = module.image_packages(channel, desktop)
                    self.assertNotIn('graphics', packages)
                    for driver in ('mesa', 'lavapipe', 'rusticl'):
                        self.assertEqual(packages.count(driver + suffix), 1)

    def test_firefox_import_matches_desktop_profiles_on_each_channel(self):
        for channel in ('testing', 'stable', 'pinned', 'edge'):
            base = module.EDGE_IMAGE_PACKAGES if channel == 'edge' else module.IMAGE_PACKAGES
            self.assertNotIn('firefox', base)
            for desktop in (None, 'minimal', 'gnome', 'kde'):
                with self.subTest(channel=channel, desktop=desktop):
                    extra = ('firefox',) if desktop in ('gnome', 'kde') else ()
                    self.assertEqual(module.image_packages(channel, desktop), base + extra)

    def test_all_images_request_the_native_uboot_export_once(self):
        for channel in ('testing', 'stable', 'pinned', 'edge'):
            for desktop in (None, 'minimal', 'gnome', 'kde'):
                with self.subTest(channel=channel, desktop=desktop):
                    self.assertEqual(module.image_packages(channel, desktop).count('uboot'), 1)

    def test_firefox_and_uboot_allow_normal_substitution_without_candidates(self):
        with patch.object(module.cache_inputs, 'expected_outputs', return_value={'firefox': {'outputs': []}, 'uboot': {'outputs': []}}), \
             patch.object(module.cache_inputs, 'gh_json', return_value={'workflow_runs': [], 'artifacts': []}):
            proof = module.import_build(self.commit, ['firefox', 'uboot'])
        self.assertEqual(proof['inputs'], [])
        self.assertEqual(proof['narHashes'], {})

    def test_recent_firefox_skips_older_runs(self):
        firefox = {'id': 42, 'name': 'nix-firefox-closure', 'expired': False}
        responses = [{'workflow_runs': [{**self.run, 'id': 1}]},
                     {'total_count': 1, 'artifacts': [firefox]}]
        with patch.object(module.cache_inputs, 'expected_outputs', return_value={'firefox': {'outputs': []}}), \
             patch.object(module.cache_inputs, 'gh_json', side_effect=responses), \
             patch.object(module.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
             patch.object(module.cache_inputs, 'authenticated_artifact') as auth, \
             patch.object(module.cache_inputs, 'verified_cache', return_value=None):
            module.import_build(self.commit, ['firefox'])
        auth.assert_called_once_with(firefox, self.commit)

    def test_older_lookup_ignores_expired_unlinked_and_recent_uploads(self):
        firefox = {'name': 'nix-firefox-closure', 'expired': False}
        listing = {'artifacts': [firefox, {**firefox, 'workflow_run': {'id': 1}},
                                 {**firefox, 'expired': True, 'workflow_run': {'id': 2}}]}
        with patch.object(module.cache_inputs, 'gh_json', side_effect=[listing]):
            self.assertEqual(module.older_firefox_runs([{'id': 1}]), [])

    def test_retained_firefox_build_can_predate_the_successful_run_window(self):
        actions = f'repos/{module.REPOSITORY}/actions'
        older = {**self.run, 'id': 7}
        upload = {'name': 'nix-firefox-closure', 'expired': False, 'workflow_run': {'id': 7}}
        responses = {
            f'{actions}/artifacts?name=nix-firefox-closure&per_page=100': {'artifacts': [upload, upload]},
            f'{actions}/runs/7': older,
        }
        with patch.object(module.cache_inputs, 'gh_json', side_effect=responses.__getitem__) as api:
            self.assertEqual(module.older_firefox_runs([{'id': i} for i in range(100, 200)]), [older])
        self.assertEqual(api.call_count, 2)

    def test_desktop_recovers_only_firefox_from_an_older_validated_run(self):
        expected = {'firefox': {'outputs': []}, 'uboot': {'outputs': []}}
        firefox = {'id': 42, 'name': 'nix-firefox-closure', 'expired': False}
        recent = [{**self.run, 'id': i, 'conclusion': 'cancelled'} for i in range(10, 110)]
        history = [{**self.run, 'id': 1}, {**self.run, 'id': 2, 'event': 'pull_request'}]
        actions = f'repos/{module.REPOSITORY}/actions'
        responses = {
            f'{actions}/workflows/checks.yml/runs?per_page=100': {'workflow_runs': recent},
            f'{actions}/artifacts?name=nix-firefox-closure&per_page=100': {
                'artifacts': [{**firefox, 'id': i, 'workflow_run': {'id': i}} for i in (1, 2)]},
            f'{actions}/runs/1': history[0],
            f'{actions}/runs/2': history[1],
            f'{actions}/runs/1/artifacts?per_page=100': {'total_count': 3, 'artifacts': [
                {**firefox, 'id': 41}, firefox, {**firefox, 'id': 43, 'name': 'nix-uboot-closure'}]},
        }
        with patch.object(module.cache_inputs, 'expected_outputs', return_value=expected), \
             patch.object(module.cache_inputs, 'gh_json', side_effect=responses.__getitem__), \
             patch.object(module.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
             patch.object(module.cache_inputs, 'authenticated_artifact') as auth, \
             patch.object(module.cache_inputs, 'verified_cache', return_value=None) as verify:
            proof = module.import_build(self.commit, ['firefox', 'uboot'])
        auth.assert_called_once_with(firefox, self.commit)
        verify.assert_called_once_with(auth.return_value.__enter__.return_value, expected['firefox'])
        self.assertEqual(proof['inputs'], [])

    def test_native_import_without_firefox_never_queries_older_runs(self):
        with patch.object(module.cache_inputs, 'expected_outputs', return_value={'uboot': {'outputs': []}}), \
             patch.object(module.cache_inputs, 'gh_json', return_value={'workflow_runs': []}) as api:
            module.import_build(self.commit, ['uboot'])
        api.assert_called_once_with(f'repos/{module.REPOSITORY}/actions/workflows/checks.yml/runs?per_page=100')

    def test_image_import_accepts_only_the_explicit_commit(self):
        module.validate_run(self.run, self.commit)
        with self.assertRaises(ValueError):
            module.validate_run(self.run, '2' * 40)
        with self.assertRaises(ValueError):
            module.validate_run(self.run, 'short')

    def test_failed_foreign_or_unrelated_workflow_is_rejected(self):
        for key, bad in (('conclusion', 'failure'), ('path', '.github/workflows/images.yml'),
                         ('event', 'workflow_run'), ('event', 'pull_request'),
                         ('head_repository', {'full_name': 'other/fork'})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                module.validate_run({**self.run, key: bad}, self.commit)

    def test_only_proven_history_can_supply_an_unchanged_derivation(self):
        older = {**self.run, 'head_sha': '2' * 40}
        module.validate_run(older, self.commit, lambda source: source == '2' * 40)
        with self.assertRaises(ValueError):
            module.validate_run(older, self.commit, lambda _source: False)

    def test_a_stale_or_expired_newer_artifact_does_not_hide_a_current_older_one(self):
        path = '/nix/store/' + 'a' * 32 + '-guest'
        expected = {'fex-mesa': {'drvPath': '/nix/store/current.drv', 'outputs': [path]}}
        runs = [{**self.run, 'id': run_id} for run_id in (3, 2, 1)]
        artifacts = {
            run_id: {'id': run_id, 'name': 'nix-fex-mesa-closure', 'expired': run_id == 3,
                     'size_in_bytes': 100, 'digest': 'sha256:fixture'}
            for run_id in (3, 2, 1)
        }
        attempted = []

        def api(route):
            if '/workflows/checks.yml/runs?' in route:
                return {'workflow_runs': runs}
            run_id = int(route.split('/runs/')[1].split('/')[0])
            return {'total_count': 1, 'artifacts': [artifacts[run_id]]}

        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary)

            @contextmanager
            def authenticated(artifact, commit):
                self.assertEqual(commit, self.commit)
                attempted.append(artifact['id'])
                yield artifact['id']

            def verified(source, wanted):
                self.assertEqual(wanted, expected['fex-mesa'])
                return None if source == 2 else ([], cache, {path})

            with patch.object(module.cache_inputs, 'expected_outputs', return_value=expected), \
                 patch.object(module.cache_inputs, 'gh_json', side_effect=api), \
                 patch.object(module.cache_inputs, 'authenticated_artifact', side_effect=authenticated), \
                 patch.object(module.cache_inputs, 'verified_cache', side_effect=verified), \
                 patch.object(module.subprocess, 'run', side_effect=lambda args, **_: SimpleNamespace(
                     returncode=1 if args[:3] == ['nix', 'copy', '--from'] else 0)) as run, \
                 patch.object(module.subprocess, 'check_output', return_value=json.dumps({
                     path: {'narHash': 'sha256-' + 'A' * 43 + '='}})):
                proof = module.import_build(self.commit, ['fex-mesa'])
            self.assertEqual(attempted, [2, 1])
            self.assertEqual(proof['inputs'][0]['artifact'], 1)
            self.assertEqual(proof['narHashes'], {path: 'sha256-' + 'A' * 43 + '='})
            self.assertTrue(any(call.args[0][:3] == ['nix', 'copy', '--no-check-sigs']
                                for call in run.call_args_list))

    def test_shared_kernel_prefers_newest_run_then_collector_order(self):
        shared = {'drvPath': 'linux.drv', 'outputs': ['out', 'modules', 'dev']}
        expected = {'kernel': shared, 'kernel-edge': {**shared, 'outputs': ['modules', 'dev', 'out']}}
        available = {
            'nix-kernel-edge-closure': [({'id': 5}, 'edge5'), ({'id': 4}, 'edge4')],
            'nix-kernel-closure': [({'id': 4}, 'regular4')],
        }
        for name in expected:
            with self.subTest(name=name):
                candidates = module.candidates_for(name, expected, available)
                self.assertEqual([artifact for _, artifact, _ in candidates], ['edge5', 'regular4', 'edge4'])

    def test_distinct_derivation_or_partial_outputs_never_supply_the_other_kernel(self):
        shared = {'drvPath': 'linux.drv', 'outputs': ['out', 'modules', 'dev']}
        for other in ({**shared, 'drvPath': 'edge.drv'}, {**shared, 'outputs': ['out', 'modules']}):
            expected = {'kernel': shared, 'kernel-edge': other}
            for name, alias in (('kernel', 'kernel-edge'), ('kernel-edge', 'kernel')):
                with self.subTest(name=name, other=other):
                    available = {f'nix-{alias}-closure': [({'id': 4}, 'other')]}
                    self.assertEqual(module.candidates_for(name, expected, available), [])

    def test_shared_graphics_match_the_collector_only_for_identical_derivations(self):
        shared = {'drvPath': 'driver.drv', 'outputs': ['out', 'debug']}
        for base in ('mesa', 'flatpak-gl', 'lavapipe', 'rusticl'):
            edge = base + '-edge'
            available = {
                f'nix-{edge}-closure': [({'id': 5}, 'edge5'), ({'id': 4}, 'edge4')],
                f'nix-{base}-closure': [({'id': 4}, 'regular4')],
            }
            for other, identical in (({**shared, 'outputs': ['debug', 'out']}, True),
                                     ({**shared, 'outputs': ['out']}, False),
                                     ({**shared, 'drvPath': 'other.drv'}, False)):
                expected = {base: shared, edge: other}
                for name in expected:
                    with self.subTest(name=name, other=other):
                        candidates = module.candidates_for(name, expected, available)
                        if identical:
                            self.assertEqual([(artifact, source) for _, artifact, source in candidates],
                                             [('edge5', edge), ('regular4', base), ('edge4', edge)])
                        else:
                            self.assertEqual({source for _, _, source in candidates}, {name})

    def test_gcp_built_kernel_passes_gcp_invocations_and_records_provenance(self):
        path = '/nix/store/' + 'b' * 32 + '-kernel'
        expected = {'kernel': {'drvPath': '/nix/store/current-kernel.drv', 'outputs': [path]}}
        run_meta = {
            **self.run, 'id': 42, 'head_branch': 'main', 'status': 'completed',
            'event': 'push', 'workflow_id': module.cache_inputs.WORKFLOW_ID,
        }
        uri = f'https://github.com/{module.REPOSITORY}/actions/runs/42/attempts/1'
        artifact = {'id': 9, 'name': 'nix-kernel-closure', 'expired': False,
                    'size_in_bytes': 100, 'digest': 'sha256:fixture'}
        job = {
            'id': 73, 'run_id': 42, 'run_attempt': 1, 'name': 'hardware (kernel)',
            'status': 'completed', 'conclusion': 'success',
            'runner_group_name': 'aurora-gcp-arm64', 'labels': ['aurora-gcp-arm64'],
        }

        def api(route, *, paginate=False):
            if '/workflows/checks.yml/runs?' in route:
                return {'workflow_runs': [run_meta]}
            if '/artifacts?' in route:
                return {'total_count': 1, 'artifacts': [artifact]}
            if '/jobs?' in route:
                self.assertTrue(paginate)
                return [{'jobs': [job]}]
            raise AssertionError(f'unexpected route: {route}')

        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary)
            seen_invocations = []

            @contextmanager
            def authenticated(art, commit, *, gcp_invocations=None, provenance=None):
                self.assertEqual(art['id'], 9)
                self.assertEqual(commit, self.commit)
                seen_invocations.append(gcp_invocations)
                if provenance is not None and gcp_invocations:
                    provenance.update({'schema': 1, 'source_sha': commit,
                                       'invocation_uri': uri, 'job_id': gcp_invocations[uri]})
                yield cache

            with patch.object(module.cache_inputs, 'expected_outputs', return_value=expected), \
                 patch.object(module.cache_inputs, 'gh_json', side_effect=api), \
                 patch.object(module.cache_inputs, 'authenticated_artifact', side_effect=authenticated), \
                 patch.object(module.cache_inputs, 'verified_cache', return_value=([], cache, {path})), \
                 patch.object(module.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
                 patch.object(module.subprocess, 'check_output', return_value=json.dumps({
                     path: {'narHash': 'sha256-' + 'B' * 43 + '='}})):
                proof = module.import_build(self.commit, ['kernel'])
                expected['kernel-edge'] = expected['kernel']
                edge = module.import_build(self.commit, ['kernel-edge'])
            self.assertEqual(seen_invocations, [{uri: 73}, {uri: 73}])
            self.assertEqual(edge['inputs'][0], {
                **proof['inputs'][0], 'package': 'kernel-edge', 'source_package': 'kernel',
            })
            self.assertEqual(edge['narHashes'], proof['narHashes'])
            self.assertEqual(proof['inputs'][0]['gcp_provenance'], {
                'schema': 1, 'source_sha': self.commit, 'run_id': 42,
                'invocation_uri': uri, 'job_id': 73,
            })

    def test_explicit_graphics_import_keeps_admitted_shared_dep(self):
        mesa_path = '/nix/store/' + 'm' * 32 + '-mesa-27.0.0'
        gfx_path = '/nix/store/' + 'g' * 32 + '-aurora-graphics-interfaces'
        mesa_hash = 'sha256-' + 'M' * 43 + '='
        gfx_mesa_hash = 'sha256-' + 'N' * 43 + '='
        gfx_hash = 'sha256-' + 'G' * 43 + '='
        expected = {
            'mesa': {'drvPath': '/nix/store/mesa.drv', 'outputs': [mesa_path]},
            'graphics': {'drvPath': '/nix/store/graphics.drv', 'outputs': [gfx_path]},
        }
        run_meta = {**self.run, 'id': 50}
        artifacts = [
            {'id': 1, 'name': 'nix-mesa-closure', 'expired': False, 'digest': 'sha256:mesa'},
            {'id': 2, 'name': 'nix-graphics-closure', 'expired': False, 'digest': 'sha256:gfx'},
        ]

        def api(route):
            if '/workflows/checks.yml/runs?' in route:
                return {'workflow_runs': [run_meta]}
            return {'total_count': 2, 'artifacts': artifacts}

        with tempfile.TemporaryDirectory() as temporary:
            mesa_cache = Path(temporary) / 'mesa'
            gfx_cache = Path(temporary) / 'gfx'
            mesa_cache.mkdir()
            gfx_cache.mkdir()

            @contextmanager
            def authenticated(art, commit):
                yield mesa_cache if art['id'] == 1 else gfx_cache

            def verified(source, wanted):
                if source == mesa_cache:
                    return ([], mesa_cache, {mesa_path})
                return ([], gfx_cache, {mesa_path, gfx_path})

            def path_info(args, text=True):
                if mesa_cache.as_uri() in args:
                    return json.dumps({mesa_path: {'narHash': mesa_hash}})
                return json.dumps({mesa_path: {'narHash': gfx_mesa_hash}, gfx_path: {'narHash': gfx_hash}})

            with patch.object(module.cache_inputs, 'expected_outputs', return_value=expected), \
                 patch.object(module.cache_inputs, 'gh_json', side_effect=api), \
                 patch.object(module.cache_inputs, 'authenticated_artifact', side_effect=authenticated), \
                 patch.object(module.cache_inputs, 'verified_cache', side_effect=verified), \
                 patch.object(module.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
                 patch.object(module.subprocess, 'check_output', side_effect=path_info):
                # Canonical order (mesa before graphics): graphics keeps mesa's admitted NAR hash.
                proof = module.import_build(self.commit, ['mesa', 'graphics'])
                self.assertEqual(proof['narHashes'], {mesa_path: mesa_hash, gfx_path: gfx_hash})
                # Reverse order (graphics before mesa): mesa's own declared output conflicts -> rejected.
                with self.assertRaisesRegex(ValueError, 'Conflicting authenticated NAR identities'):
                    module.import_build(self.commit, ['graphics', 'mesa'])


if __name__ == '__main__':
    unittest.main()
