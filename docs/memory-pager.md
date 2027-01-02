# Encrypted swap on demand

Set `services.aurora-memory-pager.enable = true;` in your NixOS configuration,
run `nixos-rebuild boot` and reboot. Use a boot generation change to avoid
stopping active zram swap on a busy system. The option defaults to false.
Enabling it disables Aurora's desktop zram default. Remove an explicit
`zramSwap.enable = true;` first. Configured disk swap remains in place.

The pager uses WKdm when available, then zstd or lz4. With compressed swap it
sets swappiness to 180, page-cluster to 0 and watermark_boost_factor to 0.
Files under `/var/swap/aurora-pager` grow under pressure. The pager requires
loop and dm-crypt on unencrypted filesystems and refuses growth when it cannot
ensure encryption or preserve the free-space floor.

Check `aurora-pagerd status --json`, `swapon --show` and
`/sys/module/zswap/parameters/compressor` after boot. To revert, release memory
pressure, remove the option, rebuild for the next boot and reboot. Never delete
an active swapfile.
