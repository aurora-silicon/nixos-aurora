# Updates and releases

## Installed systems

Factory images write `/etc/nixos/flake.nix` and lock the `aurora` input to the
image's source commit. Images follow one of three channels — `channel-testing`,
`channel-stable`, or `channel-edge` — or remain pinned to a commit. Rebuilds
start from those locked inputs and include your machine's `machine.nix` and
`owner.nix`.

Today only `channel-testing` is published. `channel-stable` and `channel-edge`
do not exist yet, so a flake that names them cannot be updated. Images from
the installer's Beta, Nightly and Testing channels follow `channel-testing`;
the Beta channel picks a tested image, not a separate flake ref.

When a rebuild installs a changed Stage 2 on a running Mac with SEP
attached, the installer runs the new generation’s identity mirror before
arming the trial or replacing the boot file. This also covers
`nixos-rebuild boot`, which does not activate the new services. A failed
mirror command stops the update. The [mirror’s existing rules](../sep/README.md#os-identity-for-aura-stage-2-aurora-sep-identity-mirror)
still apply to an undecided driver or ambiguous options. The installer
does not start the SEP loader or change kernel parameters.

### Everyday updates and local rebuilds

Update to the latest commit on your configured channel:

```sh
sudo aurora-update
```

On factory images this updates the `aurora` input in `/etc/nixos/flake.lock`
and runs `nixos-rebuild switch --flake /etc/nixos#aurora`. Nothing updates
unattended.

To apply local edits in `/etc/nixos/owner.nix` without moving the channel lock:

```sh
sudo nixos-rebuild switch --flake /etc/nixos#aurora
```

Use `test` instead of `switch` to activate changes immediately without touching
GRUB or Stage 2.

If you manage a custom consumer flake outside `/etc/nixos`, declare its flake
reference in your configuration:

```nix
aurora.update.flake = "/home/owner/nixos#macbook";
```

Set `aurora.update.inputName` if the input is not named `aurora`. The flake
must have a writable local lockfile; omitting `#CONFIG` defaults to the
hostname, as in `nixos-rebuild`. You can also pass a source once:

```sh
sudo aurora-update --flake '/home/owner/my flake#macbook'
```

After a successful local switch, `aurora-update` remembers that canonical
source for the exact `/run/current-system` generation. Selection order is:
explicit `--flake`, matching-generation memory, `aurora.update.flake`, then
`/etc/nixos#aurora` when `aurora.imageLayout` is set. Direct `nixos-rebuild`
does not record a flake reference, so declare `aurora.update.flake` if you mix
both commands. Extra arguments are forwarded to `nixos-rebuild switch`.

When the `aurora` input follows `channel-testing`, `channel-stable`, or
`channel-edge`, `aurora-update` verifies the channel pointer against
`nixos-aurora`'s `main` branch commit graph on every run (fetching graph
metadata only, no files). It accepts the target only if that commit is on
`main` and is a descendant of the currently installed commit. If verification
fails, is interrupted, or GitHub is unreachable, `flake.lock` is restored
unchanged. Inputs pointing to a fork, local path, or exact commit skip this
check.

### Switching channels

Once `channel-stable` or `channel-edge` is published, you can switch to it (or
move an older pinned install onto a channel): change the `inputs.aurora.url`
ref in `/etc/nixos/flake.nix`, update the lockfile, and switch:

```sh
# Replace channel-testing with channel-stable or channel-edge as desired:
sudo sed -i -E 's|github:aurora-silicon/nixos-aurora/([^"]+)|github:aurora-silicon/nixos-aurora/channel-testing|' /etc/nixos/flake.nix
sudo nix flake update aurora --flake /etc/nixos
sudo nixos-rebuild switch --flake /etc/nixos#aurora
```

When switching onto `channel-edge`, also enable the Edge kernel and Mesa stack
in `/etc/nixos/owner.nix`:

```nix
aurora.edge.enable = true;
```

When moving off `channel-edge` back to `channel-testing` or `channel-stable`,
remove `aurora.edge.enable = true;` (if your image originally came from Edge,
`machine.nix` sets it, so remove that line or override it with
`aurora.edge.enable = lib.mkForce false;` in `owner.nix`). On older installs
that predate `aurora-update`, the first `nixos-rebuild switch` installs
`aurora-update` and the checked Stage 2 updater; subsequent updates use
`sudo aurora-update`.

