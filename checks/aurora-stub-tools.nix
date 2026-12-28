# Exercise the real nixosModules.hardware default wiring for aurora-stub-tools,
# normalized 0444 store trust keys, /etc/aurora/channel, the deferrable login
# upgrade offer, and the guarded aurora-stub-finish.service unit in a booted
# NixOS VM (no Apple hardware, APFS partition, or network access).
{ pkgs, self }:
pkgs.testers.runNixOSTest {
  name = "aurora-stub-tools-vm";
  requiredFeatures.kvm = false;
  node.pkgsReadOnly = false;
  nodes.machine = _: {
    imports = [ self.nixosModules.hardware ];
    # Keep aurora.hardware.platform.enable at its real default (true) while
    # disabling Apple-Silicon-only kernel/GPU/audio/ESP firmware pieces in QEMU.
    aurora.hardware = {
      kernel.enable = false;
      graphics.enable = false;
      audio.enable = false;
      firmware.enable = false;
      substituter.enable = false;
    };
  };
  testScript = builtins.readFile ./aurora-stub-tools.py;
}
