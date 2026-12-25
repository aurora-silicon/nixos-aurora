{ config, lib, pkgs, ... }:
# speakerguardd 1.0, the default in-graph speaker protection stack. Its gate
# (speakerguardd-gate, upstream's) starts it on a qualified board whose kernel
# has the v2 interface; any other board runs no speaker daemon and the kernel
# holds its speakers at its floor. Set `aurora.speakers.stack = "speakersafetyd"`
# to opt into the legacy speakersafetyd stack instead.
let
  cfg = config.aurora.speakerguardd.v2;
  # What provisioning, the gate, the self-check and the session helper run:
  # the ALSA tools, pw-link and pw-dump, loginctl and systemctl, and the
  # tuning reader, setpriv and runuser for reaching the seat user's session.
  tools = [ pkgs.alsa-utils pkgs.pipewire pkgs.systemd pkgs.util-linux cfg.package ];
in {
  options.aurora.speakerguardd.v2 = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = config.aurora.speakers.stack == "sgv2";
      defaultText = lib.literalExpression ''config.aurora.speakers.stack == "sgv2"'';
      description = ''
        Install speakerguardd 1.0, Aurora's default speaker protection daemon.
        Its gate starts it on a qualified board once `aurora-speaker-upgrade`
        (`aurora.speakerguardd.upgrade.enable`) has verified this Mac's tuning
        and switched the dual-interface kernel to v2's lease; without it the
        kernel holds the speakers at its safe floor. To use the legacy
        speakersafetyd stack instead, set `aurora.speakers.stack = "speakersafetyd"`.
      '';
    };
    package = lib.mkPackageOption pkgs "speakerguardd-v2" { };
  };

  imports = [
    (lib.mkRemovedOptionModule [ "aurora" "speakerguardd" "v2" "replaceLegacy" ]
      "speakerguardd v2 is now the default speaker stack; set aurora.speakers.stack = \"speakersafetyd\" to opt into speakersafetyd instead.")
  ];

  config = lib.mkIf cfg.enable {
    assertions = [{
      # The kernel serves both speaker interfaces (linux#1279); a v2 that does
      # not know it refuses and leaves the speakers silent.
      assertion = cfg.package.passthru.dualInterface or false;
      message = "aurora.speakerguardd.v2 needs speakerguardd-v2 RC8.2 or later (dual-interface kernel, speakerguardd#117/#131/#134); this package predates it.";
    } {
      assertion = pkgs.asahi-audio.noSpeakerGraphs or false;
      message = "aurora.speakerguardd.v2 needs Aurora's aurora-audio (>= 4.1-18) with the legacy speaker graphs removed.";
    }];
    environment.systemPackages = [ cfg.package ];
    environment.pathsToLink = [ "/lib/lv2" ];
    services.pipewire.extraLv2Packages = [ cfg.package ];
    systemd.packages = [ cfg.package ];
    # Every v2 system unit carries the gate itself (ExecCondition= in the
    # upstream unit). Provisioning and the self-check (with its switch test
    # after login) are pulled in by the supervisor (Requires= and After= in
    # its unit).
    systemd.services.speakerguardd-v2 = { wantedBy = [ "multi-user.target" ]; path = tools; };
    systemd.services.speakerguardd-v2-provision.path = tools;
    systemd.services.speakerguardd-v2-selfcheck.path = tools;
    systemd.services.speakerguardd-v2-switchtest.path = tools;
    systemd.services.speakerguardd-v2-seat.path = tools;
    # Before every sleep: the amps unlinked and the supervisor stopped while
    # awake; after the resume it starts again and grants.
    systemd.services.speakerguardd-v2-sleep = { wantedBy = [ "sleep.target" ]; path = tools; };
    systemd.paths.speakerguardd-v2-seat.wantedBy = [ "multi-user.target" ];
    systemd.user.services.speakerguardd-v2-graph = { wantedBy = [ "pipewire.service" ]; path = tools; };
    systemd.user.services.speakerguardd-v2-session = { wantedBy = [ "pipewire.service" ]; path = tools; };
    # The first desktop waits briefly while first-boot setup prepares the speakers.
    systemd.user.services.speakerguardd-v2-ready = { wantedBy = [ "graphical-session-pre.target" ]; path = tools; };
  };
}
