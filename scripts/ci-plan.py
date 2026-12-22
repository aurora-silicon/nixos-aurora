#!/usr/bin/env python3
"""Build changed Nix outputs using immutable, tracked-only Git flake inputs."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
# Keep the build matrix and the historical receipt allowlist in sync.
from cache_inputs import GCP_PACKAGES as POOL_PACKAGES  # noqa: E402

# checks.yml gives these a job each: graphics installs the build of the mesa job.
OWN_JOBS = ('mesa', 'graphics')
# These hosted builds take minutes, or need steps of their own in checks.yml.
# Every other hosted package takes well under a minute and shares a job.
LONG_PACKAGES = frozenset({
    'fex-mesa', 'fex-mesa-edge', 'firefox', 'flatpak-gl', 'flatpak-gl-edge', 'gnome-control-center',
    'speaker-upgrade', 'speakerguardd-v2', 'udisks',
})
# checks.yml has this many upload steps in its job for small packages.
BATCH = 10


def select(current, previous=None, requested=(), changed_paths=()):
    if requested:
        if not set(requested) <= current.keys():
            raise ValueError('Unknown requested hardware output')
        return sorted(set(requested))
    if previous is None:
        return sorted(current)
    selected = {name for name, path in current.items() if previous.get(name) != path}
    # The generation proof sources the shared checks.
    if {'scripts/test-graphics-generation', 'scripts/testlib.sh'}.intersection(changed_paths):
        selected.add('graphics')
    return sorted(selected)


def matrices(selected):
    shared = [package for package in selected if package not in OWN_JOBS]
    hosted = [package for package in shared if package not in POOL_PACKAGES]
    small = [package for package in hosted if package not in LONG_PACKAGES]
    return {
        'packages': [package for package in hosted if package in LONG_PACKAGES],
        'small': [' '.join(small[start:start + BATCH]) for start in range(0, len(small), BATCH)],
        'pool': [package for package in shared if package in POOL_PACKAGES],
        **{job: [job] if job in selected else [] for job in OWN_JOBS},
    }


def derivations(commit):
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Expected a full Git commit')
    reference = 'git+' + ROOT.as_uri() + '?rev=' + commit
    return json.loads(subprocess.check_output([
        'nix', 'eval', '--json', reference + '#packages.aarch64-linux',
        '--apply', 'outputs: builtins.mapAttrs (_: value: value.drvPath) outputs',
    ], text=True))


def main():
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    current = derivations(os.environ['GITHUB_SHA'])
    requested = event.get('inputs', {}).get('packages', '').split()
    previous = None
    changed_paths = []
    before = event.get('before', '')
    if not requested and os.environ['GITHUB_EVENT_NAME'] != 'workflow_dispatch':
        if (os.environ['GITHUB_EVENT_NAME'] == 'pull_request'
                or os.environ.get('GITHUB_REF', '').startswith('refs/heads/ci/')
                or not before.strip('0')):
            before = subprocess.check_output(['git', 'merge-base', 'HEAD', 'origin/main'], text=True).strip()
        previous = derivations(before)
        changed_paths = subprocess.check_output([
            'git', 'diff', '--name-only', before, os.environ['GITHUB_SHA']], text=True).splitlines()
    selected = select(current, previous, requested, changed_paths)
    for name, packages in matrices(selected).items():
        print(f'{name}={json.dumps(packages)}')


if __name__ == '__main__':
    main()
