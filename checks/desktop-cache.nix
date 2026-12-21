{ pkgs, self, system }:
let
  # Everything the desktop profiles build themselves must be the exported
  # (and so cached) derivation. A difference here means every image build and
  # every installed system compiles the package from source.
  inherit (pkgs) lib;
  exported = self.packages.${system};
  systems = self.nixosConfigurations;
  # A package counts when its derivation differs from plain nixpkgs, whose
  # builds cache.nixos.org already serves.
  stock = import pkgs.path { inherit system; };
  installed = desktop: systems."aurora-${desktop}".config.environment.systemPackages;
  # Some scope entries refuse to evaluate (insecure or unsupported packages).
  path = drv: let result = builtins.tryEval (drv.drvPath or null); in
    if result.success then result.value else null;
  kdeInstalled = map path (installed "kde");
  kde = systems.aurora-kde.pkgs.kdePackages;
  missing = builtins.filter
    (name: let current = path (kde.${name} or null); in
      current != null
      && builtins.elem current kdeInstalled
      && current != path (stock.kdePackages.${name} or null)
      && current != path (exported.kde-desktop.packages.${name} or null)) (builtins.attrNames kde);
  gnome = systems.aurora-gnome.pkgs;
  gnomeMissing = builtins.filter
    (name: path gnome.${name} != path (exported.${name} or null))
    [ "gnome-control-center" "gnome-settings-daemon" "gnome-shell" "mutter" ];
  networkmanager = systems.aurora-kde.config.networking.networkmanager.package;
in
assert lib.assertMsg (path networkmanager == path exported.networkmanager)
  "export the installed NetworkManager in flake.nix so the cache covers it";
assert lib.assertMsg (missing == [ ])
  "add these installed KDE packages to kde-desktop in flake.nix so the cache covers them: ${toString missing}";
assert lib.assertMsg (gnomeMissing == [ ])
  "export the installed GNOME builds in flake.nix so the cache covers them: ${toString gnomeMissing}";
pkgs.runCommand "aurora-desktop-cache" { } "touch $out"
