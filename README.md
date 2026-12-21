# Aurora NixOS

NixOS modules and pinned Aurora packages for Apple Silicon. The [Aurora Installer](https://github.com/aurora-silicon/aurora-installer) provides KDE Plasma, GNOME and minimal images.

## Quick start (installed system)

1. Install with the [Aurora Installer](https://github.com/aurora-silicon/aurora-installer). Factory images write `/etc/nixos/flake.nix`, `/etc/nixos/machine.nix` and `/etc/nixos/owner.nix`.
2. Customize your system by editing `/etc/nixos/owner.nix`. Keep `machine.nix` as generated; it holds filesystem UUIDs and `system.stateVersion`.
3. Apply local changes: `sudo nixos-rebuild switch --flake /etc/nixos#aurora` (use `test` instead of `switch` to try changes without modifying GRUB or Stage 2).
4. Update from your configured channel: `sudo aurora-update`. Today the only published channel ref is `channel-testing`, which installs from the Beta, Nightly and Testing installer channels all follow ([Updates](docs/updates.md#installed-systems)).
5. Roll back: pick a previous generation in GRUB (press `Esc` at boot), or run `sudo nixos-rebuild switch --rollback`.

## Documentation

- [Modules](docs/modules.md): `/etc/nixos` layout, imports, defaults and system behavior.
- [Options](docs/options.md): every public Aurora option, with types, defaults and examples.
- [Gaming](docs/gaming.md): Steam, Aurora Play, native Proton and FEX.
- [Updates](docs/updates.md): installed-system updates, channels and recovery.
- [Development](docs/development.md): builds and checks.
- [Documentation](docs/documentation.md): option generation and site builds.
- [Reference notes](docs/README.md): hardware guides and historical investigations.

## Binary cache

Prebuilt hardware packages are served from `https://pkgs.aurorasilicon.org/nixos-aurora/cache` with signing key `aurora-nixos-1:ZxmPNEWsrzgXai+W+dlTE8cachb1xaatfXKK8X8go14=`.
`nixosModules.default` configures this substituter and trusted key automatically alongside `cache.nixos.org`.
Channel refs advance only after the live cache covers that commit's hardware outputs.

## Flake outputs

Use `nixosModules.default` with the pinned Apple Silicon module and both overlays. Add `nixosModules.installed` for update commands and checked Stage 2 updates. `nixosModules.image` is for the native installer's partition layout. See the [import example](docs/modules.md#existing-system).

The flake exposes `aurora-kde`, `aurora-gnome`, `aurora-minimal` and their Edge configurations (`aurora-kde-edge`, `aurora-gnome-edge`, `aurora-minimal-edge`). Hardware packages are under `packages.aarch64-linux`; `packages.x86_64-linux` exposes `fex-mesa` and `fex-mesa-edge`.

```sh
nix build .#kernel .#mesa .#steam
```

Flatpak graphics extensions and per-user overrides are configured by default; see [Modules](docs/modules.md#first-boot-and-everyday-services). Firmware and calibration are read from the installed Mac; builds do not include per-device firmware. Aurora NixOS is part of Aurora Beta 1. Build checks alone do not establish device or game compatibility: check the [Hardware Validation Board](https://github.com/aurora-silicon/hardware-validation) for your Mac and the installer's [release notes](https://github.com/aurora-silicon/aurora-installer/releases) for known issues.
