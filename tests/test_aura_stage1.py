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
        self.assertEqual(release['release_tag'], 'v1.0.0b23')
        self.assertEqual(release['archive_file'], 'aura-1.0.0b23-stage1.zip')
        self.assertEqual(release['sha256'], '90902aa61de9605018638f7d6c4b18e8e8f1afc72775f70621278c319962a2e4')
        self.assertEqual(release['nix_hash'], 'sha256-kJAqph3pYFAYY499bEsY6Ojxr8cndfcGISeMMZliouQ=')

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
