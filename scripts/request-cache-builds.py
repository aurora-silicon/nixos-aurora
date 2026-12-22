#!/usr/bin/env python3
"""Request native checks.yml builds for missing cache outputs on main.

Inspects active checks.yml runs on main so unrelated push runs (docs, scripts
or other packages) cannot starve cache publication:

- Any active workflow_dispatch run whose evaluate job has not finished (or
  whose hardware matrix jobs have not appeared yet) causes us to wait,
  avoiding duplicate dispatches.
- Any active push run at HEAD or an ancestor of HEAD whose evaluate job has
  not finished causes us to wait, because it may schedule builds for our
  missing outputs. Newer push runs only diff their own commit and do not block.
- For every active run whose evaluate job succeeded, any non-failed
  `hardware (<pkg>)` job (still active, or already succeeded while the run
  finishes) counts as covering `<pkg>`.
- Only the remaining uncovered packages are dispatched to checks.yml on main.
"""
import argparse
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'scripts'))
from cache_inputs import gh_json  # noqa: E402
import updatelib as lib  # noqa: E402

HARDWARE_JOB = re.compile(r'hardware \(([a-z0-9-]+(?: [a-z0-9-]+)*)\)')
PACKAGE_NAME = re.compile(r'[a-z0-9-]+')


def active_main_runs(repository, *, api=gh_json):
    listing = api(f'repos/{repository}/actions/workflows/checks.yml/runs?branch=main&per_page=100')
    return [
        run for run in listing.get('workflow_runs', [])
        if run.get('status') != 'completed'
        and run.get('event') in ('push', 'workflow_dispatch')
        and run.get('head_branch') == 'main'
        and (run.get('head_repository') or {}).get('full_name') in (None, repository)
    ]


def run_jobs(repository, run_id, *, api=gh_json):
    pages = api(f'repos/{repository}/actions/runs/{run_id}/jobs?per_page=100', paginate=True)
    if isinstance(pages, dict):
        return pages.get('jobs', [])
    return [job for page in pages for job in page.get('jobs', [])]


def plan_rebuild(missing_packages, active_runs, jobs_for_run, *, head_sha, is_ancestor):
    missing = {pkg for pkg in missing_packages if pkg}
    if not missing or any(not PACKAGE_NAME.fullmatch(pkg) for pkg in missing):
        raise ValueError('Expected one or more valid package names')
    in_flight = set()
    pending_runs = []
    for run in active_runs:
        run_id = run['id']
        event = run.get('event')
        jobs = jobs_for_run(run_id)
        # New checks.yml runs split `plan` (~1m) from `evaluate` (~27m); fall
        # back to `evaluate` for legacy in-flight runs without a `plan` job.
        plan_jobs = [job for job in jobs if job.get('name') == 'plan']
        if not plan_jobs:
            plan_jobs = [job for job in jobs if job.get('name') == 'evaluate']
        plan_done = bool(plan_jobs) and all(job.get('status') == 'completed' for job in plan_jobs)
        plan_ok = plan_done and any(job.get('conclusion') == 'success' for job in plan_jobs)
        eval_failed = any(
            job.get('name') == 'evaluate' and job.get('status') == 'completed'
            and job.get('conclusion') not in (None, 'success')
            for job in jobs
        )
        hw_jobs = []
        for job in jobs:
            match = HARDWARE_JOB.fullmatch(job.get('name', ''))
            if match is not None:
                # Small packages share a job, which names them all.
                hw_jobs.extend((package, job) for package in match[1].split())
        if event == 'workflow_dispatch':
            if not plan_done or (plan_ok and not eval_failed and not hw_jobs):
                pending_runs.append(run_id)
                continue
        elif event == 'push':
            if not plan_done:
                run_sha = run.get('head_sha', '')
                if run_sha and (run_sha == head_sha or is_ancestor(run_sha, head_sha)):
                    pending_runs.append(run_id)
                continue
        else:
            continue
        if plan_ok and not eval_failed:
            for pkg, job in hw_jobs:
                if job.get('status') != 'completed' or job.get('conclusion') == 'success':
                    in_flight.add(pkg)
                # graphics waits for mesa, and GitHub lists no job for it until then.
                if pkg == 'mesa' and job.get('status') != 'completed':
                    in_flight.add('graphics')
    covered = sorted(missing & in_flight)
    if pending_runs:
        return {'action': 'wait', 'packages': [], 'in_flight': covered, 'pending_runs': sorted(pending_runs)}
    remaining = sorted(missing - in_flight)
    if not remaining:
        return {'action': 'wait', 'packages': [], 'in_flight': covered, 'pending_runs': []}
    return {'action': 'dispatch', 'packages': remaining, 'in_flight': covered, 'pending_runs': []}


def dispatch_builds(repository, packages):
    subprocess.run(
        ['gh', 'workflow', 'run', 'checks.yml', '--repo', repository, '--ref', 'main',
         '-f', 'packages=' + ' '.join(packages)],
        check=True,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--head', required=True)
    parser.add_argument('--packages', nargs='+', required=True)
    args = parser.parse_args(argv)
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', args.repository):
        parser.error('--repository owner/name')
    if not re.fullmatch('[a-f0-9]{40}', args.head):
        parser.error('--head must be a full Git commit')
    runs = active_main_runs(args.repository)
    decision = plan_rebuild(
        args.packages,
        runs,
        lambda run_id: run_jobs(args.repository, run_id),
        head_sha=args.head,
        is_ancestor=lambda before, after: lib.is_ancestor(ROOT, before, after),
    )
    if decision['action'] == 'wait':
        if decision['pending_runs']:
            ids = ', '.join(map(str, decision['pending_runs']))
            print(f'A main build is already evaluating ({ids}); publication waits for it.')
        else:
            covered = ' '.join(decision['in_flight'])
            print(f'All missing outputs are already building on main ({covered}); publication waits for them.')
        return 0
    if decision['in_flight']:
        print('Already building on main: ' + ' '.join(decision['in_flight']))
    dispatch_builds(args.repository, decision['packages'])
    print('Requested native builds on main: ' + ' '.join(decision['packages']))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
