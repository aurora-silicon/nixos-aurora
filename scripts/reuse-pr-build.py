#!/usr/bin/env python3
"""On main, take over the Nix outputs a merged pull request already built.

    reuse-pr-build.py --find
    reuse-pr-build.py --package NAME

--find runs once, in the plan job, and prints `source=JSON`: the pull request,
its run and that run's artifacts. The package jobs read it from REUSE_SOURCE.
All jobs of the repository share GitHub's limit of about 1,000 API calls an
hour, so each of them makes only two.

With --package it writes build.json, closure.json and cache/ as a build would,
and prints `reused=true`. In every other case it prints `reused=false`, and the
reason on stderr: the caller then builds the package as usual.

A build is taken over only if all of this holds:

  - this commit is the merge of a pull request from this repository;
  - the newest checks.yml run of that pull request's final head succeeded and
    holds the package;
  - the artifact carries an attestation from that run, made by checks.yml at the
    pull request's test merge;
  - the test merge has the .github and scripts directories of this commit, so
    the build ran the workflow that was reviewed and merged;
  - it built the derivation this commit evaluates to, with the same outputs. A
    derivation pins every input, so other changes on main do not matter;
  - every file of the cache matches its hash.

Packages in ALWAYS_BUILT are never taken over.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cache_inputs import (  # noqa: E402
    ROOT, WORKFLOW, digest, gh_json, newest_per_name, unpack, verified_cache,
)

# The kernels restore a compiler cache that a pull request can write to, and
# only main saves it. graphics tests the switch from the main branch and takes
# Mesa from the same run. checks.yml has the same list.
ALWAYS_BUILT = frozenset({'graphics', 'kernel', 'kernel-edge', 'mesa', 'mesa-edge'})
SAME_FILES = ('.github', 'scripts')
LIMIT = 2 * 1024**3


class NotReusable(Exception):
    """This package has to be built."""


def git(*args):
    return subprocess.run(['git', '-C', str(ROOT), *args], check=True, stdout=subprocess.PIPE,
                          text=True, timeout=120).stdout.strip()


def merged_pull(repository, commit):
    for pull in gh_json(f'repos/{repository}/commits/{commit}/pulls'):
        if (pull.get('merged_at') and pull.get('merge_commit_sha') == commit
                and pull['base']['ref'] == 'main' and pull['base']['repo']['full_name'] == repository
                and (pull['head'].get('repo') or {}).get('full_name') == repository):
            return pull
    raise NotReusable('this commit is not the merge of a pull request from this repository')


def newest_run(repository, head):
    runs = gh_json(f'repos/{repository}/actions/workflows/checks.yml/runs'
                   f'?event=pull_request&head_sha={head}&per_page=100')['workflow_runs']
    runs = [run for run in runs if run.get('head_sha') == head and run.get('event') == 'pull_request'
            and run.get('path') == WORKFLOW
            and (run.get('head_repository') or {}).get('full_name') == repository]
    run = max(runs, key=lambda run: run['id'], default=None)
    if run is None or run.get('status') != 'completed' or run.get('conclusion') != 'success':
        raise NotReusable('the pull request has no successful build of its final commit')
    return run


def find(repository, commit):
    """What the package jobs need to know about the merged pull request's build."""
    pull = merged_pull(repository, commit)
    run = newest_run(repository, pull['head']['sha'])
    listing = gh_json(f'repos/{repository}/actions/runs/{run["id"]}/artifacts?per_page=100')
    if listing['total_count'] > 100:
        raise NotReusable('unexpected number of artifacts')
    artifacts = {item['name']: {'id': item['id'], 'digest': item['digest'], 'size': item['size_in_bytes']}
                 for item in newest_per_name(listing['artifacts']) if not item['expired']}
    return {'pull': pull['number'], 'run': run['id'], 'artifacts': artifacts}


def download(repository, artifact, archive):
    if artifact['size'] > LIMIT:
        raise NotReusable('the artifact is too large')
    with archive.open('xb') as stream:
        subprocess.run(['gh', 'api', f'repos/{repository}/actions/artifacts/{int(artifact["id"])}/zip'],
                       check=True, stdin=subprocess.DEVNULL, stdout=stream, timeout=600)
    if 'sha256:' + digest(archive) != artifact['digest']:
        raise NotReusable('the artifact does not match its digest')


