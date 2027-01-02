{ pkgs, nixpkgs, makeSystem }:
let
  inherit (nixpkgs) lib;
  marker = pkgs.writeText "aurora-grub-extra-file" "host-owned GRUB file\n";
  installed = (makeSystem "minimal").extendModules {
    modules = [ {
      system.stateVersion = "25.11";
      boot.loader.grub.extraFiles."host/marker" = marker;
    } ];
  };
  disabled = installed.extendModules {
    modules = [ { aurora.stage2.enable = false; } ];
  };
  customPortal = installed.extendModules {
    modules = [ { xdg.portal.config.common.default = [ "host-portal" ]; } ];
  };
  noSpeakerUpgrade = installed.extendModules {
    modules = [ { aurora.speakerguardd.upgrade.enable = false; } ];
  };
  minimalWithFraming = installed.extendModules {
    modules = [ { aurora.cameraDenoise.framing.enable = true; } ];
  };
  kdeWithoutFraming = (makeSystem "kde").extendModules {
    modules = [ { aurora.cameraDenoise.framing.enable = false; } ];
  };
  userOverrides = (makeSystem "kde").extendModules {
    modules = [ {
      programs.firefox.enable = false;
      security.pam.services.sudo.fprintAuth = false;
      nix.settings.http-connections = 16;
    } ];
  };
  greeterFpWithoutGdm = installed.extendModules {
    modules = [ { aurora.sep.greeterFingerprint.enable = true; } ];
  };
  adoptKeyInStore = installed.extendModules {
    modules = [ { aurora.secureBoot.keyDir = "${builtins.storeDir}/unsafe-keys"; } ];
  };
  upgradePackage = installed.pkgs.aurora-speaker-upgrade;
  # avd-fw 6062e851, whose 0x12000-byte v4 image the T8122 (M3) device tree
  # of linux#2586 no longer fits.
  olderAvdFirmware = installed.extendModules {
    modules = [ { nixpkgs.overlays = lib.mkAfter [ (_: prev: {
      # Only the version matters here: the platform assertion compares it.
      aurora-avd-firmware = prev.aurora-avd-firmware.overrideAttrs {
        version = "0.1-unstable-2026-11-01.2";
        __intentionallyOverridingVersion = true;
      };
    }) ]; } ];
  };
  awdl = installed.extendModules {
    modules = [ { aurora.awdl.enable = true; } ];
  };
  systemdBoot = (makeSystem "minimal").extendModules {
    modules = [ {
      system.stateVersion = "25.11";
      boot.loader.systemd-boot.enable = true;
      boot.loader.systemd-boot.extraFiles."host/marker" = marker;
    } ];
  };
  systemdBootLimited = systemdBoot.extendModules {
    modules = [ { boot.loader.systemd-boot.configurationLimit = 5; } ];
  };
  systemdBootDisabledStage2 = systemdBoot.extendModules {
    modules = [ { aurora.stage2.enable = false; } ];
  };
  systemdBootSingleHook = systemdBootDisabledStage2.extendModules {
    modules = [ {
      boot.loader.efi.efiSysMountPoint = lib.mkForce "/build/single-esp";
      boot.loader.systemd-boot.bootCounting.enable = true;
    } ];
  };
  systemdBootXbootldrHook = systemdBootDisabledStage2.extendModules {
    modules = [ {
      boot.loader.efi.efiSysMountPoint = lib.mkForce "/build/split-esp";
      boot.loader.systemd-boot.xbootldrMountPoint = "/build/split-boot";
      boot.loader.systemd-boot.bootCounting.enable = true;
    } ];
  };
  grubZeroLimit = installed.extendModules {
    modules = [ { boot.loader.grub.configurationLimit = 0; } ];
  };
  systemdBootSecboot = systemdBoot.extendModules {
    modules = [ { aurora.secureBoot.enable = true; } ];
  };
  fromSourceKernel = { lib, pkgs, ... }: {
    boot.kernelPackages = lib.mkForce (pkgs.linuxPackagesFor pkgs.linux-asahi.kernel.fromSource);
  };
  externalModule = { config, ... }: {
    boot.extraModulePackages = [ config.boot.kernelPackages.v4l2loopback ];
  };
  signedExternalModule = installed.extendModules {
    modules = [ externalModule { aurora.secureBoot.enable = true; } ];
  };
  signedExternalModuleFromSource = signedExternalModule.extendModules {
    modules = [ fromSourceKernel ];
  };
  lockedExternalModule = installed.extendModules { modules = [ externalModule ]; };
  lockedExternalModuleFromSource = lockedExternalModule.extendModules {
    modules = [ fromSourceKernel ];
  };
  unsignedExternalModule = installed.extendModules {
    modules = [ externalModule { aurora.lockdown = "none"; } ];
  };
  refusesSystemdBootSecboot = system: lib.any
    (entry: !entry.assertion && lib.hasInfix "aurora.secureBoot" entry.message)
    system.config.assertions;
  hasFailedAssertion = infix: system: lib.any
    (entry: !entry.assertion && lib.hasInfix infix entry.message)
    system.config.assertions;
  preservesSystemdBootHostFile = config:
    config.boot.loader.systemd-boot.extraFiles."host/marker" == marker
    && !(config.boot.loader.systemd-boot.extraFiles ? "m1n1/boot.bin");
  awdlSleepHook = "systemd/system-sleep/omdrop-awdl";
  refusesAvdFirmware = system: lib.any (entry: !entry.assertion && lib.hasInfix "aurora-avd-firmware" entry.message)
    system.config.assertions;
  preservesHostFile = config:
    config.boot.loader.grub.extraFiles."host/marker" == marker
    && !(config.boot.loader.grub.extraFiles ? "m1n1/boot.bin");
