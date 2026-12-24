#!/usr/bin/env python3
"""Shared validation and transport for native CI cache artifacts.

Image imports and signed publication keep their own acceptance policies.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'aurora-silicon/nixos-aurora'
WORKFLOW = '.github/workflows/checks.yml'
WORKFLOW_ID = 388347633
GCP_LABEL = 'aurora-gcp-arm64'
# Ubicloud (AURORA_UBICLOUD_ARM64): single-use repository-level runners in the Default
# group, named by their Ubicloud id; checks.yml pool picks the label per package.
# The same packages use the 32-core size on Namespace. The 8-core label stays
# valid for them: older builds have it.
NAMESPACE_LARGE_LABEL = 'nscloud-ubuntu-24.04-arm64-32x64'
LARGE_PACKAGES = frozenset({'chromium', 'kernel', 'kernel-edge', 'mesa', 'mesa-edge'})
UBICLOUD_RUNNER_NAME = re.compile(r'gr[0-9a-z]{24}')


def ubicloud_label(package):
    return 'ubicloud-standard-30-arm' if package in LARGE_PACKAGES else 'ubicloud-standard-16-arm'


# Preserve the package allowlist shared by the planner and receipt verifier.
# Namespace runners auto-disable Nix sandboxing, which leaks Ubuntu's
# /etc/os-release into plasma-workspace's CMake (tripping UBUNTU_PACKAGEKIT
# alongside GLIBC_LOCALE_PREGENERATED) and stalls udisks's build. So udisks
# stays on hosted runners, and checks.yml sends kde-desktop and gnome-desktop only
# to Ubicloud, which keeps the sandbox, or to a hosted runner.
GCP_PACKAGES = frozenset({
    'aura', 'chromium', 'docker', 'fex', 'firefox', 'fprintd', 'gnome-desktop', 'gnome-shell',
    'kde-desktop', 'kernel', 'lavapipe', 'libfprint',
    'libva-v4l2-request-avd', 'lsp-plugins', 'mesa', 'mutter',
    'networkmanager', 'pipewire', 'plymouth', 'rusticl',
    'kernel-edge', 'mesa-edge', 'lavapipe-edge', 'rusticl-edge',
})
# FEX guest Mesa contains x86 code, so it builds on x86 and never in the arm64 pool.
X86_PACKAGES = frozenset({'fex-mesa', 'fex-mesa-edge'})
STORE_PATH = re.compile(r'/nix/store/[a-z0-9]{32}-[^/\s]+')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def gh_json(route, *, paginate=False):
    args = ['gh', 'api']
    if paginate:
        args += ['--paginate', '--slurp']
    args.append(route)
    return json.loads(subprocess.check_output(args))


def validate_build(metadata, ancestor):
    commit = metadata.get('head_sha', '')
    if (metadata.get('conclusion') != 'success'
            or metadata.get('head_repository', {}).get('full_name') != REPOSITORY
            or metadata.get('event') not in ('push', 'workflow_dispatch')
            or (metadata.get('event') == 'push' and metadata.get('head_branch') != 'main')
            or metadata.get('path') != WORKFLOW
            or not re.fullmatch('[a-f0-9]{40}', commit) or not ancestor(commit)):
        raise ValueError('Not a successful merged native main-branch or manual build')


def expected_outputs(commit=None):
    commit = commit or subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if not re.fullmatch('[a-f0-9]{40}', commit):
        raise ValueError('Expected a full source commit')
    reference = 'git+' + ROOT.as_uri() + '?rev=' + commit
    expression = ('packages: builtins.mapAttrs (_: value: { drvPath = value.drvPath; '
                  'outputs = map (name: value.${name}.outPath) value.outputs; }) packages')
    return json.loads(subprocess.check_output([
        'nix', 'eval', '--json', reference + '#packages.aarch64-linux', '--apply', expression,
    ], text=True))


def require_coverage(expected, covered):
    missing = sorted(name for name, item in expected.items() if not set(item['outputs']) <= covered)
    if missing:
        raise ValueError('Cache omits current hardware outputs: ' + ', '.join(missing))


def graphics_evidence(path):
    """checks.yml keeps the graphics package's generation switch evidence
    (graphics-generation/*.txt and *.sha256) beside its build record. It is
    extracted with the artifact but never read or published from here."""
    return (path.parts[:1] == ('graphics-generation',)
            and (len(path.parts) == 1 or len(path.parts) == 2 and path.suffix in ('.txt', '.sha256')))


def unpack(archive, directory):
    with zipfile.ZipFile(archive) as package:
        entries = package.infolist()
        if len(entries) > 30_000 or sum(item.file_size for item in entries) > 4 * 1024**3:
            raise ValueError('Expanded cache artifact exceeds its budget')
        names = set()
        for item in entries:
            path = Path(item.filename)
            mode = (item.external_attr >> 16) & 0o170000
            if (path.is_absolute() or '..' in path.parts or '\\' in item.filename
                    or item.filename in names or mode not in (0, 0o040000, 0o100000)):
                raise ValueError('Unsafe cache artifact entry')
            names.add(item.filename)
            if not (path.parts and path.parts[0] == 'cache'
                    or item.filename in ('build.json', 'closure.json')
                    or graphics_evidence(path)):
                raise ValueError('Unexpected cache artifact path')
        # Budget the extracted input plus a verified merged copy before writing.
        peak = 2 * sum(item.file_size for item in entries)
        if shutil.disk_usage(directory.parent).free < 10 * 1024**3 + peak:
            raise ValueError('Insufficient space for extraction and the merged cache')
        package.extractall(directory)


def current_build(record, expected):
    return (isinstance(record, list) and len(record) == 1
            and record[0].get('drvPath') == expected['drvPath']
            and isinstance(record[0].get('outputs'), dict)
            and set(record[0]['outputs'].values()) == set(expected['outputs']))


SIGNED_FIELDS = ('StorePath', 'NarHash', 'NarSize', 'References')
TRANSPORT_FIELDS = ('Compression', 'FileHash', 'FileSize')


def cache_fields(text):
    result = {}
    for line in text.splitlines():
        name, value = line.split(': ', 1)
        if name != 'Sig' and name in result:
            raise ValueError('duplicate cache metadata field: ' + name)
        if name != 'Sig':
            result[name] = value
    for name in (*SIGNED_FIELDS, *TRANSPORT_FIELDS, 'URL'):
        if name not in result:
            raise ValueError('missing cache metadata field: ' + name)
    return result


def signed_identity(values):
    return tuple(values[name] for name in SIGNED_FIELDS)


def narinfo_identity(path):
    """Every narinfo field except signatures, which independent exports may differ in."""
    return [line for line in path.read_text().splitlines() if not line.startswith('Sig: ')]


def merge_file(source, target):
    if source.is_symlink() or not source.is_file():
        raise ValueError('Cache input must be a regular file')
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if digest(source) != digest(target):
            # Independently verified exports may carry different signature sets.
            # Keep the first valid signature only when every other field agrees.
            if source.suffix != '.narinfo':
                raise ValueError('Conflicting cache transport: ' + source.name)
            if narinfo_identity(source) != narinfo_identity(target):
                raise ValueError('Conflicting cache identity: ' + source.name)
    else:
        shutil.copyfile(source, target)
        if digest(source) != digest(target):
            raise ValueError('Cache copy verification failed')


def store_paths(directory):
    result = set()
    for path in directory.glob('*.narinfo'):
        if (path.is_symlink() or path.stat().st_size > 1024**2
                or not re.fullmatch('[a-z0-9]{32}[.]narinfo', path.name)):
            raise ValueError('Unsafe NAR metadata filename')
        lines = [line.removeprefix('StorePath: ') for line in path.read_text().splitlines()
                 if line.startswith('StorePath: ')]
        if len(lines) != 1 or not STORE_PATH.fullmatch(lines[0]):
            raise ValueError('Invalid signed store path')
        if path.stem != Path(lines[0]).name.split('-', 1)[0]:
            raise ValueError('Store path does not match metadata filename')
        result.add(lines[0])
    return result


class MissingOutputs(ValueError):
    def __init__(self, packages):
        super().__init__('Current output proofs missing for: ' + ', '.join(packages))
        self.packages = packages


def newest_per_name(artifacts):
    """A re-run job uploads under the same name; only the newest upload
    belongs to the attempt that made the run succeed."""
    newest = {}
    for artifact in artifacts:
        current = newest.get(artifact['name'])
        if current is None or (artifact.get('created_at', ''), artifact['id']) > (current.get('created_at', ''), current['id']):
            newest[artifact['name']] = artifact
    return sorted(newest.values(), key=lambda artifact: artifact['name'])


def attests(commit):
    workflow = subprocess.run(['git', 'show', f'{commit}:{WORKFLOW}'], cwd=ROOT,
                              capture_output=True, text=True)
    return 'actions/attest-build-provenance' in workflow.stdout


def gcp_build_invocations(metadata, package, *, repository=REPOSITORY, jobs=None, api=None):
    """Return signed invocation URIs mapped to successful, eligible GitHub job IDs."""
    run = metadata.get('id')
    if (repository != REPOSITORY or package not in GCP_PACKAGES | X86_PACKAGES
            or type(run) is not int or run <= 0
            or metadata.get('head_branch') != 'main'
            or metadata.get('workflow_id') != WORKFLOW_ID or metadata.get('path') != WORKFLOW
            or metadata.get('event') not in ('push', 'workflow_dispatch')
            or metadata.get('status') != 'completed' or metadata.get('conclusion') != 'success'
            or (metadata.get('head_repository') or {}).get('full_name') != repository):
        return {}
    if jobs is None:
        fetch = api or gh_json
        pages = fetch(f'repos/{repository}/actions/runs/{run}/jobs?filter=all&per_page=100', paginate=True)
        jobs = (job for page in pages for job in page['jobs'])
    name = f'hardware ({package})'

    def namespace_x86(job):
        return (job.get('runner_group_name') == 'Default' and job.get('runner_group_id') == 1
                and job.get('labels') == ['namespace-profile-linux-amd64-build']
                and (job.get('runner_name') or '').startswith('nsc-runner-'))

    def managed_arm64(job):
        # Keep the existing receipt schema for carried snapshots. A new
        # profile must match GitHub's exact assignment as well as the job.
        return ((job.get('runner_group_name') == GCP_LABEL and GCP_LABEL in (job.get('labels') or ()))
                or (package != 'firefox'
                    and job.get('runner_group_name') == 'Default' and job.get('runner_group_id') == 1
                    and (job.get('labels') == ['namespace-profile-linux-arm64-8x16']
                         or package in LARGE_PACKAGES and job.get('labels') == [NAMESPACE_LARGE_LABEL])
                    and (job.get('runner_name') or '').startswith('nsc-runner-'))
                or (package != 'firefox'
                    and job.get('runner_group_name') == 'Default' and job.get('runner_group_id') == 1
                    and job.get('labels') == [ubicloud_label(package)]
                    and UBICLOUD_RUNNER_NAME.fullmatch(job.get('runner_name') or '') is not None))

    managed = namespace_x86 if package in X86_PACKAGES else managed_arm64
    return {
        f'https://github.com/{repository}/actions/runs/{run}/attempts/{job["run_attempt"]}': job['id']
        for job in jobs
        if job.get('name') == name and job.get('run_id') == run
        and job.get('status') == 'completed' and job.get('conclusion') == 'success'
        and managed(job)
        and type(job.get('run_attempt')) is int and job['run_attempt'] > 0
        and type(job.get('id')) is int and job['id'] > 0
    }


def verify_attestation(archive, commit, gcp_invocations=None, *, repository=REPOSITORY):
    """Return the attested managed runner invocation, or None for a verified hosted artifact."""
    command = ['gh', 'attestation', 'verify', str(archive), '--repo', repository,
               '--signer-workflow', f'{repository}/{WORKFLOW}', '--source-digest', commit]
    if not gcp_invocations:
        subprocess.run([*command, '--deny-self-hosted-runners'], check=True, stdout=subprocess.DEVNULL)
        return None
    verified = subprocess.check_output([*command, '--source-ref', 'refs/heads/main',
                                        '--signer-digest', commit, '--format', 'json'], text=True)
    for entry in json.loads(verified):
        certificate = entry['verificationResult']['signature']['certificate']
        invocation = certificate.get('runInvocationURI')
        if certificate.get('runnerEnvironment') == 'self-hosted' and invocation in gcp_invocations:
            return invocation
    raise ValueError(f'{Path(archive).name}: no attestation from the expected Aurora GCP runner job')


@contextmanager
def authenticated_artifact(artifact, commit, *, require_attestation=True,
                           gcp_invocations=None, provenance=None, parent=None):
    """Yield bounded extracted bytes after digest and provenance verification."""
    if artifact['expired'] or artifact['size_in_bytes'] > 2 * 1024**3:
        raise ValueError('Required artifact is unavailable or exceeds its budget')
    if gcp_invocations and not require_attestation:
        raise ValueError('GCP runner artifacts always require build provenance attestation')
    with tempfile.TemporaryDirectory(prefix='aurora-cache-input-', dir=parent) as temporary:
        staging = Path(temporary)
        if shutil.disk_usage(staging).free < 10 * 1024**3 + 6 * 1024**3:
            raise ValueError('Insufficient space for a bounded cache import')
        archive = staging / 'artifact.zip'
        with archive.open('xb') as stream:
            subprocess.run(['gh', 'api', f'repos/{REPOSITORY}/actions/artifacts/{artifact["id"]}/zip'],
                           stdout=stream, check=True)
        if 'sha256:' + digest(archive) != artifact['digest']:
            raise ValueError('Native artifact digest mismatch')
        if require_attestation:
            if gcp_invocations:
                invocation = verify_attestation(archive, commit, gcp_invocations)
                if provenance is not None:
                    provenance.update({
                        'schema': 1,
                        'source_sha': commit,
                        'invocation_uri': invocation,
                        'job_id': gcp_invocations[invocation],
                    })
            else:
                verify_attestation(archive, commit)
        unpack(archive, staging / 'unpacked')
        yield staging / 'unpacked'


def verified_cache(source, expected):
    """Return a matching build and complete verified cache, or skip a stale one."""
    if not (source / 'build.json').is_file() or not (source / 'cache').is_dir():
        return None
    build = json.loads((source / 'build.json').read_text())
    if not current_build(build, expected):
        return None
    cache = source / 'cache'
    subprocess.run(['nix', 'store', 'verify', '--store', cache.as_uri(), '--all', '--no-trust'], check=True)
    paths = store_paths(cache)
    if not set(expected['outputs']) <= paths:
        raise ValueError('The verified cache omits a declared output')
    return build, cache, paths


NAR_HASH = re.compile(r'sha256-[A-Za-z0-9+/]{43}=')


def nar_hashes(data):
    if isinstance(data, list):
        data = {item['path']: item for item in data}
    if not isinstance(data, dict) or not data or len(data) > 30_000:
        raise ValueError('Expected a bounded nonempty Nix closure')
    result = {}
    for path, info in data.items():
        value = info.get('narHash', '') if isinstance(info, dict) else ''
        if not STORE_PATH.fullmatch(path) or not NAR_HASH.fullmatch(value):
            raise ValueError('Invalid Nix closure path or NAR hash')
        result[path] = value
    return result


DEFAULT_CACHE_PRIORITY = 50


def normalize_cache_info(text, *, priority=DEFAULT_CACHE_PRIORITY):
    """Ensure nix-cache-info advertises mass query support and lower priority than cache.nixos.org.

    nix copy --to file:// writes only StoreDir: /nix/store, which Nix treats as
    default Priority 40 (tied with cache.nixos.org). Setting WantMassQuery: 1
    and Priority: 50 lets Nix check cache.nixos.org first for upstream nixpkgs
    paths and query Aurora only for paths absent upstream.
    """
    fields = {}
    order = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        name, sep, value = line.partition(': ')
        if not sep or not name or not value:
            raise ValueError(f'malformed nix-cache-info line: {raw!r}')
        if name in fields:
            raise ValueError(f'duplicate nix-cache-info field: {name}')
        fields[name] = value
        order.append(name)
    if fields.get('StoreDir') != '/nix/store':
        raise ValueError('nix-cache-info must declare StoreDir: /nix/store')
    if 'WantMassQuery' not in fields:
        fields['WantMassQuery'] = '1'
        order.append('WantMassQuery')
    if 'Priority' not in fields:
        fields['Priority'] = str(priority)
        order.append('Priority')
    return ''.join(f'{name}: {fields[name]}\n' for name in order)
