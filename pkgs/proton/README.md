# Aurora Proton for ARM64

This package replaces Wine's `ntdll.so`, `winepulse.so` and both FEX Wine pairs in
GE-Proton11-9's native AArch64 release.
The internal Steam compatibility-tool name is `Aurora-Proton11-9`.

`sources.json` pins the release archive, GE source, exact Wine commit, matching
Wine-Staging snapshot, configure restoration patch and Vulkan XML inputs.
`ntdll.nix` reproduces GE's own Wine patch preparation before applying
`wine-sve-guard.patch`. The patch checks the SVE signal-record extent before
writing FEX predicates, including SME-only/header-only records. Packaging
compares the complete exported-symbol sets of the original and replacement
library before replacing it.

`wine-pulse-cap-8ch.patch` offers games the largest complete standard layout
up to 7.1 on wider endpoints. This avoids distorted audio in Buck Up and Drive!
on 7.1.4 devices. Stereo, 5.1 and 7.1 endpoints and the host channel map
remain unchanged. Packaging checks WinePulse against GE's Unix interface.

`fex-wine.nix` reuses the host FEX source and submodules from the root
`sources.json`. The Proton manifest adds LLVM-MinGW, fmt and xxHash.
The build compiles the ARM64EC and WOW64 DLLs and their Unix libraries
from source. Packaging checks DLL exports and resolves imports against
GE's providers. It also checks Unix exports, dependencies, symbol versions
and runtime paths before replacing any files.

The recipes were adapted, with the owner's authorization, from
`mchalunderscore`'s `flake` repository, `pkgs/ge-proton-arm64/{default.nix,ntdll.nix}`.
The signal fix retains its author attribution and LGPL-2.1-or-later license.
The package retains GE's licenses alongside `aurora-wine-LGPL-2.1`,
`aurora-wine-sve-guard.patch`, `aurora-wine-pulse-cap-8ch.patch` and `aurora-fex-LICENSE`.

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
