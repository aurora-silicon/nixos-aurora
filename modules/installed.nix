{ config, lib, pkgs, ... }:
# An installed Aurora NixOS system (the image's /etc/nixos flake imports this).
#
# - Every bootloader install (nixos-rebuild switch or boot) refreshes the ESP
#   Stage 2 as update-m1n1 does on ALARM and Fedora: aura, the new kernel's
#   Apple device trees and U-Boot, written only when it changes. Every Mac gets
#   m1n1/boot.bin with every Mac tree until aura has no monitor. Then a Mac that
#   boots a Mach-O Stage 1 gets m1n1/boot-ctxr.bin with its own board's trees,
#   and its m1n1/boot.bin stays as it is. Stage 1 is never written.
# - With aura Stage 1 1.0.0b4 or later the new file is a trial: it is staged as
#   <name>.next and armed as aura's one-shot aura-try, and
#   aurora-stage2-commit.service makes it live only after a trial boot passes
#   its device-tree checks; a guard timer reboots a trial that was not
#   committed. Older Stage 1 gets the file directly, the previous one kept as
#   .old. The logic is fedora-aurora's (stage2/, docs/updates.md).
# - Device trees whose DT ABI generation a configuration GRUB lists cannot boot
#   are refused before the switch, and again at install and commit time.
# - aurora-update updates the declared consumer flake's Aurora input, in one
#   command. A channel update is taken only from nixos-aurora's reviewed main
#   history, and never backwards without --allow-downgrade. Nothing upgrades
#   unattended.
let
  cfg = config.aurora.stage2;
  esp = config.boot.loader.efi.efiSysMountPoint;
  # The aura build the Apple Silicon module puts at the front of Stage 2.
  aura = pkgs.m1n1.override (lib.optionalAttrs (config.boot.m1n1CustomLogo != null) {
    customLogo = config.boot.m1n1CustomLogo;
  });
  # The DT ABI generation of this system's kernel (kernel/dtb-abi). A kernel
  # that does not declare one is generation 0, as on Fedora.
  dtbAbi = config.boot.kernelPackages.kernel.auroraDtbAbi or 0;
  bootloader = if config.boot.loader.systemd-boot.enable then "systemd-boot" else "grub";
  configurationLimit = toString (
    if config.boot.loader.systemd-boot.enable
    then (if config.boot.loader.systemd-boot.configurationLimit == null then 0 else config.boot.loader.systemd-boot.configurationLimit)
    else config.boot.loader.grub.configurationLimit
  );
  # aurora-secboot from secure-boot.nix while aurora.secureBoot is on: each
  # Stage 2 goes through its stage2 hook before it is compared or written.
  signer = config.system.build.auroraStage2Signer or null;
  signerEnv = lib.optionalString (signer != null) "AURORA_STAGE2_SIGNER=${signer} ";
  # aurora.stage2.bootFile reaches every entry point as a command-line
  # argument, never through the environment, so an inherited variable cannot
  # move an install, check, commit or guard to another file.
  bootFileArg = lib.optionalString (cfg.bootFile != null)
    "--boot-file ${lib.escapeShellArg cfg.bootFile} ";
  stage2Parser = pkgs.writeTextDir "stage2.py" (builtins.readFile ../scripts/stage2.py);
  # The combined Stage 2, built as the Apple Silicon module builds
  # system.build.m1n1 but with only the Mac device trees, t6*.dtb and t81*.dtb,
  # the ones update-m1n1 takes on Fedora and ALARM. Nixpkgs also compiles every
  # tree with DTC_FLAGS=-@, adding a large /__symbols__ table. Emptying
  # /__symbols__ (deleting and recreating an empty /__symbols__ node) restores
  # ~2.36 MiB of headroom under the 16 MiB CTXR slot without changing the
  # kernel build, while keeping /__symbols__ present so built-in overlays
  # compiled with -@ (e.g. T6030 PMP overlays) still apply in of/overlay.c.
  # The shared kernel's trees have no /__symbols__. They get an empty one too:
  # Stage 2 keeps the newest trees, and an older generation's kernel has such
  # an overlay.
  uboot = config.hardware.asahi.pkgs.uboot-asahi.override { m1n1 = aura; };
  dtbs = "${config.boot.kernelPackages.kernel}/dtbs/apple";
  # Stage 2 reads a blank line as the start of the next setting, so that one is
  # lost. Comments are not settings either, and signing refuses both.
  extraOptions = lib.filter (line: builtins.match "[[:space:]]*(#.*)?" line == null)
    (lib.splitString "\n" config.boot.m1n1ExtraOptions);
  combined = pkgs.runCommand "boot.bin" { nativeBuildInputs = [ pkgs.dtc ]; } ''
    cat ${aura}/lib/m1n1/m1n1.bin > $out
    tmp=$(mktemp)
    for dtb in ${dtbs}/t6*.dtb ${dtbs}/t81*.dtb; do
      cat "$dtb" > "$tmp"
      subnodes=$(fdtget -l "$dtb" /)
      if printf '%s\n' "$subnodes" | grep -qx '__symbols__'; then
        fdtput -r "$tmp" /__symbols__
      fi
      fdtput -c "$tmp" /__symbols__
      dtc -q -a 8 -I dtb -O dtb "$tmp" >> $out
    done
    rm -f -- "''${tmp:?}"
    cat ${uboot}/u-boot-nodtb.bin.gz >> $out
    ${lib.optionalString (extraOptions != [ ])
      "printf '%s\\n' ${lib.escapeShellArgs extraOptions} >> $out"}
  '';
  # The same bytes the image ships in m1n1/boot.bin, so an unchanged system
  # never rewrites the ESP.
  stage2 = pkgs.runCommand "aurora-stage2" { nativeBuildInputs = [ pkgs.python3 ]; } ''
    export PYTHONPATH=${stage2Parser}
    mkdir $out
    cp ${combined} $out/boot.bin
    # The trial checks the device trees that follow aura.
    ln -s ${aura}/lib/m1n1/m1n1.bin $out/aura.bin
    echo ${toString dtbAbi} > $out/dtb-abi
    python3 ${../scripts/check-stage2.py} --stage2 $out/boot.bin \
      --aura ${aura}/lib/m1n1/m1n1.bin ${lib.concatMapStringsSep " " (board: "--require-board ${lib.escapeShellArg board}") cfg.requiredBoards} \
      > $out/manifest.json
    sha256sum $out/boot.bin | cut -d' ' -f1 > $out/boot.bin.sha256
    if [[ -e ${aura}/share/aura/monitor-free ]]; then
      touch $out/monitor-free
      ${pkgs.runtimeShell} ${../scripts/build-ctxr-stage2.sh} ${../scripts/check-stage2.py} \
        ${../scripts/prepare-stage2.py} ${../scripts/prepare-ctxr-stage2.py} \
        $out/boot.bin ${aura}/lib/m1n1/m1n1.bin $out/ctxr
    fi
  '';
  installStage2 = pkgs.writeShellApplication {
    name = "aurora-install-stage2";
    runtimeInputs = [ pkgs.coreutils pkgs.util-linux pkgs.aurora-stage2 ];
    # writeShellApplication supplies the shebang and strict mode.
    text = lib.removePrefix "#!/usr/bin/env bash\n" (builtins.readFile ../scripts/install-stage2.sh);
  };
  # The boot-time side of a trial: commit (the default) or guard.
  commit = pkgs.writeShellApplication {
    name = "aurora-stage2-commit";
    runtimeInputs = [ pkgs.coreutils pkgs.util-linux pkgs.aurora-stage2 ];
    text = ''
      mode=''${1:-commit}
      esp=${lib.escapeShellArg esp}
      if ! mountpoint -q "$esp"; then
        echo "aurora-stage2-commit: $esp is not mounted" >&2
        exit 1
      fi
      ESP_ROOT=$esp
      ESP_DEVICE=$(findmnt -n -o SOURCE --mountpoint "$esp" | tail -n 1)
      ESP_FSTYPE=$(findmnt -n -o FSTYPE --mountpoint "$esp" | tail -n 1)
      # bootchain.py takes m1n1/boot-ctxr.bin instead on a Mac that boots it.
      TARGET=$esp/m1n1/boot.bin
      AURORA_MONITOR_FREE_MARKER=${aura}/share/aura/monitor-free
      AURORA_BOOTLOADER=${bootloader}
      AURORA_CONFIGURATION_LIMIT=${configurationLimit}
      export ESP_ROOT ESP_DEVICE ESP_FSTYPE TARGET AURORA_MONITOR_FREE_MARKER AURORA_BOOTLOADER AURORA_CONFIGURATION_LIMIT
      exec aurora-stage2 ${bootFileArg}"$mode"
    '';
  };
  update = pkgs.writeShellApplication {
    name = "aurora-update";
    # git reads nixos-aurora's main history to check channel updates.
    runtimeInputs = [ config.nix.package pkgs.nixos-rebuild pkgs.git ];
    text = ''
      exec ${pkgs.python3}/bin/python3 ${../scripts/aurora-update.py} \
        --configured-input ${lib.escapeShellArg config.aurora.update.inputName} \
        ${lib.optionalString (config.aurora.update.flake != null)
          "--configured-flake ${lib.escapeShellArg config.aurora.update.flake}"} \
        ${lib.optionalString ((config.aurora.imageLayout or null) != null)
          "--factory-flake /etc/nixos#aurora"} "$@"
    '';
  };
