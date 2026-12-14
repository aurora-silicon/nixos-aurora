# Apple Silicon power-profile parity

This distribution uses power-profiles-daemon (PPD), rather than Fedora's
tuned-ppd. On most Apple Silicon machines PPD has no Apple CPU/platform-profile driver.
Its placeholder path provides no equivalent CPU performance tuning and does
not pin the CPUs at their maximum frequency. Available profile names alone
do not establish hardware support; generic PPD actions may still apply.
No governor override, tuned profile or CPU frequency floor is added here.

The Fedora regression motivating this audit was measured on a Neo, Fedora 45,
AC, settled desktop, with 120-second idle samples:

| TuneD profile | Idle power | 20 s single-thread count | 20 s all-thread count |
| --- | ---: | ---: | ---: |
| balanced | 3476 mW | 2615 | 7152 |
| powersave | 3475 mW | 2648 | 7059 |
| throughput-performance | 4953 mW | 2668 | 6881 |
| balanced (repeat) | 3493 mW | 2747 | 7138 |

These integer-loop counts are baseline observations, not stress-ng results.
Fedora's GNOME Performance mapping selected `throughput-performance`, whose
`performance` governor pinned CPU clocks: +1477 mW (1.48 W, 42%) idle power,
without a measured throughput gain. Fedora's `aurora-platform-core` fix maps
the stock Performance entry to `aurora-performance`, replacing the CPU section
with `schedutil` and removing inherited boost writes. Stock tuned per-policy
boost writes also fail with EINVAL on M2. That tuned-specific migration does
not apply to PPD here.

## Games (GameMode)

