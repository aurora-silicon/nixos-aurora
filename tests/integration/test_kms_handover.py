"""Evaluate the splash and GPU ordering without fetching a nixpkgs closure."""
from graphlib import TopologicalSorter
import json
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]


class HandoverTests(unittest.TestCase):
    def test_card_wait_precedes_pivot_and_preserves_greeter_ordering(self):
        # Keep the payload of writeShellScript so the test exercises the
        # actual ExecStart selected by the module. Evaluate only these units.
        expr = """
          let
            args = {
              config.boot.plymouth.enable = true;
              config.boot.initrd.systemd.package = "/systemd";
              config.services.displayManager.plasma-login-manager.enable = true;
              lib.mkIf = enabled: value: if enabled then value else {};
              pkgs.coreutils = "/coreutils";
              pkgs.writeShellScript = name: text: text;
            };
            splash = import ./modules/boot-splash.nix args;
            gpu = (import ./modules/gpu-ready.nix args).systemd.services;
          in {
            initrd = { inherit (splash.boot.initrd.systemd.services) aurora-early-kms aurora-kms-handover; };
            inherit (gpu.aurora-gpu-ready) before;
            inherit (gpu.plasmalogin) wants;
            after = gpu.plasmalogin.after ++ splash.systemd.services.plasmalogin.after;
            inherit (splash.systemd.services.plasmalogin) conflicts;
          }
        """
        units = json.loads(subprocess.check_output(
            ['nix', 'eval', '--impure', '--json', '--expr', expr], cwd=ROOT))
        handover = units['initrd']['aurora-kms-handover']
        self.assertEqual(handover['serviceConfig']['ExecStart'],
                         (ROOT / 'modules/aurora-early-kms-wait.sh').read_text())
        self.assertEqual(handover['wantedBy'], ['initrd.target'])
        self.assertIn('plymouth-start.service', handover['after'])
        self.assertIn('initrd-root-fs.target', handover['after'])
        self.assertIn('aurora-early-kms.service', handover['after'])
        self.assertIn('initrd-cleanup.service', handover['before'])
        self.assertIn('initrd-switch-root.target', handover['before'])
        graph = TopologicalSorter()
        for name, unit in units['initrd'].items():
            graph.add(name + '.service', *unit.get('after', []))
            for successor in unit.get('before', []):
                graph.add(successor, name + '.service')
        graph.prepare()  # raises CycleError on contradictory ordering
        self.assertIn('plasmalogin.service', units['before'])
        self.assertIn('aurora-gpu-ready.service', units['wants'])
        self.assertIn('aurora-gpu-ready.service', units['after'])
        self.assertIn('plymouth-quit.service', units['conflicts'])
        self.assertNotIn('plymouth-quit-wait.service', units['after'])
