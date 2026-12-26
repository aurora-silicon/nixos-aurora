# Gaming

Requires the Aurora overlay and module; see [Modules](modules.md). Steam is optional.

## Steam and Aurora Play

```nix
programs.steam.enable = true;
```

The overlay replaces `pkgs.steam` with Aurora's native ARM64 client launcher inside the Steam FHS environment. Its first run downloads Valve's client into the user's home. The module removes the unsupported x86-only 32-bit graphics/audio setup on ARM64. `programs.steam.extest.enable` is unsupported.

The Steam package includes `steam`, `aurora-play`, `aurora-fex-vk` and `aurora-core-pin`. Aurora Play lists installed games, launches them through Steam and manages MangoHud settings for discovered native Proton tools. `aurora-fex-vk` exposes the host ARM64 Borealis Vulkan ICD for FEX Vulkan thunks inside `SteamLinuxRuntime_4`, and `aurora-core-pin` pins latency-critical game/render threads on heterogeneous Apple Silicon CPUs. There is no separate Aurora Play package.

## GameMode

Games that Steam starts run under GameMode: Aurora's `steam` starts a watcher that follows the client's `logs/gameprocess_log.txt` through inotify and registers every process Steam tracks for a game with `gamemoded`. GameMode is active only while a game runs, and the watcher wakes only when that log changes. With Aurora's defaults GameMode keeps the `schedutil` governor and runs the game on the P cores of Macs with at least four ([power profiles](power-profiles.md#games-gamemode)). The KDE and GNOME profiles enable `programs.gamemode`; on `minimal`, set `programs.gamemode.enable = true` to get it. To start games without GameMode, set `AURORA_STEAM_GAMEMODE=0` in Steam's environment, for example `programs.steam.package = pkgs.steam.override { extraEnv.AURORA_STEAM_GAMEMODE = "0"; };`, or turn GameMode off with `programs.gamemode.enable = false;`.

## Native Proton

Steam includes `pkgs.aurora-proton`, also available as `packages.aarch64-linux.proton`. This is pinned ARM64 GE-Proton with Aurora's Wine SME signal-frame fix, Borealis `vkd3d-proton` (`d3d12.dll` and `d3d12core.dll`) patches, and ARM64EC/WOW64 DLLs and Unix libraries built from the same FEX revision as `pkgs.fex`. Select `Aurora-Proton11-9` in a game's Steam Compatibility settings.

The launcher creates a writable copy under `${XDG_DATA_HOME:-$HOME/.local/share}/aurora-proton/<package-revision>`. Updates retain older copies and user settings. A nonempty `STEAM_EXTRA_COMPAT_TOOLS_PATHS` environment value takes precedence. To disable the bundled tool:

```nix
programs.steam.package = pkgs.steam.override { proton = null; };
```

Source pins, licenses and patch details: [Proton package notes](../pkgs/proton/README.md).

## FEX and page size

`pkgs.fex` uses Aurora's FEX fork. Install its commands explicitly:

```nix
environment.systemPackages = [ pkgs.fex ];
```

Steam automatically enters a 4 KiB process tree. FEX asks the kernel for 4 KiB pages itself when it starts, so its commands work from an ordinary terminal:

```sh
FEXBash
```

This requires `aurora.userpages.enable` and a kernel with per-process 4 KiB page support. The rest of the system retains its normal page size.

`aurora.fexMesa` mounts Aurora's x86 Mesa over an owner-supplied distribution rootfs. It does not download that rootfs. Set `aurora.fexMesa.rootfs` to its directory; the default is `/var/lib/aurora/fex/rootfs`. While the combined provider is mounted, it is FEX's global RootFS for every x86 program: the service bind-mounts it read-only at `/run/fex-emu/rootfs` and names that in `/run/fex-emu/Config.json`, a runtime config Aurora's FEX reads over its global one. It does so only if the layer's x86-64 Vulkan driver is in the same directory as the guest rootfs's x86-64 loader, `usr/lib64` (otherwise `usr/lib`), so the layout of the rootfs decides: a Fedora-style rootfs passes and gets Aurora's GL and Vulkan; a Debian or Ubuntu rootfs passes too, because its `usr/lib64/ld-linux-x86-64.so.2` links into `usr/lib/x86_64-linux-gnu`, but only Vulkan uses Aurora's driver (its ICD names an absolute path) while GL stays on the rootfs's own Mesa, whose loader doesn't search `usr/lib64`; an Arch-style rootfs, with x86-64 libraries in `usr/lib`, doesn't pass, since the layer's `usr/lib` holds the i686 build. Otherwise, or if the runtime config can't be written in full (a full `/run`), FEX gets no runtime RootFS and the service's journal says why. Your own `~/.fex-emu/Config.json` RootFS and `FEX_ROOTFS` override the provider; remove that RootFS entry to use Aurora's Mesa. x86 programs run from the bind, so a switch can remount the provider while they run; they keep the mount they started on until they exit, though files they open later can come from the new layer.

The Fedora 44 guest image can have an older Expat and a different
libdisplay-info ABI than the NixOS build. Older Aurora layers can then
fail to load both GLX and Vulkan. The updated layer supplies private
copies for both x86 architectures. After switching to the updated system,
restart Steam and any running FEX programs so they use the new layer.
Keep the original Fedora image and its system libraries intact.

Changed in November 2026 ([#355](https://github.com/aurora-silicon/nixos-aurora/pull/355)): the module used to select the provider by setting `FEX_ROOTFS` in login sessions, which beat a RootFS in your own `~/.fex-emu/Config.json`. Your own RootFS now wins, as on Fedora and Arch. If you set one (FEXRootFSFetcher does), you keep it and don't get Aurora's Mesa; remove that entry to use the provider. Sessions started before the switch keep the old variable until you log in again.

Aurora's Flatpak graphics extension is separate and enabled by default. See [the option reference](options.md) for `aurora.fexMesa.*`, `aurora.flatpak.*` and `aurora.userpages.enable`.
