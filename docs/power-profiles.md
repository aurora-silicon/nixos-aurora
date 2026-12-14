# Power profiles

Aurora NixOS runs `power-profiles-daemon` (PPD) together with Apple Silicon
power services enabled by default:

- **`aurora-power-defaults`** (`modules/platform.nix`): applies PCIe ASPM
  `powersupersave` and `kernel.sched_util_clamp_min_rt_default=0` at boot on
  every Mac.
- **`aurora-power-budget` and `aurora-power-modes`** (`modules/power-budget.nix`):
  give the Power Saver profile a dynamic CPU power budget, optional Low Power
  Mode on battery, and kernel platform-profile tracking whenever PPD is enabled.
- **GameMode** (`modules/gamemode.nix`): pins games to P cores on Macs with at
  least four P cores while keeping the `schedutil` governor.

Performance is never mapped to the `performance` CPU frequency governor, and no
CPU frequency floor is added. On most Apple Silicon Macs PPD uses its
placeholder driver (no Apple CPU/platform-profile driver); on T6050 the patched
PPD drives the kernel's `apple-clpc` class device directly.

## Power defaults

Every Apple Silicon Mac gets two defaults at boot from `aurora-power-defaults`
(`modules/platform.nix`):

- PCIe ASPM policy `powersupersave`, so links whose ends support L1.1/L1.2
  (Wi-Fi, Bluetooth, SD reader) enter them;
- `kernel.sched_util_clamp_min_rt_default=0`, so realtime threads (threaded
  IRQs, PipeWire's data loop) no longer force their CPU to its top clock.

Idle power fell 14–19% on a MacBook Neo, an M4 Pro and an M1 Pro, with no
PipeWire xruns and no Wi-Fi or Bluetooth drops. The unit runs before
`aurora-power-modes`, which records the boot values as its baseline, so
Balanced keeps them. To retain the kernel's defaults instead:

```nix
systemd.services.aurora-power-defaults.enable = false;
```

## Power Saver

Power Saver gets a CPU power budget from `aurora-power-budget`, built from
[aurora-platform](https://github.com/aurora-silicon/aurora-platform/blob/main/power/README.md)
and controlled by `aurora.powerBudget.enable` (default: on wherever
`power-profiles-daemon` is enabled).

Like macOS Low Power Mode it is a short-window budget rather than a fixed
frequency table: while PPD reports `power-saver`, every 100 ms the budget (the
device tree energy model's power for every CPU at 0.45× its cluster maximum) is
allocated to the frequency steps that buy the most CPU capacity per milliwatt,
and each cluster is capped with `scaling_max_freq`. The biggest cores are also
held at 0.64× their maximum. Thermal limits still win and the governor stays
`schedutil`. Balanced and Performance are untouched, and outside Power Saver
the daemon only waits on D-Bus. The GPU, ANE, display and fan legs of Low Power
Mode are not covered yet.

### Companion legs and battery scheduling (`aurora-power-modes`)

Whenever `aurora.powerBudget.enable` is on, `modules/power-budget.nix` also
runs `aurora-power-modes` from the same package. It follows PPD over D-Bus and
manages three legs: in Power Saver, realtime threads lose their top-clock floor
(`kernel.sched_util_clamp_min_rt_default=0`) and PCIe links use L1.1/L1.2 (ASPM
`powersupersave`), returning to their boot baseline outside Power Saver; the
third leg keeps kernel platform-profile handlers other than `apple-clpc` in
sync with the active profile when PPD is not driving the class itself. Because
`aurora-power-defaults` sets the first two values at boot before
`aurora-power-modes` starts, every profile keeps them by default.

`/etc/aurora/power-modes.conf` ships with all defaults commented out, including
macOS's optional "Low Power Mode on battery" setting (default `never`) and
per-leg toggles. To enable Low Power Mode automatically on battery:

```nix
environment.etc."aurora/power-modes.conf".text = ''
  low_power_mode = battery
'';
```

Changing this file restarts `aurora-power-modes` on the next switch. To keep
the CPU budget without `aurora-power-modes`:

```nix
systemd.services.aurora-power-modes.enable = false;
```

## Kernel platform profiles

On T6050 the kernel's CLPC driver registers a platform profile, `apple-clpc`,
modeled on macOS's power modes. Balanced and Performance set no limit;
`low-power` caps a single thread at 2880 MHz and holds the package at 15 W
(the SMC's PHPC). On a J714sAP under an 18-thread FMA loop, it held
14.3–14.9 W with the P cluster at 1980 MHz (76.3 Gfma/s, vs macOS Low Power's
14.3–14.7 W and 67.0 Gfma/s).

A device-tree boot exposes platform profiles only as a class device
(`/sys/class/platform-profile`), whereas stock PPD reads only ACPI's
`/sys/firmware/acpi/platform_profile`. The overlay patches
`power-profiles-daemon` so that without the ACPI file it drives the first class
device instead.

On class devices offering only `low-power` and `balanced`, Power Saver writes
`low-power` and Balanced restores `balanced`. Performance appears only if
another driver supplies it; selecting CPU-only Performance also returns the
platform to `balanced`. If Performance was saved on a boot where it is
unavailable, PPD starts in Balanced while keeping the saved preference unless
you select another profile.

When the kernel handler is present, `aurora-power-budget` hands `low-power`
over to it and caps CPU frequencies itself only while the handler is outside
`low-power`. Inspect hand-overs with `journalctl -u aurora-power-budget` and
`/run/aurora-power-budget/status.json` (`kernel_profiles`).

## Games (GameMode)

GameMode is enabled by default in the KDE and GNOME profiles (`minimal` leaves
it off). `modules/gamemode.nix` applies the same Apple Silicon defaults as
Fedora and ALARM
([aurora-platform `power/GAMEMODE.md`](https://github.com/aurora-silicon/aurora-platform/blob/main/power/GAMEMODE.md)):
games started with GameMode run on the P cores (`pin_cores = "yes"`), and the
governor stays `schedutil` instead of GameMode's default `performance`. On a
MacBook Pro M4 Pro that reduces two-frames-in-flight render times from 197 to
179 µs per frame (geometry) and 162 to 145 µs (fill) at the same energy per
frame. Macs with fewer than four P cores (A18 Pro) are left unpinned by
GameMode itself. Any `programs.gamemode.settings` value you set takes
precedence.

Aurora's `steam` registers every game it launches with GameMode while the game
runs (see [Gaming](gaming.md)). To disable GameMode:

```nix
programs.gamemode.enable = false;
```

## Note on Fedora TuneD comparison

Fedora uses `tuned-ppd` rather than `power-profiles-daemon`. On Fedora, stock
GNOME Performance mapped to TuneD's `throughput-performance` profile, whose
`performance` governor pinned CPU clocks and added +1477 mW (42%) idle power on
a MacBook Neo without a throughput gain, so Fedora maps Performance to
`aurora-performance` (`schedutil`, no boost writes). Because Aurora NixOS uses
PPD and never selects the `performance` governor, that TuneD-specific migration
does not apply here. See
[fedora-aurora power profiles](https://github.com/aurora-silicon/fedora-aurora/blob/main/docs/power-profiles.md)
for Fedora's TuneD details.
