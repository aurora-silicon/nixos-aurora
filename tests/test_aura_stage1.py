import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AuraStage1Tests(unittest.TestCase):
    def test_canonical_stage1_release_is_vendored_and_verified(self):
        pins = json.loads((ROOT / 'sources.json').read_text())['aura']
        release = pins['extra_sources']['aura-stage1-release']
        self.assertEqual(release['release_tag'], 'v1.0.0b21')
        self.assertEqual(release['archive_file'], 'aura-1.0.0b21-stage1.zip')
        self.assertEqual(release['sha256'], '061176f2985d3253ee1c4bd580d99a23840e18553e18ed865667f37293b31930')
        self.assertEqual(release['nix_hash'], 'sha256-BhF28phdMlPuHEvVgNmaI4QOGFU+GO2GVmfzcpOzGTA=')

        overlay = (ROOT / 'overlay.nix').read_text()
        self.assertIn('stage1ReleasePin = pins.aura.extra_sources.aura-stage1-release;', overlay)
        self.assertIn('stage1ReleaseZip = final.fetchurl {', overlay)

        recipe = (ROOT / 'pkgs/aura.nix').read_text()
        self.assertIn('python3 -m zipfile -e ${stage1ReleaseZip} "$NIX_BUILD_TOP/stage1-release"', recipe)
        self.assertIn('sha256sum -c -', recipe)
        for member, name in (('aura.bin', 'aura-raw.bin'), ('aura.macho', 'aura.macho'), ('aura-boot.macho', 'aura-boot.macho')):
            with self.subTest(name=name):
                self.assertEqual(release['files'][name]['member'], member)
                self.assertIn(f'cp "$NIX_BUILD_TOP/stage1-release/{member}" stage1/{name}', recipe)
                self.assertIn(f'"${{stage1ReleasePin.files."{name}".sha256}}" "$out/share/aura/stage1/{name}"', recipe)
        self.assertIn('SECBOOT=audit SECBOOT_FLAVOUR=secure', recipe)
        self.assertIn('buildFlags = [ "ESP_STAGE2=1" ];', recipe)

    def test_canonical_stage2_release_is_vendored_and_verified(self):
        pin = json.loads((ROOT / 'sources.json').read_text())['aura']
        release = pin['extra_sources']['aura-stage2-release']
        # The Stage 2 release and the source pin name one commit, so a pin bump
        # without a matching release fails here.
        self.assertEqual(release['commit'], pin['commit'])
        self.assertEqual(release['source_url'], 'https://github.com/aurora-silicon/aura/releases/download/'
                         f"{release['release_tag']}/{release['archive_file']}")
        self.assertEqual(release['files']['aura.bin']['member'], 'aura.bin')
        overlay = (ROOT / 'overlay.nix').read_text()
        self.assertIn('stage2ReleasePin = pins.aura.extra_sources.aura-stage2-release;', overlay)
        self.assertIn('stage2ReleaseZip = final.fetchurl {', overlay)
        recipe = (ROOT / 'pkgs/aura.nix').read_text()
        install = recipe.split('installPhase = \'\'', 1)[1]
        self.assertIn('python3 -m zipfile -e ${stage2ReleaseZip} "$NIX_BUILD_TOP/stage2-release"', install)
        self.assertIn('cp "$NIX_BUILD_TOP/stage2-release/aura.bin" $out/lib/m1n1/m1n1.bin', install)
        self.assertIn('"${stage2ReleasePin.files."aura.bin".sha256}" "$out/lib/m1n1/m1n1.bin"', install)
        # Only a custom logo ships the source-built Stage 2.
        self.assertIn("${if customLogo then ''\n      cp build/aura.bin $out/lib/m1n1/m1n1.bin", install)

    def test_stage1_hash_check_rejects_mismatch_and_accepts_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage1_dir = Path(tmp) / 'share/aura/stage1'
            stage1_dir.mkdir(parents=True)
            manifest_lines = []
            for name, payload in (('aura-raw.bin', b'raw'), ('aura.macho', b'macho'), ('aura-boot.macho', b'boot')):
                p = stage1_dir / name
                p.write_bytes(payload)
                manifest_lines.append(f'{hashlib.sha256(payload).hexdigest()}  {p}\n')
            manifest = ''.join(manifest_lines)
            ok = subprocess.run(['sha256sum', '-c', '-'], input=manifest, text=True, capture_output=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            (stage1_dir / 'aura.macho').write_bytes(b'rebuilt-mismatch')
            bad = subprocess.run(['sha256sum', '-c', '-'], input=manifest, text=True, capture_output=True)
            self.assertNotEqual(bad.returncode, 0)


if __name__ == '__main__':
    unittest.main()
