# Aurora options

Generated from the module declarations. See [Modules](https://github.com/aurora-silicon/nixos-aurora/blob/main/docs/modules.md)
for imports and behavior, and [Documentation](https://github.com/aurora-silicon/nixos-aurora/blob/main/docs/documentation.md) to regenerate this reference.

This lists every public `aurora.*` option, including submodule fields. Standard NixOS and
Apple Silicon options remain available; see the links in the module guide. For daemon settings,
`null` preserves the program's default. Required fields apply only when their parent is configured.

## `aurora.ane.enable`

Install the Apple Neural Engine (ANE) tools and compiler. The `accel` group and the
`/dev/accel` access rule come from the platform module either way. Disabling this
omits the tools; it does not change the kernel driver or fetch firmware.

**Type:** boolean

**Default:** `false`

**Example:** `true`

**Declared in:** [ane.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/ane.nix)

## `aurora.ane.firmwarePackage`

Optional owner-supplied firmware package with uncompressed files under
`lib/firmware/apple/ane`. Used only when `aurora.ane.enable` is true;
null adds no firmware. Fetch locally with `omarchy-ane-firmware-fetch`;
no Apple firmware is included or fetched by a build.

**Type:** null or package

**Default:** `null`

**Declared in:** [ane.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/ane.nix)

## `aurora.audio.initrdSequencer`

Add `snd-seq` to the modules available in the initrd for early display
audio. This includes the module without forcing an early load; false
omits Aurora's additional entry.

**Type:** boolean

**Default:** `true`

**Declared in:** [audio.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/audio.nix)

## `aurora.audio.skipLockedControls`

Select and install Aurora's ALSA utilities, whose restore skips controls
locked by another process. False leaves ALSA utility selection unchanged.

**Type:** boolean

**Default:** `true`

**Declared in:** [audio.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/audio.nix)

## `aurora.awdl.createAtBoot`

Create awdl0 at boot (awdl0.service), idle until a window opens.

**Type:** boolean

**Default:** `false`

**Declared in:** [awdl.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/awdl.nix)

## `aurora.awdl.enable`

Install the userspace tools for AirDrop over AWDL on Macs with
Broadcom Wi-Fi (BCM4378, BCM4387, BCM4388; not the MacBook Neo's
MediaTek radio). Enables the tools, the `airdrop-receiver` user unit,
and the suspend/resume sleep hook, and keeps `awdl0` unmanaged by
NetworkManager. It does not create `awdl0` or make the Mac
discoverable automatically: run `sudo awdl-up`, then
`pkexec omdrop-discoverable start 600` for a ten-minute window, and
`systemctl --user start airdrop-receiver` to receive.

**Type:** boolean

**Default:** `false`

**Declared in:** [awdl.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/awdl.nix)

## `aurora.awdl.package`

The omdrop-awdl package to use.

**Type:** package

**Default:** `pkgs.omdrop-awdl`

**Declared in:** [awdl.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/awdl.nix)

## `aurora.btsync.enable`

Use the Bluetooth pairings made in macOS: when the NVRAM device appears,
aurora-btsync copies them into BlueZ's storage before bluetoothd starts
and refreshes the keys of devices macOS paired again. Pairings made only
on Linux are left alone. False leaves BlueZ's storage to bluetoothd.

**Type:** boolean

**Default:** `true`

**Declared in:** [btsync.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/btsync.nix)

## `aurora.btsync.package`

The aurora-btsync package to use.

**Type:** package

**Default:** `pkgs.aurora-btsync`

**Declared in:** [btsync.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/btsync.nix)

## `aurora.cameraDenoise.enable`

Start the denoise filter with each user's PipeWire service and enable
PipeWire by default. It publishes filtered camera nodes while retaining
the originals. False omits this integration, its settings and its
default PipeWire enablement. It also disables the WirePlumber rules that
remove the `(V4L2)` suffix and hide the raw camera.

CPU filtering is built in. Additional backends must be installed in
the selected package's `lib/aurora-camera-denoise` directory.

**Type:** boolean

**Default:** `true`

**Declared in:** [camera-denoise.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/camera-denoise.nix)

## `aurora.cameraDenoise.framing.enable`

Include the Center Stage face-framing effects plugin and YuNet model
(OpenCV) in the default camera denoise package. Enabled by default on
desktop profiles (KDE and GNOME) and off on minimal, matching Fedora
and Debian's recommended framing package. Setting
`aurora.cameraDenoise.package` overrides this selection.

**Type:** boolean

**Default:** `config.aurora.desktop != "minimal"`

**Declared in:** [camera-denoise.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/camera-denoise.nix)

## `aurora.cameraDenoise.package`

The aurora-camera-denoise package to use.

**Type:** package

**Default:** `if config.aurora.cameraDenoise.framing.enable then pkgs.aurora-camera-denoise-framing else pkgs.aurora-camera-denoise`

**Declared in:** [camera-denoise.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/camera-denoise.nix)

## `aurora.cameraDenoise.settings`

Values for `[denoise]` in `/etc/aurora-camera-denoise/denoise.conf`;
an empty set writes no file. Nix validates value types, not freeform
key names or numeric ranges. Unknown keys fail daemon configuration;
some numeric values are normalized instead of rejected.

Gain/noise thresholds (`enter-gain`, `exit-gain`, `enter-noise`,
`exit-noise`) override board data. Use nonnegative integer gains and
frame counts. Zero `enter-gain` disables its trigger; nonpositive
`enter-noise` disables the noise trigger. Exit thresholds are capped
at their entry thresholds. `fps-threshold` defaults to 30; nonpositive
values remove the frame-rate gate. `ramp-up-frames` and
`ramp-down-frames` default to 0 and 30; zero makes transitions immediate.

Other keys are `low-light-frame-rate` (`on` by default, permits longer
exposures and lower frame rates), `prefer` (preferred plugin names,
comma-separated; default `ane`) and `drivers` (camera driver names,
comma-separated; default `apple-isp`). Strings, integers and floats are
accepted as freeform values; use `"on"` or `"off"` for switch keys.
These values override board data; each user's
`~/.config/aurora-camera-denoise/denoise.conf` wins over this file.
Running services pick up a change with
`systemctl --user reload aurora-camera-denoise`.

**Type:** open submodule of attribute set of (string or signed integer or floating point number)

**Default:** `{ }`

**Example:**

```nix
{
  enter-gain = 1536;
  exit-gain = 1280;
  mode = "auto";
}
```

**Declared in:** [camera-denoise.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/camera-denoise.nix)

## `aurora.cameraDenoise.settings.backend`

`auto` tries preferred installed plugins. With temporal filtering
on, the CPU temporal filter remains when no plugin is usable;
`cpu` selects that filter alone. With temporal filtering off,
`auto` falls back to the CPU as the sole backend. Null keeps `auto`.

**Type:** null or string

**Default:** `null`

**Declared in:** [camera-denoise.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/camera-denoise.nix)

## `aurora.cameraDenoise.settings.mode`

Trigger mode: `auto` follows gain/noise thresholds, `on` forces
filtering, and `off` passes frames through. Temporal filtering
is controlled separately. Null leaves the package default (`auto`).

**Type:** null or one of "auto", "on", "off"

**Default:** `null`

**Declared in:** [camera-denoise.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/camera-denoise.nix)

## `aurora.cameraDenoise.settings.temporal`

`on` runs the temporal filter on every frame unless mode is `off`;
`off` gates the selected backend with the trigger. Null leaves
the package default (`on`).

**Type:** null or one of "on", "off"

**Default:** `null`

**Declared in:** [camera-denoise.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/camera-denoise.nix)

## `aurora.cameraDenoise.settings.threads`

CPU worker count; 0 uses one worker. Null leaves the package default (0).

**Type:** null or (unsigned integer, meaning >=0)

**Default:** `null`

**Declared in:** [camera-denoise.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/camera-denoise.nix)

## `aurora.cec.enable`

HDMI-CEC TV power, input switch, and volume control on the built-in
HDMI port (`apple-dcp` CEC adapters). Turns the TV on and selects this
Mac at boot, resume, and hotplug, puts the TV in standby on sleep
unless another device is the active source, grants the local seat
`uaccess` on the built-in adapter, and installs the `aurora-cec` CLI.
Macs without an HDMI port, kernels without `CONFIG_DRM_APPLE_CEC`, and
USB CEC dongles are left untouched.

**Type:** boolean

**Default:** `true`

**Declared in:** [cec.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/cec.nix)

## `aurora.cec.package`

The aurora-cec package to use.

**Type:** package

**Default:** `pkgs.aurora-cec`

**Declared in:** [cec.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/cec.nix)

## `aurora.control.enable`

The `aurora-control` command, which changes settings of this Mac:
`aurora-control notch on` uses the whole built-in screen, including
the area beside the notch, and `aurora-control notch off` keeps the
desktop below it. `aurora-control privacy` does the same for the
on-screen camera and microphone indicator. The choices are applied
before the login screen.

**Type:** boolean

**Default:** `true`

**Declared in:** [control.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/control.nix)

## `aurora.control.package`

The aurora-control package to use.

**Type:** package

**Default:** `pkgs.aurora-control`

**Declared in:** [control.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/control.nix)

## `aurora.desktop`

Desktop profile: KDE with Plasma Login Manager, GNOME with GDM, or
`minimal` without a desktop or greeter. Shared hardware services remain
enabled in all three profiles.

**Type:** one of "kde", "gnome", "minimal"

**Default:** `"kde"`

**Declared in:** [aurora.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/aurora.nix)

## `aurora.diag.enable`

Install `aurora-diag` for hardware inspection and regression checks
(sensors, clocks, hardware blocks, services, GPU APIs, plus `check`,
`snapshot`, `diff`, and `report`), along with `aurora-panic-log` to
read the last panic recorded by iBoot.

**Type:** boolean

**Default:** `false`

**Declared in:** [diag.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/diag.nix)

## `aurora.diag.package`

The aurora-diag package to use.

**Type:** package

**Default:** `pkgs.aurora-diag`

**Declared in:** [diag.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/diag.nix)

## `aurora.edge.enable`

Whether to enable Aurora's Edge kernel and Mesa packages, including the matching FEX and Flatpak graphics providers.

**Type:** boolean

**Default:** `false`

**Example:** `true`

**Declared in:** [edge.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/edge.nix)

## `aurora.fexMesa.enable`

Mount x86_64 and i686 Aurora Mesa over the guest rootfs at
`/var/lib/aurora/fex/mesa-rootfs`. While it is mounted, FEX's global
RootFS is a read-only bind of it at `/run/fex-emu/rootfs`; a user's own
FEX config and `FEX_ROOTFS` override it. False removes this integration
and unmounts the provider on a switch; guest distribution files remain.

**Type:** boolean

**Default:** `true`

**Declared in:** [fex-mesa.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/fex-mesa.nix)

## `aurora.fexMesa.package`

The aurora-fex-mesa package to use.

**Type:** package

**Default:** `pkgs.aurora-fex-mesa`

**Declared in:** [fex-mesa.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/fex-mesa.nix)

## `aurora.fexMesa.rootfs`

Absolute path to an unpacked FEX guest distribution containing `usr`.
It is neither downloaded nor modified; the service skips a missing
`usr` directory. Colons, commas, backslashes and newlines are unsupported
because this path is an overlay mount's lower layer.

**Type:** string

**Default:** `"/var/lib/aurora/fex/rootfs"`

**Example:** `"/srv/fex/Fedora"`

**Declared in:** [fex-mesa.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/fex-mesa.nix)

## `aurora.fido.enable`

Run `aurora-fidod`, exposing this Mac's Secure Enclave and Touch ID as
a FIDO2/U2F security key (WebAuthn/passkeys, SSH `ecdsa-sk` keys,
`pam_u2f`, and `systemd-cryptenroll --fido2-device`). Keys remain in
the Secure Enclave, which enforces Touch ID verification on every
signature. Requires an enrolled Touch ID finger and a kernel exposing
`/dev/sep-key`.

**Type:** boolean

**Default:** `false`

**Declared in:** [fido.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/fido.nix)

## `aurora.fido.package`

The aurora-fido package to use.

**Type:** package

**Default:** `pkgs.aurora-fido`

**Declared in:** [fido.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/fido.nix)

## `aurora.fido.settings`

INI settings written to `/etc/aurora-fido/aurora-fido.conf`, grouped by
section (`[touchid]`, `[authenticator]`, `[keys]`). Unset keys keep the
daemon's defaults. `touchid.policy` selects how new credentials are
approved by the Secure Enclave: `"auto"` (default: `touchid-or-password`
where supported, else `touchid-any`), `"touchid-any"`, or
`"touchid-current"` (retires credentials when enrolled fingers change).

**Type:** attribute set of attribute set of (string or signed integer or boolean)

**Default:** `{ }`

**Example:**

```nix
{
  touchid = {
    policy = "touchid-current";
  };
}
```

**Declared in:** [fido.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/fido.nix)

## `aurora.firstboot.passwordHooks`

Declare PAM hooks that make the owner's first password sign-in unlock
the encrypted disk. Used only with `aurora.imageLayout`. After rekeying,
the hooks become inert and the generated `owner.nix` disables them for
the next rebuild; hand-edited files receive instructions in the journal.
False omits these hooks, not the rest of first-boot setup.

**Type:** boolean

**Default:** `true`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.flatpak.enable`

Enable Flatpak and install pinned Aurora GL runtime extensions before
desktop login. Supply GL driver defaults without replacing an explicit
`FLATPAK_GL_DRIVERS`. False removes Aurora's managed extensions and
overrides on a switch; Flatpak itself follows its other configuration.

**Type:** boolean

**Default:** `true`

**Declared in:** [flatpak.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/flatpak.nix)

## `aurora.flatpak.package`

The aurora-flatpak-gl package to use.

**Type:** package

**Default:** `pkgs.aurora-flatpak-gl`

**Declared in:** [flatpak.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/flatpak.nix)

## `aurora.gnomeInitialSetup.enable`

Create the first owner account with GNOME Initial Setup.
Requires GDM and mutable users. False omits Aurora's setup
integration without disabling GNOME or removing existing accounts.

**Type:** boolean

**Default:** `config.aurora.desktop == "gnome" && config.aurora.imageLayout != null`

**Declared in:** [gnome-initial-setup.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/gnome-initial-setup.nix)

## `aurora.imageLayout`

Filesystem identities of an Aurora installer layout. Non-null enables
its root-unlock, first-boot and GRUB filesystem-lookup adapters and selects
these devices for `/`, `/home`, `/boot` and `/boot/efi`. Identities must
match an installer-prepared layout; this does not create that layout.
Null omits those adapters. The image module
supplies profile defaults; generated `machine.nix` preserves installed
identities.

**Type:** null or (submodule)

**Default:** `null`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.imageLayout.bootUUID`

Lowercase ext4 filesystem UUID for the separate `/boot` filesystem.

**Type:** string matching the pattern [a-f0-9-]{36}

**Default:** required.

**Example:** `"3429647d-29a2-411c-8924-2545fda1ec34"`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.imageLayout.efiUUID`

FAT filesystem UUID for `/boot/efi`, in `XXXX-XXXX` form; not its GPT PARTUUID.

**Type:** string matching the pattern [A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}

**Default:** required.

**Example:** `"1E08-14ED"`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.imageLayout.perInstallDevices`

Mount `/`, `/home`, `/boot` and `/boot/efi` through the per-install
`/dev/disk/aurora/{root,boot,efi}` udev links published by the
initrd, instead of `/dev/disk/by-uuid/*`. Kept false by default so
existing installations keep their `by-uuid` mount paths across
rebuilds; enabled on new installer images and preserved in
`machine.nix` so the factory generation and later rebuilds share one
mount naming scheme.

**Type:** boolean

**Default:** `false`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.imageLayout.rootEncrypted`

Whether the APFS root volume uses native APFS FileVault encryption.

**Type:** boolean

**Default:** `false`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.imageLayout.rootFstype`

Root filesystem type for this Aurora installation (`btrfs` by
default, or `apfs` for opt-in experimental APFS root installs).

**Type:** one of "btrfs", "apfs"

**Default:** `"btrfs"`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.imageLayout.rootPartUUID`

GPT PARTUUID of the APFS root container partition when `rootFstype = "apfs"`.

**Type:** null or string matching the pattern [a-fA-F0-9-]{36}

**Default:** `null`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.imageLayout.rootUUID`

Lowercase Btrfs filesystem UUID shared by the `root` and `home`
subvolumes. Use the filesystem UUID, not the GPT partition or LUKS UUID.

**Type:** string matching the pattern [a-f0-9-]{36}

**Default:** required.

**Example:** `"eb688499-cc41-4c4c-b00b-dbf33e05427c"`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.imageLayout.rootVolumeUUID`

APFS volume UUID of the Linux root volume when `rootFstype = "apfs"`.

**Type:** null or string matching the pattern [a-fA-F0-9-]{36}

**Default:** `null`

**Declared in:** [firstboot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/firstboot.nix)

## `aurora.kbdLight.enable`

Start the ambient-light keyboard backlight service (`aurora-kbd-light`)
at boot and the display ambient-light user service (`aurora-display-light`)
with graphical sessions. The keyboard backlight follows ambient light,
turns off with the lid closed or displays asleep, and respects manual
desktop adjustments; machines without a keyboard backlight skip it.
False removes both service integrations and their environment settings.

**Type:** boolean

**Default:** `true`

**Declared in:** [kbd-light.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/kbd-light.nix)

## `aurora.kbdLight.package`

The aurora-kbd-light package to use.

**Type:** package

**Default:** `pkgs.aurora-kbd-light`

**Declared in:** [kbd-light.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/kbd-light.nix)

## `aurora.kbdLight.settings`

Overrides passed through the service environment; null fields leave
package defaults. Use nonnegative numbers and
`0 < fullLux < onLux <= offLux`; the daemon enforces this ordering,
not the Nix option types. Percentage fractions are truncated by
the daemon. Its optional `/etc/default/aurora-kbd-light` environment
file remains supported and takes precedence over these values.

**Type:** submodule

**Default:** `{ }`

**Example:**

```nix
{
  maxPercent = 70;
}
```

**Declared in:** [kbd-light.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/kbd-light.nix)

## `aurora.kbdLight.settings.fullLux`

Lux at or below which the maximum level is used; positive and below onLux. The default package uses 2. Null leaves the selected package's default.

**Type:** null or (nonnegative integer or floating point number, meaning >=0)

**Default:** `null`

**Declared in:** [kbd-light.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/kbd-light.nix)

## `aurora.kbdLight.settings.maxPercent`

Automatic level in darkness, capped at 100 percent by the daemon. The default package uses 50. Null leaves the selected package's default.

**Type:** null or (nonnegative integer or floating point number, meaning >=0)

**Default:** `null`

**Declared in:** [kbd-light.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/kbd-light.nix)

## `aurora.kbdLight.settings.minPercent`

Initial automatic level in percent; the daemon limits it to maxPercent. The default package uses 10. Null leaves the selected package's default.

**Type:** null or (nonnegative integer or floating point number, meaning >=0)

**Default:** `null`

**Declared in:** [kbd-light.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/kbd-light.nix)

## `aurora.kbdLight.settings.offLux`

Lux above which the backlight turns off; at least onLux. The default package uses 120. Null leaves the selected package's default.

**Type:** null or (nonnegative integer or floating point number, meaning >=0)

**Default:** `null`

**Declared in:** [kbd-light.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/kbd-light.nix)

## `aurora.kbdLight.settings.onLux`

Lux below which the backlight turns on; above fullLux and at most offLux. The default package uses 60. Null leaves the selected package's default.

**Type:** null or (nonnegative integer or floating point number, meaning >=0)

**Default:** `null`

**Declared in:** [kbd-light.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/kbd-light.nix)

## `aurora.openssh.startAtBoot`

Start the OpenSSH server and generate its host keys at boot, and open
its configured firewall ports by default. When false, manual or socket
activation remains available and the firewall opens the SSH ports only
while `sshd.service` is running unless `services.openssh.openFirewall`
is set explicitly.

**Type:** boolean

**Default:** `false`

**Declared in:** [aurora.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/aurora.nix)

## `aurora.panelNits.enable`

Share the built-in panel's brightness with the boot loader and macOS
through the NVRAM backlight-nits variable: the panel starts at the boot
loader's level instead of a level systemd-backlight saved, and the level
the user picks is stored back after 5 s without a change, at most once a
minute and at shutdown. Machines without the panel backlight or the NVRAM
device skip it. False keeps systemd-backlight's own restore.

**Type:** boolean

**Default:** `true`

**Declared in:** [panel-nits.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/panel-nits.nix)

## `aurora.panelNits.package`

The aurora-panel-nits package to use.

**Type:** package

**Default:** `pkgs.aurora-panel-nits`

**Declared in:** [panel-nits.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/panel-nits.nix)

## `aurora.plasmaSetup.enable`

Create the first owner account with Plasma Setup.
Requires Plasma Login Manager and mutable users. False omits this setup
integration without disabling KDE or removing existing accounts.

**Type:** boolean

**Default:** `config.aurora.desktop == "kde" && config.aurora.imageLayout != null`

**Declared in:** [plasma-setup.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/plasma-setup.nix)

## `aurora.powerBudget.enable`

Give the Power Saver profile a CPU power budget, similar to macOS Low
Power Mode: every 100 ms the budget is split across the CPU clusters
from the device tree energy model and each cluster is capped to its
share. Balanced and Performance are not capped. Where the kernel
budgets Power Saver itself (an `apple-clpc` platform profile), the
profile is handed to it instead.

Also runs `aurora-power-modes` to propagate the active profile to
kernel platform-profile handlers and apply optional battery Low Power
Mode scheduling (plus RT floor and PCIe ASPM toggles if
`aurora-power-defaults` is disabled). `/etc/aurora/power-modes.conf`
controls "Low Power Mode on battery" (default: `never`); set
`environment.etc."aurora/power-modes.conf".text` to change it. Set
`systemd.services.aurora-power-modes.enable = false` to keep the CPU
budget without `aurora-power-modes`.

**Type:** boolean

**Default:** `config.services.power-profiles-daemon.enable`

**Declared in:** [power-budget.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/power-budget.nix)

## `aurora.secureBoot.adoptInstallerKey`

At first boot, move the Stage 2 key the installer left on the ESP
(aurora/secboot/stage2.key, owner-managed installs) into keyDir and
wipe the ESP copy (aurora-secboot-adopt.service). Works without
enable, so the key never stays on the unencrypted ESP.

**Type:** boolean

**Default:** `true`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.secureBoot.enable`

Build a signed unified kernel image (UKI) for each boot generation at
every bootloader install, with aurora-secboot: the generation's kernel,
its initrd (boot.initrd.secrets included) and its kernel parameters
plus init= and lockdown=, minus debug and shell parameters. UKIs go to
ESP/EFI/Linux/aurora-nixos-<hash>.efi and are signed with the db key in
keyDir. The keys stay in keyDir and never enter the Nix store. The
command line also binds this Mac's vendor firmware archive on the ESP
(aurora.vendorfw=): its digest, or none without one, is pinned in
keyDir/vendorfw.sha256 by the first UKI built, and the initrd refuses
any other archive, also one that appears later. After the installer
replaces or adds the archive, remove that file and install the boot
loader again (nixos-rebuild boot). GRUB
stays the boot loader unless securePath is set. Writes
/etc/aurora/secboot.conf; `aurora-secboot status` reports the chain.

**Type:** boolean

**Default:** `false`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.secureBoot.generations`

Number of newest system generations that keep a UKI, besides the
default one. Each UKI holds a kernel and an initrd, so this bounds the
space taken on the ESP.

**Type:** positive integer, meaning >0

**Default:** `3`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.secureBoot.keyDir`

Directory with the signing keys (db.key/db.crt, KEK, PK and the Stage 2
key), root only. It must not be in the Nix store.

**Type:** string

**Default:** `"/var/lib/aurora/secboot/keys"`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.secureBoot.keyOwner`

Who signs this Mac's boot chain, as chosen at install: Aurora's release
keys (no private key on the machine, locally built UKIs stay unsigned),
the owner's keys made on the machine (`aurora-secboot keys create`), or
both.

**Type:** one of "aurora", "owner", "both"

**Default:** `"aurora"`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.secureBoot.lockdown`

Kernel lockdown level on the UKI command line. integrity refuses
unsigned modules, unsigned kexec images and raw memory or I/O port
access; confidentiality also blocks reading kernel memory.

**Type:** one of "integrity", "confidentiality"

**Default:** `"integrity"`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.secureBoot.package`

The aurora-secboot package to use.

**Type:** package

**Default:** `pkgs.aurora-secboot`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.secureBoot.securePath`

Boot the default generation's signed UKI directly: it becomes
ESP/EFI/BOOT/BOOTAA64.EFI, with GRUB kept as BOOTAA64.EFI.aurora-shim
and put back when this is turned off. Needs owner keys (keyOwner
"owner" or "both") and a UKI that verifies against db.crt; the
bootloader install fails otherwise. Signatures are only checked once
U-Boot and Stage 1 enforce them.

**Type:** boolean

**Default:** `false`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.secureBoot.ukiBuild`

Build UKIs at bootloader installs: auto builds them only when keyDir
has db.key (so they are signed), yes builds unsigned ones too, no
builds none and removes the ones this module made.

**Type:** one of "auto", "yes", "no"

**Default:** `"auto"`

**Declared in:** [secure-boot.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/secure-boot.nix)

## `aurora.sep.greeterFingerprint.enable`

Patch GNOME Shell's greeter to offer fingerprint sign-in as well as
lock-screen authentication. The greeter waits for Touch ID readiness,
up to 90 seconds after boot; fingerprint sign-in does not unlock the
keyring. False leaves the normal password greeter and keeps lock-screen,
sudo and polkit fingerprint authentication enabled.

**Type:** boolean

**Default:** `false`

**Declared in:** [sep.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep.nix)

## `aurora.sep.requirePasswordAfterBoot`

Touch ID after a restart. On (the default): as on macOS, the first login
or unlock after boot needs the password ("Your password is required to
enable Touch ID."), and Touch ID works after that password. Off: Touch ID
works from the first login after boot. Written
to /etc/aurora/touchid.conf (require_password_after_boot) and applied
by aurora-touchid-boot.service at every boot.

**Type:** boolean

**Default:** `true`

**Declared in:** [sep.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep.nix)

## `aurora.sepLuks.bootChain`

What the token plugin does before it asks the Secure Enclave for a
volume key (fde.conf boot-chain). audit unlocks and logs one line
when the boot chain is not verified from an enforcing Stage 1 on
(/sys/firmware/aurora/boot_security). require leaves the volume to its
passphrase or recovery key on such a boot. Set require only on a Mac
whose `aurora-sep-fde boot-chain` reports a verified chain, and keep a
passphrase or offline recovery keyslot on every volume: otherwise
every boot asks for them. The initrd carries the same file.

**Type:** one of "audit", "require"

**Default:** `"audit"`

**Declared in:** [sep-luks.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep-luks.nix)

## `aurora.sepLuks.enable`

Install aurora-sep-cryptenroll, aurora-sep-fde and the libcryptsetup
token plugin, which unlock LUKS2 volumes with this Mac's Secure Enclave.
aurora-sep-cryptenroll seals a volume to the Mac, the way
systemd-cryptenroll --tpm2-device=auto does with a TPM. aurora-sep-fde
seals it to users' passwords, checked by the Secure Enclave (the
FileVault model): each user gets their own keyslot, and volume owners
add, remove and reset users. Nothing is enrolled by this option: run
either tool for each volume. /etc/aurora-sep/fde.conf comes from the
package, with bootChain applied, unless
environment.etc."aurora-sep/fde.conf" is set.

**Type:** boolean

**Default:** `false`

**Declared in:** [sep-luks.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep-luks.nix)

## `aurora.sepLuks.initrd.enable`

Open Secure Enclave volumes in the initrd too, the root volume included.
Needs a kernel whose apple_sep has the
key-store-only attach phase (the keystore_only parameter); with an
older kernel the initrd leaves the driver alone and those volumes ask
for their passphrase. For volumes sealed by aurora-sep-cryptenroll the
SEP key store files from /var/lib go into the initrd through
boot.initrd.secrets (never the Nix store), so they must exist when the
boot loader is installed: enable Touch ID or run the SEP once first.
Rebuild after the key store changes. Every volume keeps its passphrase
or recovery key.

**Type:** boolean

**Default:** `false`

**Declared in:** [sep-luks.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep-luks.nix)

## `aurora.sepLuks.initrd.keyStore`

Copy the SEP key store (/var/lib/aurora-sep-keybag.bin and
/var/lib/aurora-sep-refkey.bin) into the initrd as boot.initrd.secrets,
for volumes sealed by aurora-sep-cryptenroll. Turn it off on a system
whose initrd volumes are all sealed to passwords
(initrd.passwordUnlock) and that has no key store yet.

**Type:** boolean

**Default:** `true`

**Declared in:** [sep-luks.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep-luks.nix)

## `aurora.sepLuks.initrd.passwordUnlock`

Also open volumes sealed to a user's password by aurora-sep-fde in the
initrd: apple_sep loads there with keystore_only=2, which unlocks the
user's key bag with the password typed at the prompt. Needs a kernel
whose keystore_only parameter offers per-user key bags. Those tokens
carry their wrapped key bag in the LUKS2 header, so this mode needs no
key store copies.

**Type:** boolean

**Default:** `false`

**Declared in:** [sep-luks.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep-luks.nix)

## `aurora.sepLuks.package`

The aurora-sep-luks package to use.

**Type:** package

**Default:** `pkgs.aurora-sep-luks`

**Declared in:** [sep-luks.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep-luks.nix)

## `aurora.sepLuks.passwordSync.enable`

Keep a user's disk password equal to their login password: after
pam_unix changed a password (passwd, GNOME Settings), the
pam_aurora_sep_fde module re-wraps the user's key bag in the Secure
Enclave and writes it to every volume listed in
/etc/aurora-sep/fde-volumes. The password stacks of
passwordSync.services run it after pam_unix, which becomes
authoritative there: a failed pam_unix change fails the stack
instead of falling through to later password modules. A change
without the old password (root running passwd for another user,
chpasswd) leaves the disk password as it was and says how a volume
owner resets it.

**Type:** boolean

**Default:** `config.aurora.sepLuks.enable`

**Declared in:** [sep-luks.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep-luks.nix)

## `aurora.sepLuks.passwordSync.services`

PAM services whose password changes also change the disk password.
passwd covers passwd and GNOME Settings; add the login services to
follow a change of an expired password at login.

**Type:** list of string

**Default:**

```nix
[
  "passwd"
]
```

**Example:**

```nix
[
  "passwd"
  "login"
  "gdm-password"
]
```

**Declared in:** [sep-luks.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/sep-luks.nix)

## `aurora.speakerguardd.upgrade.enable`

Install `aurora-speaker-upgrade` and run it at boot to migrate speakers to
speakerguardd v2 once this Mac's tuning passes the silent self-check
(requires `aurora.speakerguardd.v2.enable`). A refused Mac keeps its
speakers at the kernel's safe floor. Set
`aurora.speakers.stack = "speakersafetyd"` to opt into speakersafetyd
instead.

**Type:** boolean

**Default:** `config.aurora.speakers.stack == "sgv2"`

**Declared in:** [speaker-upgrade.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/speaker-upgrade.nix)

## `aurora.speakerguardd.v2.enable`

Install speakerguardd 1.0, Aurora's default speaker protection daemon.
Its gate starts it on a qualified board once `aurora-speaker-upgrade`
(`aurora.speakerguardd.upgrade.enable`) has verified this Mac's tuning
and switched the dual-interface kernel to v2's lease; without it the
kernel holds the speakers at its safe floor. To use the legacy
speakersafetyd stack instead, set `aurora.speakers.stack = "speakersafetyd"`.

**Type:** boolean

**Default:** `config.aurora.speakers.stack == "sgv2"`

**Declared in:** [speakerguardd-v2.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/speakerguardd-v2.nix)

## `aurora.speakerguardd.v2.package`

The speakerguardd-v2 package to use.

**Type:** package

**Default:** `pkgs.speakerguardd-v2`

**Declared in:** [speakerguardd-v2.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/speakerguardd-v2.nix)

## `aurora.speakers.stack`

Speaker protection stack for Apple Silicon Macs. The default `"sgv2"`
runs speakerguardd v2 with `aurora-speaker-upgrade`. Setting
`"speakersafetyd"` is an explicit user opt-out that disables
speakerguardd v2 and `aurora-speaker-upgrade`, adds nixpkgs'
`speakersafetyd` systemd unit and udev rules, adds the Asahi speaker
graphs, FIRs and raw speaker volume lock (`aurora-audio-legacy-speakers`)
to WirePlumber, installs the privileged
`aurora-speaker-stack interlock-apply` `ExecStartPre` hook, and writes
`/etc/aurora/speaker-stack.conf` so upgrades preserve the choice.
interlock-apply refuses to release the speakers on a Mac without an
Asahi speaker graph.

**Type:** one of "sgv2", "speakersafetyd"

**Default:** `"sgv2"`

**Declared in:** [audio.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/audio.nix)

## `aurora.stage2.bootFile`

ESP Stage 2 filename configured in the enrolled Stage 1, relative to
m1n1/. Null uses the packaged layout. Existing Mach-O installations
may still load boot.bin and must select it explicitly. This changes
the update and trial target, not the board-specific image or Stage 1.
It is a checked destination: the file must exist, "boot-ctxr.bin"
needs a CTXR selection, Stage 1 must be aura 1.0.0b4 or later (the
previous image stays live until the trial commits), and the boot must
show that Stage 1 loaded this file. Stage 1 b12 and later verify the
recorded image digest. Versions b4 through b11 compare the aura version
tag, so they cannot distinguish two builds with the same tag.

With an explicit filename, a failed check blocks `nixos-rebuild switch`
and `nixos-rebuild boot` before the bootloader menu changes. The install
hook checks again before writing Stage 2. Correct the filename or remove
the override to return to packaged-layout handling.

**Type:** null or one of "boot.bin", "boot-ctxr.bin"

**Default:** `null`

**Example:** `"boot.bin"`

**Declared in:** [installed.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/installed.nix)

## `aurora.stage2.enable`

Refresh the checked ESP Stage 2 on bootloader installs and commit trials
on compatible aura versions. Monitor-free aura uses a board-specific
CTXR image on Macs booting Mach-O Stage 1. False disables automatic
installs, DT ABI pre-switch checks and trial commit/guard units, including
the upstream unchecked copy. Update commands remain installed; Stage 1
is never written by this module.

**Type:** boolean

**Default:** `true`

**Declared in:** [installed.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/installed.nix)

## `aurora.stage2.requiredBoards`

Board identifiers whose device trees must be present in the shared
Stage 2; omit the `apple,` prefix. A missing board fails its build.
This validates contents, not which boards are included by the kernel.

**Type:** list of string

**Default:**

```nix
[
  "j700"
  "j616s"
  "j614s"
]
```

**Example:**

```nix
[
  "j700"
  "j616s"
  "j614s"
]
```

**Declared in:** [installed.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/installed.nix)

## `aurora.systemFixes.malcontentSignal`

Add the signal-handling and exit-status drop-ins for malcontent's optional
daemons. This does not start or install absent daemons; false omits the
drop-ins and retains their packaged behavior.

**Type:** boolean

**Default:** `true`

**Declared in:** [system-fixes.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/system-fixes.nix)

## `aurora.systemFixes.wakeForNetwork`

Wake for network access (magic packet on wired interfaces that support
it and on Wi-Fi phys with magic-packet WoWLAN). The default follows the
power adapter, as macOS laptops do: armed on AC, disarmed on battery.

**Type:** one of "power-adapter", "always", "never"

**Default:** `"power-adapter"`

**Declared in:** [system-fixes.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/system-fixes.nix)

## `aurora.update.flake`

Consumer flake updated by `aurora-update`, optionally followed by its
NixOS configuration name. Without a selector the host name is used.
Set this for systems maintained with direct `nixos-rebuild` commands:
NixOS does not retain their original consumer flake reference.
An explicit `aurora-update --flake` overrides this and remembers a
successful local activation only for that exact system generation.
Factory images fall back to `/etc/nixos#aurora`; other systems require
this option or an explicit reference. Updating requires a writable
local consumer lockfile.

**Type:** null or string

**Default:** `null`

**Example:** `"/home/owner/nixos#macbook"`

**Declared in:** [installed.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/installed.nix)

## `aurora.update.inputName`

Name of the Aurora input to update in the consumer flake.

**Type:** string

**Default:** `"aurora"`

**Declared in:** [installed.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/installed.nix)

## `aurora.userpages.enable`

Add `user4k=on` first on the kernel command line and install the
`userpages` launcher (`userpages 4k COMMAND`). False omits both.
`boot.kernelParams = [ "user4k=off" ];` overrides the boot selection
while retaining the launcher. Kernel-command-line changes need a reboot.

**Type:** boolean

**Default:** `true`

**Declared in:** [userpages.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/userpages.nix)

## `aurora.wifiFirmware.followMacOS`

Update Wi-Fi and Bluetooth firmware from the Apple restore image
(IPSW) matching the Mac's stub firmware version. The service stages
changes on the EFI system partition for the next boot and checks
driver initialization before accepting the update.

**Type:** boolean

**Default:** `true`

**Declared in:** [wifi-firmware.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/wifi-firmware.nix)

## `aurora.wifisync.enable`

Use the Wi-Fi networks saved in macOS: when the NVRAM device appears,
aurora-wifisync adds them to NetworkManager as keyfiles before
NetworkManager starts, so a first boot joins a network macOS knows.
Profiles made on Linux are left alone and no key is printed. False
leaves NetworkManager's profiles alone.

**Type:** boolean

**Default:** `config.networking.networkmanager.enable`

**Declared in:** [wifisync.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/wifisync.nix)

## `aurora.wifisync.package`

The aurora-wifisync package to use.

**Type:** package

**Default:** `pkgs.aurora-wifisync`

**Declared in:** [wifisync.nix](https://github.com/aurora-silicon/nixos-aurora/blob/main/modules/wifisync.nix)
