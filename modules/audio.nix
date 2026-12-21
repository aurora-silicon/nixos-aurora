{ config, lib, pkgs, ... }:
{
  imports = [
    (lib.mkRemovedOptionModule [ "aurora" "audio" "pipewireFixes" ]
      "The PipeWire daemon now always defaults to aurora-pipewire; set services.pipewire.package to override it.")
  ];
  options.aurora.audio = {
    skipLockedControls = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Select and install Aurora's ALSA utilities, whose restore skips controls
        locked by another process. False leaves ALSA utility selection unchanged.
      '';
    };
    initrdSequencer = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Add `snd-seq` to the modules available in the initrd for early display
        audio. This includes the module without forcing an early load; false
        omits Aurora's additional entry.
      '';
    };
  };
  options.aurora.speakers.stack = lib.mkOption {
    type = lib.types.enum [ "sgv2" "speakersafetyd" ];
    default = "sgv2";
    description = ''
      Speaker protection stack for Apple Silicon Macs. The default `"sgv2"`
      runs speakerguardd v2 with `aurora-speaker-upgrade`. Setting
      `"speakersafetyd"` is an explicit user opt-out that disables
      speakerguardd v2 and `aurora-speaker-upgrade`, adds nixpkgs'
      `speakersafetyd` systemd unit and udev rules, adds the Asahi speaker
      graphs, FIRs and raw speaker volume lock (`aurora-audio-legacy-speakers`)
      to WirePlumber, installs the privileged
      `aurora-speaker-stack interlock-apply` `ExecStartPre` hook, and writes
      `/etc/aurora/speaker-stack.conf` so upgrades preserve the choice.
      interlock-apply refuses to release the speakers on a Mac without an
      Asahi speaker graph.
    '';
  };
  config = lib.mkMerge [
    (lib.mkIf config.aurora.audio.skipLockedControls {
      nixpkgs.overlays = [ (final: _: { alsa-utils = final.aurora-alsa-utils; }) ];
      environment.systemPackages = [ pkgs.alsa-utils ];
    })
    {
      # aurora-pipewire is nixpkgs' PipeWire with the filter-graph volume and
      # latency fixes and the AirPlay sender fixes that Fedora and Arch Linux
      # ARM carry. Without it, an update that repeats the current volume or
      # mute state applies the speaker volume twice.
      services.pipewire.package = lib.mkDefault pkgs.aurora-pipewire;
      environment.systemPackages = [ pkgs.aurora-speaker-stack ];
    }
    {
      # pipewire-pulse is the sound server, and there is no PulseAudio daemon
      # to launch. With libpulse's default (autospawn = yes) a connection made
      # while the server is down fails at once, inside GNOME's own reconnect,
      # which then never tries again: the output list stays empty until the
      # next login. With autospawn off libpulse waits for the server's D-Bus
      # name. The speaker setup restarts the sound server at first login.
      environment.etc."pulse/client.conf" = lib.mkIf
        (config.services.pipewire.pulse.enable && !config.services.pulseaudio.enable)
        { text = lib.mkDefault "autospawn = no\n"; };
    }
    (lib.mkIf config.aurora.audio.initrdSequencer {
      # availableKernelModules includes it without forcing an early load.
      boot.initrd.availableKernelModules = [ "snd-seq" ];
    })
    (lib.mkIf (config.aurora.speakers.stack == "speakersafetyd") {
      assertions = [{
        assertion = config.services.pipewire.enable && config.services.pipewire.wireplumber.enable;
        message = "aurora.speakers.stack = \"speakersafetyd\" requires PipeWire and WirePlumber (services.pipewire.enable and services.pipewire.wireplumber.enable).";
      }];
      aurora.speakerguardd.v2.enable = false;
      aurora.speakerguardd.upgrade.enable = false;
      systemd.services.speakersafetyd = {
        enable = true;
        overrideStrategy = "asDropin";
        serviceConfig.ExecStartPre = [
          "+${pkgs.aurora-speaker-stack}/bin/aurora-speaker-stack interlock-apply"
        ];
      };
      systemd.packages = [ pkgs.speakersafetyd-nixpkgs ];
      services.udev.packages = [ pkgs.speakersafetyd-nixpkgs ];
      # speakersafetyd protects the amplifiers only: the speaker voicing and
      # the raw speaker volume lock are the Asahi speaker graphs, which
      # aurora-audio no longer ships. interlock-apply refuses without them.
      # WirePlumber creates the graphs in its own process: the plugins go on
      # its LV2 path (the package also lists them as requiredLv2Packages).
      services.pipewire.wireplumber.configPackages = [ pkgs.aurora-audio-legacy-speakers ];
      services.pipewire.wireplumber.extraLv2Packages = [ pkgs.bankstown-lv2 pkgs.lsp-plugins ];
      # The daemon reads its configuration from the store paths in its own
      # XDG_DATA_DIRS; the root interlock check reads the same directories.
      environment.etc."aurora/wireplumber-data-dirs".text =
        let
          wpEnv = if config.services.pipewire.systemWide
            then config.systemd.services.wireplumber.environment or { }
            else config.systemd.user.services.wireplumber.environment or { };
        in "${wpEnv.XDG_DATA_DIRS or ""}\n";
      environment.etc."aurora/speaker-stack.conf".text = "stack=speakersafetyd\n";
    })
  ];
}
