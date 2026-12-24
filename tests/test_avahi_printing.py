"""Desktop images enable Avahi and NSS mDNS4 alongside CUPS for driverless printing."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DesktopPrintingAvahiTests(unittest.TestCase):
    def test_desktop_enables_avahi_mdns_alongside_printing(self):
        aurora_mod = (ROOT / 'modules' / 'aurora.nix').read_text()
        self.assertIn('services.printing.enable = lib.mkDefault (config.aurora.desktop != "minimal");', aurora_mod)
        self.assertIn('services.avahi = lib.mkIf (config.aurora.desktop != "minimal") {', aurora_mod)
        self.assertIn('nssmdns4 = lib.mkDefault true;', aurora_mod)
        self.assertIn('openFirewall = lib.mkDefault true;', aurora_mod)


if __name__ == '__main__':
    unittest.main()
