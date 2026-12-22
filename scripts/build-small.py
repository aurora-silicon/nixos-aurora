#!/usr/bin/env python3
"""Build small packages one after another in one job.

    build-small.py --output DIRECTORY PACKAGE...

Each package gets DIRECTORY/<n> with the files its own hardware job would
upload: build.json, closure.json and cache/. One that fails does not stop the
others. The step outputs name<n>=PACKAGE say which directories are complete.
The summary has one line per package, and the exit status is 1 if any failed.

On main a build of the merged pull request is taken over where possible
(reuse-pr-build.py, REUSE_SOURCE). A pull request from a fork exports no cache:
it cannot sign, so nothing would read it (EXPORT=false).
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'


def run(*command, **options):
    return subprocess.run([str(part) for part in command], check=True, cwd=ROOT, text=True, **options)


def reuse(package, directory):
    if not os.environ.get('REUSE_SOURCE'):
        return False
    result = subprocess.run([sys.executable, str(SCRIPTS / 'reuse-pr-build.py'), '--package', package],
                            cwd=directory, stdout=subprocess.PIPE, text=True)
    return result.returncode == 0 and result.stdout.strip() == 'reused=true'


def build(package, directory, export):
    run(sys.executable, SCRIPTS / 'prefetch-sources.py', '--jobs', '4', package)
    built = run('nix', 'build', '--no-link', '--max-jobs', '1', '--cores', os.cpu_count() or 1, '--print-build-logs',
                '--json', f'.#packages.aarch64-linux.{package}^*', stdout=subprocess.PIPE).stdout
    (directory / 'build.json').write_text(built)
    outputs = [path for item in json.loads(built) for path in item['outputs'].values()]
    if not outputs:
        raise ValueError('the build has no output')
    with (directory / 'closure.json').open('x') as stream:
        run('nix', 'path-info', '--json', '--recursive', *outputs, stdout=stream)
    run('nix', 'store', 'verify', '--recursive', *outputs)
    if export:
        run('bash', SCRIPTS / 'export-cache', directory / 'cache', *outputs)
        run('nix', 'store', 'verify', '--store', (directory / 'cache').as_uri(), '--all', '--no-trust')


def build_all(packages, output, export):
    """-> [(package, result, seconds)]. Directories of failed packages are removed."""
    rows = []
    for number, package in enumerate(packages, 1):
        directory = output / str(number)
        directory.mkdir(parents=True)
        started = time.monotonic()
        print(f'::group::{package}', flush=True)
        try:
            result = 'taken over from the pull request' if reuse(package, directory) else None
            if result is None:
                build(package, directory, export)
                result = 'built'
        except (subprocess.SubprocessError, OSError, KeyError, TypeError, ValueError) as error:
            result, reason = 'FAILED', error
            shutil.rmtree(directory)
        print('::endgroup::', flush=True)
        if result == 'FAILED':
            print(f'::error::{package} failed: {reason}', flush=True)
        rows.append((package, result, time.monotonic() - started))
    return rows


def append(variable, text):
    if os.environ.get(variable):
        with open(os.environ[variable], 'a') as stream:
            stream.write(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('packages', nargs='+')
    args = parser.parse_args()
    if any(not re.fullmatch('[a-z0-9][a-z0-9-]*', package) for package in args.packages):
        parser.error('invalid package name')
    rows = build_all(args.packages, args.output.resolve(), os.environ.get('EXPORT') != 'false')
    append('GITHUB_OUTPUT', ''.join(f'name{number}={package}\n' for number, (package, result, _)
                                    in enumerate(rows, 1) if result != 'FAILED'))
    summary = '| package | result | seconds |\n| --- | --- | --- |\n' + ''.join(
        f'| {package} | {result} | {seconds:.0f} |\n' for package, result, seconds in rows)
    append('GITHUB_STEP_SUMMARY', summary)
    print(summary, flush=True)
    return 1 if any(result == 'FAILED' for _, result, _ in rows) else 0


if __name__ == '__main__':
    raise SystemExit(main())
