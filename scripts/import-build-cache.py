#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Import verified, unchanged hardware derivations for a native ARM image.

This is an unsigned, build-local import. It neither publishes a binary cache
nor admits a pull-request artifact to the signed cache publication workflow.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cache_inputs  # noqa: E402
REPOSITORY = cache_inputs.REPOSITORY
# Import the individual drivers. The graphics buildEnv is a CI switch and
# rollback test. Its separate builds can have different NAR hashes at the
# same store paths as the drivers the image actually uses.
IMAGE_PACKAGES = ('fex-mesa', 'flatpak-gl', 'kernel', 'mesa', 'audio', 'ucm', 'aura', 'uboot',
                  'avd-fw', 'alsa-utils', 'lavapipe', 'rusticl')
EDGE_IMAGE_PACKAGES = ('fex-mesa-edge', 'flatpak-gl-edge', 'kernel-edge', 'mesa-edge', 'audio',
                       'ucm', 'aura', 'uboot', 'avd-fw', 'alsa-utils', 'lavapipe-edge', 'rusticl-edge',
                       'userpages-edge')
GUEST_PACKAGES = {'fex-mesa', 'fex-mesa-edge'}
SIGNED_CACHE = 'https://pkgs.aurorasilicon.org/nixos-aurora/cache'


def image_packages(channel, desktop):
    packages = EDGE_IMAGE_PACKAGES if channel == 'edge' else IMAGE_PACKAGES
    # Match programs.firefox.enable in modules/aurora.nix. Reuse the dedicated
    # builder's attested output when available instead of compiling it again.
    if desktop in ('gnome', 'kde'):
        return packages + ('firefox',)
    return packages


def validate_run(metadata, commit, ancestor=None):
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Expected the full image source commit')
    # Keep the existing cache producer's repository, workflow, event and
    # successful-run gates. A candidate image may reuse its own history,
    # but every imported derivation must still equal the current one below.
    cache_inputs.validate_build(metadata, ancestor or (lambda source: source == commit))


def candidates_for(package, expected, available):
    # The cache collector visits artifacts by name within each run. When
    # both channels cover the same outputs, it keeps the first complete
    # export. Independent builds can have different NARs at those paths.
    base = package.removesuffix('-edge')
    pair = (base, base + '-edge')
    sources = (package,)
    if base in ('kernel', 'mesa', 'flatpak-gl', 'lavapipe', 'rusticl') and all(k in expected for k in pair):
        regular, edge = (expected[name] for name in pair)
        if (regular['drvPath'] == edge['drvPath']
                and set(regular['outputs']) == set(edge['outputs'])):
            sources = pair
    candidates = [(run, artifact, source) for source in sources
                  for run, artifact in available.get('nix-' + source + '-closure', [])]
    if len(sources) > 1:
        # Match the automatic publication plan. A stable sort keeps the
        # regular export first when both were produced in the same run.
        candidates.sort(key=lambda item: (item[0].get('created_at', ''), item[0]['id']), reverse=True)
    return candidates


def older_firefox_runs(recent):
    # Firefox builds are infrequent. Look up their run IDs by name, then use
    # checks.yml metadata and the run's own newest upload for admission.
    actions = f'repos/{REPOSITORY}/actions'
    listing = cache_inputs.gh_json(f'{actions}/artifacts?name=nix-firefox-closure&per_page=100')
    ids = {artifact['workflow_run']['id'] for artifact in listing['artifacts']
           if artifact['name'] == 'nix-firefox-closure' and not artifact['expired']
           and artifact.get('workflow_run')}
    ids.difference_update(run['id'] for run in recent)
    # A retained build can also fall outside the last 100 successful runs.
    # Resolve only the linked run IDs. collect() applies the same workflow,
    # event, success and ancestry checks as it does for recent runs.
    return [cache_inputs.gh_json(f'{actions}/runs/{run_id}') for run_id in sorted(ids, reverse=True)]


