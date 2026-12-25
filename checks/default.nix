{ self, nixpkgs, pkgs, system, overlays, makeSystem }:
let
  imageProbe = (makeSystem "minimal").extendModules {
    modules = [ ({ lib, ... }: { aurora.imageLayout = lib.mkForce {
      rootUUID = "eb688499-cc41-4c4c-b00b-dbf33e05427c";
      bootUUID = "3429647d-29a2-411c-8924-2545fda1ec34";
      efiUUID = "1E08-14ED";
      perInstallDevices = false;
    }; }) ];
  };
in (import ./nix-lint.nix { inherit pkgs; }) // {
  documentation = import ./documentation.nix { inherit pkgs nixpkgs self; };
  documentation-site = import ../docs/site.nix { inherit pkgs self system; };
  steam-packaging = import ./steam-packaging.nix { inherit pkgs self nixpkgs; };
  clean-boot = import ./clean-boot.nix { inherit pkgs nixpkgs self; };
  speakerguardd-v2-opt-in = import ./speakerguardd-v2-opt-in.nix { inherit pkgs nixpkgs makeSystem; };
  speaker-stack = import ./speaker-stack.nix { inherit pkgs nixpkgs makeSystem; };
  removed-options = import ./removed-options.nix { inherit pkgs nixpkgs makeSystem; };
  diag-opt-in = import ./diag-opt-in.nix { inherit pkgs nixpkgs makeSystem; };
  gamemode-defaults = import ./gamemode-defaults.nix { inherit pkgs nixpkgs makeSystem; };
  # Exercise the daemon selected by the system module, including its Meson tests.
  upower = imageProbe.config.services.upower.package;
  power-defaults = import ./power-defaults.nix { inherit pkgs nixpkgs makeSystem; };
  power-modes = import ./power-modes.nix { inherit pkgs nixpkgs makeSystem; };
  cec = import ./cec.nix { inherit pkgs nixpkgs makeSystem; };
  control = import ./control.nix { inherit pkgs nixpkgs makeSystem; };
  sep-luks = import ./sep-luks.nix { inherit pkgs nixpkgs makeSystem; };
  secure-boot = import ./secure-boot.nix { inherit pkgs nixpkgs makeSystem; };
  ane-packaging = import ./ane-packaging.nix { inherit pkgs nixpkgs system overlays; };
  touchid-pam = import ./touchid-pam.nix { inherit pkgs nixpkgs self; };
  fex-overlay-upgrade = import ./fex-overlay-upgrade.nix { inherit pkgs; };
  flatpak-sandbox = import ./flatpak-sandbox.nix { inherit pkgs; };
  flathub-remote = import ./flathub-remote.nix { inherit pkgs nixpkgs makeSystem; };
  fedora-parity = import ./fedora-parity.nix { inherit pkgs nixpkgs self; };
  gnome-topbar-schema = import ./gnome-topbar-schema.nix { inherit pkgs; };
  sep-kernel-transition = import ./sep-kernel-transition.nix { inherit pkgs imageProbe; };
  stage2 = imageProbe.config.system.build.auroraStage2;
  stage2-tools = imageProbe.config.system.build.auroraStage2Tools;
  systemd-boot-kernel = import ./systemd-boot-kernel.nix { inherit pkgs imageProbe; };
  stage2-trial = import ./stage2-trial.nix { inherit pkgs nixpkgs self imageProbe; };
  userpages = import ./userpages.nix { inherit pkgs nixpkgs self; };
  plymouth-initrd = import ./plymouth-initrd.nix { inherit pkgs makeSystem; };
  firstboot-image = import ./firstboot-image.nix { inherit pkgs nixpkgs self imageProbe; };
  firstboot-rekey = import ./firstboot-rekey.nix { inherit pkgs imageProbe self; };
  sep-lifecycle = import ./sep-lifecycle.nix { inherit pkgs; };
  aurora-stub-tools = import ./aurora-stub-tools.nix { inherit pkgs self; };
  peripheral-firmware = import ./peripheral-firmware.nix { inherit pkgs nixpkgs self; };
  profiles = import ./profiles.nix { inherit pkgs nixpkgs self; };
  hardware-module = import ./hardware-module.nix { inherit self nixpkgs pkgs system; };
  module-composition = import ./module-composition.nix { inherit pkgs nixpkgs makeSystem; };
  package-overrides = import ./package-overrides.nix { inherit pkgs; };
  desktop-cache = import ./desktop-cache.nix { inherit pkgs self system; };
  kernel-overrides = import ./kernel-overrides.nix { inherit pkgs; };
  bootloader-overrides = import ./bootloader-overrides.nix { inherit pkgs; };
  grub-install-script = import ./grub-install-script.nix { inherit pkgs nixpkgs self; };
}
