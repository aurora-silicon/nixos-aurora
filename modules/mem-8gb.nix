# Low-RAM (<= 9 GiB) memory diet defaults (matching aurora-platform#230).
#
# On Macs with at most 9 GiB of RAM (7.3-7.9 GiB reported on 8 GB models):
# - Override 99-aurora-mthp-2m.conf after systemd-tmpfiles-setup so 2 MiB
#   contpte mTHP runs in madvise mode with khugepaged/max_ptes_none=0 (keeping
#   explicit MADV_HUGEPAGE working for FEX, games, and JVMs while stopping
#   blind 2 MiB folio inflation across small heaps and glibc thread arenas).
# - Cap volatile /run/log/journal at 32 MiB before systemd-journald starts.
# - Emit glibc malloc arena/THP/trim tunables via system and user environment
#   generators without overriding pre-existing environment settings.
# - Gate background content indexers (Baloo / LocalSearch) to > 9 GiB.
#
# Larger Macs keep the existing defaults untouched. Creating
# /etc/aurora/no-mem-8gb or setting aurora.systemFixes.mem8gbDiet = false
# opts out completely.
{ config, lib, pkgs, ... }:
let
  mthp8gbConf = pkgs.writeText "aurora-mthp-8gb.conf" (builtins.readFile ./mthp-8gb.conf);
  journald8gbConf = pkgs.writeText "aurora-journald-8gb.conf" (builtins.readFile ./journald-8gb.conf);
  envGenerator = pkgs.writeScript "50-aurora-mem-8gb" (
    "#!${pkgs.runtimeShell}\n"
    + lib.removePrefix "#!/bin/sh\n" (builtins.readFile ./50-aurora-mem-8gb)
  );
  indexerDropinText = builtins.readFile ./aurora-indexer-8gb.conf;
in
{
  options.aurora.systemFixes.mem8gbDiet = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Apply low-RAM (<= 9 GiB) memory defaults: 2 MiB mTHP in madvise mode with
      khugepaged max_ptes_none=0, glibc malloc arena/THP/trim environment
      generators, 32 MiB volatile journald cap, and > 9 GiB gating for
      background desktop content indexers. Larger Macs are unaffected.
    '';
  };

  config = lib.mkIf config.aurora.systemFixes.mem8gbDiet {
    # NixOS places systemd.tmpfiles.packages in /etc/tmpfiles.d, which outranks
    # /run/tmpfiles.d; reapply our madvise + max_ptes_none=0 settings right
    # after systemd-tmpfiles-setup.service on <= 9 GiB Macs.
    systemd.services.aurora-mem-8gb = {
      description = "Tune mTHP defaults for 8 GB of memory";
      documentation = [ "man:tmpfiles.d(5)" ];
      wantedBy = [ "sysinit.target" ];
      after = [ "systemd-tmpfiles-setup.service" ];
      before = [ "sysinit.target" "multi-user.target" "display-manager.service" ];
      restartTriggers = [ mthp8gbConf ];
      unitConfig = {
        DefaultDependencies = false;
        ConditionMemory = "<=9G";
        ConditionPathExists = "!/etc/aurora/no-mem-8gb";
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${config.systemd.package}/bin/systemd-tmpfiles --create ${mthp8gbConf}";
      };
    };

    systemd.services.aurora-journald-8gb = {
      description = "Cap volatile runtime journal for 8 GB of memory";
      documentation = [ "man:journald.conf(5)" ];
      before = [ "systemd-journald.service" ];
      restartIfChanged = false;
      unitConfig = {
        DefaultDependencies = false;
        ConditionMemory = "<=9G";
        ConditionPathExists = "!/etc/aurora/no-mem-8gb";
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        StandardOutput = "null";
        StandardError = "kmsg";
        ExecStart = "${pkgs.coreutils}/bin/install -Dm644 ${journald8gbConf} /run/systemd/journald.conf.d/50-aurora-mem-8gb.conf";
      };
    };

    systemd.units."systemd-journald.service" = {
      overrideStrategy = "asDropinIfExists";
      text = ''
        [Unit]
        Wants=aurora-journald-8gb.service
      '';
    };

    environment.etc."systemd/system-environment-generators/50-aurora-mem-8gb".source = envGenerator;
    environment.etc."systemd/user-environment-generators/50-aurora-mem-8gb".source = envGenerator;

    systemd.user.units = lib.genAttrs
      [ "kde-baloo.service" "localsearch-3.service" "tracker-miner-fs-3.service" ]
      (_: {
        overrideStrategy = "asDropinIfExists";
        text = indexerDropinText;
      });
  };
}
