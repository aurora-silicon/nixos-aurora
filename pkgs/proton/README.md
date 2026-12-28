# Aurora Proton for ARM64

This package replaces Wine's `ntdll.so`, `winepulse.so`, `win32u.so`, both FEX Wine pairs, and
`vkd3d-proton`'s `d3d12.dll` and `d3d12core.dll` in GE-Proton11-9's native AArch64
release. It also replaces five ARM64X DXVK DLLs.
The internal Steam compatibility-tool name is `Aurora-Proton11-9`.

`sources.json` pins the release archive, GE source, exact Wine commit, matching
Wine-Staging snapshot, configure restoration patch and Vulkan XML inputs.
`ntdll.nix` reproduces GE's own Wine patch preparation before applying
`wine-sve-guard.patch`. The patch checks the SVE signal-record extent before
writing FEX predicates, including SME-only/header-only records. Packaging
compares the complete exported-symbol sets of the original and replacement
library before replacing it.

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

`proton/wine-win32u-vulkan-vr-ext-null-guard.patch` (from the pinned
`aurora-steam-native` revision) guards `parse_instance_extensions()` and
`parse_device_extensions()` in `dlls/win32u/vulkan.c` against `NULL` `getenv()`
results when OpenXR environment variables are unset. `ntdll.nix` enables
FreeType, Fontconfig, D-Bus, EGL and Vulkan configure checks so rebuilt
`win32u.so` retains all GE-Proton11-9 runtime `dlopen` SONAMEs and Unix ABI.

`fex-wine.nix` reuses the host FEX source and submodules from the root
`sources.json`. The Proton manifest adds LLVM-MinGW, fmt and xxHash.
The build compiles the ARM64EC and WOW64 DLLs and their Unix libraries
from source. Packaging checks DLL exports and resolves imports against
GE's providers. It also checks Unix exports, dependencies, symbol versions
and runtime paths before replacing any files.

`vkd3d-proton.nix` compiles ARM64X `d3d12.dll` and `d3d12core.dll` from upstream
`vkd3d-proton` (with pinned `dxil-spirv`, `dxbc-spirv`, `SPIRV-Headers` and
`Vulkan-Headers` subprojects) after applying all 18 Borealis patches from the
pinned `aurora-steam-native` revision plus GE's swapchain-drain patch. Packaging
verifies PE machine headers, exports and imports against GE's DLLs before
replacing them.

DXVK is built from `aurora-silicon/dxvk` (`fb4a2e5c86a5`), which includes
Aurora's Borealis optimizations (direct swapchain present, D3D11 event-query
routing and `GetData` flush, explicit WAR barriers and TBDR render-pass
load/store elision, storage allocation and `DiscardSlice`/`DiscardStorage` OOM
fixes) and GE's Wine-Wayland swapchain backpressure and HDR auto-detection
patches, followed by GE's seven remaining DXVK patches.
The build checks PE machine type, exports including ordinal-only entries,
and imports before replacing `d3d8.dll`, `d3d9.dll`, `d3d10core.dll`,
`d3d11.dll` and `dxgi.dll` under `files/lib/wine/dxvk/aarch64-windows`.
GE's i386 libraries and OpenVR bridge stay unchanged.

The recipes were adapted, with the owner's authorization, from
`mchalunderscore`'s `flake` repository, `pkgs/ge-proton-arm64/{default.nix,ntdll.nix}`.
The signal fix retains its author attribution and LGPL-2.1-or-later license.
The package retains GE's licenses alongside `aurora-wine-LGPL-2.1`,
`aurora-wine-sve-guard.patch`, `aurora-wine-pulse-cap-8ch.patch`,
`aurora-wine-win32u-vulkan-vr-ext-null-guard.patch`,
`aurora-fex-LICENSE`, `aurora-vkd3d-proton-LICENSE`, `aurora-vkd3d-proton-COPYING`,
`aurora-dxil-spirv-LICENSE.MIT` `aurora-dxbc-spirv-LICENSE`, `aurora-DXVK-LICENSE`,
`aurora-libdisplay-info-LICENSE` and `aurora-dxvk-dxbc-spirv-LICENSE`.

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
