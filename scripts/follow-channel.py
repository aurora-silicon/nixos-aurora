#!/usr/bin/env python3
"""Point an image's /etc/nixos flake at an Aurora update channel.

The image builder first locks flake.nix against the exact commit the image
was built from. This rewrites the `aurora` input to follow the channel ref
(`channel-testing`, `channel-stable` or `channel-edge`) and records that ref as the lock's
`original` while leaving the locked commit untouched, so:

- the first rebuild uses exactly the image's commit, offline from GitHub's
  point of view (the lock already names it);
- `nix flake update` (or `aurora-update`) moves to the channel's newest
  commit, which the deploy and promotion workflows move only after the signed
  cache holds its outputs.

`pinned` keeps the exact-commit input. It also writes /etc/nixos/README.
"""
import json
from pathlib import Path
import re
import sys

OWNER, REPO = 'aurora-silicon', 'nixos-aurora'


def follow(directory, revision, channel):
    if not re.fullmatch(r'[0-9a-f]{40}', revision) or channel not in ('pinned', 'testing', 'stable', 'edge'):
        raise ValueError('expected a full commit and pinned, testing, stable or edge')
    directory = Path(directory)
    flake = directory / 'flake.nix'
    lock_path = directory / 'flake.lock'
    lock = json.loads(lock_path.read_text())
    name = lock['nodes'][lock['root']]['inputs']['aurora']
    node = lock['nodes'][name]
    locked = node['locked']
    if (locked.get('type'), locked.get('owner'), locked.get('repo'), locked.get('rev')) != ('github', OWNER, REPO, revision):
        raise ValueError(f'the lock does not pin {OWNER}/{REPO} at {revision}')
    if channel != 'pinned':
        ref = f'channel-{channel}'
        text = flake.read_text()
        old = f'"github:{OWNER}/{REPO}/{revision}"'
        if text.count(old) != 1:
            raise ValueError('flake.nix does not name the image commit exactly once')
        flake.write_text(text.replace(old, f'"github:{OWNER}/{REPO}/{ref}"'))
        node['original'] = {'owner': OWNER, 'ref': ref, 'repo': REPO, 'type': 'github'}
        lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + '\n')
        follows = (
            f'This system follows the Aurora {channel} channel (the `{ref}` branch of\n'
            f'{OWNER}/{REPO}), which advances only after the signed binary cache holds\n'
            'its outputs. To pull and apply the newest update:\n\n'
            '  sudo aurora-update\n\n'
            'That updates the `aurora` input in flake.lock (verifying the commit is in\n'
            'reviewed main history) and runs `nixos-rebuild switch --flake /etc/nixos#aurora`.'
        )
        if channel == 'edge':
            follows += (
                '\n\nTo switch to the testing channel instead, change `inputs.aurora.url` in\n'
                f'flake.nix to `github:{OWNER}/{REPO}/channel-testing`, remove\n'
                '`aurora.edge.enable = true;` from machine.nix, and run `sudo aurora-update`.'
            )
    else:
        follows = (
            f'This system is pinned to {OWNER}/{REPO} at {revision}.\n'
            f'To receive updates, change `inputs.aurora.url` in flake.nix to\n'
            f'`github:{OWNER}/{REPO}/channel-testing` and run `sudo aurora-update`.'
        )
    (directory / 'README').write_text(
        'Aurora NixOS (/etc/nixos)\n'
        '=========================\n\n'
        'Files\n'
        '-----\n'
        '- flake.nix   : Flake entry point and Aurora update channel.\n'
        '- machine.nix : Installer profile and filesystem UUIDs (keep this file).\n'
        '- owner.nix   : Put your own packages, services, and NixOS options here.\n'
        '                First boot records disk-rekey cleanup here; user password\n'
        '                hashes remain outside the Nix store. If you declare\n'
        '                users.users.<name> here, include extraGroups = [ "wheel" ]\n'
        '                so your account keeps sudo access across rebuilds.\n'
        f'- flake.lock  : Pins the Aurora commit this system was installed from ({revision}).\n\n'
        'Rebuilding after editing owner.nix\n'
        '----------------------------------\n'
        '  sudo nixos-rebuild switch --flake /etc/nixos#aurora\n\n'
        'Use `test` instead of `switch` to try changes without modifying GRUB or\n'
        'Stage 2. The `#aurora` output stays available even if you change the hostname.\n\n'
        'Gaming (Steam)\n'
        '--------------\n'
        'Add `programs.steam.enable = true;` to `/etc/nixos/owner.nix` and run:\n\n'
        '  sudo nixos-rebuild switch --flake /etc/nixos#aurora\n\n'
        'That enables Aurora\'s native ARM64 Steam client, Aurora Proton, controller\n'
        'udev rules (`/dev/uinput`), and GameMode integration.\n\n'
        'Updating\n'
        '--------\n'
        f'{follows}\n\n'
        'Tracking upstream nixpkgs directly\n'
        '----------------------------------\n'
        'Aurora tracks NixOS/nixpkgs (nixos-unstable) with weekly refreshes.\n'
        'If you prefer to manage your own nixpkgs input independently of Aurora,\n'
        'import `aurora.nixosModules.hardware` (no global overlay) alongside your\n'
        'own `inputs.nixpkgs` — see docs/updates.md in aurora-silicon/nixos-aurora.\n\n'
        'Rolling back\n'
        '------------\n'
        'Choose an earlier generation from the GRUB menu (press Esc at boot), or run:\n\n'
        '  sudo nixos-rebuild switch --rollback\n\n'
        'Stage 2 boot updates\n'
        '--------------------\n'
        'Every `nixos-rebuild switch` or `boot` checks and updates `m1n1/` on the EFI\n'
        'partition. A new Stage 2 image is tried once and kept only after a healthy\n'
        'boot, with the previous image preserved beside it. Nothing updates unattended.\n'
    )


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit('usage: follow-channel.py ETC_NIXOS COMMIT pinned|testing|stable|edge')
    follow(*sys.argv[1:])
