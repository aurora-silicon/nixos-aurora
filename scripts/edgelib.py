"""The NixOS Edge channel: the ref `channel-edge`.

`channel-edge` names a main commit whose Edge kernel and Mesa pins
(`kernel-aurora-edge`, `mesa-aurora-edge` in sources.json) are the
aurora-edge pair of the adopted aurora-distributions Edge train, and whose
outputs are in the signed cache. It moves only when that train is adopted.
"""
import re

FEED = 'github:aurora-silicon/nixos-aurora/channel-edge'
PINS = {'linux': 'kernel-aurora-edge', 'mesa': 'mesa-aurora-edge'}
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
    entry = ((record or {}).get('distributions') or {}).get('nixos') or {}
    if (not isinstance(record, dict) or record.get('schema_version') != 1
            or entry.get('repository') != 'aurora-silicon/nixos-aurora' or entry.get('snapshot') != commit):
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
