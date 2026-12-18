# Exercise the packaged aurora-stub-tools binaries, normalized 0444 store trust
# keys, /etc/aurora/channel, and the guarded aurora-stub-finish.service unit in
# a booted NixOS VM (no Apple hardware, APFS partition, or network access).
{ pkgs, imageProbe }:
let
  probe = imageProbe.config;
  stubTools = pkgs.aurora-stub-tools;
in pkgs.testers.runNixOSTest {
  name = "aurora-stub-tools-vm";
  requiredFeatures.kvm = false;
  nodes.machine = _: {
    environment.systemPackages = [ stubTools ];
    environment.etc."aurora/channel".text = probe.environment.etc."aurora/channel".text;
    systemd.packages = [ stubTools ];
    systemd.services.aurora-stub-finish.wantedBy = probe.systemd.services.aurora-stub-finish.wantedBy;
  };
  testScript = builtins.readFile ./aurora-stub-tools.py;
}
