# MTE stays off on the M5 (T8142) until it is qualified there. Patch nixpkgs'
# systemd-boot-builder.py so arm64.nomte is added before BootFile.from_entry
# hashes entry contents into the filename (keeping boot-counting entries intact
# across rebuilds). The script is a file of nixpkgs' systemd-boot module, not a
# package, so this disables that module and imports it with the script patched
# (patches/nixpkgs-systemd-boot-t8142-nomte.patch).
{ modulesPath, ... }:
let
  systemdBootModule = import "${modulesPath}/system/boot/loader/systemd-boot/systemd-boot.nix";
  patched = pkgs: src: pkgs.runCommand "nixpkgs-systemd-boot" { preferLocalBuild = true; } ''
    install -m755 -D ${src} $out
    patch $out ${../patches/nixpkgs-systemd-boot-t8142-nomte.patch}
    ${pkgs.lib.getExe pkgs.buildPackages.mypy} \
      --no-implicit-optional \
      --disallow-untyped-calls \
      --disallow-untyped-defs \
      $out
  '';
in
{
  disabledModules = [ "system/boot/loader/systemd-boot/systemd-boot.nix" ];
  imports = [
    ({ pkgs, ... }@args: systemdBootModule (args // {
      pkgs = pkgs // {
        replaceVarsWith = attrs: pkgs.replaceVarsWith (
          if (attrs.name or null) == "systemd-boot"
          then attrs // { src = patched pkgs attrs.src; }
          else attrs
        );
      };
    }))
  ];
}
