# Aurora's kernel boots from systemd-boot as well as GRUB (CONFIG_EFI_STUB=y):
# NixOS's systemd-boot module only accepts kernels that declare efiBootStub.
# Upgraded nixos-apple-silicon installs keep systemd-boot, so a systemd-boot
# system must evaluate. This checks evaluation only; nothing is built.
{ pkgs, imageProbe }:
let
  kernel = imageProbe.config.boot.kernelPackages.kernel;
  systemdBoot = imageProbe.extendModules {
    modules = [ ({ lib, ... }: {
      boot.loader.grub.enable = lib.mkForce false;
      boot.loader.systemd-boot.enable = true;
    }) ];
  };
in
assert pkgs.lib.assertMsg (kernel.features.efiBootStub or false)
  "Aurora's kernel must declare features.efiBootStub (CONFIG_EFI_STUB=y) for systemd-boot";
pkgs.writeText "aurora-systemd-boot-kernel"
  (builtins.unsafeDiscardStringContext systemdBoot.config.system.build.toplevel.drvPath)