def in_signed_cache(outputs):
    """Whether the public Aurora cache serves every output."""
    return subprocess.run(['nix', 'path-info', '--store', SIGNED_CACHE, *outputs],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def import_build(commit, packages):
    expected = cache_inputs.expected_outputs()
    if not packages or not set(packages) <= expected.keys():
        raise ValueError('Unknown or empty image input package set')
    proofs = []
    admitted_hashes = {}
    # Routine images can use the already published, signed guest output. This
    # does not build foreign code on the ARM host or change Nix's trust policy.
    guests_available = set()
    for package in sorted(GUEST_PACKAGES.intersection(packages)):
        cached = subprocess.run(['nix', 'copy', '--from', SIGNED_CACHE,
                                 *expected[package]['outputs']], capture_output=True, text=True)
        if cached.returncode == 0:
            guests_available.add(package)
            proofs.append({'package': package, 'source': 'signed-cache', 'expected': expected[package]})
    # A package the signed cache already holds needs no artifact download: the
    # image build substitutes only the outputs it uses, in parallel, and Nix
    # checks the Aurora signature. verify-image-closure.py then treats these
    # paths like any other signed path.
    signed = set()
    for package in packages:
        if package not in GUEST_PACKAGES and in_signed_cache(expected[package]['outputs']):
            signed.add(package)
            proofs.append({'package': package, 'source': 'signed-cache', 'expected': expected[package]})
            print(f'{package}: using the signed Aurora cache')
    packages = [package for package in packages if package not in signed]
    if not set(packages) - guests_available:
        return {'schema': 1, 'commit': commit, 'inputs': proofs, 'narHashes': admitted_hashes}
    listing = cache_inputs.gh_json(
        f'repos/{REPOSITORY}/actions/workflows/checks.yml/runs?per_page=100')
    runs = sorted(listing['workflow_runs'], key=lambda run: run['id'], reverse=True)
    available = {}

    def collect(run, only=None):
        try:
            validate_run(run, commit, lambda source: subprocess.run(
                ['git', 'merge-base', '--is-ancestor', source, commit], cwd=ROOT,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0)
        except ValueError:
            return
        listing = cache_inputs.gh_json(f'repos/{REPOSITORY}/actions/runs/{run["id"]}/artifacts?per_page=100')
        if listing['total_count'] > 100:
            raise ValueError('Unexpected artifact matrix size')
        for artifact in cache_inputs.newest_per_name(listing['artifacts']):
            if not artifact['expired'] and (only is None or artifact['name'] == only):
                available.setdefault(artifact['name'], []).append((run, artifact))

    for run in runs:
        collect(run)
    if 'firefox' in packages and 'nix-firefox-closure' not in available:
        for run in older_firefox_runs(runs):
            collect(run, only='nix-firefox-closure')
    jobs_cache = {}

    def fetch_jobs(route, *, paginate=False):
        if route not in jobs_cache:
            jobs_cache[route] = cache_inputs.gh_json(route, paginate=paginate)
        return jobs_cache[route]

    for package in packages:
        if package in guests_available:
            continue
        candidates = candidates_for(package, expected, available)
        if not candidates:
            if package in GUEST_PACKAGES:
                raise ValueError(f'Build and attest {package} for this commit before building its ARM image')
            # Native outputs may come from the signed cache or a normal Nix
            # source build. Candidate imports merely avoid repeated work.
            print(f'{package}: using standard Nix substitution or source build')
            continue
        imported = False
        for run_meta, artifact, producer in candidates:
            run_id, source_commit = run_meta['id'], run_meta['head_sha']
            gcp_invocations = cache_inputs.gcp_build_invocations(run_meta, producer, api=fetch_jobs)
            provenance = {}
            auth_kwargs = {'gcp_invocations': gcp_invocations, 'provenance': provenance} if gcp_invocations else {}
            with cache_inputs.authenticated_artifact(artifact, source_commit, **auth_kwargs) as source:
                verified = cache_inputs.verified_cache(source, expected[package])
                if verified is None:
                    continue
                _, cache, paths = verified
                hashes = cache_inputs.nar_hashes(json.loads(subprocess.check_output([
                    'nix', 'path-info', '--store', cache.as_uri(), '--json', '--recursive',
                    *expected[package]['outputs'],
                ], text=True)))
                if not hashes.keys() <= paths:
                    raise ValueError('An authenticated closure contains an unverified NAR')
                own_outputs = set(expected[package]['outputs'])
                conflicts = {path for path, value in hashes.items()
                             if path in admitted_hashes and admitted_hashes[path] != value}
                if conflicts & own_outputs:
                    raise ValueError('Conflicting authenticated NAR identities')
                subprocess.run(['nix', 'copy', '--no-check-sigs', '--from', cache.as_uri(), *expected[package]['outputs']], check=True)
                # Separate jobs rebuild shared, non-deterministic dependencies
                # (for example graphics carries its own mesa/lavapipe/rusticl).
                # nix copy preserves paths already in /nix/store, so keep the
                # already-admitted NAR identity for any shared dependency.
                for path, value in hashes.items():
                    admitted_hashes.setdefault(path, value)
                record = {'package': package, 'run': run_id, 'source_commit': source_commit, 'artifact': artifact['id'],
                          'artifact_digest': artifact['digest'], 'expected': expected[package]}
                if producer != package:
                    record['source_package'] = producer
                if provenance:
                    record['gcp_provenance'] = {**provenance, 'run_id': run_id}
                proofs.append(record)
                imported = True
                break
        if not imported:
            if package in GUEST_PACKAGES:
                raise ValueError(f'Build the current {package} derivation before building its ARM image')
            print(f'{package}: no current candidate; using standard Nix substitution or source build')
    return {'schema': 1, 'commit': commit, 'inputs': proofs, 'narHashes': admitted_hashes}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    target = parser.add_mutually_exclusive_group()
    target.add_argument('--packages', nargs='+')
    target.add_argument('--image-channel', choices=('testing', 'stable', 'pinned', 'edge'))
    parser.add_argument('--desktop', choices=('minimal', 'gnome', 'kde'))
    args = parser.parse_args()
    if args.desktop and not args.image_channel:
        parser.error('--desktop requires --image-channel')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    packages = args.packages or ('fex-mesa',)
    if args.image_channel:
        packages = image_packages(args.image_channel, args.desktop)
    proof = import_build(commit, packages)
    args.output.write_text(json.dumps(proof, indent=2) + '\n')
