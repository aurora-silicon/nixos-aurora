# Modules and configuration

Use Aurora's pinned Nixpkgs and Apple Silicon inputs together with its overlay.
The [option reference](options.md) lists the Aurora settings, defaults and
examples. Standard NixOS settings still control accounts, disks and services.
For standard options, use the [NixOS reference](https://search.nixos.org/options)
and the [Apple Silicon module reference](https://github.com/nix-community/nixos-apple-silicon).

## Exported modules

| Module | Purpose |
| --- | --- |
| `aurora.nixosModules.default` | The shared Apple Silicon system: hardware services, desktop selection, graphics, audio, firmware handoff and the internal modules below. Requires the Apple Silicon module and both overlays. |
| `aurora.nixosModules.hardware` | Decoupled Apple Silicon hardware-only module for hosts with their own `nixpkgs`: pulls Aurora's binary-cached kernel, Mesa/graphics, firmware handoff, `speakerguardd-v2`, and platform tools directly without applying `overlays.default` globally. Do not combine with `default`. |
| `aurora.nixosModules.installed` | Checked Stage 2 updates on bootloader installation, plus `aurora-update` and `aurora-install-stage2`. Use with `default` on an installer-provisioned Mac; it supplies no disk layout or accounts. `aurora.stage2.*` controls Stage 2 updates. |
| `aurora.nixosModules.image` | The native installer's Btrfs root/home, ext4 boot and FAT ESP layout, image filesystem identities, mutable accounts and initial `system.stateVersion`. Use for Aurora installer images, alongside the other two modules. |

`default` selects KDE unless `aurora.desktop` is changed to `gnome` or
`minimal`. It does not import `image` or `installed` for you. The exported
`aurora-kde`, `aurora-gnome` and `aurora-minimal` configurations (and their
`-edge` variants) import all three and describe installer images.

`default` also enables GRUB/EFI, NetworkManager, graphics and fingerprint
services. Use `overlays.default` alone for packages without those system
settings. Settings declared with `mkDefault` accept ordinary overrides;
replacing fixed standard NixOS settings can require `lib.mkForce`.

## `/etc/nixos` layout (installer images)

Factory images created by the Aurora Installer place three files in `/etc/nixos`:

- `flake.nix`: imports the pinned Apple Silicon module, `default`, `image`, `installed`, both overlays, `machine.nix` and `owner.nix`, and exposes `nixosConfigurations.aurora` (plus your configured hostname).
- `machine.nix`: stores the image's desktop profile, `aurora.imageLayout` (filesystem UUIDs and partition identities), `system.stateVersion` and, on Edge images, `aurora.edge.enable = true`. Keep this file as generated.
- `owner.nix`: your local configuration. Edit this file and apply changes with `sudo nixos-rebuild switch --flake /etc/nixos#aurora`. If you declare your own `users.users.<name>` entry here on a desktop image, include `extraGroups = [ "wheel" ];` so NixOS keeps your `sudo` access across rebuilds.

Example `/etc/nixos/owner.nix`:

```nix
{ pkgs, ... }: {
  environment.systemPackages = with pkgs; [ vim tmux htop ];
  aurora.openssh.startAtBoot = true;
  programs.steam.enable = true;
  # Optional: Low Power Mode on battery, or explicit speakersafetyd opt-out:
  # environment.etc."aurora/power-modes.conf".text = "low_power_mode = battery\n";
  # aurora.speakers.stack = "speakersafetyd";
}
```

## Existing system

Keep the Mac's existing filesystem declarations, accounts and initial
`system.stateVersion`. Do not import `image` to reuse the hardware stack on an
existing layout. This example uses Aurora's own input versions and the same
module/overlay order as the installer-generated flake:

```nix
{
  inputs.aurora.url = "github:aurora-silicon/nixos-aurora/channel-testing";

  outputs = { aurora, ... }: {
    nixosConfigurations.aurora = aurora.inputs.nixpkgs.lib.nixosSystem {
      system = "aarch64-linux";
      modules = [
        aurora.inputs.apple-silicon.nixosModules.default
        aurora.nixosModules.default
        aurora.nixosModules.installed
        ./hardware-configuration.nix
        ./host.nix
        {
          nixpkgs.overlays = [
            aurora.inputs.apple-silicon.overlays.default
            aurora.overlays.default
          ];
          aurora.desktop = "minimal";
        }
      ];
    };
  };
}
```

`hardware-configuration.nix` and `host.nix` are your machine's configuration,
including its mounts, accounts and original state version. Leave
`aurora.imageLayout` unset for an existing layout. The Apple Silicon installer
must already have provisioned the Mac's boot environment.

The input follows the testing channel; `flake.lock` pins the selected commit.
Set `aurora.update.flake = "/etc/nixos#aurora";` in `host.nix` for updates of
this consumer flake, or first run `sudo aurora-update --flake /etc/nixos#aurora`.
The latter remembers its source only after a successful local switch, for that
system generation. Direct `nixos-rebuild` does not record the original source;
use the declarative option for that workflow. `aurora.update.inputName` defaults
to `aurora`. Updates do not run unattended. Stage 2 uses trial-then-commit updates
when Stage 1 supports them, with CTXR selection and retained-generation DT ABI checks.
Stage 1 stays unchanged. See [updates and recovery](updates.md#stage-2-on-rebuild).

## Bring your own Nixpkgs (`hardware` module)

If your flake already tracks its own `nixpkgs` and you do not want to overlay
your entire package set with `aurora.overlays.default` (which would rebuild
overlaid desktop and core packages against your `nixpkgs`), import
`aurora.nixosModules.hardware` on its own. Leave `aurora`'s own `nixpkgs` input
un-overridden (do not set `inputs.aurora.inputs.nixpkgs.follows`) so Aurora's
kernel, Mesa, firmware, and `speakerguardd-v2` hit Aurora's binary cache:

```nix
{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    aurora.url = "github:aurora-silicon/nixos-aurora/channel-testing";
  };

  outputs = { nixpkgs, aurora, ... }: {
    nixosConfigurations.my-mac = nixpkgs.lib.nixosSystem {
      system = "aarch64-linux";
      modules = [
        aurora.nixosModules.hardware
        ./hardware-configuration.nix
        ./host.nix
      ];
    };
  };
}
```

Because Aurora's Mesa and PipeWire are built against Aurora's `nixpkgs`
(`nixos-unstable`) and loaded into host applications, track a compatible
`nixpkgs` channel on the host (`nixos-unstable`, or a release whose glibc is at
least as new as Aurora's locked `nixpkgs`).

Set `aurora.hardware.edge = true;` to pull the Edge kernel and Mesa stack. Each
subsystem (`kernel`, `graphics`, `audio`, `firmware`, `platform`, `substituter`)
can be toggled independently under `aurora.hardware.<name>.enable`,
`aurora.hardware.lockdown` defaults to `"integrity"` while `kernel.enable` is
on (set `"none"` for unsigned `boot.extraModulePackages` on the shared kernel
or writable debugfs), and `aurora.hardware.packages.{aura,uboot,kernel,mesa}`
exposes Aurora's cached bootchain and hardware derivations directly.

## Kernel source overrides

When overriding the kernel source, retain its revision in `src.rev`, as
`fetchFromGitHub` and `fetchgit` do. For a fixed-output archive, add that metadata
explicitly:

```nix
kernel.override {
  src = (pkgs.fetchurl {
    url = "https://example.org/linux-COMMIT.tar.gz";
    hash = "sha256-...";
  }) // { rev = "COMMIT"; };
}
```

The kernel exposes `auroraSourceCommit` and writes the revision to
`aurora-source-commit`; the parity manifest follows the selected kernel.
An archive without `rev` records `unknown` and a null manifest revision, which
the installer parity check rejects. Source metadata does not establish hardware
compatibility or replace a matching kernel configuration.

## First boot and everyday services

The image first-boot services run only when `aurora.imageLayout` is set.
When the installer supplies `aurora/install-ids` on the EFI partition, the
initrd assigns this copy its own Boot and Root UUIDs before encryption and
updates GRUB and `machine.nix`. New installer images set
`aurora.imageLayout.perInstallDevices = true` (and record it in `machine.nix`)
so both the factory generation and later rebuilds mount Root, Boot and EFI
through the per-install `/dev/disk/aurora/{root,boot,efi}` udev links published
by the initrd, keeping mount names stable across live switches and rollbacks.
Existing installations without `perInstallDevices` keep their `/dev/disk/by-uuid/*`
mount paths unchanged. Leave the EFI handoff file in place so the factory
generation can still boot after a rollback.

KDE uses Plasma Setup and GNOME uses GNOME Initial Setup to create the owner;
minimal uses the text wizard. `aurora.firstboot=text` selects text setup when
recovering a machine that has no owner. On encrypted image installations, the
first graphical password sign-in also sets the disk password. Once rekeying
succeeds, the factory `owner.nix`
disables `aurora.firstboot.passwordHooks` for the next rebuild. Keyboard settings
come from `services.xserver.xkb`, with an explicit `console.keyMap` taking
precedence for the initrd prompt. Images use mutable accounts, so rebuilds retain
the owner created by the setup wizard.

OpenSSH is available but does not start automatically, and port 22 stays
closed while `sshd` is off. Turning on SSH opens the configured SSH port(s)
automatically and closes them again when `sshd` stops:

```sh
sudo systemctl start sshd
```

For persistent access across reboots, set `aurora.openssh.startAtBoot = true;`
(which also opens the SSH firewall ports by default). Set
`services.openssh.openFirewall = false;` explicitly to keep the firewall closed
even when `sshd` runs.

USB4 and Thunderbolt devices get their PCIe tunnel (an NVMe enclosure, the
PCIe devices of a dock) only once userspace authorizes them: the kernel's USB4
domain is at security level `user`. Every profile sets
`services.hardware.bolt.enable` by default, which on KDE also installs Plasma's
Thunderbolt settings. boltd starts at the first Thunderbolt device and, where
the domain reports `iommu_dma_protection` = 1, enrolls a new device itself with
bolt's `iommu` policy (including on the lock screen and before login, with no
prompt), so its tunnel comes up before a USB4 enclosure gives up and falls back
to USB 3 (about 10 s). `boltctl config auth-mode disabled` stops new enrolment.
`boltctl list` shows the enrolled devices and `boltctl forget` removes one. A
drive already plugged in at power-on may fall back before boltd runs, for
example while the disk passphrase prompt waits; plug it in again after login
and it comes up over USB4.

Vendor firmware and calibration are read from this Mac's EFI partition at
boot into `/run/aurora-firmware`; they are not embedded in the distributable
Nix-store closure. A signed UKI (`aurora.secureBoot`) carries the archive's
digest on its command line, and the initrd then uses only that archive: any
other one on the EFI partition is refused and peripherals that need it stay
off. A boot that is not signed (GRUB) takes the archive as it is. Peripheral admission follows the handoff, and Bluetooth is
admitted by the runtime service before BlueZ. Broadcom radios, the Touch Bar
digitizer and the ALS wait for successful extraction and the real-root firmware
search path. PCI aliases
select the installed Broadcom drivers. ALS calibration remains optional where
the sensor supports operation without it.

Speaker protection defaults to speakerguardd v2; `aurora.speakers.stack = "speakersafetyd"` (or `sudo aurora-speaker-stack select speakersafetyd`) is the supported explicit opt-out and installs `speakersafetyd` alongside `aurora-audio-legacy-speakers` (see [speakerguardd v2](speakerguardd-v2.md)).

### Flatpak graphics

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

Steam and FEX use are described in [Gaming](gaming.md). The graphics integration
is enabled by default; Steam and a FEX guest distribution are installed separately.

## Internal modules

These are imported by `default`. Use the options below or standard NixOS
settings; they do not need separate imports. Full option details are in the
[reference](options.md).

| File in `modules/` | Role and configuration |
| --- | --- |
| `ane.nix` | Opt-in Apple Neural Engine (ANE) tools and compiler. `aurora.ane.enable` and `firmwarePackage`; Apple firmware must be supplied locally. See [ANE setup](ane.md). |
| `audio.nix` | ALSA restore handling, the early sequencer, PipeWire volume/latency/AirPlay fixes, and the `aurora-speaker-stack` selector. `aurora.audio.skipLockedControls` and `initrdSequencer` default on; `aurora.speakers.stack` defaults to `"sgv2"` (`"speakersafetyd"` opts out and installs `speakersafetyd` alongside `aurora-audio-legacy-speakers`); `services.pipewire.package` is a `lib.mkDefault`. |
| `awdl.nix` | Opt-in AirDrop userspace for supported Broadcom Wi-Fi, excluding the Neo's MediaTek. `aurora.awdl.enable` installs tools without creating `awdl0` or enabling discovery; `createAtBoot` is also off by default. See the option reference for activation commands. |
| `boot-splash.nix` | Desktop Plymouth splash, early display coldplug and quiet GRUB defaults. Configure `boot.plymouth.*` and `boot.loader.*`; minimal has no splash by default. |
| `branding.nix` | Aurora artwork and Plasma's About page. No Aurora-specific options. |
| `btsync.nix` | Bluetooth pairings made in macOS, copied from NVRAM into BlueZ's storage before bluetoothd starts; keys of devices macOS paired again are refreshed and Linux-only pairings are left alone. `aurora.btsync.enable` and `package`. |
| `camera-denoise.nix` | PipeWire camera filter. `aurora.cameraDenoise.enable`, `framing.enable` (on for desktop profiles, off for minimal), `package` and `settings`; per-user configuration takes precedence. |
| `cec.nix` | HDMI-CEC TV power, input switch, and volume control on the built-in HDMI port (`apple-dcp` CEC adapters): turns the TV on at boot/resume/hotplug, puts it in standby on sleep unless another device is active, tags the adapter `uaccess`, and installs `aurora-cec`. `aurora.cec.enable` and `package`; Macs without an HDMI port are left untouched. |
| `control.nix` | `aurora-control`: change settings of this Mac from a terminal, `aurora-control notch` and `aurora-control privacy`. The choices are applied before the login screen. `aurora.control.enable` and `package`; on by default. |
| `dbus.nix` | Removes duplicate service-directory lookups from the system/session bus configuration. No Aurora-specific options. |
| `diag.nix` | Opt-in aurora-diag, the bring-up and regression tool, and `aurora-panic-log`. `aurora.diag.enable` and `package`; off by default. See [aurora-diag](aurora-diag.md). |
| `edge.nix` | Opt-in Edge kernel and Mesa stack, including matching FEX and Flatpak graphics providers. Controlled by `aurora.edge.enable`. |
| `fex-mesa.nix` | Read-only guest Mesa layer, remounted across switches and rollbacks. `aurora.fexMesa.enable`, `package` and `rootfs`; an absent guest rootfs skips the mount. |
| `fido.nix` | Opt-in Secure Enclave/Touch ID FIDO2/U2F service. `aurora.fido.enable`, `package` and `settings`; requires an enrolled finger. See the option reference for key-storage limits. |
| `firmware.nix` | Initrd/runtime vendor-firmware extraction, peripheral ordering and firmware-search-path restoration after activation. No Aurora-specific options. |
| `firstboot.nix` | Image root preparation/unlock, account handoff and disk rekeying. Activated by `aurora.imageLayout`; `aurora.firstboot.passwordHooks` controls the temporary PAM hooks. |
| `flatpak.nix` | Installs and pins the local Aurora GL extensions for the locked Freedesktop runtimes. `aurora.flatpak.enable` and `package`; it does not add an application repository. |
| `gamemode.nix` | Apple Silicon GameMode defaults (`schedutil` governor and P-core pinning on Macs with at least four P cores), enabled by default on KDE and GNOME (`programs.gamemode.enable`). See [Power profiles](power-profiles.md#games-gamemode). |
| `gnome-initial-setup.nix` | GNOME owner-account setup when an image layout is present. `aurora.gnomeInitialSetup.enable`; requires GDM and mutable users. |
| `kbd-light.nix` | Ambient-light keyboard backlight control. `aurora.kbdLight.enable`, `package` and `settings`; the service skips machines without a keyboard backlight. |
| `lockdown.nix` | Kernel lockdown (`aurora.lockdown`, default `"integrity"`, `"confidentiality"`, or `"none"`). Adds `lockdown=` to `boot.kernelParams` and rejects unsigned `boot.extraModulePackages` on the default shared kernel unless lockdown is `"none"` or the kernel is built from source. |
| `m5-platform.nix` | Enables `aurora-m5-sleep-policy` so logind suspends on lid close when the kernel selects `[deep]` sleep; kernels using `s2idle` keep standard lid behavior. No Aurora-specific options. |
| `nixpkgs-grub.nix` | nixpkgs' GRUB module with its `install-grub.pl` patched to load `efi_uga` only on x86 EFI GRUB: arm64-efi GRUB has no such module, and every boot printed an error for it. Goes once nixpkgs has the change. No Aurora-specific options. |
| `nixpkgs-systemd-boot.nix` | nixpkgs' systemd-boot module with its `systemd-boot-builder.py` patched to append `arm64.nomte` on Apple T8142 before entry filenames are hashed, keeping boot-counting entries intact across rebuilds. No Aurora-specific options. |
| `panel-nits.nix` | Built-in panel brightness shared with the boot loader and macOS through NVRAM `backlight-nits`: the panel starts at the loader's level, and the user's level is stored back (rate limited). `aurora.panelNits.enable` and `package`; machines without the panel backlight or the NVRAM device skip it. |
| `parity.nix` | Records payload paths and source identities for finished-image verification. No Aurora-specific options. |
| `plasma-setup.nix` | KDE owner-account setup when an image layout is present. `aurora.plasmaSetup.enable`; requires Plasma Login Manager and mutable users. |
| `platform.nix` | Bluetooth, UPower, regulatory data, default speaker protection (speakerguardd v2 and `aurora-speaker-upgrade` enabled; `speakersafetyd.service` masked by default), `aurora-power-defaults`, the `/dev/accel` rule and `accel` group, and model-specific platform rules. No Aurora-specific options. |
| `power-budget.nix` | Power Saver CPU power budget (`aurora-power-budget`) and companion profile legs/battery scheduling (`aurora-power-modes`), controlled by `aurora.powerBudget.enable` (defaults to `services.power-profiles-daemon.enable`). See [Power profiles](power-profiles.md). |
| `secure-boot.nix` | Opt-in signed UKIs for Secure Boot (`aurora.secureBoot.*`), built on every bootloader install from keys outside the Nix store, with optional `securePath` and installer-key adoption. See the [option reference](options.md). |
| `sep.nix` | Touch ID/PAM integration; ordinary login still uses a password. `aurora.sep.greeterFingerprint.enable` adds GNOME greeter authentication. Logind defaults a short power-key press to suspend. The Secure Enclave OpenSSH provider is installed; device access requires explicitly configured `sep-key` group membership. See [Touch ID setup](../sep/README.md). |
| `sep-luks.nix` | Opt-in Secure Enclave LUKS2 unlock (`aurora.sepLuks.*`) installing `aurora-sep-cryptenroll`, `aurora-sep-fde`, PAM password sync and optional initrd unlock. See the [option reference](options.md). |
| `speaker-upgrade.nix` | `aurora.speakerguardd.upgrade.enable` (default on via the platform module; requires `aurora.speakerguardd.v2.enable`) installs `aurora-speaker-upgrade` and runs it at boot so a Mac moves to v2 only when its own tuning passes the silent self-check; a refused Mac keeps its speakers at the kernel's floor. See [speakerguardd v2](speakerguardd-v2.md). |
| `speakerguardd-v2.nix` | `aurora.speakerguardd.v2.enable` (default on via the platform module) and `package`. Default speaker protection stack; takes over once `aurora-speaker-upgrade` passes, otherwise the kernel holds speakers at its floor. Set `aurora.speakers.stack = "speakersafetyd"` to opt out to `speakersafetyd` with `aurora-audio-legacy-speakers`. See [speakerguardd v2](speakerguardd-v2.md). |
| `steam.nix` | Adapts the standard `programs.steam` module to ARM64 host graphics/audio. Steam is not enabled automatically; x86-only `extest` injection is rejected. |
| `system-fixes.nix` | Apple SoC reboot/kexec watchdog timeouts (2 min), Wake-on-LAN/WLAN policy (`aurora.systemFixes.wakeForNetwork`), malcontent signal drop-ins (`aurora.systemFixes.malcontentSignal`), Plasma `drkonqi` ordering, persistent `NetworkManager-dispatcher` with WoL keep-activated patch, and secondary Btrfs swapfile ordering. |
| `userpages.nix` | The kernel's per-process page-size launcher and `user4k=on`. `aurora.userpages.enable`; an explicit `user4k=off` kernel parameter takes precedence. |
| `video.nix` | Puts aurora-gst-plugins-good's `video4linux2` plugin on `GST_PLUGIN_PATH_1_0`, ahead of an application's own copy, so GStreamer's hardware video encoders work at every frame height, such as 1080. |
| `wifi-firmware.nix` | Stages Wi-Fi and Bluetooth firmware from the restore image matching the Mac's stub firmware. Checks driver initialization after the next boot (`aurora.wifiFirmware.followMacOS`, enabled by default). See the [option reference](options.md). |
| `wifisync.nix` | Wi-Fi networks saved in macOS, added from NVRAM to NetworkManager as keyfiles before NetworkManager starts; profiles made on Linux are left alone and no key is printed. `aurora.wifisync.enable` (default: NetworkManager enabled) and `package`. |

## Troubleshooting

- **Hardware and service status**: enable `aurora.diag.enable = true;` and run `aurora-diag status` (see [aurora-diag](aurora-diag.md)).
- **Stage 2 / boot updates**: inspect `journalctl -u aurora-stage2-commit -u aurora-stage2-guard` after a kernel or Stage 2 update (see [Updates](updates.md#stage-2-on-rebuild)).
- **Speakers quiet or stuck at floor**: check `sudo aurora-speaker-upgrade status` and `aurora-speaker-stack status` (see [speakerguardd v2](speakerguardd-v2.md)).
- **USB4 / Thunderbolt devices**: list enrolled devices with `boltctl list`.
- **Bad configuration or kernel**: press `Esc` at boot to choose a previous generation in GRUB, or run `sudo nixos-rebuild switch --rollback`.
