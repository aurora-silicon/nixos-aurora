# Aurora's kernel boots from systemd-boot as well as GRUB (CONFIG_EFI_STUB=y):
# NixOS's systemd-boot module only accepts kernels that declare efiBootStub.
# Upgraded nixos-apple-silicon installs keep systemd-boot, so a systemd-boot
# system must evaluate, and boot.json must name the kernel image that holds the
# module certificates. This checks evaluation only; nothing is built.
{ pkgs, imageProbe }:
let
  kernel = imageProbe.config.boot.kernelPackages.kernel;
  systemdBoot = imageProbe.extendModules {
    modules = [ ({ lib, ... }: {
      boot.loader.grub.enable = lib.mkForce false;
      boot.loader.systemd-boot.enable = true;
    }) ];
  };
  fromSource = (systemdBoot.extendModules {
    modules = [ ({ lib, pkgs, ... }: {
      boot.kernelPackages = lib.mkForce (pkgs.linuxPackagesFor pkgs.linux-asahi.kernel.fromSource);
    }) ];
  }).config;
  certifiedImage = builtins.unsafeDiscardStringContext
    "${fromSource.system.build.auroraKernelImage}/${fromSource.system.boot.loader.kernelFile}";
in
assert pkgs.lib.assertMsg (kernel.features.efiBootStub or false)
  "Aurora's kernel must declare features.efiBootStub (CONFIG_EFI_STUB=y) for systemd-boot";
assert pkgs.lib.assertMsg (pkgs.lib.hasInfix certifiedImage fromSource.boot.bootspec.writer)
  "boot.json must name the kernel image with the module certificates: systemd-boot installs that one";
pkgs.writeText "aurora-systemd-boot-kernel"
  (builtins.unsafeDiscardStringContext systemdBoot.config.system.build.toplevel.drvPath)
