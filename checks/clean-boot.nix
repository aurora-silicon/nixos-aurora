{ pkgs, nixpkgs, self }:
let
  inherit (nixpkgs) lib;
  profiles = lib.attrValues self.nixosConfigurations;
  fwupdRefreshOk = profile:
    if profile.config.services.fwupd.enable then
      let svc = profile.config.systemd.services.fwupd-refresh; in
      lib.elem "time-sync.target" svc.after
      && svc.startLimitIntervalSec == 600
      && svc.startLimitBurst == 3
      && svc.serviceConfig.Restart == "on-failure"
      && svc.serviceConfig.RestartSec == "15s"
    else
      !(profile.config.systemd.services ? fwupd-refresh);
  valid = lib.versionAtLeast pkgs.bluez.version "5.87"
    && lib.any (patch: lib.hasSuffix "docker-query-forwarding-policy.patch" (toString patch))
      (pkgs.docker.moby.patches or [ ])
    && pkgs.docker.moby.doCheck
    && lib.all (profile: let unit = profile.config.systemd.units."var-swap-swapfile2.swap"; in
      unit.overrideStrategy == "asDropin"
      && lib.hasInfix "After=var-swap-swapfile.swap" unit.text) profiles
    && lib.all fwupdRefreshOk profiles;
in assert lib.assertMsg valid "Aurora clean-boot packaging parity failed";
  pkgs.runCommand "aurora-clean-boot-defaults" { } "touch $out"
