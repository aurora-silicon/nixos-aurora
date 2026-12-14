#!/usr/bin/env python3
"""Collect current Nix outputs from authenticated native CI cache artifacts."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cache_inputs import (  # noqa: E402
    ROOT, REPOSITORY, MissingOutputs, authenticated_artifact, attests,
    expected_outputs, gcp_build_invocations, gh_json, merge_file,
    narinfo_identity, newest_per_name, store_paths, validate_build, verified_cache,
)


def collect(runs, output, previous):
    if output.exists():
        raise ValueError('Use a new candidate cache directory')
    expected = expected_outputs()
    covered = store_paths(previous) if previous else set()
    previous_narinfos = {Path(path).name.split('-', 1)[0] + '.narinfo' for path in covered}
    needed = {name for name, item in expected.items() if not set(item['outputs']) <= covered}
    output.mkdir(parents=True)
    records = []
    served = {}
    superseded = []
    for run in runs:
        if not needed:
            break
        metadata = gh_json(f'repos/{REPOSITORY}/actions/runs/{run}')
        validate_build(metadata, lambda commit: subprocess.run(
            ['git', 'merge-base', '--is-ancestor', commit, 'HEAD'], cwd=ROOT).returncode == 0)
        listing = gh_json(f'repos/{REPOSITORY}/actions/runs/{run}/artifacts?per_page=100')
        if listing['total_count'] > 100:
            raise ValueError('Unexpected native artifact matrix size')
        jobs_cache = {}

        def fetch_jobs(route, *, paginate=False):
            if route not in jobs_cache:
                jobs_cache[route] = gh_json(route, paginate=paginate)
            return jobs_cache[route]

        for artifact in newest_per_name(listing['artifacts']):
            match = re.fullmatch(r'nix-([a-z0-9-]+)-closure', artifact['name'])
            if match is None or match[1] not in needed:
                continue
            if artifact['expired']:
                continue
            gcp_invocations = gcp_build_invocations(metadata, match[1], api=fetch_jobs)
            provenance = {}
            with authenticated_artifact(artifact, metadata['head_sha'],
                                        require_attestation=attests(metadata['head_sha']),
                                        gcp_invocations=gcp_invocations,
                                        provenance=provenance,
                                        parent=output.parent) as source:
                verified = verified_cache(source, expected[match[1]])
                if verified is None:
                    continue
                build, cache, paths = verified
                needed_nars = set()
                narinfos = []
                for path in sorted(cache.rglob('*')):
                    if path.is_dir():
                        continue
                    relative = path.relative_to(cache)
                    if relative.name == 'nix-cache-info' and len(relative.parts) == 1:
                        merge_file(path, output / relative)
                    elif re.fullmatch(r'[a-z0-9]{32}[.]narinfo', str(relative)):
                        if relative.name in previous_narinfos:
                            # Reuse the immutable signed entry from the base snapshot.
                            # Re-exporting an already-published dependency risks
                            # conflicting with a non-deterministic rebuild (e.g.
                            # buildFHSEnv) that was not substituted during CI.
                            continue
                        narinfos.append((path, relative))
                    elif re.fullmatch(r'nar/[a-z0-9]+[.]nar[.](zst|xz)', str(relative)):
                        if path.is_symlink() or not path.is_file():
                            raise ValueError('Cache input must be a regular file')
                        continue
                    elif str(relative) == 'closure.json':
                        # closure.json is evidence, not a cache object.
                        continue
                    else:
                        raise ValueError('Unexpected exported cache file')
                own_outputs = set(expected[match[1]]['outputs'])
                origin = {'package': match[1], 'run': run, 'artifact_id': artifact['id']}
                for path, relative in narinfos:
                    if path.is_symlink() or not path.is_file():
                        raise ValueError('Cache input must be a regular file')
                    lines = path.read_text().splitlines()
                    urls = [line.removeprefix('URL: ') for line in lines if line.startswith('URL: ')]
                    if len(urls) != 1 or not re.fullmatch(r'nar/[a-z0-9]+[.]nar[.](zst|xz)', urls[0]):
                        raise ValueError('Unexpected exported NAR path')
                    stores = [line.removeprefix('StorePath: ') for line in lines if line.startswith('StorePath: ')]
                    if len(stores) != 1:
                        raise ValueError('Unexpected exported store path')
                    own = stores[0] in own_outputs
                    target = output / relative
                    if target.exists() and narinfo_identity(path) != narinfo_identity(target):
                        # Separate jobs rebuild shared, non-deterministic
                        # dependencies (graphics carries its own lavapipe).
                        # Each package's own job supplies its declared
                        # outputs, so out and debug come from one build;
                        # otherwise the first authenticated export is kept.
                        kept = served[relative.name]
                        if kept['own'] == own:
                            if own:
                                raise ValueError('Conflicting cache identity: ' + relative.name)
                            superseded.append({'store_path': stores[0], 'kept': kept['origin'],
                                               'skipped': origin})
                            continue
                        if kept['own']:
                            superseded.append({'store_path': stores[0], 'kept': kept['origin'],
                                               'skipped': origin})
                            continue
                        superseded.append({'store_path': stores[0], 'kept': origin,
                                           'skipped': kept['origin']})
                        del served[relative.name]
                        target.unlink()
                        if all(entry['url'] != kept['url'] for entry in served.values()):
                            (output / kept['url']).unlink(missing_ok=True)
                    needed_nars.add(urls[0])
                    merge_file(path, target)
                    served.setdefault(relative.name, {'own': own, 'url': urls[0], 'origin': origin})
                for nar in sorted(needed_nars):
                    source_nar = cache / nar
                    if source_nar.is_symlink() or not source_nar.is_file():
                        raise ValueError('Missing exported NAR archive')
                    merge_file(source_nar, output / nar)
                covered.update(paths)
                record = {'run': run, 'commit': metadata['head_sha'], 'artifact_id': artifact['id'],
                          'artifact_digest': artifact['digest'], 'package': match[1], 'build': build}
                if provenance:
                    record['gcp_provenance'] = {**provenance, 'run_id': metadata['id']}
                records.append(record)
                needed = {name for name in needed if not set(expected[name]['outputs']) <= covered}
                if not needed:
                    break
    if needed:
        raise MissingOutputs(sorted(needed))
    if not records:
        raise ValueError('The previous snapshot already covers every current output')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    return {'schema': 1, 'commit': commit, 'expected': expected, 'native_inputs': records,
            'superseded_copies': superseded, 'previous_metadata': previous is not None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous-metadata', type=Path)
    parser.add_argument('--missing-output', type=Path,
                        help='when outputs lack a current build, write the flake packages to rebuild and exit 3')
    args = parser.parse_args()
    if any(not re.fullmatch('[0-9]+', run) for run in args.runs):
        parser.error('Expected numeric native build IDs')
    try:
        proof = collect(args.runs, args.output.resolve(), args.previous_metadata)
    except MissingOutputs as error:
        if args.missing_output:
            args.missing_output.write_text(' '.join(error.packages) + '\n')
            print(error, file=sys.stderr)
            raise SystemExit(3)
        raise
    args.output.with_suffix('.json').write_text(json.dumps(proof, indent=2) + '\n')
    print(f'Authenticated {len(proof["native_inputs"])} native cache inputs')


if __name__ == '__main__':
    main()
