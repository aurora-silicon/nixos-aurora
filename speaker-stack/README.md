# aurora-audio

Aurora Apple Silicon audio profiles for PipeWire and WirePlumber: built-in
microphone DSP graphs, headphone jack and built-in card routing rules, and
period-interrupt scheduling for speaker PCMs.

## Speaker protection (speakerguardd v2 by default)

Built-in speakers on every Mac are protected and voiced by **speakerguardd v2**
(`speakerguardd-v2`), compiled from the Mac's own Apple tuning bundle fetched
from the pinned macOS restore image by `aurora-speaker-upgrade`. No Asahi
speaker DSP graphs, speaker FIRs, or WirePlumber raw speaker volume lock are
installed.

Existing installations migrate to `speakerguardd-v2` automatically on package
upgrade: `aurora-audio` pulls `speakerguardd-v2` and `aurora-speaker-upgrade`,
retires legacy Aurora speaker protection builds, and runs
`aurora-speaker-stack migrate --on-upgrade` to mask legacy units and enable
the v2 presets.

## Optional user opt-out (`aurora-speaker-stack`)

Users who explicitly choose to run `speakersafetyd` instead of `speakerguardd`
v2 can switch with one command:

```sh
sudo aurora-speaker-stack select speakersafetyd
```

This checks kernel support and installs `speakersafetyd` first, then masks the
v2 and upgrade units, switches the kernel interlock, records the choice in
`/etc/aurora/speaker-stack.conf`, installs a root `ExecStartPre` drop-in on
`speakersafetyd.service` (`aurora-speaker-stack interlock-apply`) so the
per-bind kernel interlock is armed on every boot, and starts
`speakersafetyd.service`. Later package upgrades read
`/etc/aurora/speaker-stack.conf` and preserve the user's choice. If package
installation, interlock switching, or service startup fails, the prior `sgv2`
state is kept or restored and the command exits non-zero.

`speakersafetyd` protects the amplifiers only. The speaker voicing and the
raw speaker volume lock come from the Asahi speaker DSP graph in WirePlumber,
which `aurora-audio` itself no longer ships. On NixOS,
`aurora.speakers.stack = "speakersafetyd"` therefore also adds
`aurora-audio-legacy-speakers` to WirePlumber's configuration: the Asahi
speaker graphs, their FIRs and the raw speaker volume lock, cut from the same
asahi-audio tree. Switching back to `"sgv2"` removes it again. Macs with no
Asahi speaker graph (for example the 14-inch M4 MacBook Pros, J604 and J614)
cannot use the opt-out. After `nixos-rebuild switch`, the command checks
that this Mac's complete speaker DSP chain is installed: a WirePlumber rule
that creates a speaker graph for the Mac's speaker PCM, the graph and every
FIR it loads, the rule that gives the speaker PCM the node name the graph
targets, and the loaded `asahi-lock-volume.lua` script. It reads the
system's WirePlumber configuration the way WirePlumber merges it (search
path priority, fragment order, `override.` sections, and the last ALSA rule
that names the speaker PCM; on NixOS the WirePlumber service's own
directories, which the module lists in `/etc/aurora/wireplumber-data-dirs`);
a user's own `~/.config/wireplumber` is not checked. If any part is
missing, it lists what is missing, restores the previous configuration and
rebuilds, so `speakerguardd` v2 stays in charge. The same check runs before `speakersafetyd` starts on every
boot: if the chain goes missing later, the interlock stays held and the
speakers stay at the kernel's safe level. `aurora-speaker-stack status` shows
whether the chain is complete.

To check the active selection or switch back to `speakerguardd` v2:

```sh
aurora-speaker-stack status
sudo aurora-speaker-stack select sgv2
```

See `man 8 aurora-speaker-stack` for all options.
