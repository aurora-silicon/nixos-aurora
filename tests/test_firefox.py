"""Firefox: nixpkgs' Firefox with the RDD V4L2 Request patch."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches' / 'firefox-rdd-v4l2-request.patch'


class FirefoxTests(unittest.TestCase):
    def test_overlay_patches_the_unwrapped_browser_that_programs_firefox_wraps(self):
        overlay = (ROOT / 'overlay.nix').read_text()
        self.assertRegex(overlay, r'firefox-unwrapped =\n'
                                  r'\s+\(prev\.firefox-unwrapped\.override \{\n'
                                  r'\s+enablePGO = false;\n'
                                  r'\s+enableLTO = false;\n'
                                  r'\s+\}\)\.overrideAttrs \(old: \{\n'
                                  r'\s+patches = \(old\.patches or \[ \]\) \+\+ \[\n'
                                  r'\s+\(stableFile \./patches/firefox-rdd-v4l2-request\.patch\)\n'
                                  r'\s+\(stableFile \./patches/firefox-v4l2m2m-hw-encode\.patch\)\n'
                                  r'\s+\];')
        aurora_mod = (ROOT / 'modules' / 'aurora.nix').read_text()
        self.assertIn('programs.firefox.enable', aurora_mod)
        self.assertIn('programs.firefox.preferences."media.use-remote-encoder.video.platform" = lib.mkDefault true;', aurora_mod)

    def test_gnome_uses_firefox_instead_of_epiphany(self):
        aurora_mod = (ROOT / 'modules' / 'aurora.nix').read_text()
        self.assertIn('environment.gnome.excludePackages', aurora_mod)
        self.assertIn('pkgs.epiphany', aurora_mod)
        self.assertIn("favorite-apps=['firefox.desktop', 'org.gnome.Calendar.desktop', 'org.gnome.Nautilus.desktop', 'org.gnome.Software.desktop', 'org.gnome.TextEditor.desktop', 'org.gnome.Calculator.desktop']", aurora_mod)
        self.assertIn('xdg.mime.defaultApplications', aurora_mod)
        for mime in ('text/html', 'x-scheme-handler/http', 'x-scheme-handler/https'):
            self.assertIn(f'"{mime}" = lib.mkDefault "firefox.desktop";', aurora_mod)

    def test_ci_builds_and_caches_it(self):
        self.assertRegex((ROOT / 'flake.nix').read_text(), r'(?m)^\s+firefox = pkgs\.firefox-unwrapped;$')
        self.assertIn("'firefox': []", (ROOT / 'scripts' / 'prefetch-sources.py').read_text())
        self.assertIn("matrix.package == 'firefox' && 355", (ROOT / '.github/workflows/checks.yml').read_text())

    def test_seccomp_admits_exactly_four_media_ioctls(self):
        patch = PATCH.read_text()
        added = ''.join(line[1:] for line in patch.splitlines(True)
                        if line.startswith('+') and not line.startswith('+++'))
        rule = re.search(r'\.ElseIf\(AnyOf\((.*?)\),\s*Allow\(\)\)', added, re.S)
        self.assertEqual(re.findall(r'request == (\w+)', rule[1]),
                         ['MEDIA_IOC_G_TOPOLOGY', 'MEDIA_IOC_REQUEST_ALLOC',
                          'MEDIA_REQUEST_IOC_QUEUE', 'MEDIA_REQUEST_IOC_REINIT'])
        self.assertIn('aM2mDevices.Contains(', patch)

    def test_rdd_allows_sysinfo_for_mesa(self):
        self.assertIn('+      case __NR_sysinfo:\n+        return Allow();\n', PATCH.read_text())


    def test_v4l2m2m_hw_encode_probes_and_configures_nv12(self):
        patch = (ROOT / 'patches' / 'firefox-v4l2m2m-hw-encode.patch').read_text()
        self.assertIn('HasV4L2M2MEncoder(AV_CODEC_ID_H264)', patch)
        self.assertIn('HasV4L2M2MEncoder(AV_CODEC_ID_HEVC)', patch)
        self.assertIn('"h264_v4l2m2m"', patch)
        self.assertIn('"hevc_v4l2m2m"', patch)
        self.assertIn('V4L2_PIX_FMT_NV12', patch)
        self.assertIn('isV4L2M2M ? ffmpeg::FFMPEG_PIX_FMT_NV12 : ffmpeg::FFMPEG_PIX_FMT_YUV420P', patch)

if __name__ == '__main__':
    unittest.main()
