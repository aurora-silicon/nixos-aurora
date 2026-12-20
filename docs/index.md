# Aurora NixOS

NixOS modules and pinned hardware packages for Apple Silicon Macs.

## Getting started

1. Install with the [Aurora Installer](https://github.com/aurora-silicon/aurora-installer) (writes `/etc/nixos/flake.nix`, `machine.nix` and `owner.nix`).
2. Edit `/etc/nixos/owner.nix` for your packages and settings; keep `machine.nix` as generated.
3. Apply local changes with `sudo nixos-rebuild switch --flake /etc/nixos#aurora` (use `test` to try without modifying GRUB or Stage 2).
4. Update from your configured channel with `sudo aurora-update` (today `channel-testing`, the only published channel ref; see [Updates](updates.md#installed-systems)).
5. Roll back by choosing a previous generation in GRUB (press `Esc` at boot) or running `sudo nixos-rebuild switch --rollback`.

## Core documentation

- [Modules](modules.md): `/etc/nixos` layout, imports, desktop selection and system behavior.
- [Search options](/nixos-aurora/docs/options/): types, defaults and descriptions for every Aurora option.
- [Updates](updates.md): channels, rebuilds, Stage 2 updates and recovery.
- [Gaming](gaming.md): native Steam, Aurora Play, Proton and FEX.
- [Development](development.md): builds and checks.

## Hardware and feature guides

- [Speaker protection (speakerguardd v2)](speakerguardd-v2.md): speaker qualification, status checks and `speakersafetyd` opt-out.
- [Power profiles](power-profiles.md): power defaults, Power Saver budgeting, GameMode and platform profiles.
- [Hardware video acceleration (AVD VA-API)](avd-vaapi.md): decode/encode driver, GStreamer and Firefox.
- [Ambient white point](ambient-white-point.md): automatic display colour temperature on supported light sensors.
- [Diagnostics (aurora-diag)](aurora-diag.md): hardware status, kernel checks and panic logs.
- [Apple Neural Engine (ANE)](ane.md): optional tools, compiler and local firmware handoff.

For firmware, hardware and historical notes, see the [reference index](README.md).
