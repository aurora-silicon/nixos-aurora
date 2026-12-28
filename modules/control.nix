{ config, lib, pkgs, ... }:
let
  cfg = config.aurora.control;
in {
  options.aurora.control = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        The `aurora-control` command, which changes settings of this Mac:
        `aurora-control notch on` uses the whole built-in screen, including
        the area beside the notch, and `aurora-control notch off` keeps the
        desktop below it. `aurora-control privacy` does the same for the
        on-screen camera and microphone indicator. The choices are applied
        before the login screen.
      '';
    };
    package = lib.mkPackageOption pkgs "aurora-control" { };
  };

  config = lib.mkIf cfg.enable {
    # The command and its polkit action.
    environment.systemPackages = [ cfg.package ];
    # The restore unit, and the Plasma Login drop-in, which sorts after the
    # one that hides the notch (modules/aurora.nix).
    systemd.packages = [ cfg.package ];
    # NixOS ignores the .wants links of packages.
    systemd.services.aurora-control-restore.wantedBy = [ "multi-user.target" ];
  };
}
