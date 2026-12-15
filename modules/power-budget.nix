{ config, lib, pkgs, ... }:
let cfg = config.aurora.powerBudget;
in {
  options.aurora.powerBudget.enable = lib.mkOption {
    type = lib.types.bool;
    default = config.services.power-profiles-daemon.enable;
    defaultText = lib.literalExpression "config.services.power-profiles-daemon.enable";
    description = ''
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
    '';
  };

  config = lib.mkIf cfg.enable {
    systemd.services.aurora-power-budget = {
      description = "CPU power budget for the power-saver profile (Apple silicon)";
      documentation = [ "https://github.com/aurora-silicon/aurora-platform/blob/main/power/README.md" ];
      wantedBy = [ "multi-user.target" ];
      # Let multi-user.target pull in this service without waiting for it
      # (aurora-platform#39): the profile provider can start after multi-user.target.
      after = [ "multi-user.target" "tuned-ppd.service" "power-profiles-daemon.service" ];
      unitConfig.ConditionPathExists = "/sys/firmware/devicetree/base/cpus";
      path = [ config.systemd.package ];
      serviceConfig = {
        ExecStart = "${pkgs.aurora-power-budget}/libexec/aurora/aurora-power-budget";
        Restart = "on-failure";
        RestartSec = 5;
        RuntimeDirectory = "aurora-power-budget";
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectHome = true;
        ProtectSystem = "full";
      };
    };
    # The other legs of each profile, and Low Power Mode scheduling: the same
    # unit as aurora-platform's power/aurora-power-modes.service, which
    # Fedora and ALARM enable by preset beside the budget.
    systemd.services.aurora-power-modes = {
      description = "Apple silicon power profile hooks and Low Power Mode scheduling";
      documentation = [ "https://github.com/aurora-silicon/aurora-platform/blob/main/power/README.md" ];
      wantedBy = [ "multi-user.target" ];
      # Let multi-user.target pull in this service without waiting for it
      # (aurora-platform#39): the profile provider can start after multi-user.target.
      after = [ "multi-user.target" "tuned-ppd.service" "power-profiles-daemon.service" ];
      unitConfig.ConditionPathExists = "/sys/firmware/devicetree/base/cpus";
      path = [ config.systemd.package ];
      # The configuration is read at start.
      restartTriggers = [ config.environment.etc."aurora/power-modes.conf".source ];
      serviceConfig = {
        ExecStart = "${pkgs.aurora-power-budget}/libexec/aurora/aurora-power-modes";
        Restart = "on-failure";
        RestartSec = 5;
        RuntimeDirectory = "aurora-power-modes";
        # Keeps baselines.json across Restart=on-failure, so a restarted
        # daemon restores the values found at boot, not the ones its last
        # profile wrote.
        RuntimeDirectoryPreserve = "restart";
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectHome = true;
        ProtectSystem = "full";
      };
    };
    # Every line commented out, so the defaults apply. A `text` set for this
    # file replaces it.
    environment.etc."aurora/power-modes.conf".source =
      lib.mkDefault "${pkgs.aurora-power-budget}/etc/aurora/power-modes.conf";
  };
}
