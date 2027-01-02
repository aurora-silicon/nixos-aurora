{ config, lib, ... }:
let
  cfg = config.aurora.lockdown;
in {
  options.aurora.lockdown = lib.mkOption {
    type = lib.types.enum [ "integrity" "confidentiality" "none" ];
    default = "integrity";
    description = ''
      Kernel lockdown level added to `boot.kernelParams`. `integrity` refuses
      unsigned kernel modules, unsigned kexec images, and raw memory or I/O
      access; `confidentiality` additionally blocks reading kernel memory;
      `none` disables kernel lockdown and is required for unsigned
      `boot.extraModulePackages` on the default shared kernel or writable
      debugfs interfaces. Linux cannot lower `lockdown=` via an extra
      `boot.kernelParams` entry, so set this option instead. When
      `aurora.secureBoot.enable` is on, signed UKIs use
      `aurora.secureBoot.lockdown`.
    '';
  };

  config = lib.mkIf (cfg != "none") {
    boot.kernelParams = [ "lockdown=${cfg}" ];
    assertions = lib.optional (!(config.aurora.secureBoot.enable or false)) {
      assertion = config.boot.extraModulePackages == [ ]
        || (config.boot.kernelPackages.kernel.auroraModuleCertificates or true);
      message = "aurora.lockdown = \"${cfg}\": the shared Aurora kernel refuses unsigned modules in "
        + "boot.extraModulePackages (-EKEYREJECTED). Build the kernel from source instead "
        + "(boot.kernelPackages = lib.mkForce (pkgs.linuxPackagesFor pkgs.linux-asahi.kernel.fromSource);) "
        + "or disable lockdown (aurora.lockdown = \"none\";).";
    };
  };
}
