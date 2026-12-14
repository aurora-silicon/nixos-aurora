# speakerguardd v2

speakerguardd v2 is the default speaker protection stack on Aurora NixOS. The
Aurora platform enables `aurora.speakerguardd.v2` and
`aurora.speakerguardd.upgrade` by default, masks `speakersafetyd.service`, and
installs `asahi-audio` without the legacy Asahi speaker graphs. On `nixos-apple-silicon`,
the overlay keeps the default `speakersafetyd` attribute empty while retaining
nixpkgs' build as `pkgs.speakersafetyd-nixpkgs` for the explicit opt-out below.

`aurora-speaker-upgrade` moves a Mac's speakers to v2 with that Mac's own
tuning:

```sh
sudo aurora-speaker-upgrade --check    # dry run: collect, compile and self-check; nothing stored or switched
sudo aurora-speaker-upgrade            # switches only if this Mac's self-check passes
sudo aurora-speaker-upgrade status
```

The `aurora-speaker-upgrade` boot unit runs the same switch at boot without
a prompt, and moves only a speaker whose protected playback rows are on
record; a refusal is recorded and not retried until the kernel,
speakerguardd v2 or the tool changes. A Mac that v2 does not qualify keeps
its speakers at the kernel's floor by default.

## Optional user opt-out (`aurora-speaker-stack`)

Users who explicitly choose to run `speakersafetyd` instead of speakerguardd v2
can opt out declaratively in their NixOS configuration:

```nix
aurora.speakers.stack = "speakersafetyd";
```

or run the one-command helper:

```sh
sudo aurora-speaker-stack select speakersafetyd
```

Selecting `"speakersafetyd"` disables `aurora.speakerguardd.v2` and
`aurora.speakerguardd.upgrade`, enables `pkgs.speakersafetyd-nixpkgs` (with its
systemd unit and udev rules), installs `pkgs.aurora-audio-legacy-speakers`
(the Asahi speaker DSP graphs, speaker FIRs and WirePlumber raw speaker volume
lock) along with its required LV2 plugins (`bankstown-lv2` and `lsp-plugins`),
adds the privileged `aurora-speaker-stack interlock-apply` `ExecStartPre`
drop-in on `speakersafetyd.service` so the per-bind kernel interlock is armed
on every boot, and writes `/etc/aurora/speaker-stack.conf` so upgrades preserve
the opt-out.

Because `speakersafetyd` protects only the amplifiers, speaker voicing and the
raw speaker volume lock depend on `aurora-audio-legacy-speakers`;
`interlock-apply` refuses to release the speakers on a Mac without an Asahi
speaker graph.

To inspect the current state or return to speakerguardd v2:

```sh
aurora-speaker-stack status
sudo aurora-speaker-stack select sgv2
```

See `man 8 aurora-speaker-stack`.
