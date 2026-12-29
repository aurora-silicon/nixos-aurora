"""The PipeWire daemon carries the patches Fedora and ALARM carry."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCHES = [
    '1000-module-raop-match-an-RTSP-reply-without-CSeq-to-the-.patch',
    '1001-module-raop-sink-say-why-a-receiver-session-was-drop.patch',
    '1002-module-raop-sink-default-sess.latency.msec-to-whole-.patch',
    '1003-module-raop-discover-reload-a-sink-that-unloaded-its.patch',
    '1004-module-raop-sink-give-up-on-a-session-that-never-rea.patch',
    '1005-filter-graph-follow-plugin-latency-after-activation.patch',
    '1006-filter-graph-keep-the-software-volume-at-unity-on-ev.patch',
    '1007-alsa-back-off-a-refused-snd_pcm_start-and-rate-limit.patch',
    '1008-alsa-a-start-on-a-suspended-PCM-is-expected-not-an-error.patch',
    '1009-alsa-put-the-ELD-product-name-on-HDMI-DP-nodes.patch',
    '1010-alsa-prepare-a-stream-again-after-its-start-failed.patch',
    '1011-alsa-announce-an-HDMI-DP-node-again-when-its-monitor.patch',
    '1012-alsa-use-the-ELD-product-name-as-the-HDMI-DP-node-an.patch',
    '1013-impl-node-don-t-update-the-driver-pending-state.patch',
    '1014-impl-node-remove-pending-from-peers-of-inactive-node.patch',
    '1015-filter-graph-let-a-volume-control-carry-the-mute-sof.patch',
    '1016-impl-node-preserve-async-slot-parity-on-driver-change.patch',
    '1018-gst-report-incompatible-source-caps.patch',
    '1019-module-rtp-fix-the-sender-timestamp-alignment.patch',
    '1020-module-raop-discover-keep-a-sink-while-any-mDNS-entr.patch',
    '1021-module-raop-back-off-from-a-receiver-that-refuses-th.patch',
    '1022-module-raop-sink-always-start-the-session-of-a-running-s.patch',
    '1023-module-raop-discover-look-a-receiver-up-again-when-it.patch',
    '1024-module-raop-sink-end-sessions-the-receiver-does-not-e.patch',
]


class PipeWireTests(unittest.TestCase):
    def test_overlay_applies_every_patch_in_order(self):
        overlay = (ROOT / 'overlay.nix').read_text()
        block = re.search(r'^  aurora-pipewire = prev\.pipewire\.overrideAttrs \(old: \{\n(.*?)^  \}\);',
                          overlay, re.M | re.S)
        self.assertIsNotNone(block)
        listed = re.findall(r'\./patches/pipewire/(\S+\.patch)', block[1])
        self.assertEqual(listed, PATCHES)
        self.assertEqual(sorted(p.name for p in (ROOT / 'patches/pipewire').glob('*.patch')), PATCHES)
        self.assertIn('(old.patches or [ ]) ++ map stableFile [', block[1])
        self.assertIn('doCheck = true;', block[1])
        # Shell needs the fixed GStreamer plugin even when the daemon is patched.
        self.assertRegex(overlay, r'gnome-shell = \(prev\.gnome-shell\.override \{\s+pipewire = final\.aurora-pipewire;')
        self.assertNotRegex(overlay, re.compile(r'^  pipewire = ', re.M))

    def test_daemon_uses_it_and_ci_builds_it(self):
        audio = (ROOT / 'modules/audio.nix').read_text()
        self.assertIn('services.pipewire.package = lib.mkDefault pkgs.aurora-pipewire;', audio)
        self.assertNotIn('pipewireFixes = lib.mkOption', audio)
        self.assertIn('lib.mkRemovedOptionModule [ "aurora" "audio" "pipewireFixes" ]', audio)
        flake = (ROOT / 'flake.nix').read_text()
        self.assertIn('pipewire = pkgs.aurora-pipewire;', flake)
        registry = (ROOT / 'checks/default.nix').read_text()
        self.assertIn('fedora-parity = import ./fedora-parity.nix', registry)
        parity = (ROOT / 'checks/fedora-parity.nix').read_text()
        self.assertIn('-1006-filter-graph-keep-the-software-volume-at-unity-on-ev.patch', parity)
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        built = workflow.split('scripts/flake-check', 1)[1].split('- name:', 1)[0]
        self.assertIn('fedora-parity', built.split())


if __name__ == '__main__':
    unittest.main()
