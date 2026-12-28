# Apple Neural Engine (ANE)

Aurora NixOS provides optional ANE userspace tools (`omarchy-ane-tools`) and
compiler (`mil-hwx-compiler` / `mil-hwxc`). The Aurora kernel supplies the ANE
driver; these opt-in packages install no kernel modules, device-tree overlays,
boot hooks, Apple firmware, or Apple models. Current pinned versions and source
commits live in [`sources.json`](../sources.json).

## Quick setup

Enable the opt-in module in your configuration (for example `/etc/nixos/owner.nix`):

```nix
aurora.ane.enable = true;
```

This installs `omarchy-ane-run`, `omarchy-ane-smoke`, `omarchy-ane-firmware-fetch`
and `mil-hwxc`.

Device permissions for `/dev/accel/accel*` are configured on every Aurora
system by `modules/platform.nix` whether or not `aurora.ane.enable` is set:
nodes are mode `0660`, group `accel`, with `uaccess` ACLs for the active local
seat session. For access outside a local session (such as SSH or background
services), add the user to the `accel` group and log in again. On desktop
images where your account was created during first setup, keep `"wheel"` in
`extraGroups` so `sudo` access is preserved across rebuilds:

```nix
users.users.<name> = {
  isNormalUser = true;
  extraGroups = [ "wheel" "accel" ];
};
```

Run `omarchy-ane-smoke` to verify the driver and runtime (runs 20 add calls and
prints a JSON summary; exits 2 on an unsupported chip or missing driver).

## NixOS firmware handoff

M1-family Macs use iBoot's preloaded firmware and need no fetched package.
On M2, `sudo omarchy-ane-firmware-fetch` stages the pin-checked raw image under
`/var/lib/aurora/ane-firmware/apple/ane`. It does not write `/usr`, the ESP, or
any macOS volume. Nothing fetches at evaluation, build, activation, or boot.
Supply those local bytes to `hardware.firmware` through the module:

```nix
{ pkgs, ... }: {
  aurora.ane.enable = true;
  aurora.ane.firmwarePackage = pkgs.runCommand "local-ane-firmware" {
    src = builtins.path {
      path = /var/lib/aurora/ane-firmware;
      name = "local-ane-firmware-source";
    };
  } ''
    mkdir -p "$out/lib/firmware/apple/ane"
    cp "$src"/apple/ane/*.macho "$out/lib/firmware/apple/ane/"
  '';
}
```

Use `sudo nixos-rebuild switch --impure --flake ...` on this Mac when a flake
needs access to that absolute local path, then reboot to reprobe the driver.
This copies the owner's firmware into the local Nix store; keep the derivation,
its inputs and its closure out of public caches, images and source control.
The package may instead come from another owner-controlled local Nix expression;
its only required layout is `lib/firmware/apple/ane/<driver-requested-name>`.

The module marks only this firmware package as uncompressed, so the upstream
fetcher's raw-image hash check remains meaningful. NixOS joins it into the
system firmware tree exposed at `/run/current-system/firmware`; Aurora's
`/lib/firmware` fallback links there while `firmware_class.path` retains the
per-device ESP handoff at `/run/aurora-firmware/vendorfw`. Thus the kernel sees
the owner-supplied file without a new global search-path override. Other
firmware packages keep their normal compression policy.

`omarchy-ane-firmware-fetch --check` checks the active loader/vendor paths and
then the activated system firmware tree. A staged file alone fails the check;
an earlier conflicting vendor file is still refused. Fetch and rebuild after
updating a pin. An existing wrong-pin vendor image must be corrected by the
owner; the fetcher does not overwrite it. `omarchy-ane-smoke` uses this same
check for its missing-driver diagnostic.

Rollback: remove `aurora.ane.firmwarePackage`, rebuild and reboot. Disable
`aurora.ane.enable` to remove the tools; the `/dev/accel` device rule stays.
Explicitly fetched staging files remain local until deleted, and old Nix
generations retain local firmware until normal generation deletion and garbage
collection.

## Packaging notes

- **Packages and pins**: `omarchy-ane-tools` and `mil-hwx-compiler` are pinned
  in [`sources.json`](../sources.json). The tools install the MIT userspace
  runner (statically linked `libane`), smoke and fetch scripts, and the
  `h13-anec`/`h14-anec` add smoke fixtures. The MIT compiler installs `mil-hwxc`
  against nixpkgs' `libobjc2`/`gnustep-make` and a compiler-private GNUstep Base
  derivation (also pinned in [`sources.json`](../sources.json) with upstream
  fix [4a61eee44f53](https://github.com/gnustep/libs-base/commit/4a61eee44f537e5f83f68d447c29a6e5b6e40fdc));
  the system GNUstep package is not overridden. No macOS frameworks or compiled
  Apple model examples are installed, and the compiler's H13/H14 software test
  suite runs during package builds without hardware.
- **Source redistribution**: upstream archives include unrelated binary research
  inputs, so `redistribute_source = false` excludes both archives from Aurora's
  source mirror. Builders fetch and hash-check upstream directly, and only the
  runtime outputs are distributed. Owner-fetched firmware remains outside all
  distributable builds.
- **Fixture provenance**: the H13 add fixture is open encoder output, and the
  H14 add fixture SHA-256 (`b416b9d14059a0918f6b05bfcf4a8ba982dd92e7b25f2b042c1a15f1ab2a439a`)
  is regenerated and verified from `tests/fixtures/h14/add.mil` by the
  compiler's `tests/test_h14_fixture_programs.py` suite.
- **Local checks**: build `nix build .#omarchy-ane-tools .#mil-hwx-compiler` and
  run `nix flake check --no-build` plus
  `nix build .#checks.aarch64-linux.ane-packaging` (which uses a synthetic
  marker, never Apple firmware, to verify uncompressed firmware handling and the
  `/dev/accel` udev rule).