in
assert lib.assertMsg (installed.config.system.stateVersion == "25.11")
  "Aurora must preserve the host's initial stateVersion";
assert lib.assertMsg (preservesHostFile installed.config && preservesHostFile disabled.config)
  "Aurora must preserve host GRUB files and suppress the unchecked Stage 2 copy";
assert lib.assertMsg
  (installed.config.xdg.portal.config.common.default == "gtk"
    && customPortal.config.xdg.portal.config.common.default == "host-portal")
  "The minimal portal backend must be selected explicitly and remain overridable";
assert lib.assertMsg
  (lib.hasInfix "aurora-install-stage2" installed.config.boot.loader.grub.extraInstallCommands
    && !(lib.hasInfix "aurora-install-stage2" disabled.config.boot.loader.grub.extraInstallCommands))
  "Disabling Aurora Stage 2 updates must leave the ESP Stage 2 unchanged";
assert lib.assertMsg
  (!userOverrides.config.programs.firefox.enable
    && !userOverrides.config.security.pam.services.sudo.fprintAuth
    && userOverrides.config.nix.settings.http-connections == 16
    && installed.config.nix.settings.http-connections == 8)
  "User overrides for Firefox, sudo Touch ID, and http-connections must work without lib.mkForce";
assert lib.assertMsg
  (hasFailedAssertion "aurora.sep.greeterFingerprint.enable" greeterFpWithoutGdm
    && hasFailedAssertion "aurora.secureBoot.keyDir" adoptKeyInStore)
  "greeterFingerprint without GDM and store-backed secureBoot.keyDir during key adoption must fail assertions";
assert lib.assertMsg
  (hasFailedAssertion "aurora.secureBoot" signedExternalModule
    && hasFailedAssertion "boot.extraModulePackages" signedExternalModule
    && !(hasFailedAssertion "aurora.lockdown" signedExternalModule)
    && !(hasFailedAssertion "boot.extraModulePackages" signedExternalModuleFromSource))
  "Signed images of the shared kernel must refuse external modules without duplicating lockdown assertions";
assert lib.assertMsg
  (hasFailedAssertion "aurora.lockdown" lockedExternalModule
    && hasFailedAssertion "boot.extraModulePackages" lockedExternalModule
    && !(hasFailedAssertion "boot.extraModulePackages" lockedExternalModuleFromSource)
    && !(hasFailedAssertion "boot.extraModulePackages" unsignedExternalModule))
  "Locked-down shared kernels must refuse external modules unless built from source or aurora.lockdown = \"none\"";
assert lib.assertMsg
  (installed.config.aurora.speakerguardd.upgrade.enable
    && lib.elem upgradePackage installed.config.environment.systemPackages
    && lib.elem upgradePackage installed.config.systemd.packages
    && (installed.config.systemd.services.aurora-speaker-upgrade.wantedBy or [ ]) == [ "multi-user.target" ])
  "Speaker migration must be installed and run at boot by default";