in {
  # Remove only the upstream unchecked Stage 2 copy after merging all file
  # declarations. Other bootloader files remain available to the host. Keep this
  # exclusion when stage2.enable is false, so opting out leaves the ESP alone.
  options.boot.loader.grub.extraFiles = lib.mkOption {
    apply = files: builtins.removeAttrs files [ "m1n1/boot.bin" ];
  };
  options.boot.loader.systemd-boot.extraFiles = lib.mkOption {
    apply = files: builtins.removeAttrs files [ "m1n1/boot.bin" ];
  };
  options.aurora.stage2 = {
    bootFile = lib.mkOption {
      type = lib.types.nullOr (lib.types.enum [ "boot.bin" "boot-ctxr.bin" ]);
      default = null;
      example = "boot.bin";
      description = ''
        ESP Stage 2 filename configured in the enrolled Stage 1, relative to
        m1n1/. Null uses the packaged layout. Existing Mach-O installations
        may still load boot.bin and must select it explicitly. This changes
        the update and trial target, not the board-specific image or Stage 1.
        It is a checked destination: the file must exist, "boot-ctxr.bin"
        needs a CTXR selection, Stage 1 must be aura 1.0.0b4 or later (the
        previous image stays live until the trial commits), and the boot must
        show that Stage 1 loaded this file. Stage 1 b12 and later verify the
        recorded image digest. Versions b4 through b11 compare the aura version
        tag, so they cannot distinguish two builds with the same tag.

        With an explicit filename, a failed check blocks `nixos-rebuild switch`
        and `nixos-rebuild boot` before the bootloader menu changes. The install
        hook checks again before writing Stage 2. Correct the filename or remove
        the override to return to packaged-layout handling.
      '';
    };
    enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Refresh the checked ESP Stage 2 on bootloader installs and commit trials
        on compatible aura versions. Monitor-free aura uses a board-specific
        CTXR image on Macs booting Mach-O Stage 1. False disables automatic
        installs, DT ABI pre-switch checks and trial commit/guard units, including
        the upstream unchecked copy. Update commands remain installed; Stage 1
        is never written by this module.
      '';
    };
    requiredBoards = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "j700" "j616s" "j614s" ];
      example = [ "j700" "j616s" "j614s" ];
      description = ''
        Board identifiers whose device trees must be present in the shared
        Stage 2; omit the `apple,` prefix. A missing board fails its build.
        This validates contents, not which boards are included by the kernel.
      '';
    };
  };
  options.aurora.update = {
    flake = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "/home/owner/nixos#macbook";
      description = ''
        Consumer flake updated by `aurora-update`, optionally followed by its
        NixOS configuration name. Without a selector the host name is used.
        Set this for systems maintained with direct `nixos-rebuild` commands:
        NixOS does not retain their original consumer flake reference.
        An explicit `aurora-update --flake` overrides this and remembers a
        successful local activation only for that exact system generation.
        Factory images fall back to `/etc/nixos#aurora`; other systems require
        this option or an explicit reference. Updating requires a writable
        local consumer lockfile.
      '';
    };
    inputName = lib.mkOption {
      type = lib.types.str;
      default = "aurora";
      description = "Name of the Aurora input to update in the consumer flake.";
    };
  };
  config = {
    # An aura without the monitor moves the kernel into the CTXR window, and only
    # a kernel built with CONFIG_ARM64_CTXR_EXECMEM keeps its code inside it. This
    # checks the kernel this system boots, so an overridden kernel is checked too.
    assertions = [{
      assertion = !(aura.auroraMonitorFree or false)
        || (config.boot.kernelPackages.kernel.auroraCtxrExecmem or false);
      message = "This aura has no monitor, so the kernel needs CONFIG_ARM64_CTXR_EXECMEM=y "
        + "(kernelCtxrExecmem in overlay.nix, with a kernel pin that has it).";
    }];
    # Both install-grub.sh and install-systemd-boot.sh pass the default configuration as $1.
    boot.loader.grub.extraInstallCommands = lib.mkIf cfg.enable ''
      ${signerEnv}AURORA_BOOTLOADER=${bootloader} AURORA_CONFIGURATION_LIMIT=${configurationLimit} \
        ${installStage2}/bin/aurora-install-stage2 ${bootFileArg}${stage2} ${lib.escapeShellArg esp} "''${1:-}"
    '';
    boot.loader.systemd-boot.extraInstallCommands = lib.mkIf cfg.enable ''
      ${signerEnv}AURORA_BOOTLOADER=${bootloader} AURORA_CONFIGURATION_LIMIT=${configurationLimit} \
        ${installStage2}/bin/aurora-install-stage2 ${bootFileArg}${stage2} ${lib.escapeShellArg esp} "''${1:-}"
    '';
    # Refuse device trees a listed configuration cannot boot before the boot
    # menu changes; the install step checks again.
    system.preSwitchChecks.aurora-stage2-dt-abi = lib.mkIf cfg.enable ''
      case "$2" in
        switch|boot)
          ${signerEnv}AURORA_STAGE2_DIR=${stage2} ESP_ROOT=${lib.escapeShellArg esp} AURORA_TOPLEVEL="$1" \
            AURORA_BOOTLOADER=${bootloader} AURORA_CONFIGURATION_LIMIT=${configurationLimit} ${pkgs.aurora-stage2}/bin/aurora-stage2 ${bootFileArg}check
          ;;
      esac
    '';
    # Units as fedora-aurora ships them. The commit runs once per boot, after
    # multi-user.target and only with an aura-try marker on the ESP.
    systemd.services.aurora-stage2-commit = lib.mkIf cfg.enable {
      description = "Commit a successful Aurora Stage 2 trial";
      wantedBy = [ "multi-user.target" ];
      after = [ "local-fs.target" "multi-user.target" "aurora-sep-identity-mirror.service" ];
      before = [ "shutdown.target" ];
      conflicts = [ "shutdown.target" ];
      unitConfig = {
        # Avoid the target's implicit ordering before its wanted services.
        DefaultDependencies = false;
        RequiresMountsFor = esp;
        ConditionPathExists = "${esp}/aura-try";
      };
      restartIfChanged = false;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${commit}/bin/aurora-stage2-commit commit";
      };
    };
    systemd.services.aurora-stage2-guard = lib.mkIf cfg.enable {
      description = "Return an uncommitted Aurora trial to the configured Stage 2";
      unitConfig = {
        ConditionPathExists = "/proc/device-tree/chosen/aurora,trial";
        RequiresMountsFor = esp;
      };
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${commit}/bin/aurora-stage2-commit guard";
      };
    };
    systemd.timers.aurora-stage2-guard = lib.mkIf cfg.enable {
      description = "Limit an uncommitted Aurora Stage 2 trial to twelve minutes";
      wantedBy = [ "timers.target" ];
      unitConfig.ConditionPathExists = "/proc/device-tree/chosen/aurora,trial";
      timerConfig = {
        OnBootSec = "12min";
        AccuracySec = "10s";
      };
    };
    system.build.auroraStage2 = stage2;
    # The installer, trial and update commands alone (shellchecked and tested,
    # no kernel build).
    system.build.auroraStage2Tools = pkgs.symlinkJoin {
      name = "aurora-stage2-tools";
      paths = [ installStage2 commit update pkgs.aurora-stage2 ];
    };
    environment.systemPackages = [ update installStage2 ];
    # `aurora-secboot stage1 build --enforce` builds a Stage 1 that refuses
    # unsigned Stage 2s only when the Stage 2 updater signs; this says it does.
    environment.etc."aurora/stage2-sign-hook" = lib.mkIf (cfg.enable && signer != null) { text = ""; };
    # Updates are taken deliberately (aurora-update), as on ALARM and Fedora.
    system.autoUpgrade.enable = lib.mkDefault false;
  };
}
