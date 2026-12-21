#!/usr/bin/env python3
"""Deploy the Nix binary cache and move the channel refs installed systems follow.

One cache serves every channel: it is content-addressed and cumulative, so it
holds the outputs of every commit either channel names. A channel is a Git
ref, `channel-testing` or `channel-stable`, pointing at a nixos-aurora commit
whose hardware outputs are in the live cache. channels.json on the `channels`
branch records which cache release is live and which commit each channel
serves, with history.

  assemble   authenticate a cache release for Pages and write the next state
  promote    check that a commit testing served may become stable
  record     commit the state and move the channel refs (after Pages deploy)
  hold       keep a new main commit on a branch until its channels moved
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'scripts'))
import updatelib as lib  # noqa: E402
from cache_inputs import (cache_fields, expected_outputs, require_coverage,  # noqa: E402
                          signed_identity, store_paths)
import edgelib  # noqa: E402

TAG = re.compile(r'cache-[A-Za-z0-9._-]+')
# channel-edge moves only with the adopted aurora-distributions Edge train (edgelib.edge_gate).
REFS = {'testing': 'channel-testing', 'stable': 'channel-stable', 'edge': 'channel-edge'}
# The workflow token may move a ref only to a commit whose workflow files exist
# on some branch. channel-hold.yml keeps each main commit on hold/<commit>.
HOLD = 'hold/'
HOLD_SERVED_DAYS = 30
CACHE_URL = 'https://pkgs.aurorasilicon.org/nixos-aurora/cache'


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def verify_attestation(directory, repository):
    sums = directory / 'SHA256SUMS'
    if not sums.exists():
        return 'none (snapshot predates attestations)'
    listed = {}
    for line in sums.read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        listed[name.lstrip('*')] = digest
    archive = directory / 'cache-metadata.tar.gz'
    for name in ('cache-metadata.tar.gz', 'manifest.json'):
        if listed.get(name) != lib.sha256_file(directory / name):
            raise ValueError('SHA256SUMS does not match ' + name)
    result = subprocess.run(['gh', 'attestation', 'verify', str(archive), '--repo', repository,
                             '--signer-workflow', f'{repository}/.github/workflows/publish-cache.yml',
                             '--deny-self-hosted-runners', '--format', 'json'],
                            check=True, capture_output=True, text=True)
    subjects = {(s['name'], s['digest']['sha256']) for v in json.loads(result.stdout)
                for s in v['verificationResult']['statement']['subject']}
    if not set(listed.items()) <= subjects:
        raise ValueError('the provenance attestation does not cover every snapshot asset')
    return 'verified'


def previous_commit(state, repository, tag):
    """The commit the live testing channel serves, or the newest older cache."""
    entry = state['channels'].get('testing')
    if entry and entry.get('commit'):
        return entry['commit']
    releases = lib.gh_api(f'repos/{repository}/releases?per_page=100')
    current = next(r for r in releases if r['tag_name'] == tag)
    older = sorted((r for r in releases
                    if TAG.fullmatch(r['tag_name']) and '.part' not in r['tag_name']
                    and r['created_at'] < current['created_at']),
                   key=lambda r: r['created_at'])
    return older[-1]['target_commitish'] if older else None


def pin_history(old_commit, new_commit, allow_downgrade):
    """Refuse moving any source pin to a commit older than the one served now."""
    if not old_commit or old_commit == new_commit:
        return []
    old = lib.json_at(ROOT, old_commit, 'sources.json')
    new = lib.json_at(ROOT, new_commit, 'sources.json')
    lines, downgrades = [], []
    for key in sorted(old.keys() & new.keys()):
        before, after = old[key], new[key]
        if before.get('commit') == after.get('commit'):
            continue
        try:
            same_repo = lib.repository_slug(before['repository']).lower() == lib.repository_slug(after['repository']).lower()
        except ValueError:
            same_repo = False
        if not same_repo:
            lines.append(f'{key}: moved from {before["repository"]} to {after["repository"]}')
            continue
        relation = lib.compare(lib.repository_slug(after['repository']), before['commit'], after['commit'])
        lines.append(f'{key}: {before["commit"][:12]} -> {after["commit"][:12]} ({relation["status"]})')
        if relation['status'] == 'behind':
            downgrades.append(key)
    if downgrades and not allow_downgrade:
        print('\n'.join(lines), file=sys.stderr)
        raise SystemExit('Pins would move backwards: ' + ', '.join(downgrades))
    return lines


def release_metadata(repository, tag, site, work):
    """Extract the release metadata without downloading NARs."""
    if not TAG.fullmatch(tag):
        raise ValueError('expected a cache-* release tag')
    download = Path(work) / 'release'
    download.mkdir(parents=True)
    lib.gh('release', 'download', tag, '--repo', repository, '--dir', str(download),
           '--pattern', 'cache-metadata.tar.gz', '--pattern', 'SHA256SUMS', '--pattern', 'manifest.json')
    provenance = verify_attestation(download, repository)
    release = lib.gh_api(f'repos/{repository}/releases/tags/{tag}')
    commit = release['target_commitish']
    if not lib.HEX40.fullmatch(commit) or not lib.is_ancestor(ROOT, commit, 'origin/main'):
        raise ValueError(f'{tag} does not target a commit on main')
    manifest = json.loads((download / 'manifest.json').read_text())
    if manifest.get('commit', commit) != commit:
        raise ValueError('Cache manifest does not name the release target commit')
    subprocess.run([sys.executable, str(ROOT / 'scripts/extract-cache-metadata.py'),
                    str(download / 'cache-metadata.tar.gz'), str(site)], check=True)
    return release, provenance


def authenticate_release(repository, tag, site, work):
    """Authenticate an immutable release without changing channel state."""
    release, provenance = release_metadata(repository, tag, site, work)
    commit = release['target_commitish']
    expected = expected_outputs(commit)
    require_coverage(expected, store_paths(Path(site) / 'cache'))
    subprocess.run([sys.executable, str(ROOT / 'scripts/verify-published-cache.py'), '--cache-dir',
                    str(Path(site) / 'cache'), '--public-key', str(ROOT / 'keys/cache.pub')], check=True)
    # Only the selected hardware outputs, not every historical dependency.
    names = {Path(path).name[:32] + '.narinfo' for item in expected.values() for path in item['outputs']}
    (Path(work) / 'hardware-narinfo.txt').write_text(''.join(n + '\n' for n in sorted(names)))
    return release, provenance


def authenticate(args):
    release, provenance = authenticate_release(args.repository, args.tag, Path(args.site), Path(args.work))
    print(f'Authenticated {args.tag} ({release["target_commitish"]}): {provenance}')


def check_live_cache(repository, live, candidate, work):
    """A selected publication base may differ from the cache users have."""
    if not live:
        return
    site = work / 'site'
    release, provenance = release_metadata(repository, live['tag'], site, work)
    if release['target_commitish'] != live['commit'] or provenance != 'verified':
        raise ValueError('Cannot verify the deployed cache metadata for ' + live['tag'])
    previous = site / 'cache'
    store_paths(previous)  # Validate filenames against the store paths as for the candidate.
    for before in previous.glob('*.narinfo'):
        after = candidate / before.name
        if not after.exists():
            continue
        old = cache_fields(before.read_text())
        new = cache_fields(after.read_text())
        if signed_identity(old) != signed_identity(new):
            raise ValueError(f'Cache would replace {old["StorePath"]} from {live["tag"]} '
                             f'({old["NarHash"]} -> {new["NarHash"]}). Use a new store path.')


def assemble(args):
    repository = args.repository
    state = lib.load_channels(ROOT, repository)
    site = Path(args.site)
    release, provenance = authenticate_release(repository, args.tag, site, Path(args.work))
    commit = release['target_commitish']
    current = {state.get('cache', {}).get('commit')}
    if args.advance_testing:
        current.add(state['channels'].get('testing', {}).get('commit'))
    if not args.allow_downgrade and any(
            before and not lib.is_ancestor(ROOT, before, commit) for before in current):
        raise SystemExit('Cache or testing would move backwards; use --allow-downgrade for an approved rollback')
    report = pin_history(previous_commit(state, repository, args.tag), commit, args.allow_downgrade)
    advance_edge = getattr(args, 'advance_edge', False)
    if advance_edge:
        if not getattr(args, 'edge_train', None):
            raise SystemExit('Advancing channel-edge needs the adopted Edge train record (--edge-train).')
        edgelib.edge_gate(json.loads(Path(args.edge_train).read_text()), commit,
                          lib.json_at(ROOT, commit, 'sources.json'))
    covered = store_paths(site / 'cache')
    check_live_cache(repository, state.get('cache'), site / 'cache', Path(args.work) / 'live')
    for channel, entry in state['channels'].items():
        if ((channel == 'testing' and args.advance_testing) or (channel == 'edge' and advance_edge)
                or entry['commit'] == commit):
            continue
        expected = expected_outputs(entry['commit'])
        try:
            require_coverage(expected, covered)
        except ValueError as error:
            raise ValueError(f'{channel} channel outputs would be lost; deploy a cumulative cache '
                             f'containing the selected release and {entry["commit"]}: {error}') from error
    shutil.copyfile(ROOT / 'keys/cache.pub', site / 'cache.pub')
    stamp = now()
    entry = {'tag': args.tag, 'commit': commit, 'released_at': release['created_at'], 'deployed_at': stamp,
             'run_id': os.environ.get('GITHUB_RUN_ID', ''), 'actor': os.environ.get('GITHUB_ACTOR', ''),
             'provenance': provenance}
    state = json.loads(json.dumps(state))
    state['cache'] = entry
    if args.advance_testing:
        state = lib.record_channel(state, 'testing', entry)
    if advance_edge:
        state = lib.record_channel(state, 'edge', entry)
    (site / 'channels.json').write_text(json.dumps({'repository': repository, 'cache': state['cache'],
                                                    'channels': state['channels'], 'updated_at': stamp},
                                                   indent=2, sort_keys=True) + '\n')
    (site / 'index.html').write_text(
        '<!doctype html><title>Aurora NixOS</title><h1>Aurora NixOS binary cache</h1>'
        '<p><a href="docs/">Documentation</a> · <a href="docs/options/">Options</a></p>'
        f'<p><code>{CACHE_URL}</code>, key <code>{(ROOT / "keys/cache.pub").read_text().strip()}</code></p>\n')
    Path(args.state_out).write_text(json.dumps(state, indent=2) + '\n')
    print('\n'.join([f'## Cache {args.tag} ({commit[:12]})', '', f'- attestation: {provenance}',
                     f'- channel-testing: {"advances to " + commit[:12] if args.advance_testing else "unchanged"}',
                     *([] if not advance_edge else [f'- channel-edge: advances to {commit[:12]}']),
                     '', '```', '\n'.join(report) or 'no pin changes', '```']))


def promote(args):
    repository = args.repository
    state = lib.load_channels(ROOT, repository)
    commit = args.commit or state['channels'].get('testing', {}).get('commit')
    if not commit or not lib.HEX40.fullmatch(commit):
        raise SystemExit('Nothing is on testing to promote.')
    served = lib.served_on(state, 'testing', 'commit', commit)
    if not served:
        raise SystemExit(f'{commit} has never been served on testing; promote only what testing users had.')
    first = min(item['deployed_at'] for item in served)
    soaked = (datetime.datetime.now(datetime.timezone.utc)
              - datetime.datetime.fromisoformat(first.replace('Z', '+00:00'))).total_seconds() / 3600
    if soaked < args.min_soak_hours:
        raise SystemExit(f'{commit[:12]} has been on testing for {soaked:.1f} h; the minimum is {args.min_soak_hours} h.')
    current = state['channels'].get('stable', {}).get('commit')
    if current and not args.allow_downgrade and not lib.is_ancestor(ROOT, current, commit):
        raise SystemExit('Stable would move backwards; use --allow-downgrade for an approved rollback')
    report = pin_history(current, commit, args.allow_downgrade)
    # Every hardware output of the commit must be in the live cache with a
    # valid signature, or stable systems would rebuild the kernel locally.
    expression = ('packages: builtins.concatLists (builtins.attrValues (builtins.mapAttrs (_: value: '
                  'map (name: value.${name}.outPath) value.outputs) packages))')
    paths = json.loads(subprocess.check_output(
        ['nix', 'eval', '--json', f'git+{ROOT.as_uri()}?rev={commit}#packages.aarch64-linux', '--apply', expression],
        text=True))
    subprocess.run(['nix', 'store', 'verify', '--store', args.cache_url, '--no-contents', '--sigs-needed', '1',
                    '--trusted-public-keys', (ROOT / 'keys/cache.pub').read_text().strip(), *paths], check=True)
    entry = {'commit': commit, 'tag': served[0].get('tag'), 'deployed_at': now(),
             'run_id': os.environ.get('GITHUB_RUN_ID', ''), 'actor': os.environ.get('GITHUB_ACTOR', '')}
    Path(args.state_out).write_text(json.dumps(lib.record_channel(state, 'stable', entry), indent=2) + '\n')
    print('\n'.join([f'## Stable: {current[:12] if current else "(none)"} -> {commit[:12]}', '',
                     f'{len(paths)} hardware outputs are signed in the live cache; on testing for {soaked:.1f} h.',
                     '', '```', '\n'.join(report) or 'no pin changes', '```']))


def move_ref(repository, ref, commit, force=False):
    """Point `ref` at `commit`. Without `force` GitHub accepts a fast-forward only."""
    route = f'repos/{repository}/git/refs/heads/{ref}'
    exists = lib.gh('api', route, check=False).returncode == 0
    if exists:
        lib.gh('api', '--method', 'PATCH', route, '-f', f'sha={commit}',
               '-F', f'force={"true" if force else "false"}')
    else:
        lib.gh('api', '--method', 'POST', f'repos/{repository}/git/refs', '-f', f'ref=refs/heads/{ref}',
               '-f', f'sha={commit}')


def hold(args):
    if not lib.HEX40.fullmatch(args.commit):
        raise SystemExit(f'not a commit: {args.commit}')
    move_ref(args.repository, HOLD + args.commit, args.commit)
    print(f'{HOLD}{args.commit}')


def spent_holds(holds, state, is_ancestor, today=None):
    """The held commits that no channel can move to any more.

    Testing may still reach a commit that is not in its history, and Stable may
    still take one that Testing served lately.
    """
    testing = state['channels'].get('testing', {}).get('commit')
    if not testing:
        return []
    today = today or datetime.datetime.now(datetime.timezone.utc)
    oldest = (today - datetime.timedelta(days=HOLD_SERVED_DAYS)).strftime('%Y-%m-%dT%H:%M:%SZ')
    keep = {item['commit'] for item in state.get('history', [])
            if item.get('channel') == 'testing' and item.get('deployed_at', '') >= oldest}
    keep |= {entry['commit'] for entry in state['channels'].values()}
    return [commit for commit in holds if commit not in keep and is_ancestor(commit, testing)]


def drop_spent_holds(repository, state):
    """Housekeeping after the channels moved: a failure here only leaves a hold behind."""
    listed = lib.gh('api', '--paginate', f'repos/{repository}/git/matching-refs/heads/{HOLD}', '--jq', '.[].ref',
                    check=False)
    holds = [ref.removeprefix('refs/heads/' + HOLD) for ref in listed.stdout.split()]
    holds = [commit for commit in holds if lib.HEX40.fullmatch(commit)]
    for commit in spent_holds(holds, state, lambda old, new: lib.is_ancestor(ROOT, old, new)):
        lib.gh('api', '--method', 'DELETE', f'repos/{repository}/git/refs/heads/{HOLD}{commit}', check=False)
        print(f'dropped {HOLD}{commit}')


def record(args):
    state = json.loads(Path(args.state).read_text())
    if state.get('repository') != args.repository:
        raise SystemExit('state belongs to another repository')
    for channel in args.channels:
        entry = state['channels'][channel]
        # Installed systems accept a channel commit only from main's reviewed
        # history (aurora-update); never point a channel anywhere else.
        if not lib.HEX40.fullmatch(entry['commit']) or not lib.is_ancestor(ROOT, entry['commit'], 'origin/main'):
            raise SystemExit(f'{REFS[channel]} may only name a commit on main, not {entry["commit"]}')
        # A re-run of an old deployment must not take installed systems back.
        move_ref(args.repository, REFS[channel], entry['commit'], force=args.allow_downgrade)
        print(f'{REFS[channel]} -> {entry["commit"]}')
    summary = ', '.join(f'{c} {state["channels"][c]["commit"][:12]}' for c in args.channels) or 'cache only'
    lib.commit_channels(ROOT, state, f'Serve {summary}\n\nRun {os.environ.get("GITHUB_RUN_ID", "")}')
    drop_spent_holds(args.repository, state)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repository', default=os.environ.get('GITHUB_REPOSITORY', ''))
    commands = parser.add_subparsers(dest='command', required=True)
    auth = commands.add_parser('authenticate')
    auth.add_argument('--tag', required=True)
    auth.add_argument('--site', required=True)
    auth.add_argument('--work', required=True)
    build = commands.add_parser('assemble')
    build.add_argument('--tag', required=True)
    build.add_argument('--advance-testing', action='store_true')
    build.add_argument('--advance-edge', action='store_true')
    build.add_argument('--edge-train', help="aurora-distributions' adopted site/installer/edge-train.json")
    build.add_argument('--allow-downgrade', action='store_true')
    build.add_argument('--site', required=True)
    build.add_argument('--work', required=True)
    build.add_argument('--state-out', required=True)
    stable = commands.add_parser('promote')
    stable.add_argument('--commit', default='')
    stable.add_argument('--allow-downgrade', action='store_true')
    stable.add_argument('--min-soak-hours', type=float, default=0.0)
    stable.add_argument('--cache-url', default=CACHE_URL)
    stable.add_argument('--state-out', required=True)
    store = commands.add_parser('record')
    store.add_argument('--state', required=True)
    store.add_argument('--channels', nargs='*', choices=sorted(REFS), default=[])
    store.add_argument('--allow-downgrade', action='store_true')
    held = commands.add_parser('hold')
    held.add_argument('--commit', required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', args.repository):
        parser.error('--repository owner/name is required')
    {'authenticate': authenticate, 'assemble': assemble, 'promote': promote, 'record': record,
     'hold': hold}[args.command](args)


if __name__ == '__main__':
    main()
