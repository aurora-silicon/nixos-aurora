#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Export and authenticate prebuilt unsigned NixOS image closures.

Used by images.yml to split heavy Arm64 Nix compilation (on the 32-vCPU
aurora-gcp-arm64 pool or hosted fallback) from privileged image assembly and
GitHub-hosted provenance attestation on ubuntu-24.04-arm.
"""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cache_inputs  # noqa: E402

REPOSITORY = cache_inputs.REPOSITORY
IMAGES_WORKFLOW = '.github/workflows/images.yml'
GCP_LABEL = cache_inputs.GCP_LABEL
DESKTOPS = frozenset({'minimal', 'kde', 'gnome'})
SHA256_DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
TRUSTED_KEY_PREFIXES = ('cache.nixos.org-1:', 'aurora-nixos-1:')
MAX_ARTIFACT_BYTES = 6 * 1024**3
MAX_EXPANDED_BYTES = 8 * 1024**3
MAX_ARCHIVE_ENTRIES = 60_000
CHUNK_SIZE = 200


def _chunks(items, size=CHUNK_SIZE):
    for offset in range(0, len(items), size):
        yield items[offset:offset + size]


def normalize_path_info(raw):
    if isinstance(raw, list):
        data = {item['path']: item for item in raw}
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError('Unexpected nix path-info payload')
    if not data or len(data) > MAX_ARCHIVE_ENTRIES:
        raise ValueError('Expected a bounded nonempty Nix closure')
    for path, info in data.items():
        if not cache_inputs.STORE_PATH.fullmatch(path) or not isinstance(info, dict):
            raise ValueError('Invalid store path entry in nix path-info')
        nar_hash = info.get('narHash', '')
        if not cache_inputs.NAR_HASH.fullmatch(nar_hash):
            raise ValueError('Invalid NAR hash in nix path-info: ' + path)
    return data


def topo_sort_unsigned(path_info):
    """Split path_info into (signed_paths, topologically_sorted_unsigned_paths)."""
    signed = []
    unsigned = {}
    for path, info in path_info.items():
        sigs = info.get('signatures') or []
        if any(isinstance(sig, str) and sig.startswith(TRUSTED_KEY_PREFIXES) for sig in sigs):
            signed.append(path)
        else:
            unsigned[path] = info

    unsigned_set = set(unsigned)
    indegree = {path: 0 for path in unsigned_set}
    dependents = {path: [] for path in unsigned_set}
    for path, info in unsigned.items():
        for ref in info.get('references') or []:
            if ref != path and ref in unsigned_set:
                indegree[path] += 1
                dependents[ref].append(path)

    queue = deque(sorted(path for path, deg in indegree.items() if deg == 0))
    order = []
    while queue:
        node = queue.popleft()
        order.append(node)
        for dep in sorted(dependents[node]):
            indegree[dep] -= 1
            if indegree[dep] == 0:
                queue.append(dep)

    if len(order) != len(unsigned_set):
        # Cyclic self/mutual references are rare in Nix but possible in some
        # fixed-output/runtime-ref graphs; append remaining deterministically.
        remaining = sorted(unsigned_set - set(order))
        order.extend(remaining)

    return sorted(signed), order


def export_closures(desktop, roots, proof_path, cache_dir, manifest_path, *, commit=None):
    if desktop not in DESKTOPS:
        raise ValueError('Unknown desktop profile: ' + str(desktop))
    commit = commit or subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Expected a full 40-hex source commit')

    proof = json.loads(Path(proof_path).read_text())
    if proof.get('schema') != 1 or proof.get('commit') != commit:
        raise ValueError('Import proof does not match current commit')

    resolved_roots = {}
    for label, path in roots.items():
        resolved = os.path.realpath(path)
        if not cache_inputs.STORE_PATH.fullmatch(resolved):
            raise ValueError(f'Root {label} did not resolve to a Nix store path: {resolved}')
        resolved_roots[label] = resolved

    raw_info = json.loads(subprocess.check_output(
        ['nix', 'path-info', '--json', '--recursive', *resolved_roots.values()],
        text=True,
    ))
    path_info = normalize_path_info(raw_info)
    signed_paths, unsigned_order = topo_sort_unsigned(path_info)
    unsigned_hashes = {path: path_info[path]['narHash'] for path in unsigned_order}

    cache_dir = Path(cache_dir)
    if cache_dir.exists():
        shutil.rmtree(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    if unsigned_order:
        cache_uri = cache_dir.resolve().as_uri() + '?compression=zstd'
        for batch in _chunks(unsigned_order):
            subprocess.run(['nix', 'copy', '--no-recursive', '--to', cache_uri, *batch], check=True)
        subprocess.run(['nix', 'store', 'verify', '--store', cache_dir.resolve().as_uri(), '--all', '--no-trust'],
                       check=True)

    manifest = {
        'schema': 1,
        'commit': commit,
        'desktop': desktop,
        'roots': resolved_roots,
        'signedPaths': signed_paths,
        'unsignedOrder': unsigned_order,
        'narHashes': unsigned_hashes,
    }
    Path(manifest_path).write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Exported image closures for {desktop}: {len(unsigned_order)} unsigned NARs, '
          f'{len(signed_paths)} signed paths left to normal Nix substitution')
    return manifest


def closures_job_invocations(run_id, *, use_gcp, repository=REPOSITORY, jobs=None, api=None):
    """Return attested invocation URI -> job ID mapping for verified closures jobs in this run."""
    if type(run_id) is not int or run_id <= 0 or repository != REPOSITORY:
        return {}
    if jobs is None:
        fetch = api or cache_inputs.gh_json
        pages = fetch(f'repos/{repository}/actions/runs/{run_id}/jobs?filter=all&per_page=100', paginate=True)
        jobs = [job for page in pages for job in page['jobs']]
    invocations = {}
    for job in jobs:
        if (job.get('name') != 'closures'
                or job.get('run_id') != run_id
                or job.get('status') != 'completed'
                or job.get('conclusion') != 'success'
                or type(job.get('run_attempt')) is not int or job['run_attempt'] <= 0
                or type(job.get('id')) is not int or job['id'] <= 0):
            continue
        if use_gcp:
            if (job.get('runner_group_name') != GCP_LABEL
                    or GCP_LABEL not in (job.get('labels') or ())):
                continue
        else:
            if job.get('runner_group_name') == GCP_LABEL or GCP_LABEL in (job.get('labels') or ()):
                continue
        uri = f'https://github.com/{repository}/actions/runs/{run_id}/attempts/{job["run_attempt"]}'
        invocations[uri] = job['id']
    return invocations


def verify_closures_attestation(archive, commit, invocations, *, use_gcp, repository=REPOSITORY):
    if not invocations:
        raise ValueError('No eligible completed closures job found for this workflow run')
    command = [
        'gh', 'attestation', 'verify', str(archive),
        '--repo', repository,
        '--signer-workflow', f'{repository}/{IMAGES_WORKFLOW}',
        '--source-digest', commit,
        '--signer-digest', commit,
        '--format', 'json',
    ]
    if use_gcp:
        command += ['--source-ref', 'refs/heads/main']
    else:
        command += ['--deny-self-hosted-runners']
    expected_env = 'self-hosted' if use_gcp else 'github-hosted'
    verified = subprocess.check_output(command, text=True)
    for entry in json.loads(verified):
        cert = entry['verificationResult']['signature']['certificate']
        invocation = cert.get('runInvocationURI')
        if cert.get('runnerEnvironment') == expected_env and invocation in invocations:
            return invocation, expected_env
    raise ValueError(f'{Path(archive).name}: no matching {expected_env} attestation for this run')


def unpack_closures_archive(archive, directory):
    with zipfile.ZipFile(archive) as package:
        entries = package.infolist()
        total_size = sum(item.file_size for item in entries)
        if len(entries) > MAX_ARCHIVE_ENTRIES or total_size > MAX_EXPANDED_BYTES:
            raise ValueError('Expanded closures artifact exceeds its budget')
        names = set()
        for item in entries:
            path = Path(item.filename)
            mode = (item.external_attr >> 16) & 0o170000
            if (path.is_absolute() or '..' in path.parts or '\\' in item.filename
                    or item.filename in names or mode not in (0, 0o040000, 0o100000)):
                raise ValueError('Unsafe closures artifact entry: ' + item.filename)
            names.add(item.filename)
            if not (item.filename in ('build-import.json', 'closure-manifest.json')
                    or (path.parts and path.parts[0] == 'closure-cache')):
                raise ValueError('Unexpected closures artifact path: ' + item.filename)
        if shutil.disk_usage(directory.parent).free < 6 * 1024**3 + total_size:
            raise ValueError('Insufficient disk space to unpack closures artifact')
        package.extractall(directory)


def import_closures(run_id, artifact_id, artifact_digest, desktop, *, use_gcp, output_path,
                    commit=None, api=None):
    if desktop not in DESKTOPS:
        raise ValueError('Unknown desktop profile: ' + str(desktop))
    if type(run_id) is not int or run_id <= 0 or type(artifact_id) is not int or artifact_id <= 0:
        raise ValueError('Positive integer run_id and artifact_id are required')
    if not SHA256_DIGEST.fullmatch(artifact_digest):
        raise ValueError('Expected a sha256:<hex> artifact digest')
    commit = commit or subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Expected a full 40-hex source commit')

    fetch = api or cache_inputs.gh_json
    artifact = fetch(f'repos/{REPOSITORY}/actions/artifacts/{artifact_id}')
    expected_name = f'nixos-{desktop}-closures'
    if (artifact.get('name') != expected_name
            or artifact.get('expired')
            or artifact.get('digest') != artifact_digest
            or (artifact.get('workflow_run') or {}).get('id') != run_id
            or artifact.get('size_in_bytes', 0) > MAX_ARTIFACT_BYTES):
        raise ValueError('Closures artifact metadata does not match this workflow run')

    invocations = closures_job_invocations(run_id, use_gcp=use_gcp, api=fetch)
    with tempfile.TemporaryDirectory(prefix='aurora-image-closures-') as temporary:
        staging = Path(temporary)
        archive = staging / f'{expected_name}.zip'
        with archive.open('xb') as stream:
            subprocess.run(['gh', 'api', f'repos/{REPOSITORY}/actions/artifacts/{artifact_id}/zip'],
                           stdout=stream, check=True)
        if 'sha256:' + cache_inputs.digest(archive) != artifact_digest:
            raise ValueError('Downloaded closures artifact digest mismatch')

        invocation, runner_env = verify_closures_attestation(archive, commit, invocations, use_gcp=use_gcp)

        unpacked = staging / 'unpacked'
        unpacked.mkdir()
        unpack_closures_archive(archive, unpacked)

        manifest_file = unpacked / 'closure-manifest.json'
        proof_file = unpacked / 'build-import.json'
        cache_dir = unpacked / 'closure-cache'
        if not manifest_file.is_file() or not proof_file.is_file():
            raise ValueError('Closures artifact is missing manifest or import proof')

        manifest = json.loads(manifest_file.read_text())
        proof = json.loads(proof_file.read_text())
        if (manifest.get('schema') != 1 or manifest.get('commit') != commit
                or manifest.get('desktop') != desktop
                or not isinstance(manifest.get('signedPaths'), list)
                or not isinstance(manifest.get('unsignedOrder'), list)
                or not isinstance(manifest.get('narHashes'), dict)):
            raise ValueError('Invalid or mismatched closure-manifest.json')
        if proof.get('schema') != 1 or proof.get('commit') != commit or not isinstance(proof.get('narHashes'), dict):
            raise ValueError('Invalid or mismatched build-import.json in closures artifact')

        signed_paths = manifest['signedPaths']
        unsigned_order = manifest['unsignedOrder']
        expected_hashes = manifest['narHashes']

        for path in signed_paths:
            if not cache_inputs.STORE_PATH.fullmatch(path):
                raise ValueError('Invalid signed store path in manifest: ' + str(path))
        for path in unsigned_order:
            if not cache_inputs.STORE_PATH.fullmatch(path):
                raise ValueError('Invalid unsigned store path in manifest: ' + str(path))
        if len(unsigned_order) != len(set(unsigned_order)) or set(unsigned_order) != set(expected_hashes.keys()):
            raise ValueError('closure-manifest.json unsignedOrder and narHashes disagree')
        for path, nar_hash in expected_hashes.items():
            if not cache_inputs.STORE_PATH.fullmatch(path) or not cache_inputs.NAR_HASH.fullmatch(nar_hash):
                raise ValueError('Invalid NAR hash in closure-manifest.json')

        # 1. Realise all signed upstream/Aurora cache paths using normal Nix signature trust.
        for batch in _chunks(signed_paths):
            subprocess.run(['nix-store', '--realise', '--max-jobs', '0', *batch], check=True)

        # 2. Verify and import the attested unsigned paths in topological order.
        if unsigned_order:
            if not cache_dir.is_dir():
                raise ValueError('Closures artifact omits closure-cache directory')
            cache_uri = cache_dir.resolve().as_uri()
            subprocess.run(['nix', 'store', 'verify', '--store', cache_uri, '--all', '--no-trust'], check=True)
            actual_info = normalize_path_info(json.loads(subprocess.check_output(
                ['nix', 'path-info', '--store', cache_uri, '--json', '--all'], text=True)))
            actual_hashes = {path: info['narHash'] for path, info in actual_info.items()}
            if actual_hashes != expected_hashes:
                raise ValueError('Exported closure-cache NAR hashes do not match closure-manifest.json')
            for batch in _chunks(unsigned_order):
                subprocess.run(['nix', 'copy', '--no-check-sigs', '--no-recursive', '--from', cache_uri, *batch],
                               check=True)

        merged_hashes = dict(proof['narHashes'])
        for path, nar_hash in expected_hashes.items():
            if path in merged_hashes and merged_hashes[path] != nar_hash:
                raise ValueError('Conflicting NAR hash between build-import.json and closure-manifest.json: ' + path)
            merged_hashes[path] = nar_hash

        merged_proof = {
            **proof,
            'narHashes': merged_hashes,
            'closures_import': {
                'schema': 1,
                'run_id': run_id,
                'artifact_id': artifact_id,
                'artifact_digest': artifact_digest,
                'runner_environment': runner_env,
                'invocation_uri': invocation,
                'job_id': invocations[invocation],
                'unsigned_count': len(unsigned_order),
                'signed_count': len(signed_paths),
            },
        }
        Path(output_path).write_text(json.dumps(merged_proof, indent=2) + '\n')
        print(f'Imported verified closures for {desktop}: {len(unsigned_order)} unsigned NARs '
              f'({runner_env}), {len(signed_paths)} signed paths realised')
        return merged_proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)

    exp = sub.add_parser('export')
    exp.add_argument('--desktop', required=True, choices=sorted(DESKTOPS))
    exp.add_argument('--proof', type=Path, required=True)
    exp.add_argument('--cache-dir', type=Path, required=True)
    exp.add_argument('--manifest', type=Path, required=True)
    exp.add_argument('--system', required=True)
    exp.add_argument('--installer', required=True)
    exp.add_argument('--aura', required=True)
    exp.add_argument('--grub', required=True)
    exp.add_argument('--stage2', required=True)

    imp = sub.add_parser('import')
    imp.add_argument('--run-id', type=int, required=True)
    imp.add_argument('--artifact-id', type=int, required=True)
    imp.add_argument('--artifact-digest', required=True)
    imp.add_argument('--desktop', required=True, choices=sorted(DESKTOPS))
    imp.add_argument('--use-gcp', required=True, choices=('true', 'false'))
    imp.add_argument('--output', type=Path, required=True)

    args = parser.parse_args()
    if args.command == 'export':
        export_closures(
            args.desktop,
            {
                'system': args.system,
                'installer': args.installer,
                'aura': args.aura,
                'grub': args.grub,
                'stage2': args.stage2,
            },
            args.proof,
            args.cache_dir,
            args.manifest,
        )
    else:
        import_closures(
            args.run_id,
            args.artifact_id,
            args.artifact_digest,
            args.desktop,
            use_gcp=(args.use_gcp == 'true'),
            output_path=args.output,
        )


if __name__ == '__main__':
    main()
