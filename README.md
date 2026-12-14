# Aurora NixOS

NixOS modules and pinned Aurora packages for Apple Silicon. The [native installer](https://github.com/aurora-silicon/aurora-installer) provides KDE Plasma, GNOME and minimal images.

- [Modules](docs/modules.md): imports, defaults and system behavior.
- [Options](docs/options.md): every public Aurora option, with types, defaults and examples.
- [Gaming](docs/gaming.md): Steam, Aurora Play, native Proton and FEX.
- [Updates](docs/updates.md): installed-system updates, channels and recovery.
- [Development](docs/development.md): builds and checks.
- [Documentation](docs/documentation.md): option generation and site builds.
- [Reference notes](docs/README.md): hardware guides and historical investigations.

Use `nixosModules.default` with the pinned Apple Silicon module and both overlays. Add `nixosModules.installed` for update commands and checked Stage 2 updates. `nixosModules.image` is for the native installer's partition layout. See the [import example](docs/modules.md#existing-system).

The flake exposes `aurora-kde`, `aurora-gnome` and `aurora-minimal` NixOS configurations. Hardware packages are under `packages.aarch64-linux`; `fex-mesa` also has an `x86_64-linux` build output.

```sh
nix build .#kernel .#mesa .#steam
```

Firmware and calibration are read from the installed Mac; builds do not include per-device firmware. Images remain development releases; build checks alone do not establish device or game compatibility.

## Flatpak graphics

The Aurora Flatpak extension for Freedesktop 25.08 and 26.08 puts only
Mesa's EGL, GLX, GBM and Gallium libraries ahead of bundled copies in
`/app/lib`. Applications keep their other libraries and existing device
permissions. A launcher that sets its own search path or loads a library
by absolute path can still bypass these defaults.

Flatpak ignores system overrides for user-installed apps. At login,
`aurora-flatpak-gl-user.service` copies the four graphics defaults into
the user's global Flatpak overrides. These apply to both install scopes.
Explicit user settings and unsets take precedence. The service removes
only unchanged values it added when the user manager stops. After an
upgrade, start a fresh login session and restart apps. To opt out of the
user defaults, run `systemctl --user mask --now aurora-flatpak-gl-user.service`.
