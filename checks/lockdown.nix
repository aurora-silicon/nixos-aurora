{ pkgs, nixpkgs, self, system }:
let
  inherit (nixpkgs) lib;
  profiles = lib.attrValues self.nixosConfigurations;
  base = self.nixosConfigurations.aurora-minimal;
  extend = modules: (base.extendModules { inherit modules; }).config;
  hasLockdownParam = cfg: lib.any (lib.hasPrefix "lockdown=") cfg.boot.kernelParams;
  failed = cfg: lib.filter (entry: !entry.assertion) cfg.assertions;
  failedMatching = infix: cfg: lib.filter (entry: lib.hasInfix infix entry.message) (failed cfg);

  confidentiality = extend [ { aurora.lockdown = "confidentiality"; } ];
  disabled = extend [ { aurora.lockdown = "none"; } ];

  externalModule = { config, ... }: {
    boot.extraModulePackages = [ config.boot.kernelPackages.v4l2loopback ];
  };
  fromSourceKernel = { lib, pkgs, ... }: {
    boot.kernelPackages = lib.mkForce (pkgs.linuxPackagesFor pkgs.linux-asahi.kernel.fromSource);
  };

  extDefault = extend [ externalModule ];
  extConfidentiality = extend [ externalModule { aurora.lockdown = "confidentiality"; } ];
  extDisabled = extend [ externalModule { aurora.lockdown = "none"; } ];
  extFromSource = extend [ externalModule fromSourceKernel ];
  extSecureBoot = extend [ externalModule { aurora.secureBoot.enable = true; } ];
  secBootClean = extend [ { aurora.secureBoot.enable = true; } ];

  # nixosModules.hardware parity (plain nixpkgs, no overlays).
  hwBase = nixpkgs.lib.nixosSystem {
    inherit system;
    modules = [
      self.nixosModules.hardware
      {
        system.stateVersion = "26.05";
        fileSystems."/" = { device = "/dev/disk/by-label/ROOT"; fsType = "ext4"; };
        boot.loader.grub.device = "nodev";
      }
    ];
  };
  hwExtend = modules: (hwBase.extendModules { inherit modules; }).config;
  hwDefault = hwBase.config;
  hwConfidentiality = hwExtend [ { aurora.hardware.lockdown = "confidentiality"; } ];
  hwDisabled = hwExtend [ { aurora.hardware.lockdown = "none"; } ];
  hwNoKernel = hwExtend [ { aurora.hardware.kernel.enable = false; } ];
  hwEdge = hwExtend [ { aurora.hardware.edge = true; } ];
  hwExtDefault = hwExtend [ externalModule ];
  hwExtDisabled = hwExtend [ externalModule { aurora.hardware.lockdown = "none"; } ];
  hwExtFromSource = hwExtend [
    externalModule
    ({ config, lib, pkgs, ... }: {
      boot.kernelPackages = lib.mkForce (pkgs.linuxPackagesFor config.aurora.hardware.packages.kernel.fromSource);
    })
  ];
  hwExtNoKernel = hwExtend [ externalModule { aurora.hardware.kernel.enable = false; } ];

  expectations = {
    "every profile defaults aurora.lockdown to integrity and passes lockdown=integrity" = lib.all (value:
      value.config.aurora.lockdown == "integrity"
      && lib.elem "lockdown=integrity" value.config.boot.kernelParams
      && failed value.config == [ ]) profiles;
    "aurora.lockdown = confidentiality sets lockdown=confidentiality without lockdown=integrity" =
      lib.elem "lockdown=confidentiality" confidentiality.boot.kernelParams
      && !(lib.elem "lockdown=integrity" confidentiality.boot.kernelParams)
      && failed confidentiality == [ ];
    "aurora.lockdown = none omits any lockdown= kernel parameter" =
      !(hasLockdownParam disabled)
      && failed disabled == [ ];
    "extraModulePackages on the shared kernel fails under default lockdown" =
      lib.length (failed extDefault) == 1
      && lib.length (failedMatching "aurora.lockdown" extDefault) == 1
      && lib.length (failedMatching "boot.extraModulePackages" extDefault) == 1;
    "extraModulePackages on the shared kernel fails under confidentiality lockdown" =
      lib.length (failed extConfidentiality) == 1
      && lib.length (failedMatching "aurora.lockdown" extConfidentiality) == 1
      && lib.length (failedMatching "boot.extraModulePackages" extConfidentiality) == 1;
    "extraModulePackages on the shared kernel passes with aurora.lockdown = none" =
      failed extDisabled == [ ];
    "extraModulePackages passes with a source-built kernel under default lockdown" =
      failed extFromSource == [ ];
    "aurora.secureBoot.enable avoids duplicate extraModulePackages assertions" =
      lib.length (failedMatching "boot.extraModulePackages" extSecureBoot) == 1
      && lib.length (failedMatching "aurora.secureBoot" extSecureBoot) == 1
      && failedMatching "aurora.lockdown" extSecureBoot == [ ]
      && failed secBootClean == [ ]
      && lib.elem "lockdown=integrity" secBootClean.boot.kernelParams;
    "nixosModules.hardware defaults aurora.hardware.lockdown to integrity" =
      hwDefault.aurora.hardware.lockdown == "integrity"
      && lib.elem "lockdown=integrity" hwDefault.boot.kernelParams
      && failed hwDefault == [ ]
      && lib.elem "lockdown=integrity" hwEdge.boot.kernelParams
      && failed hwEdge == [ ];
    "aurora.hardware.lockdown = confidentiality sets lockdown=confidentiality only" =
      lib.elem "lockdown=confidentiality" hwConfidentiality.boot.kernelParams
      && !(lib.elem "lockdown=integrity" hwConfidentiality.boot.kernelParams)
      && failed hwConfidentiality == [ ];
    "aurora.hardware.lockdown = none omits any lockdown= kernel parameter" =
      !(hasLockdownParam hwDisabled)
      && failed hwDisabled == [ ];
    "aurora.hardware.kernel.enable = false omits lockdown= and skips its assertion" =
      !(hasLockdownParam hwNoKernel)
      && failed hwNoKernel == [ ]
      && failed hwExtNoKernel == [ ];
    "nixosModules.hardware rejects extraModulePackages on the shared kernel until lockdown is disabled or built from source" =
      lib.length (failed hwExtDefault) == 1
      && lib.length (failedMatching "aurora.hardware.lockdown" hwExtDefault) == 1
      && lib.length (failedMatching "boot.extraModulePackages" hwExtDefault) == 1
      && failed hwExtDisabled == [ ]
      && failed hwExtFromSource == [ ];
  };
in pkgs.runCommand "aurora-lockdown-evaluation" {
  failures = lib.concatStringsSep "\n" (lib.attrNames (lib.filterAttrs (_: met: !met) expectations));
} ''
  if [[ -n "$failures" ]]; then printf '%s\n' "$failures" >&2; exit 1; fi
  touch $out
''
