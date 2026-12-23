{ pkgs, nixpkgs, makeSystem }:
let
  inherit (nixpkgs) lib;
  systems = map (desktop: (makeSystem desktop).config) [ "kde" "gnome" "minimal" ];
  kde = builtins.head systems;
  off = ((makeSystem "kde").extendModules {
    modules = [ { aurora.control.enable = false; } ];
  }).config;
  package = pkgs.aurora-control;
in assert lib.assertMsg (lib.all (c: lib.elem package c.environment.systemPackages
       && lib.elem package c.systemd.packages
       && c.systemd.services.aurora-control-restore.wantedBy == [ "multi-user.target" ]) systems)
     "aurora-control and its restore unit must be on in all profiles";
   assert lib.assertMsg (!(lib.elem package off.environment.systemPackages)
       && !(off.systemd.services ? aurora-control-restore))
     "aurora.control.enable = false must remove aurora-control";
   pkgs.runCommand "aurora-control-check" { } ''
     units=${kde.environment.etc."systemd/system".source}
     helper=${package}/libexec/aurora/aurora-control-helper
     test -x "$helper"
     # The command, the polkit action and the units name the same program.
     grep -Fx "HELPER = '$helper'" ${package}/bin/aurora-control
     grep -F ">$helper<" ${package}/share/polkit-1/actions/org.aurorasilicon.control.policy
     grep -Fx "ExecStart=$helper restore" "$units/aurora-control-restore.service"
     test -e "$units/multi-user.target.wants/aurora-control-restore.service"
     # A saved choice is applied after everything else that sets the notch.
     last=$(ls "$units/plasmalogin.service.d" | LC_ALL=C sort | tail -n 1)
     test "$last" = zz-aurora-control.conf
     grep -Fx "ExecStartPre=-+$helper restore" "$units/plasmalogin.service.d/$last"
     touch $out
   ''