assert lib.assertMsg
  (!(lib.elem upgradePackage noSpeakerUpgrade.config.environment.systemPackages)
    && !(lib.elem upgradePackage noSpeakerUpgrade.config.systemd.packages)
    && (noSpeakerUpgrade.config.systemd.services.aurora-speaker-upgrade.wantedBy or [ ]) == [ ])
  "Opting out of speaker migration must remove its tool and units";
assert lib.assertMsg
  (installed.config.boot.kernelPackages.kernel.auroraMinAvdFirmware == "0.1-unstable-2026-11-21"
    && !(refusesAvdFirmware installed) && refusesAvdFirmware olderAvdFirmware
    && lib.hasInfix "('v4-t0', 0x10000, '" (builtins.readFile ../firmware/check-avd.py))
  "The kernel must require the avd-fw whose 64 KiB v4 image fits the T8122 SRAM window, and refuse an older one";
assert lib.assertMsg
  (!installed.config.aurora.cameraDenoise.package.enableFraming
    && minimalWithFraming.config.aurora.cameraDenoise.package.enableFraming
    && !kdeWithoutFraming.config.aurora.cameraDenoise.package.enableFraming)
  "aurora.cameraDenoise.framing.enable must toggle between the framing and lean camera-denoise packages";
assert lib.assertMsg
  (builtins.match "/nix/store/[^/:]+-aurora-gst-video4linux2/lib/gstreamer-1.0"
      (toString (installed.config.environment.sessionVariables.GST_PLUGIN_PATH_1_0 or "")) != null
    && !(installed.config.environment.sessionVariables ? GST_PLUGIN_SYSTEM_PATH_1_0))
  "Every profile must put only the patched video4linux2 plugin on GST_PLUGIN_PATH_1_0";
assert lib.assertMsg
  ((awdl.config.environment.etc.${awdlSleepHook}.source or null)
      == "${awdl.pkgs.omdrop-awdl}/lib/systemd/system-sleep/omdrop-awdl"
    && !(installed.config.environment.etc ? ${awdlSleepHook}))
  "AirDrop over AWDL must install its system-sleep hook where systemd-sleep runs it, and only when enabled";
assert lib.assertMsg
  (systemdBoot.config.boot.loader.systemd-boot.enable
    && !systemdBoot.config.boot.loader.grub.enable
    && preservesSystemdBootHostFile systemdBoot.config
    && preservesSystemdBootHostFile systemdBootDisabledStage2.config
    && lib.hasInfix "aurora-install-stage2" systemdBoot.config.boot.loader.systemd-boot.extraInstallCommands
    && lib.hasInfix "AURORA_BOOTLOADER=systemd-boot" systemdBoot.config.boot.loader.systemd-boot.extraInstallCommands
    && lib.hasInfix "AURORA_BOOTLOADER=systemd-boot" systemdBoot.config.system.preSwitchChecks.aurora-stage2-dt-abi
    && lib.hasInfix "AURORA_CONFIGURATION_LIMIT=0" systemdBoot.config.boot.loader.systemd-boot.extraInstallCommands
    && lib.hasInfix "AURORA_CONFIGURATION_LIMIT=5" systemdBootLimited.config.boot.loader.systemd-boot.extraInstallCommands
    && lib.hasInfix "AURORA_BOOTLOADER=grub AURORA_CONFIGURATION_LIMIT=0" grubZeroLimit.config.boot.loader.grub.extraInstallCommands
    && !(lib.hasInfix "aurora-install-stage2" systemdBootDisabledStage2.config.boot.loader.systemd-boot.extraInstallCommands)
    && refusesSystemdBootSecboot systemdBootSecboot)
  "Aurora must allow opting into systemd-boot with Stage 2 updates, T8142 arm64.nomte, and clear secureBoot refusal";
pkgs.runCommand "aurora-module-composition" { nativeBuildInputs = [ pkgs.python3 ]; } ''
  # Replay the patched systemd-boot builder on single-ESP and ESP+XBOOTLDR
  # layouts with boot counting enabled, verifying T8142 arm64.nomte is hashed
  # into the entry filename and preserves +2-1 counted entries across rebuilds.
  single_builder=$(grep -oE '/nix/store/[^ ]+/bin/systemd-boot' ${systemdBootSingleHook.config.system.build.installBootLoader} | head -n1)
  split_builder=$(grep -oE '/nix/store/[^ ]+/bin/systemd-boot' ${systemdBootXbootldrHook.config.system.build.installBootLoader} | head -n1)
  test -x "$single_builder"
  test -x "$split_builder"

  python3 - "$single_builder" "$split_builder" <<'PY'