### Rolling back and recovery

- **Previous NixOS generation**: press `Esc` at boot to select an earlier
  generation in GRUB, or run `sudo nixos-rebuild switch --rollback`. With a
  `boot.loader.grub.configurationLimit`, GRUB lists the newest ones and always
  the one that was running during the last rebuild. On some
  newer laptops the built-in keyboard does not work in U-Boot and GRUB yet
  (see the release notes); use the rollback command there.
- **Announced channel downgrade**: run `sudo aurora-update --allow-downgrade`
  (the target commit must still be on `main`).
- **Stage 2 trial diagnostics**: after a kernel or Stage 2 update, check
  `journalctl -u aurora-stage2-commit -u aurora-stage2-guard`.
- **Manual ESP Stage 2 recovery**: if a committed Stage 2 fails to boot,
  restore `m1n1/<name>.prev` (after a trial update) or `m1n1/<name>.old` (after
  a direct update) over `m1n1/<name>` from macOS or the recovery environment,
  and remove `aura-try` from the ESP root.

### Binary cache

`nixosModules.default` automatically configures Aurora's signed binary cache
alongside `cache.nixos.org`:

- **Substituter**: `https://pkgs.aurorasilicon.org/nixos-aurora/cache`
- **Public key**: `aurora-nixos-1:ZxmPNEWsrzgXai+W+dlTE8cachb1xaatfXKK8X8go14=` (`keys/cache.pub`)

Channel refs advance only after the live cache covers that commit's hardware
outputs, so installed systems can substitute them without compiling locally.
Before moving the refs, deployment compares the public channel record,
public key, cache information and every selected hardware output's narinfo
with the authenticated snapshot. The R2 mirror uses its own expected hashes
because its NAR URLs are relative. Installed systems use this mirror even
if the upload job was skipped, so it must always pass the public check.
Each check reads a fresh query URL and
the normal client URL. If stale metadata persists after the bounded retries,
the workflow stops before recording the release. Check the listed paths
on Pages and the mirror before retrying. The deployment has no CDN purge
permission. NAR objects are immutable and should stay cached.

### Stage 2 on rebuild

