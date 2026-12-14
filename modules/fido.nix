{ config, lib, pkgs, ... }:
let
  cfg = config.aurora.fido;
  conf = pkgs.writeText "aurora-fido.conf" (lib.generators.toINI { } cfg.settings);
in {
  options.aurora.fido = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Run `aurora-fidod`, exposing this Mac's Secure Enclave and Touch ID as
        a FIDO2/U2F security key (WebAuthn/passkeys, SSH `ecdsa-sk` keys,
        `pam_u2f`, and `systemd-cryptenroll --fido2-device`). Keys remain in
        the Secure Enclave, which enforces Touch ID verification on every
        signature. Requires an enrolled Touch ID finger and a kernel exposing
        `/dev/sep-key`.
      '';
    };
    package = lib.mkPackageOption pkgs "aurora-fido" { };
    settings = lib.mkOption {
      type = with lib.types; attrsOf (attrsOf (oneOf [ str int bool ]));
      default = { };
      example = { touchid.policy = "touchid-current"; };
      description = ''
        INI settings written to `/etc/aurora-fido/aurora-fido.conf`, grouped by
        section (`[touchid]`, `[authenticator]`, `[keys]`). Unset keys keep the
        daemon's defaults. `touchid.policy` selects how new credentials are
        approved by the Secure Enclave: `"auto"` (default: `touchid-or-password`
        where supported, else `touchid-any`), `"touchid-any"`, or
        `"touchid-current"` (retires credentials when enrolled fingers change).
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    boot.kernelModules = [ "uhid" ];
    environment.systemPackages = [ cfg.package ];
    environment.etc."aurora-fido/aurora-fido.conf".source = conf;
    services.udev.packages = [ cfg.package ];
    systemd.packages = [ cfg.package ];
    systemd.services.aurora-fido = {
      wantedBy = [ "multi-user.target" ];
      # loginctl (whose finger), setpriv + notify-send + gdbus (the notification).
      path = [ config.systemd.package pkgs.util-linux pkgs.libnotify pkgs.glib.bin ];
      restartTriggers = [ conf ];
    };
  };
}
