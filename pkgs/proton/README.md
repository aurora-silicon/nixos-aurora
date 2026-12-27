# Aurora Proton for ARM64

This package replaces Wine's `ntdll.so`, ARM64X `ntdll.dll`, `winepulse.so`, `win32u.so`,
`wineserver`, both FEX Wine pairs, and `vkd3d-proton`'s `d3d12.dll` and `d3d12core.dll` in
GE-Proton11-9's native AArch64 release.
The internal Steam compatibility-tool name is `Aurora-Proton11-9`.

`sources.json` pins the release archive, GE source, exact Wine commit, matching
Wine-Staging snapshot, configure restoration patch, Vulkan XML inputs, pinned
`llvm-mingw` cross-compiler, `aurora-steam-native` patch archive and `vkd3d-proton`.
`ntdll.nix` reproduces GE's own Wine patch preparation before applying
`wine-sve-guard.patch` and `wine-pulse-cap-8ch.patch`, followed by the pinned
`aurora-steam-native` Wine patch set. `wine-sve-guard.patch` checks the SVE
signal-record extent before writing FEX predicates, including SME-only/header-only
records. Packaging compares the complete exported-symbol sets of the original and
replacement `ntdll.so` before replacing it.

Both halves of `ntdll` are built from the same prepared Wine tree using
`--enable-archs=arm64ec,aarch64` with pinned `llvm-mingw` appended to `PATH`
(preserving Nix's `stdenv` compiler for Unix libraries while supplying
`*-w64-mingw32-clang` for PE ARM64X). Alongside `wine-arm64-yield-spin-backoff.patch`,
the Unix-side ntdll patches apply in order: `wine-arm64-alert-futex.patch`,
`wine-arm64-alert-adaptive-spin.patch`, `wine-arm64-slim-syscall-dispatcher.patch`,
`wine-ntdll-virtual-query-seqlock.patch` and `wine-uninterrupted-section-abort.patch`.
The PE-side ARM64X ntdll patches are `wine-arm64-el0-qpc.patch`,
`ge-proton11-9/wine-arm64-futex-queue-fast-wake.patch` and
`wine-ntdll-unwind-seqlock-cache.patch`. `wine-arm64ec-exception-record.patch` is
omitted on GE-Proton11-9 because this Wine tree predates `fc0d79cf5b` and already
uses the matching `0xcd0` exception frame offset on both ARM64EC and x64.
Packaging verifies both the `ARM64X` and `ARM64EC` views of `ntdll.dll` with
`ge-proton11-9/verify-ntdll.py` (CHPE metadata present, no imports or delay
imports, and stock exports plus only `__wine_qpc_arm64_info` in both views).

`proton/wine-arm64-yield-spin-backoff.patch` from the pinned
`aurora-steam-native` revision backs off sustained `NtYieldExecution()` calls
on Linux ARM64. Short bursts and internal wait yields keep their original
behavior. The build runs the patch's deterministic tests against the
prepared Wine source and ships the patch as
`aurora-wine-arm64-yield-spin-backoff.patch`.

`wine-pulse-cap-8ch.patch` offers games the largest complete standard layout
up to 7.1 on wider endpoints. This avoids distorted audio in Buck Up and Drive!
on 7.1.4 devices. Stereo, 5.1 and 7.1 endpoints and the host channel map
remain unchanged. Packaging checks WinePulse against GE's Unix interface.

`proton/wine-win32u-vulkan-vr-ext-null-guard.patch`,
`proton/wine-win32u-message-poll-yield.patch` and
`proton/wine-share-unaligned-image-sections.patch` (from the pinned
`aurora-steam-native` revision) guard `parse_instance_extensions()` and
`parse_device_extensions()` in `dlls/win32u/vulkan.c` against `NULL` `getenv()`
results when OpenXR environment variables are unset, avoid sleeping in `win32u`
message polls, and share memory for unaligned image sections in `wineserver` and
`ntdll.so`. `ntdll.nix` enables FreeType, Fontconfig, D-Bus, EGL and Vulkan
configure checks so rebuilt `win32u.so` retains all GE-Proton11-9 runtime
`dlopen` SONAMEs and Unix ABI.

`fex-wine.nix` reuses the host FEX source and submodules from the root
`sources.json`. The Proton manifest adds LLVM-MinGW, fmt and xxHash.
The build compiles the ARM64EC and WOW64 DLLs and their Unix libraries
from source. Packaging checks DLL exports and resolves imports against
GE's providers. It also checks Unix exports, dependencies, symbol versions
and runtime paths before replacing any files.

`vkd3d-proton.nix` compiles ARM64X `d3d12.dll` and `d3d12core.dll` from
Aurora's `vkd3d-proton` fork (with pinned `dxil-spirv`, `dxbc-spirv`,
`SPIRV-Headers` and `Vulkan-Headers` subprojects) plus GE's swapchain-drain
patch. Packaging verifies PE machine headers, exports and imports against GE's
DLLs before replacing them.

The recipes were adapted, with the owner's authorization, from
`mchalunderscore`'s `flake` repository, `pkgs/ge-proton-arm64/{default.nix,ntdll.nix}`.
The signal fix retains its author attribution and LGPL-2.1-or-later license.
The package retains GE's licenses alongside `aurora-wine-LGPL-2.1`,
`aurora-wine-sve-guard.patch`, `aurora-wine-pulse-cap-8ch.patch`,
every applied `aurora-wine-*.patch` from `aurora-steam-native`,
`aurora-fex-LICENSE`, `aurora-vkd3d-proton-LICENSE`, `aurora-vkd3d-proton-COPYING`,
`aurora-dxil-spirv-LICENSE.MIT` and `aurora-dxbc-spirv-LICENSE`.

Steam prepares a writable copy under
`${XDG_DATA_HOME:-$HOME/.local/share}/aurora-proton/<package-revision>` before
its first launch and discovers it through `STEAM_EXTRA_COMPAT_TOOLS_PATHS`.
Copies belonging to older package revisions and user settings are retained.
An explicitly configured compatibility-tool path takes precedence; setting
`pkgs.steam.override { proton = null; }` disables the bundled tool.

Aurora Play discovers the configured native Wine tools, including GE-Proton
names, and changes only the `user_settings.py` files it owns. Its game launch
uses the public Steam FHS wrapper, which enters the required 4 KiB process
tree. Building the tool and matching its library ABI do not establish game or
hardware compatibility.