GameMode is on by default in the KDE and GNOME profiles (`minimal` leaves it
off), and `modules/gamemode.nix` gives it
the same defaults Fedora and ALARM install as `/etc/gamemode.ini`
([aurora-platform `power/GAMEMODE.md`](https://github.com/aurora-silicon/aurora-platform/blob/main/power/GAMEMODE.md)):
games started with GameMode run on the P cores (`pin_cores = "yes"`), and the
governor stays `schedutil` instead of GameMode's default `performance`. On a
MacBook Pro M4 Pro that takes two-frames-in-flight rendering from 197 to
179 us per frame (geometry) and 162 to 145 us (fill) at the same energy per
frame. Macs with fewer than four P cores (A18 Pro) are left unpinned by
GameMode itself. Any `programs.gamemode.settings` value you set wins.
Aurora's `steam` registers every game it starts with GameMode while the game
runs (see [Gaming](gaming.md)). To turn GameMode off:

```nix
programs.gamemode.enable = false;
```

## Power defaults

Every Apple silicon Mac gets two defaults at boot from the
`aurora-power-defaults` unit (`modules/platform.nix`), the same unit as
Fedora's `aurora-platform-core` and ALARM's `aurora-system-fixes`: the PCIe
ASPM policy `powersupersave`, so links whose two ends support L1.1/L1.2 (Wi-Fi,
Bluetooth, the SD reader) enter them, and
`kernel.sched_util_clamp_min_rt_default=0`, so realtime threads (threaded IRQs,
PipeWire's data loop) no longer run their CPU at its top clock. Idle power fell
14-19 % on a MacBook Neo, an M4 Pro and an M1 Pro, with no PipeWire xruns and
no Wi-Fi or Bluetooth drops. The unit runs before `aurora-power-modes`, which
takes the values it finds at start as its baseline, so Balanced keeps them. To
keep the kernel's defaults:

```nix
systemd.services.aurora-power-defaults.enable = false;
```

## Power Saver

Power Saver gets a CPU power budget from `aurora-power-budget`, built from
[aurora-platform](https://github.com/aurora-silicon/aurora-platform/blob/main/power/README.md)
and packaged here as `pkgs.aurora-power-budget` with the `aurora.powerBudget.enable` option (default: on wherever power-profiles-daemon is enabled).
Like macOS Low Power Mode it is a short-window
budget, not a fixed frequency table: while the profile daemon reports
`power-saver`, every 100 ms the budget (the device tree energy model's power
for every CPU at 0.45 x its cluster maximum) is spent on the frequency steps
that buy the most CPU capacity per milliwatt, and each cluster is capped with
`scaling_max_freq`; the biggest cores are also held at 0.64 x their maximum,
as macOS holds one busy P core. Thermal limits still win; the governor stays
`schedutil`. Balanced and Performance are
untouched, and outside Power Saver the daemon only waits on D-Bus. The GPU,
ANE, display and fan legs of Low Power Mode are not covered yet. Measurements
are in the aurora-platform README. Performance is still never mapped to the
`performance` governor.

## Kernel platform profiles

On T6050 the kernel's CLPC driver registers a platform profile,
`apple-clpc`, after macOS's power modes
([linux#1655](https://github.com/aurora-silicon/linux/pull/1655),
[linux#1656](https://github.com/aurora-silicon/linux/pull/1656)). Balanced and
performance set no limit, like Automatic and High Power. Low-power caps one
thread at the 2880 MHz state and holds the package at 15 W (the SMC's PHPC). On
a J714sAP under an 18-thread FMA loop, it held 14.3-14.9 W with the P cluster at
1980 MHz and gave 76.3 Gfma/s; macOS's Low Power gave 14.3-14.7 W and 67.0 Gfma/s.

A device tree boot has the profile only as a class device
(`/sys/class/platform-profile`); stock PPD reads only ACPI's
`/sys/firmware/acpi/platform_profile`. The overlay patches
`power-profiles-daemon` so that, without the ACPI file, it drives
the first class device instead.

On class devices offering only `low-power` and `balanced`, Power Saver writes
`low-power` and Balanced restores `balanced`. Performance appears only if
another driver supplies it. Selecting CPU-only Performance also returns
the platform to `balanced`. On a boot where Performance is unavailable,
PPD starts in Balanced if Performance was saved. It keeps that preference
for a later boot unless the user selects another profile.

When the kernel handler is present, `aurora-power-budget` checks the
available choices and skips the write if PPD already selected the requested
profile. It caps the CPU itself only while the handler is outside `low-power`
([aurora-platform#38](https://github.com/aurora-silicon/aurora-platform/pull/38)).
`journalctl -u aurora-power-budget` logs each hand-over, and
`/run/aurora-power-budget/status.json` shows `kernel_profiles`.

## The other legs: `aurora-power-modes`

Wherever `aurora.powerBudget.enable` is on, `modules/power-budget.nix` also
runs `aurora-power-modes` from the same package, the unit Fedora and ALARM
enable by preset. It follows the same D-Bus profile and has three legs. In
Power Saver the realtime threads lose their top-clock floor
(`kernel.sched_util_clamp_min_rt_default` 0) and the PCIe links use L1.1/L1.2
(ASPM `powersupersave`); outside Power Saver, and when the service stops, each
goes back to the value found at start. Here `aurora-power-defaults` sets both
at boot, before `aurora-power-modes` starts, so these two legs find their Power
Saver values already in place and every profile keeps them. The third leg makes
every platform-profile handler other than `apple-clpc` follow the profile; it
writes nothing while PPD lists its `platform_profile` driver, because PPD then
writes the class itself.

`/etc/aurora/power-modes.conf` is the package's default, with every line
commented out. It has macOS's optional "Low Power Mode on battery" setting
(default `never`) and switches for each leg. To set it:

```nix
environment.etc."aurora/power-modes.conf".text = ''
  low_power_mode = battery
'';
```

A change restarts the service on the next switch. To keep the CPU budget
without these legs:

```nix
systemd.services.aurora-power-modes.enable = false;
```

## PWR acceptance plan

Before merging, record the installed PPD version, `powerprofilesctl list`,
reported driver, available profiles and each CPU policy's governor, min/max,
current frequency and boost state. Select each supported profile and verify
that no performance governor or new frequency floor appears. If Performance
is unavailable on the placeholder driver, record it as unavailable.

On the Neo, use matched AC/brightness/background-workload conditions and repeat
settled 120-second idle-power samples per profile, ending on Balanced. Compare
Fedora's candidate Performance with Balanced; separately record this distro's
placeholder behavior. Repeat identical stress-ng `--cpu 1 --cpu-method int64
--timeout 60s --metrics-brief` and `--cpu 0` runs per supported profile, recording
bogo-ops/s, temperature, clocks and throttling. Restore the original profile.
On M2 verify no new boost writes or changed kernel boost policy. These docs
make no claim that a package-power budget or performance boost exists.

PWR owns hardware qualification and merging. This parity PR changes only
documentation and is left unmerged. Fedora's design, transaction tests and
rollback are documented in
[fedora-aurora power profiles](https://github.com/aurora-silicon/fedora-aurora/blob/main/docs/power-profiles.md).