`nixosModules.installed` (`modules/installed.nix`) refreshes the ESP Stage 2
image (`aura`, the kernel's Mac device trees, and U-Boot) on every bootloader
install (`nixos-rebuild switch`, `boot`, or `switch --rollback`). `nixos-rebuild
test` does not install a bootloader and leaves the ESP untouched. Stage 1
(`aurora/stage1.bin`, `aurora/stage1.macho` and the boot object) belongs to the
installer and is never modified.

- **Layout and target file**: M1–M3 Macs use `m1n1/boot.bin`. Macs with a
  Mach-O Stage 1 (T8130 and later, T6040 and later) use `m1n1/boot-ctxr.bin`,
  built with only that board's device trees so it stays within aura's 16 MiB
  CTXR slot. Older Mach-O installs whose Stage 1 still loads `m1n1/boot.bin`
  can set `aurora.stage2.bootFile = "boot.bin";` after verifying the loaded
  file; the updater checks that the target exists and matches what Stage 1
  loaded before writing anything.
- **Checks and signing**: build-time validation ensures the Stage 2 image starts
  with the system's aura build and includes the device trees listed in
  `aurora.stage2.requiredBoards` (`j700`, `j616s` and `j614s` by default). At
  install time `aurora-install-stage2` verifies the image digest, confirms the
  ESP matches the booted FAT partition, skips unchanged files, and refuses to
  downgrade aura unless `/var/lib/aurora-stage2/allow-downgrade` exists for
  that run (`sudo touch` it before `sudo nixos-rebuild boot`; it is removed
  afterward). When `aurora.secureBoot.enable` is set, the Stage 2 image is
  signed with the owner's Stage 2 key before installation. Set
  `aurora.stage2.enable = false;` to disable Stage 2 management entirely.
- **Trial-then-commit on next boot**: with aura Stage 1 1.0.0b4 or later, the
  updater leaves the working Stage 2 in place, writes `m1n1/<name>.next` with a
  receipt (`<name>.next.json`), verifies its DTB headers and display aliases
  (`dcp`, `disp0`), and arms `aura-try` on the ESP root. Stage 1 marks
  `aura-try` as `spent` before loading the candidate, so a boot failure falls
  back automatically to the previous Stage 2. On a successful trial boot,
  `aurora-stage2-commit.service` verifies the receipt, NVMe root, deferred
  probes, and bound DCP drivers, saves `<name>.prev`, atomically replaces the
  live file, and removes `aura-try`. If a trial boot does not commit within
  twelve minutes, `aurora-stage2-guard.timer` reboots into the working Stage 2.
  Older Stage 1 releases receive a verified direct write with `<name>.old` kept
  as backup.
- **Generations and attempts**: attempts are tracked per candidate image
  SHA-256; an image that fell back is saved as `<name>.failed-<sha256>` and is
  never re-armed automatically, while a newer candidate replaces an untried
  armed one. A trial boot that has not yet committed refuses a new install
  until it commits or reboots. Booting another GRUB generation does not rewrite
  Stage 2.
- **DT ABI guard**: every generation records its kernel's DT ABI integer in
  `aurora-dtb-abi` (from `kernel/dtb-abi`). When Stage 2 would change,
  `system.preSwitchChecks`, the installer, and the commit service refuse the
  update if any GRUB-listed generation (across profiles and specialisations)
  requires an older DT ABI, and print the exact `nix-env --delete-generations`
  command needed to prune incompatible entries. Nothing is deleted
  automatically; an unchanged Stage 2 is never refused.

## Channels and cache publication

One cumulative cache serves all three channels (`channel-testing`,
`channel-stable` and `channel-edge`). Deploying a cache release can advance
`channel-testing` or `channel-edge`; `promote.yml` advances `channel-stable`
after its approval, soak-time and signed-cache coverage checks. All channel
advances move only to a commit on `main`, as installed systems require. The
`channels` branch records the live release and channel history in
`channels.json`.

Build jobs export **unsigned** candidate caches. Collection checks eligible source
commits and artifact digests, verifies build attestations where emitted, requires
exact derivations and output sets, and verifies NAR contents. The protected `testing-signing` job signs only
verified narinfo metadata. Publication verifies signatures and NARs before
creating an immutable release; deployment verifies the release provenance,
target-commit coverage and every signed NAR over HTTP before serving it.

Module-only changes can reuse existing signed metadata and immutable NAR URLs
without a signing key. The new release records the new source commit and its
complete hardware coverage. An already-published commit can be deployed later
without publishing again. Stale queued commits cannot replace newer published
or served commits. Keep older cache releases available: newer metadata can
continue to reference their NAR assets.

Deployment and promotion reject backward cache or channel commits unless an approved
rollback uses `allow-downgrade=true`. The selected cache must still cover every
unchanged channel; if an older snapshot lacks stable's outputs, use a cumulative
snapshot containing both rather than replacing the live cache with it.

## Maintainer workflows

| Workflow | Use |
| --- | --- |
| `track-sources.yml` | Every 30 minutes with `TRACK_SOURCES`, or manually. Plans source updates; optional live mode opens proposals, dispatches checks and mirrors allowed archives. `AUTO_MERGE_SOURCES` enables eligible automatic merges. FEX updates refresh selected submodule gitlinks; incomplete refreshes require review. |
| `checks.yml` | Push, PR or manual builds. Empty manual `packages` builds every exported package; an explicit list selects packages. Exports unsigned candidates and build attestations. |
| `publish-cache.yml` | Manual, after a successful main build, or every six hours with `AUTO_PUBLISH_TESTING`. Collects and publishes a signed snapshot, or reuses existing signed outputs. `deploy=yes` or `AUTO_DEPLOY_TESTING` activates it. |
| `deploy-cache.yml` | Verifies a cache release and builds documentation in parallel, then deploys one Pages site. `advance-testing=false` leaves the channel ref unchanged; an intentional downgrade uses `allow-downgrade=true` and the `stable-promotion` environment. |
| `promote.yml` | Promotes a tested commit through `stable-promotion`; `STABLE_MIN_SOAK_HOURS` sets the minimum soak interval. |
| `images.yml` | Builds a selected profile and checked Stage 2. `channel` selects the generated configuration's update channel. Edge also selects the Edge kernel and Mesa. |
| `publish-payload.yml` | Manually publishes a signed installer payload from a successful image run. Signing uses `catalog-signing`. |

Start with a publication dry run, then publish and deploy:

```sh
gh workflow run publish-cache.yml -R aurora-silicon/nixos-aurora --ref main -f dry-run=true
gh workflow run publish-cache.yml -R aurora-silicon/nixos-aurora --ref main -f deploy=yes
```

Optional `build-run`, `base-release` and `release-tag` inputs override automatic
selection. Explicit build IDs still undergo the normal admission checks. A dry
run publishes nothing; it uses a throwaway signing key for new outputs or
authenticates the existing cache when no new outputs are needed.

Deploy a chosen release or promote testing separately:

```sh
gh workflow run deploy-cache.yml -R aurora-silicon/nixos-aurora --ref main -f release-tag=cache-testing-YYYYMMDD.N
gh workflow run promote.yml -R aurora-silicon/nixos-aurora --ref main
```

See [development](development.md) for local checks and the
[shared update policy](https://github.com/aurora-silicon/aurora-distributions/blob/main/docs/updates.md)
for cross-distribution signing procedures. Artifact verification and physical
installation or hardware qualification remain separate results.

### Tests

`tests/test_stage2.py` runs the real installer script against a temporary ESP (only the mount and partition
queries are stubbed) and covers update with backup, no-op, refusal on every failed check, the hand-off to
the trial updater, DT ABI refusal over listed generations, Stage 1 left untouched, and the channel lock
rewrite. `stage2/test_nixos_stage2.py` covers the NixOS transactions: arming, the trial-boot commit, fallback
without re-arming, the guard reboot, the CTXR slot, DT ABI refusal (limits, specialisations, named profiles,
same-kernel inheritance, a configuration added after arming) and the newest-install rules;
`stage2/test_bootchain.py` is fedora-aurora's suite for the shared code (`stage2/provenance.json` records
the upstream commit and digests, and a test fails if the copies drift). `tests/test_stage2_trial.py` runs
both with the repository tests when `dtc` is installed. `checks.stage2-trial` (CI) runs both suites against
the packaged copies and checks the units, the pre-switch check and the generation record by evaluation;
`checks.stage2-tools` shellchecks the installed commands; `images.yml` builds `checks.stage2`, the checked
Stage 2 itself, next to every image.

## Edge

Edge is offered to the Macs whose chip family the adopted Edge train's rows qualify, one named machine per family; every other Mac stays on Nightly. The [Edge train document](https://github.com/aurora-silicon/aurora-distributions/blob/main/docs/edge-train.md) lists the families and machines. On NixOS it is the ref `channel-edge`: `scripts/follow-channel.py` supports `edge`, and `deploy-cache.yml -f advance-edge=true` moves `channel-edge` (leaving `channel-testing` unchanged unless `advance-testing=true` is also requested). That deploy reads `site/installer/edge-train.json` from aurora-distributions main and refuses any commit the adopted train does not name, or whose Edge pins (`kernel-aurora-edge`, `mesa-aurora-edge` in `sources.json`) are not valid 40-hex revisions matching the train's aurora-edge pair (`scripts/edgelib.py`).

Signing (`testing-signing`) and cache releases accept only commits on main, so the Edge kernel and Mesa live on main beside Testing's:

- `sources.json` carries `kernel-aurora-edge` and `mesa-aurora-edge`, with their own `kernel/edge/config` and `kernel/edge/provenance.json`. `tracking.json` never tracks them: they move only in a train PR.
- `packages.aarch64-linux` exports the Edge kernel and Mesa, built and cached like every hardware output.
- `aurora.edge.enable` selects the Edge kernel and the matching native, FEX and Flatpak Mesa packages. Edge images set the option in `/etc/nixos/machine.nix` and lock the exact image commit while following `channel-edge`.
- Dispatch `images.yml` on main with `channel=edge` for each Edge profile. The image job verifies the copied GRUB kernel and the active native graphics package against the installed NixOS closure. It attests the filesystem archive and its byte-identical detached `edge-image-proof.json` (schema 2).

The release train uses the NixOS image commit as its snapshot. `channel-edge` moves to that commit after central adoption and signed-cache coverage.