def attested_commit(archive, repository, pull, run):
    """The commit GitHub's certificate names as the source of this artifact's build in `run`."""
    ref = f'refs/pull/{pull}/merge'
    try:
        verified = json.loads(subprocess.run(
            ['gh', 'attestation', 'verify', str(archive), '--repo', repository,
             '--signer-workflow', f'{repository}/{WORKFLOW}', '--source-ref', ref, '--format', 'json'],
            check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, timeout=120).stdout)
    except subprocess.SubprocessError as error:
        raise NotReusable('the artifact has no attestation from the pull request') from error
    invocation = re.compile(re.escape(f'https://github.com/{repository}/actions/runs/{run}/attempts/') + '[0-9]+')
    commits = set()
    for entry in verified:
        certificate = entry['verificationResult']['signature']['certificate']
        if (certificate.get('sourceRepositoryRef') == ref
                and certificate.get('githubWorkflowTrigger') == 'pull_request'
                and invocation.fullmatch(certificate.get('runInvocationURI') or '')
                and certificate.get('buildSignerDigest') == certificate.get('sourceRepositoryDigest')):
            commits.add(certificate.get('sourceRepositoryDigest') or '')
    if len(commits) != 1 or not re.fullmatch('[0-9a-f]{40}', next(iter(commits))):
        raise NotReusable('the artifact has no attestation from the build of the final commit')
    return commits.pop()


def expected_output(package):
    """The derivation and outputs of one package in this checkout, evaluated as the build step does."""
    expression = ('value: { drvPath = value.drvPath; '
                  'outputs = map (name: value.${name}.outPath) value.outputs; }')
    return json.loads(subprocess.run(
        ['nix', 'eval', '--json', f'.#packages.aarch64-linux.{package}', '--apply', expression],
        check=True, cwd=ROOT, stdout=subprocess.PIPE, text=True, timeout=600).stdout)


def reuse(repository, commit, source, package, out):
    if package in ALWAYS_BUILT:
        raise NotReusable('main always builds this package')
    if git('rev-parse', 'HEAD') != commit:
        raise NotReusable('the checkout is another commit')
    if not source:
        raise NotReusable('this commit has no pull request build to take over')
    source = json.loads(source)
    pull, run = int(source['pull']), int(source['run'])
    artifact = source['artifacts'].get(f'nix-{package}-closure')
    if artifact is None:
        raise NotReusable('the pull request did not build this package')
    names = ('build.json', 'closure.json', 'cache')
    if any((out / name).exists() for name in names):
        raise NotReusable('the output directory is in use')
    # On the same file system as `out`, so that the last step is a rename.
    with tempfile.TemporaryDirectory(prefix='.reuse-', dir=out) as directory:
        archive, unpacked = Path(directory) / 'artifact.zip', Path(directory) / 'unpacked'
        download(repository, artifact, archive)
        built_from = attested_commit(archive, repository, pull, run)
        git('fetch', '--quiet', '--no-tags', '--depth=1', f'https://github.com/{repository}.git', built_from)
        for path in SAME_FILES:
            if git('rev-parse', f'{built_from}:{path}') != git('rev-parse', f'{commit}:{path}'):
                raise NotReusable(f'{path} changed on main after the pull request was built')
        unpack(archive, unpacked)
        archive.unlink()
        if verified_cache(unpacked, expected_output(package)) is None:
            raise NotReusable('the pull request built another derivation, or exported no cache')
        if not (unpacked / 'closure.json').is_file():
            raise NotReusable('the artifact has no closure record')
        for name in names:
            shutil.move(unpacked / name, out / name)
    return run, pull


ERRORS = (NotReusable, subprocess.SubprocessError, OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--find', action='store_true')
    action.add_argument('--package')
    args = parser.parse_args()
    repository, commit = os.environ['GITHUB_REPOSITORY'], os.environ['GITHUB_SHA']
    if args.find:
        try:
            print('source=' + json.dumps(find(repository, commit), separators=(',', ':')))
        except ERRORS as error:
            print(f'Building every package here: {error}', file=sys.stderr)
            print('source=')
        return
    if not re.fullmatch('[a-z0-9][a-z0-9-]*', args.package):
        parser.error('unknown package')
    try:
        run, pull = reuse(repository, commit, os.environ.get('REUSE_SOURCE', ''), args.package, Path.cwd())
    except ERRORS as error:
        print(f'Building {args.package}: {error}', file=sys.stderr)
        print('reused=false')
        return
    print(f'::notice::{args.package}: reused the build of pull request #{pull} (run {run})', file=sys.stderr)
    print('reused=true')


if __name__ == '__main__':
    main()
