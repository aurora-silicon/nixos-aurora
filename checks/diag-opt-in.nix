{ pkgs, nixpkgs, makeSystem }:
let
  inherit (nixpkgs) lib;
  systems = map (desktop: (makeSystem desktop).config) [ "kde" "gnome" "minimal" ];
  off = ((makeSystem "minimal").extendModules {
    modules = [ { aurora.diag.enable = false; } ];
  }).config;
  pkg = (builtins.head systems).aurora.diag.package;
in assert lib.assertMsg (lib.all (c: c.aurora.diag.enable
     && c.aurora.diag.package.pname == "aurora-diag"
     && lib.elem c.aurora.diag.package c.environment.systemPackages) systems)
     "aurora-diag must be installed by default in all profiles";
   assert lib.assertMsg (!off.aurora.diag.enable
     && !(lib.elem pkgs.aurora-diag off.environment.systemPackages))
     "aurora.diag.enable = false must remove aurora-diag";
   pkgs.runCommand "aurora-diag-package-check" { } ''
     p=${pkg}
     test -x $p/bin/aurora-diag
     test -x $p/bin/aurora-help
     test -x $p/bin/aurora-panic-log
     test -f $p/share/aurora-diag/aurora_diag/cli.py
     test -f $p/share/aurora-diag/aurora_diag/macos_baseline.json
     test -f $p/share/applications/org.aurorasilicon.Diag.desktop
     test -f $p/share/licenses/aurora-diag/LICENSE
     touch $out
   ''
