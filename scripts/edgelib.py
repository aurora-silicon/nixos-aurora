"""The NixOS Edge channel: the ref `channel-edge`.

`channel-edge` names a main commit whose Edge kernel and Mesa pins
(`kernel-aurora-edge`, `mesa-aurora-edge` in sources.json) match the
adopted aurora-distributions Edge train's pair, and whose
outputs are in the signed cache. It moves only when that train is adopted.
"""
import re

REPOSITORY = 'aurora-silicon/nixos-aurora'
FEED = f'github:{REPOSITORY}/channel-edge'
PINS = {'linux': 'kernel-aurora-edge', 'mesa': 'mesa-aurora-edge'}
SOURCE_BRANCHES = {'linux': 'main', 'mesa': 'aurora-wip'}
HEX40 = re.compile(r'[0-9a-f]{40}')


def _hex40(value):
    return isinstance(value, str) and bool(HEX40.fullmatch(value))


def edge_pair(sources):
    """The pair a commit's Edge pins package: {linux: revision, mesa: revision}."""
    sources = sources if isinstance(sources, dict) else {}
    return {
        name: (sources.get(pin) or {}).get('commit') if isinstance(sources.get(pin), dict) else None
        for name, pin in PINS.items()
    }


def edge_gate(record, commit, sources):
    distributions = record.get('distributions') if isinstance(record, dict) else None
    entry = distributions.get('nixos') if isinstance(distributions, dict) else None
    if (not isinstance(entry, dict) or type(record.get('schema_version')) is not int
            or record['schema_version'] not in (1, 2, 3) or not _hex40(commit)
            or entry.get('repository') != REPOSITORY or entry.get('snapshot') != commit):
        raise ValueError(f'{commit} is not the NixOS commit of the adopted Edge train')
    pair = record.get('pair')
    if not isinstance(pair, dict):
        raise ValueError('adopted Edge train record is missing a valid Linux/Mesa pair')
    train_pair = {
        name: (pair.get(name) or {}).get('revision') if isinstance(pair.get(name), dict) else None
        for name in PINS
    }
    if not all(_hex40(revision) for revision in train_pair.values()):
        raise ValueError('adopted Edge train record is missing a valid Linux/Mesa pair')
    commit_pair = edge_pair(sources)
    if not all(_hex40(revision) for revision in commit_pair.values()):
        raise ValueError(f'{commit} is missing valid Edge Linux/Mesa pins in sources.json')
    if commit_pair != train_pair:
        raise ValueError(f'{commit} pins another Edge Linux/Mesa pair than the adopted Edge train')


def packaged_sources(sources):
    """Return the common proof's exact Git identities for the current Edge pins."""
    pair = {}
    for name, key in PINS.items():
        pin = sources.get(key)
        repo = f'aurora-silicon/{name}'
        branch = SOURCE_BRANCHES[name]
        if (not isinstance(pin, dict) or pin.get('repository') != f'https://github.com/{repo}'
                or pin.get('branch') != branch or not _hex40(pin.get('commit')) or not _hex40(pin.get('tree'))):
            raise ValueError(f'{key} is missing its valid Edge Git source record')
        pair[name] = {'repository': repo, 'branch': branch, 'revision': pin['commit'], 'tree': pin['tree']}
    return pair
