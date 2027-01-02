{ pkgs, makeSystem }:
let
  kde = makeSystem "kde";
  enabled = { services.aurora-memory-pager.enable = true; };
  pager = (kde.extendModules { modules = [ enabled ]; }).config;
  withDisk = (kde.extendModules {
    modules = [ enabled { swapDevices = [ { device = "/dev/disk/by-label/swap"; } ]; } ];
  }).config;
  conflicting = (kde.extendModules {
    modules = [ enabled { zramSwap.enable = true; } ];
  }).config;
  package = pkgs.aurora-memory-pager;
  service = pager.systemd.services.aurora-pagerd;
in
assert kde.config.zramSwap.enable && !(kde.config.systemd.services ? aurora-pagerd);
assert !(kde.config.environment.etc ? "systemd/zram-generator.conf.d/90-aurora-pagerd.conf");
assert !pager.zramSwap.enable && !withDisk.zramSwap.enable;
assert (builtins.head withDisk.swapDevices).device == "/dev/disk/by-label/swap";
assert builtins.any (a: !a.assertion && pkgs.lib.hasInfix "services.aurora-memory-pager" a.message)
  conflicting.assertions;
assert service.wantedBy == [ "multi-user.target" ];
assert builtins.elem package pager.systemd.packages;
assert builtins.elem package pager.environment.systemPackages;
assert pager.environment.etc."aurora/pager.conf".source == "${package}/etc/aurora/pager.conf";
pkgs.runCommand "aurora-memory-pager-check" { } ''
  unit=${package}/lib/systemd/system/aurora-pagerd.service
  test -x ${package}/bin/aurora-pagerd
  grep -Fx 'ExecStart=${package}/bin/aurora-pagerd daemon' "$unit"
  grep -F 'modprobe@apple_wkdm.service' "$unit.d/20-modules.conf"
  grep -Fx 'encrypt_unencrypted = require' ${package}/etc/aurora/pager.conf
  grep -Fx 'zram-size = 0' ${pager.environment.etc."systemd/zram-generator.conf.d/90-aurora-pagerd.conf".source}
  touch "$out"
''
