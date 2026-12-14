{ config, lib, pkgs, ... }:
{
  # aurora-speaker-upgrade moves a Mac's speakers to speakerguardd v2 using its
  # own tuning. Enabled by default whenever `aurora.speakers.stack == "sgv2"`,
  # its unit runs at boot (`run --at-boot`): it switches only on a passing
  # self-check and does not retry a refusal until the kernel, speakerguardd, or
  # the tool changes.
  options.aurora.speakerguardd.upgrade.enable = lib.mkOption {
    type = lib.types.bool;
    default = config.aurora.speakers.stack == "sgv2";
    defaultText = lib.literalExpression ''config.aurora.speakers.stack == "sgv2"'';
    description = ''
      Install `aurora-speaker-upgrade` and run it at boot to migrate speakers to
      speakerguardd v2 once this Mac's tuning passes the silent self-check
      (requires `aurora.speakerguardd.v2.enable`). A refused Mac keeps its
      speakers at the kernel's safe floor. Set
      `aurora.speakers.stack = "speakersafetyd"` to opt into speakersafetyd
      instead.
    '';
  };
  config = lib.mkIf config.aurora.speakerguardd.upgrade.enable {
    assertions = [{
      assertion = config.aurora.speakerguardd.v2.enable;
      message = "aurora.speakerguardd.upgrade.enable switches to speakerguardd v2: set aurora.speakerguardd.v2.enable too.";
    }];
    environment.systemPackages = [ pkgs.aurora-speaker-upgrade ];
    systemd.packages = [ pkgs.aurora-speaker-upgrade ];
    systemd.services.aurora-speaker-upgrade = {
      wantedBy = [ "multi-user.target" ];
      path = [ pkgs.alsa-utils pkgs.util-linux pkgs.systemd ];
    };
  };
}
