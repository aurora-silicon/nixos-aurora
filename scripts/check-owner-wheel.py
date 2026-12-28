#!/usr/bin/env python3
"""Refuse a NixOS switch that would strip the last wheel administrator while root is locked.

Aurora desktop images create the owner account imperatively in wheel without
declaring users.users.<owner> in /etc/nixos/owner.nix. Declaring
users.users.<owner> later without "wheel" in extraGroups keeps wheel on the
first switch (while adding <owner> to /var/lib/nixos/declarative-users) and
silently removes <owner> from wheel on the next switch or aurora-update.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys


def read_wheel_members(group_path: Path, passwd_path: Path) -> set[str]:
    members: set[str] = set()
    wheel_gid: str | None = None
    if group_path.is_file():
        for line in group_path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split(":")
            if len(parts) >= 4 and parts[0] == "wheel":
                wheel_gid = parts[2]
                for name in parts[3].split(","):
                    name = name.strip()
                    if name:
                        members.add(name)
                break
    if wheel_gid and passwd_path.is_file():
        for line in passwd_path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split(":")
            if len(parts) >= 4 and parts[3] == wheel_gid and parts[0]:
                members.add(parts[0])
    return members


def root_is_locked(shadow_path: Path) -> bool:
    if not shadow_path.is_file():
        return True
    try:
        lines = shadow_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return True
    for line in lines:
        parts = line.split(":")
        if len(parts) >= 2 and parts[0] == "root":
            pw = parts[1].strip()
            return pw == "" or pw.startswith(("!", "*"))
    return True


def check(
    config: dict,
    *,
    group_path: Path = Path("/etc/group"),
    passwd_path: Path = Path("/etc/passwd"),
    shadow_path: Path = Path("/etc/shadow"),
    env: dict[str, str] | None = None,
) -> tuple[bool, str]:
    environ = os.environ if env is None else env
    if environ.get("AURORA_ALLOW_NO_WHEEL") == "1":
        return True, ""

    live_wheel = read_wheel_members(group_path, passwd_path)
    # Fresh image builds (nixos-install) have no wheel owner yet; nothing to lose.
    if not live_wheel:
        return True, ""

    if config.get("hasRootPassword") or not root_is_locked(shadow_path):
        return True, ""

    if config.get("hasCustomSudo"):
        return True, ""

    mutable = bool(config.get("mutableUsers", True))
    declared_users = set(config.get("declaredUsers") or [])
    declared_wheel = set(config.get("declaredWheelMembers") or [])

    if mutable:
        # Once a user appears in users.users, NixOS records them in
        # /var/lib/nixos/declarative-users and strips non-declared groups
        # on the following activation. Compute the steady-state wheel set.
        future_wheel = declared_wheel | (live_wheel - declared_users)
    else:
        future_wheel = declared_wheel

    if future_wheel:
        return True, ""

    stripped = sorted(live_wheel - future_wheel)
    names = ", ".join(stripped)
    first = stripped[0]
    if not mutable:
        reason = (
            "users.mutableUsers is false and no administrator is declared in the wheel group."
        )
    else:
        reason = (
            f"Declaring users.users.{first} without \"wheel\" in extraGroups removes {names} "
            "from the wheel group on a subsequent nixos-rebuild or aurora-update "
            "(even when users.mutableUsers = true)."
        )
    msg = (
        f"aurora-owner-wheel: refusing to remove sudo access for {names} while root is locked.\n"
        f"{reason}\n"
        "Add:\n"
        f'  users.users."{first}".extraGroups = [ "wheel" ];\n'
        "(or set a root password, configure security.sudo.extraRules, "
        "or set AURORA_ALLOW_NO_WHEEL=1 to override)."
    )
    return False, msg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--group", type=Path, default=Path("/etc/group"))
    parser.add_argument("--passwd", type=Path, default=Path("/etc/passwd"))
    parser.add_argument("--shadow", type=Path, default=Path("/etc/shadow"))
    args = parser.parse_args(argv)
    config = json.loads(args.config.read_text(encoding="utf-8"))
    ok, msg = check(config, group_path=args.group, passwd_path=args.passwd, shadow_path=args.shadow)
    if not ok:
        print(msg, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