import hashlib
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys

single_builder, split_builder = sys.argv[1], sys.argv[2]
build_top = Path(os.environ.get("NIX_BUILD_TOP") or os.environ.get("TMPDIR") or os.getcwd())
t8142 = build_top / "t8142-compat"
t8142.write_bytes(b"apple,j700\0apple,t8142\0")
t8112 = build_top / "t8112-compat"
t8112.write_bytes(b"apple,j413\0apple,t8112\0")

def load_builder(path: str, name: str):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod

fake_store = build_top / "store"
fake_gen = fake_store / "00000000000000000000000000000000-nixos-system"
fake_gen.mkdir(parents=True, exist_ok=True)
kernel = fake_store / "11111111111111111111111111111111-linux/Image"
initrd = fake_store / "22222222222222222222222222222222-initrd/initrd"
kernel.parent.mkdir(parents=True, exist_ok=True)
initrd.parent.mkdir(parents=True, exist_ok=True)
kernel.write_bytes(b"kernel")
initrd.write_bytes(b"initrd")

for idx, (builder_path, expected_mount, boot_dir, other_dir) in enumerate([
    (single_builder, Path("/build/single-esp"), build_top / "single-esp", None),
    (split_builder, Path("/build/split-boot"), build_top / "split-boot", build_top / "split-esp"),
]):
    (boot_dir / "loader/entries").mkdir(parents=True, exist_ok=True)
    if other_dir is not None:
        (other_dir / "loader/entries").mkdir(parents=True, exist_ok=True)
        (other_dir / "loader/entries/foreign.conf").write_text("title Foreign\noptions ro\n")

    mod = load_builder(builder_path, f"sboot_{idx}")
    mod.STORE_DIR = str(fake_store)
    mod.system_dir = lambda p, g, s: fake_gen
    assert mod.BOOT_MOUNT_POINT == expected_mount, (mod.BOOT_MOUNT_POINT, expected_mount)
    mod.BOOT_MOUNT_POINT = boot_dir
    assert mod.BOOT_COUNTING is True

    spec = mod.BootSpec(
        init=fake_gen / "init",
        initrd=initrd,
        extraInitrdPaths=[],
        kernel=kernel,
        kernelParams=["quiet"],
        label="26.11",
        system="aarch64-linux",
        toplevel=fake_gen,
        specialisations={},
        sortKey="nixos",
    )

    # Non-T8142 must not add arm64.nomte.
    os.environ["AURORA_DEVICE_TREE_COMPATIBLE"] = str(t8112)
    files_other, _ = mod.boot_file(None, 1, None, None, spec)
    contents_other = files_other[-1].writer.contents.decode("utf-8")
    assert "arm64.nomte" not in contents_other, contents_other

    # T8142 adds arm64.nomte before hashing into the entry filename.
    os.environ["AURORA_DEVICE_TREE_COMPATIBLE"] = str(t8142)
    files_1, _ = mod.boot_file(None, 1, None, None, spec)
    entry_1 = files_1[-1]
    contents_1 = entry_1.writer.contents
    digest = hashlib.sha256(contents_1).hexdigest()
    assert f"options init={fake_gen}/init quiet arm64.nomte" in contents_1.decode("utf-8")
    assert entry_1.path == Path(f"loader/entries/nixos-{digest}+3.conf"), entry_1.path

    # Simulate a boot attempt (+2-1); rebuilding must reuse the counted entry.
    counted = boot_dir / f"loader/entries/nixos-{digest}+2-1.conf"
    counted.write_bytes(contents_1)
    files_2, _ = mod.boot_file(None, 1, None, None, spec)
    assert files_2[-1].path == Path(f"loader/entries/nixos-{digest}+2-1.conf"), files_2[-1].path

    # Existing arm64.nomte is not duplicated.
    spec_dup = mod.BootSpec(
        init=fake_gen / "init",
        initrd=initrd,
        extraInitrdPaths=[],
        kernel=kernel,
        kernelParams=["quiet", "arm64.nomte"],
        label="26.11",
        system="aarch64-linux",
        toplevel=fake_gen,
        specialisations={},
        sortKey="nixos",
    )
    files_dup, _ = mod.boot_file(None, 1, None, None, spec_dup)
    assert files_dup[-1].writer.contents.decode("utf-8").count("arm64.nomte") == 1
PY

  touch $out
''
