#!/usr/bin/env python3
"""List the NixOS VM tests whose derivation has not passed yet.

A VM test is a derivation, so its .drv hash covers everything the test runs.
checks.yml saves a cache entry named after that hash when a test passes; this
script leaves out tests that have one. Entries from main count everywhere, a
pull request's own entries only in that pull request (GitHub scopes them).
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ('aurora-stub-tools', 'fex-overlay-upgrade', 'firstboot-rekey', 'sep-lifecycle', 'steam-packaging')
PREFIX = 'vm-check-ok-v1-'


def derivations(commit):
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Expected a full Git commit')
    return json.loads(subprocess.check_output([
        'nix', 'eval', '--json', f'git+{ROOT.as_uri()}?rev={commit}#checks.aarch64-linux', '--apply',
        'checks: builtins.mapAttrs (_: value: value.drvPath) { inherit (checks) ' + ' '.join(CHECKS) + '; }',
    ], text=True))


def key(check, drv):
    match = re.fullmatch(r'/nix/store/([0-9a-df-np-sv-z]{32})-[^/]+\.drv', drv)
    if not match:
        raise ValueError(f'{check}: unexpected derivation {drv}')
    return f'{PREFIX}{check}-{match[1]}'


def passed(repository, ref):
    """Keys of the passes this ref can use; none when GitHub can't list them."""
    try:
        pages = json.loads(subprocess.check_output([
            'gh', 'api', '--paginate', '--slurp',
            f'repos/{repository}/actions/caches?key={PREFIX}&per_page=100'], text=True))
        return {entry['key'] for page in pages for entry in page['actions_caches']
                if entry['ref'] in ('refs/heads/main', ref)}
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError) as error:
        print(f'vm-plan: cannot list earlier passes ({error}); running every VM test', file=sys.stderr)
        return set()


def select(drvs, proven):
    rows = [{'check': check, 'drv': drvs[check], 'key': key(check, drvs[check])} for check in CHECKS]
    return [row for row in rows if row['key'] not in proven]


def main():
    # A manual run is an explicit request to test everything.
    manual = os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch'
    proven = set() if manual else passed(os.environ['GITHUB_REPOSITORY'], os.environ['GITHUB_REF'])
    rows = select(derivations(os.environ['GITHUB_SHA']), proven)
    names = [row['check'] for row in rows]
    print('VM tests to run: ' + (', '.join(names) or 'none') + '; already passed: '
          + (', '.join(check for check in CHECKS if check not in names) or 'none'), file=sys.stderr)
    print('vm=' + json.dumps(rows))


if __name__ == '__main__':
    main()
