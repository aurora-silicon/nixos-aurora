# Prioritize loading the Apple GPU driver ahead of the real-root udev coldplug
# backlog and hold graphical display managers until the GPU render node is
# initialized. Exits immediately on non-Apple hosts, VMs, disabled GPU DT
# nodes, or blacklisted drivers, and bounds waiting to 25 s so boot never hangs.
{ config, lib, pkgs, ... }:
let
  gpuReady = pkgs.writeShellScript "aurora-gpu-ready" (''
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.kmod config.systemd.package ]}
  '' + lib.removePrefix "#!/bin/bash\n" (builtins.readFile ./aurora-gpu-ready.sh));
  plasmaLogin = config.services.displayManager.plasma-login-manager.enable or false;
  dmEnabled = config.services.displayManager.enable or false;
  greetdEnabled = config.services.greetd.enable or false;
  gpuReadyGate = {
    wants = [ "aurora-gpu-ready.service" ];
    after = [ "aurora-gpu-ready.service" ];
  };
in {
  systemd.services.aurora-gpu-ready = {
    description = "Wait for Apple GPU render node";
    unitConfig.DefaultDependencies = false;
    after = [ "systemd-udevd.service" "local-fs.target" "aurora-vendor-firmware.service" ];
    before = [ "display-manager.service" "plasmalogin.service" "greetd.service" "plymouth-quit.service" "shutdown.target" ];
    conflicts = [ "shutdown.target" ];
    wantedBy = [ "graphical.target" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${gpuReady}";
      StandardInput = "null";
      StandardOutput = "journal";
      StandardError = "journal";
    };
  };
  systemd.services.plasmalogin = lib.mkIf plasmaLogin gpuReadyGate;
  systemd.services.display-manager = lib.mkIf (dmEnabled && !plasmaLogin) gpuReadyGate;
  systemd.services.greetd = lib.mkIf greetdEnabled gpuReadyGate;
  systemd.services.plymouth-quit = lib.mkIf (config.boot.plymouth.enable or false) {
    after = [ "aurora-gpu-ready.service" ];
  };
}
