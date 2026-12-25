"""Opt-in aurora-attestation-client and aurora-attestation-verifier Nix packages."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLIENT_NIX = (ROOT / 'attestation-client.nix').read_text()
VERIFIER_NIX = (ROOT / 'attestation-verifier.nix').read_text()
OVERLAY = (ROOT / 'overlay.nix').read_text()
FLAKE = (ROOT / 'flake.nix').read_text()


class AttestationPackageTests(unittest.TestCase):
    def test_client_derivation(self):
        self.assertIn('pname = "aurora-attestation-client"', CLIENT_NIX)
        self.assertIn('make install-attestation-client', CLIENT_NIX)
        self.assertIn('mainProgram = "aurora-attest-collect"', CLIENT_NIX)

    def test_verifier_derivation(self):
        self.assertIn('pname = "aurora-attestation-verifier"', VERIFIER_NIX)
        self.assertIn('make install-attestation-stage1', VERIFIER_NIX)
        for dep in ('ps.cbor2', 'ps.cryptography', 'openssl'):
            self.assertIn(dep, VERIFIER_NIX)

    def test_wired_into_overlay_and_flake(self):
        self.assertIn('aurora-attestation-client = final.callPackage ./attestation-client.nix', OVERLAY)
        self.assertIn('aurora-attestation-verifier = final.callPackage ./attestation-verifier.nix', OVERLAY)
        self.assertIn('attestation-client = pkgs.aurora-attestation-client;', FLAKE)
        self.assertIn('attestation-verifier = pkgs.aurora-attestation-verifier;', FLAKE)


if __name__ == '__main__':
    unittest.main()
