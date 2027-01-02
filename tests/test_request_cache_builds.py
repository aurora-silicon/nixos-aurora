import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('request_cache_builds', ROOT / 'scripts/request-cache-builds.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

HEAD = 'a' * 40
ANCESTOR = 'b' * 40
NEWER = 'c' * 40


class RequestCacheBuildsTests(unittest.TestCase):
    def test_dispatches_all_when_no_active_runs(self):
        decision = module.plan_rebuild(
            ['uboot', 'aura', 'fwupd'], [], lambda _: [],
            head_sha=HEAD, is_ancestor=lambda *_: False,
        )
        self.assertEqual(decision, {
            'action': 'dispatch',
            'packages': ['aura', 'fwupd', 'uboot'],
            'in_flight': [],
            'pending_runs': [],
        })

    def test_unrelated_push_run_with_no_hardware_jobs_does_not_block(self):
        active = [{'id': 100, 'event': 'push', 'head_sha': ANCESTOR, 'status': 'in_progress'}]
        jobs = {100: [
            {'name': 'evaluate', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'documentation', 'status': 'in_progress', 'conclusion': None},
            {'name': 'hardware (${{ matrix.package }})', 'status': 'completed', 'conclusion': 'skipped'},
        ]}
        decision = module.plan_rebuild(
            ['aura', 'uboot'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda before, after: before == ANCESTOR and after == HEAD,
        )
        self.assertEqual(decision['action'], 'dispatch')
        self.assertEqual(decision['packages'], ['aura', 'uboot'])

    def test_unrelated_push_run_building_other_packages_does_not_block(self):
        active = [{'id': 101, 'event': 'push', 'head_sha': HEAD, 'status': 'in_progress'}]
        jobs = {101: [
            {'name': 'evaluate', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'hardware (kernel)', 'status': 'in_progress', 'conclusion': None},
            {'name': 'hardware (kernel-edge)', 'status': 'queued', 'conclusion': None},
        ]}
        decision = module.plan_rebuild(
            ['aura', 'fwupd', 'uboot'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda *_: True,
        )
        self.assertEqual(decision['action'], 'dispatch')
        self.assertEqual(decision['packages'], ['aura', 'fwupd', 'uboot'])

    def test_newer_evaluating_push_run_does_not_block_dispatch(self):
        active = [
            {'id': 200, 'event': 'push', 'head_sha': NEWER, 'status': 'in_progress'},
            {'id': 201, 'event': 'push', 'head_sha': NEWER, 'status': 'queued'},
        ]
        jobs = {
            200: [{'name': 'evaluate', 'status': 'in_progress', 'conclusion': None}],
            201: [],
        }
        decision = module.plan_rebuild(
            ['aura', 'uboot'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda before, after: False,
        )
        self.assertEqual(decision['action'], 'dispatch')
        self.assertEqual(decision['packages'], ['aura', 'uboot'])

    def test_ancestor_evaluating_push_run_waits(self):
        active = [{'id': 202, 'event': 'push', 'head_sha': ANCESTOR, 'status': 'in_progress'}]
        jobs = {202: [{'name': 'evaluate', 'status': 'in_progress', 'conclusion': None}]}
        decision = module.plan_rebuild(
            ['aura', 'uboot'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda before, after: before == ANCESTOR and after == HEAD,
        )
        self.assertEqual(decision['action'], 'wait')
        self.assertEqual(decision['pending_runs'], [202])

    def test_evaluating_workflow_dispatch_waits(self):
        active = [{'id': 300, 'event': 'workflow_dispatch', 'head_sha': NEWER, 'status': 'queued'}]
        jobs = {300: []}
        decision = module.plan_rebuild(
            ['aura', 'uboot'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda *_: False,
        )
        self.assertEqual(decision['action'], 'wait')
        self.assertEqual(decision['pending_runs'], [300])

    def test_workflow_dispatch_awaiting_matrix_expansion_waits(self):
        active = [{'id': 301, 'event': 'workflow_dispatch', 'head_sha': HEAD, 'status': 'in_progress'}]
        jobs = {301: [
            {'name': 'evaluate', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'steam-packaging', 'status': 'in_progress', 'conclusion': None},
        ]}
        decision = module.plan_rebuild(
            ['aura'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda *_: True,
        )
        self.assertEqual(decision['action'], 'wait')
        self.assertEqual(decision['pending_runs'], [301])

    def test_partial_in_flight_coverage_dispatches_only_remaining(self):
        active = [{'id': 302, 'event': 'workflow_dispatch', 'head_sha': HEAD, 'status': 'in_progress'}]
        jobs = {302: [
            {'name': 'evaluate', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'hardware (aura)', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'hardware (uboot)', 'status': 'in_progress', 'conclusion': None},
            {'name': 'hardware (fwupd)', 'status': 'completed', 'conclusion': 'failure'},
        ]}
        decision = module.plan_rebuild(
            ['aura', 'fwupd', 'gnome-control-center', 'uboot'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda *_: True,
        )
        self.assertEqual(decision, {
            'action': 'dispatch',
            'packages': ['fwupd', 'gnome-control-center'],
            'in_flight': ['aura', 'uboot'],
            'pending_runs': [],
        })

    def test_complete_in_flight_coverage_waits(self):
        active = [{'id': 303, 'event': 'workflow_dispatch', 'head_sha': HEAD, 'status': 'in_progress'}]
        jobs = {303: [
            {'name': 'evaluate', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'hardware (aura)', 'status': 'in_progress', 'conclusion': None},
            {'name': 'hardware (uboot)', 'status': 'queued', 'conclusion': None},
        ]}
        decision = module.plan_rebuild(
            ['aura', 'uboot'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda *_: True,
        )
        self.assertEqual(decision, {
            'action': 'wait',
            'packages': [],
            'in_flight': ['aura', 'uboot'],
            'pending_runs': [],
        })

    def test_failed_evaluate_on_dispatch_does_not_block(self):
        active = [{'id': 304, 'event': 'workflow_dispatch', 'head_sha': HEAD, 'status': 'in_progress'}]
        jobs = {304: [
            {'name': 'evaluate', 'status': 'completed', 'conclusion': 'failure'},
            {'name': 'steam-packaging', 'status': 'in_progress', 'conclusion': None},
        ]}
        decision = module.plan_rebuild(
            ['aura'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda *_: True,
        )
        self.assertEqual(decision['action'], 'dispatch')
        self.assertEqual(decision['packages'], ['aura'])

    def test_split_plan_job_counts_in_flight_hardware_while_evaluate_runs(self):
        active = [{'id': 305, 'event': 'push', 'head_sha': HEAD, 'status': 'in_progress'}]
        jobs = {305: [
            {'name': 'plan', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'evaluate', 'status': 'in_progress', 'conclusion': None},
            {'name': 'hardware (aura)', 'status': 'in_progress', 'conclusion': None},
        ]}
        decision = module.plan_rebuild(
            ['aura', 'uboot'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda *_: True,
        )
        self.assertEqual(decision['action'], 'dispatch')
        self.assertEqual(decision['in_flight'], ['aura'])
        self.assertEqual(decision['packages'], ['uboot'])

    def test_split_plan_job_does_not_count_coverage_after_evaluate_fails(self):
        active = [{'id': 306, 'event': 'push', 'head_sha': HEAD, 'status': 'in_progress'}]
        jobs = {306: [
            {'name': 'plan', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'evaluate', 'status': 'completed', 'conclusion': 'failure'},
            {'name': 'hardware (aura)', 'status': 'in_progress', 'conclusion': None},
        ]}
        decision = module.plan_rebuild(
            ['aura'], active, jobs.__getitem__,
            head_sha=HEAD, is_ancestor=lambda *_: True,
        )
        self.assertEqual(decision['action'], 'dispatch')
        self.assertEqual(decision['in_flight'], [])
        self.assertEqual(decision['packages'], ['aura'])

    def test_graphics_counts_as_building_while_its_mesa_job_runs(self):
        active = [{'id': 307, 'event': 'push', 'head_sha': HEAD, 'status': 'in_progress'}]
        for status, conclusion, action in (('in_progress', None, 'wait'), ('queued', None, 'wait'),
                                           ('completed', 'failure', 'dispatch')):
            jobs = [{'name': 'plan', 'status': 'completed', 'conclusion': 'success'},
                    {'name': 'hardware (mesa)', 'status': status, 'conclusion': conclusion}]
            decision = module.plan_rebuild(['graphics', 'mesa'], active, lambda _: jobs,
                                           head_sha=HEAD, is_ancestor=lambda *_: True)
            self.assertEqual(decision['action'], action, status)

    def test_checks_workflow_runs_hardware_from_plan_in_parallel_with_evaluate(self):
        text = (ROOT / '.github/workflows/checks.yml').read_text()
        self.assertIn('\n  plan:\n', text)
        hardware, pool = text.split('  hardware:\n')[1].split('  pool:\n')
        self.assertIn('needs: plan', hardware)
        self.assertIn('needs.plan.outputs.packages', hardware)
        self.assertIn('needs: plan', pool)
        self.assertIn('needs.plan.outputs.pool', pool)

    def test_active_main_runs_filters_completed_pr_and_fork_runs(self):
        payload = {'workflow_runs': [
            {'id': 1, 'status': 'completed', 'event': 'push', 'head_branch': 'main',
             'head_repository': {'full_name': 'aurora-silicon/nixos-aurora'}},
            {'id': 2, 'status': 'in_progress', 'event': 'pull_request', 'head_branch': 'main',
             'head_repository': {'full_name': 'aurora-silicon/nixos-aurora'}},
            {'id': 3, 'status': 'queued', 'event': 'push', 'head_branch': 'main',
             'head_repository': {'full_name': 'other/nixos-aurora'}},
            {'id': 4, 'status': 'queued', 'event': 'push', 'head_branch': 'ci/test',
             'head_repository': {'full_name': 'aurora-silicon/nixos-aurora'}},
            {'id': 5, 'status': 'in_progress', 'event': 'push', 'head_branch': 'main',
             'head_repository': {'full_name': 'aurora-silicon/nixos-aurora'}},
            {'id': 6, 'status': 'queued', 'event': 'workflow_dispatch', 'head_branch': 'main',
             'head_repository': {'full_name': 'aurora-silicon/nixos-aurora'}},
        ]}
        result = module.active_main_runs('aurora-silicon/nixos-aurora', api=lambda route: payload)
        self.assertEqual([run['id'] for run in result], [5, 6])

    def test_main_dispatches_remaining_packages(self):
        active = [{'id': 400, 'event': 'push', 'head_sha': HEAD, 'status': 'in_progress'}]
        jobs = [
            {'name': 'evaluate', 'status': 'completed', 'conclusion': 'success'},
            {'name': 'hardware (aura)', 'status': 'in_progress', 'conclusion': None},
        ]
        stdout = io.StringIO()
        with patch.object(module, 'active_main_runs', return_value=active), \
             patch.object(module, 'run_jobs', return_value=jobs), \
             patch.object(module.lib, 'is_ancestor', return_value=True), \
             patch.object(module, 'dispatch_builds') as dispatch, \
             patch('sys.stdout', stdout):
            rc = module.main(['--repository', 'aurora-silicon/nixos-aurora', '--head', HEAD,
                              '--packages', 'aura', 'uboot'])
        self.assertEqual(rc, 0)
        dispatch.assert_called_once_with('aurora-silicon/nixos-aurora', ['uboot'])
        self.assertIn('Already building on main: aura', stdout.getvalue())
        self.assertIn('Requested native builds on main: uboot', stdout.getvalue())


class WorkflowReliabilityTests(unittest.TestCase):
    def test_aurora_agent_policy_restricts_push_to_main_and_cancels_prs(self):
        text = (ROOT / '.github/workflows/aurora-agent-policy.yml').read_text()
        self.assertIn('push:\n    branches: [main]', text)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", text)

    def test_track_sources_isolates_pr_concurrency_from_main(self):
        text = (ROOT / '.github/workflows/track-sources.yml').read_text()
        self.assertIn("github.event_name == 'pull_request' && format('pr-{0}', github.event.pull_request.number) || 'main'", text)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", text)

    def test_publish_cache_isolates_dry_run_and_skipped_workflow_runs_and_uses_helper(self):
        text = (ROOT / '.github/workflows/publish-cache.yml').read_text()
        self.assertIn("nix-cache-dry-run-{0}", text)
        self.assertIn("github.event.workflow_run.conclusion != 'success'", text)
        self.assertIn("nix-cache-skip-{0}", text)
        self.assertIn('scripts/request-cache-builds.py', text)

    def test_only_runs_of_this_repository_start_or_queue_a_publication(self):
        # The repository and the event of the finished run count, not only its branch.
        # The group matters too: a waiting run is cancelled when another one arrives.
        text = (ROOT / '.github/workflows/publish-cache.yml').read_text()
        queue, plan = text.split('\nconcurrency:\n', 1)[1].split('\njobs:\n', 1)
        plan = plan.split('runs-on:', 1)[0]
        self.assertIn('github.event.workflow_run.head_repository.full_name != github.repository', queue)
        self.assertIn("github.event.workflow_run.event == 'pull_request'", queue)
        self.assertIn('github.event.workflow_run.head_repository.full_name == github.repository', plan)
        self.assertIn("github.event.workflow_run.event != 'pull_request'", plan)

    def test_no_workflow_references_removed_gcp_arm64_variable(self):
        for workflow in sorted((ROOT / '.github/workflows').glob('*.yml')):
            self.assertNotIn('AURORA_NIXOS_GCP_ARM64', workflow.read_text(), workflow.name)


if __name__ == '__main__':
    unittest.main()
