import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "speaker-stack/aurora-speaker-stack"


def load_tool():
    loader = importlib.machinery.SourceFileLoader("aurora_speaker_stack", str(TOOL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class SpeakerStackTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_tool()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = self.root / "etc/aurora/speaker-stack.conf"
        # The switch-path tests model a Mac whose legacy speaker DSP is
        # installed; the LegacyDsp tests below exercise the check itself.
        patcher = mock.patch.object(self.mod, "legacy_dsp_ready", return_value=True)
        self.legacy_dsp_ready = patcher.start()
        self.addCleanup(patcher.stop)
        # Live-mode (root=None) runs never touch the host's /etc/wireplumber.
        self.live_fragment = self.root / "live/usr/share/aurora-audio/legacy-speakers/90-aurora-legacy-speakers.conf"
        self.live_link = self.root / "live/etc/wireplumber/wireplumber.conf.d/90-aurora-legacy-speakers.conf"
        for name, value in (("LEGACY_DSP_FRAGMENT", self.live_fragment), ("LEGACY_DSP_LINK", self.live_link)):
            p = mock.patch.object(self.mod, name, value)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_selection_is_sgv2_without_config(self):
        stack, explicit = self.mod.read_selection(self.cfg)
        self.assertEqual(stack, "sgv2")
        self.assertFalse(explicit)

    def test_write_and_read_selection_roundtrip(self):
        self.mod.write_selection("speakersafetyd", self.cfg)
        self.assertEqual(os.stat(self.cfg).st_mode & 0o777, 0o644)
        self.assertEqual(self.mod.read_selection(self.cfg), ("speakersafetyd", True))

        self.mod.write_selection("sgv2", self.cfg)
        self.assertEqual(self.mod.read_selection(self.cfg), ("sgv2", True))

    def test_invalid_stack_in_config_raises(self):
        self.cfg.parent.mkdir(parents=True, exist_ok=True)
        self.cfg.write_text("stack=bogus\n", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.mod.read_selection(self.cfg)

    def test_select_speakersafetyd_installs_dropin_masks_v2_and_survives_upgrade(self):
        rc = self.mod.main([
            "--config", str(self.cfg),
            "--root", str(self.root),
            "--distro", "fedora",
            "select", "speakersafetyd", "--no-install", "--no-switch",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(self.mod.read_selection(self.cfg), ("speakersafetyd", True))

        etc_sd = self.root / "etc/systemd/system"
        for unit in self.mod.SGV2_SYSTEM_UNITS + ("aurora-speaker-upgrade.service",):
            link = etc_sd / unit
            self.assertTrue(link.is_symlink(), unit)
            self.assertEqual(os.readlink(link), "/dev/null")

        dropin = etc_sd / "speakersafetyd.service.d/50-aurora-speaker-stack.conf"
        self.assertTrue(dropin.is_file())
        self.assertIn("ExecStartPre=+/usr/bin/aurora-speaker-stack interlock-apply", dropin.read_text())

        # Subsequent package upgrade migration MUST respect the user opt-out.
        rc = self.mod.main([
            "--config", str(self.cfg),
            "--root", str(self.root),
            "migrate", "--on-upgrade",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(os.readlink(etc_sd / "speakerguardd-v2.service"), "/dev/null")
        self.assertEqual(os.readlink(etc_sd / "aurora-speaker-upgrade.service"), "/dev/null")
        self.assertFalse((etc_sd / "speakersafetyd.service").exists())
        self.assertTrue(dropin.is_file())

    def test_select_speakersafetyd_install_failure_leaves_v2_and_config_untouched(self):
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(
                 self.mod,
                 "find_speaker_cards",
                 return_value=[{"card": "0", "id": "AppleJ413", "interface_control": "dual"}],
             ), \
             mock.patch.object(
                 self.mod,
                 "install_speakersafetyd",
                 side_effect=RuntimeError("dnf failed (offline)"),
             ), \
             mock.patch.object(self.mod, "mask_units") as mask_mock, \
             mock.patch.object(self.mod, "install_speakersafetyd_dropin") as dropin_mock:
            rc = self.mod.main([
                "--config", str(self.cfg),
                "--distro", "fedora",
                "select", "speakersafetyd",
            ])
        self.assertEqual(rc, 1)
        self.assertFalse(self.cfg.exists())
        mask_mock.assert_not_called()
        dropin_mock.assert_not_called()

    def test_select_speakersafetyd_sgv2_only_kernel_refuses_before_touching_state(self):
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(
                 self.mod,
                 "find_speaker_cards",
                 return_value=[{"card": "0", "id": "AppleJ413", "interface_control": "sgv2-only"}],
             ), \
             mock.patch.object(self.mod, "install_speakersafetyd") as install_mock, \
             mock.patch.object(self.mod, "mask_units") as mask_mock, \
             mock.patch.object(self.mod, "install_speakersafetyd_dropin") as dropin_mock:
            rc = self.mod.main([
                "--config", str(self.cfg),
                "--distro", "fedora",
                "select", "speakersafetyd",
            ])
        self.assertEqual(rc, 1)
        self.assertFalse(self.cfg.exists())
        install_mock.assert_not_called()
        mask_mock.assert_not_called()
        dropin_mock.assert_not_called()

    def test_select_speakersafetyd_interlock_write_failure_rolls_back_v2(self):
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(
                 self.mod,
                 "find_speaker_cards",
                 return_value=[{"card": "0", "id": "AppleJ413", "interface_control": "dual"}],
             ), \
             mock.patch.object(self.mod, "install_speakersafetyd"), \
             mock.patch.object(self.mod, "find_provision_helper", return_value=None), \
             mock.patch.object(self.mod, "switch_kernel_interlock", return_value=False), \
             mock.patch.object(self.mod, "systemd_running", return_value=False), \
             mock.patch.object(self.mod, "mask_units") as mask_mock, \
             mock.patch.object(self.mod, "unmask_and_preset_units") as unmask_mock, \
             mock.patch.object(self.mod, "remove_speakersafetyd_dropin") as rm_dropin_mock, \
             mock.patch.object(self.mod, "install_speakersafetyd_dropin") as add_dropin_mock:
            rc = self.mod.main([
                "--config", str(self.cfg),
                "--distro", "fedora",
                "select", "speakersafetyd",
            ])
        self.assertEqual(rc, 1)
        self.assertFalse(self.cfg.exists())
        add_dropin_mock.assert_not_called()
        rm_dropin_mock.assert_called_once()
        # First call masked v2; rollback masked legacy units and restored v2.
        self.assertEqual(mask_mock.call_count, 2)
        self.assertEqual(mask_mock.call_args_list[1].args[0], self.mod.LEGACY_UNITS)
        unmask_mock.assert_called_once()

    def test_select_speakersafetyd_service_restart_failure_rolls_back_v2(self):
        def fake_run(cmd, check=False):
            if cmd == ["systemctl", "restart", "speakersafetyd.service"]:
                return mock.Mock(returncode=1, stdout="", stderr="Job failed")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(
                 self.mod,
                 "find_speaker_cards",
                 return_value=[{"card": "0", "id": "AppleJ413", "interface_control": "dual"}],
             ), \
             mock.patch.object(self.mod, "install_speakersafetyd"), \
             mock.patch.object(self.mod, "find_provision_helper", return_value=None), \
             mock.patch.object(self.mod, "switch_kernel_interlock", return_value=True), \
             mock.patch.object(self.mod, "systemd_running", return_value=True), \
             mock.patch("shutil.which", return_value="/usr/bin/systemctl"), \
             mock.patch.object(self.mod, "run_cmd", side_effect=fake_run), \
             mock.patch.object(self.mod, "mask_units") as mask_mock, \
             mock.patch.object(self.mod, "unmask_and_preset_units") as unmask_mock, \
             mock.patch.object(self.mod, "install_speakersafetyd_dropin") as add_dropin_mock, \
             mock.patch.object(self.mod, "remove_speakersafetyd_dropin") as rm_dropin_mock:
            rc = self.mod.main([
                "--config", str(self.cfg),
                "--distro", "fedora",
                "select", "speakersafetyd",
            ])
        self.assertEqual(rc, 1)
        self.assertFalse(self.cfg.exists())
        add_dropin_mock.assert_called_once()
        rm_dropin_mock.assert_called_once()
        self.assertEqual(mask_mock.call_args_list[-1].args[0], self.mod.LEGACY_UNITS)
        self.assertEqual(
            unmask_mock.call_args_list[-1].args[0],
            self.mod.SGV2_SYSTEM_UNITS + ("aurora-speaker-upgrade.service",),
        )

    def test_migrate_default_masks_legacy_removes_dropin_and_unmasks_v2(self):
        etc_sd = self.root / "etc/systemd/system"
        etc_sd.mkdir(parents=True, exist_ok=True)
        (etc_sd / "speakerguardd-v2.service").symlink_to("/dev/null")
        self.mod.install_speakersafetyd_dropin(root=self.root)

        rc = self.mod.main([
            "--config", str(self.cfg),
            "--root", str(self.root),
            "migrate", "--on-upgrade",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(os.readlink(etc_sd / "speakersafetyd.service"), "/dev/null")
        self.assertEqual(os.readlink(etc_sd / "speakerguardd.service"), "/dev/null")
        self.assertFalse((etc_sd / "speakerguardd-v2.service").exists())
        self.assertFalse((etc_sd / "speakersafetyd.service.d/50-aurora-speaker-stack.conf").exists())

    def test_select_sgv2_clears_v2_masks_dropin_and_masks_legacy(self):
        self.mod.main([
            "--config", str(self.cfg),
            "--root", str(self.root),
            "--distro", "fedora",
            "select", "speakersafetyd", "--no-install", "--no-switch",
        ])
        rc = self.mod.main([
            "--config", str(self.cfg),
            "--root", str(self.root),
            "--distro", "fedora",
            "select", "sgv2", "--no-switch",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(self.mod.read_selection(self.cfg), ("sgv2", True))
        etc_sd = self.root / "etc/systemd/system"
        self.assertFalse((etc_sd / "speakerguardd-v2.service").exists())
        self.assertFalse((etc_sd / "speakersafetyd.service.d/50-aurora-speaker-stack.conf").exists())
        self.assertEqual(os.readlink(etc_sd / "speakersafetyd.service"), "/dev/null")
        self.assertEqual(os.readlink(etc_sd / "speakerguardd.service"), "/dev/null")

    def test_interlock_apply_fails_closed_unless_opted_out(self):
        # Missing config (default sgv2) -> refuse.
        self.assertEqual(self.mod.main(["--config", str(self.cfg), "interlock-apply"]), 1)
        # Explicit sgv2 -> refuse.
        self.mod.write_selection("sgv2", self.cfg)
        self.assertEqual(self.mod.main(["--config", str(self.cfg), "interlock-apply"]), 1)
        # Explicit speakersafetyd -> fails closed when amixer is missing.
        self.mod.write_selection("speakersafetyd", self.cfg)
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(self.mod.main(["--config", str(self.cfg), "interlock-apply"]), 1)
        # Explicit speakersafetyd -> writes Speaker Volume Unlock via cset name=....
        with mock.patch("shutil.which", return_value="/usr/bin/amixer"), \
             mock.patch.object(
                 self.mod,
                 "find_speaker_cards",
                 return_value=[{"card": "0", "id": "AppleJ413", "interface_control": "dual"}],
             ), mock.patch.object(
                 self.mod,
                 "run_cmd",
                 return_value=mock.Mock(returncode=0, stdout="", stderr=""),
             ) as run_mock:
            self.assertEqual(self.mod.main(["--config", str(self.cfg), "interlock-apply"]), 0)
            run_mock.assert_called_once()
            self.assertEqual(
                run_mock.call_args.args[0],
                ["amixer", "-c", "0", "-q", "cset", "name=Speaker Protection Interface", "Speaker Volume Unlock"],
            )

    def test_find_speaker_cards_uses_cget_for_inactive_controls(self):
        sys_sound = self.root / "sys/class/sound"
        card0 = sys_sound / "card0"
        card0.mkdir(parents=True)
        (card0 / "id").write_text("AppleJ413\n", encoding="utf-8")

        cget_out = (
            "numid=40,iface=MIXER,name='Speaker Protection Interface'\n"
            "  ; type=ENUMERATED,access=rw-----I,values=1,items=2\n"
            "  ; Item #0 'Speaker Volume Unlock'\n"
            "  ; Item #1 'Speaker Protection'\n"
            "  : values=1\n"
        )

        def fake_run(cmd, check=False, env=None):
            self.assertNotIn("controls", cmd)
            if cmd == ["amixer", "-c", "0", "cget", "name=Speaker Protection Interface"]:
                return mock.Mock(returncode=0, stdout=cget_out, stderr="")
            return mock.Mock(returncode=1, stdout="", stderr="amixer: Cannot find the given element from control hw:0\n")

        with mock.patch("shutil.which", return_value="/usr/bin/amixer"), \
             mock.patch.object(self.mod, "run_cmd", side_effect=fake_run):
            cards = self.mod.find_speaker_cards(sys_sound, strict=True)
        self.assertEqual(
            cards,
            [{"card": "0", "id": "AppleJ413", "interface_control": "dual", "interface_value": "Speaker Protection"}],
        )

    def test_select_speakersafetyd_deactivates_v2_graph(self):
        calls = []

        def fake_run(cmd, check=False, env=None):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(
                 self.mod,
                 "find_speaker_cards",
                 return_value=[{"card": "0", "id": "AppleJ413", "interface_control": "dual"}],
             ), \
             mock.patch.object(self.mod, "install_speakersafetyd"), \
             mock.patch.object(self.mod, "find_provision_helper", return_value="/usr/libexec/speakerguardd-v2/speakerguardd-provision"), \
             mock.patch.object(self.mod, "switch_kernel_interlock", return_value=True), \
             mock.patch.object(self.mod, "systemd_running", return_value=True), \
             mock.patch("shutil.which", return_value="/usr/bin/systemctl"), \
             mock.patch.object(self.mod, "run_cmd", side_effect=fake_run), \
             mock.patch.object(self.mod, "mask_units"), \
             mock.patch.object(self.mod, "unmask_and_preset_units"), \
             mock.patch.object(self.mod, "install_speakersafetyd_dropin"):
            rc = self.mod.main([
                "--config", str(self.cfg),
                "--distro", "fedora",
                "select", "speakersafetyd",
            ])
        self.assertEqual(rc, 0)
        self.assertIn(
            ["/usr/libexec/speakerguardd-v2/speakerguardd-provision", "deactivate", "--graph-unit", "speakerguardd-v2-graph.service"],
            calls,
        )

    def test_nixos_select_writes_only_declarative_dropin_not_etc_conf(self):
        rc = self.mod.main([
            "--config", str(self.cfg),
            "--root", str(self.root),
            "--distro", "nixos",
            "select", "speakersafetyd", "--no-switch",
        ])
        self.assertEqual(rc, 0)
        dropin = self.root / "etc/nixos/aurora-speaker-stack.nix"
        self.assertIn('aurora.speakers.stack = "speakersafetyd";', dropin.read_text())
        # NixOS owns /etc/aurora/speaker-stack.conf via environment.etc.
        self.assertFalse(self.cfg.exists())

    def test_nixos_select_rolls_back_dropin_on_rebuild_failure(self):
        dropin = self.root / "etc/nixos/aurora-speaker-stack.nix"
        dropin.parent.mkdir(parents=True, exist_ok=True)
        prior = '{ ... }: {\n  aurora.speakers.stack = "sgv2";\n}\n'
        dropin.write_text(prior, encoding="utf-8")

        orig_is_file = Path.is_file

        def fake_is_file(path_obj):
            if str(path_obj) == "/etc/nixos/configuration.nix":
                return True
            return orig_is_file(path_obj)

        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(self.mod, "NIXOS_DROPIN", dropin), \
             mock.patch.object(self.mod, "kernel_supports_stack", return_value=True), \
             mock.patch.object(Path, "is_file", fake_is_file), \
             mock.patch("shutil.which", return_value="/run/current-system/sw/bin/nixos-rebuild"), \
             mock.patch("subprocess.run", return_value=mock.Mock(returncode=1)):
            rc = self.mod.main([
                "--config", str(self.cfg),
                "--distro", "nixos",
                "select", "speakersafetyd",
            ])
        self.assertEqual(rc, 1)
        self.assertEqual(dropin.read_text(encoding="utf-8"), prior)

    def test_status_json_output(self):
        self.mod.write_selection("speakersafetyd", self.cfg)
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf), \
             mock.patch.object(self.mod, "unit_state", return_value={"enabled": "masked", "active": "inactive"}), \
             mock.patch.object(self.mod, "find_speaker_cards", return_value=[]):
            rc = self.mod.main(["--config", str(self.cfg), "--distro", "fedora", "status", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["selected"], "speakersafetyd")
        self.assertTrue(data["explicit_override"])
        self.assertEqual(data["distro"], "fedora")

    def test_switch_kernel_interlock_sgv2_only_refuses_speakersafetyd(self):
        with mock.patch.object(
            self.mod,
            "find_speaker_cards",
            return_value=[{"card": "0", "id": "AppleJ413", "interface_control": "sgv2-only"}],
        ):
            self.assertFalse(self.mod.switch_kernel_interlock("speakersafetyd"))
            self.assertTrue(self.mod.switch_kernel_interlock("sgv2"))


    def test_select_speakersafetyd_missing_legacy_dsp_keeps_v2(self):
        # The legacy speaker graph, FIRs or volume lock are absent: the switch
        # is refused before the interlock, the v2 graph, the units or the
        # saved selection change.
        self.legacy_dsp_ready.return_value = False
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(
                 self.mod,
                 "find_speaker_cards",
                 return_value=[{"card": "0", "id": "AppleJ614", "interface_control": "dual"}],
             ), \
             mock.patch.object(self.mod, "install_speakersafetyd") as install_mock, \
             mock.patch.object(self.mod, "switch_kernel_interlock") as switch_mock, \
             mock.patch.object(self.mod, "find_provision_helper") as helper_mock, \
             mock.patch.object(self.mod, "mask_units") as mask_mock, \
             mock.patch.object(self.mod, "unmask_and_preset_units") as unmask_mock, \
             mock.patch.object(self.mod, "install_speakersafetyd_dropin") as dropin_mock, \
             mock.patch.object(self.mod, "run_cmd") as run_mock:
            rc = self.mod.main([
                "--config", str(self.cfg),
                "--distro", "alarm",
                "select", "speakersafetyd",
            ])
        self.assertEqual(rc, 1)
        install_mock.assert_called_once_with("alarm")
        self.legacy_dsp_ready.assert_called_once()
        self.assertFalse(self.cfg.exists())
        switch_mock.assert_not_called()
        helper_mock.assert_not_called()
        mask_mock.assert_not_called()
        unmask_mock.assert_not_called()
        dropin_mock.assert_not_called()
        run_mock.assert_not_called()

    def test_select_speakersafetyd_missing_legacy_dsp_keeps_prior_selection(self):
        self.mod.write_selection("sgv2", self.cfg)
        before = self.cfg.read_bytes()
        self.legacy_dsp_ready.return_value = False
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(self.mod, "find_speaker_cards", return_value=[]), \
             mock.patch.object(self.mod, "install_speakersafetyd"), \
             mock.patch.object(self.mod, "mask_units") as mask_mock:
            rc = self.mod.main(["--config", str(self.cfg), "--distro", "fedora",
                                "select", "speakersafetyd"])
        self.assertEqual(rc, 1)
        self.assertEqual(self.cfg.read_bytes(), before)
        mask_mock.assert_not_called()

    def _nixos_select(self, ready):
        dropin = self.root / "etc/nixos/aurora-speaker-stack.nix"
        dropin.parent.mkdir(parents=True, exist_ok=True)
        dropin.write_text("# before\n", encoding="utf-8")
        self.legacy_dsp_ready.return_value = ready
        real_is_file = Path.is_file
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(self.mod, "NIXOS_DROPIN", dropin), \
             mock.patch.object(self.mod, "find_speaker_cards", return_value=[]), \
             mock.patch.object(Path, "is_file", lambda p: True if str(p) == "/etc/nixos/configuration.nix" else real_is_file(p)), \
             mock.patch.object(self.mod.shutil, "which", return_value="/run/current-system/sw/bin/nixos-rebuild"), \
             mock.patch.object(self.mod.subprocess, "run", return_value=mock.Mock(returncode=0)) as run_mock:
            rc = self.mod.main(["--config", str(self.cfg), "--distro", "nixos", "select", "speakersafetyd"])
        return rc, dropin, run_mock

    def test_nixos_select_checks_the_speaker_dsp_after_the_rebuild(self):
        rc, dropin, run_mock = self._nixos_select(ready=True)
        self.assertEqual(rc, 0)
        self.assertIn('aurora.speakers.stack = "speakersafetyd"', dropin.read_text())
        self.assertEqual(run_mock.call_count, 1)
        self.legacy_dsp_ready.assert_called_once()

    def test_nixos_select_missing_legacy_dsp_restores_and_rebuilds(self):
        rc, dropin, run_mock = self._nixos_select(ready=False)
        self.assertEqual(rc, 1)
        self.assertEqual(dropin.read_text(), "# before\n")
        self.assertEqual([c.args[0] for c in run_mock.call_args_list], [["nixos-rebuild", "switch"]] * 2)

    def test_nixos_flake_hint_names_owner_nix_and_aurora_selector(self):
        dropin = self.root / "etc/nixos/aurora-speaker-stack.nix"
        dropin.parent.mkdir(parents=True, exist_ok=True)
        real_is_file = Path.is_file
        err = io.StringIO()

        def fake_is_file(path_obj):
            if str(path_obj) == "/etc/nixos/configuration.nix":
                return False
            if str(path_obj) == "/etc/nixos/flake.nix":
                return True
            return real_is_file(path_obj)

        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(self.mod, "NIXOS_DROPIN", dropin), \
             mock.patch.object(self.mod, "find_speaker_cards", return_value=[]), \
             mock.patch.object(Path, "is_file", fake_is_file), \
             mock.patch("sys.stderr", err):
            rc = self.mod.main(["--config", str(self.cfg), "--distro", "nixos", "select", "speakersafetyd"])
        self.assertEqual(rc, 0)
        self.assertIn("/etc/nixos/owner.nix", err.getvalue())
        self.assertIn("nixos-rebuild switch --flake /etc/nixos#aurora", err.getvalue())

    def test_interlock_apply_refuses_without_legacy_dsp(self):
        # Boot-time gate: an opted-out install whose speaker DSP is missing
        # (removed later, or selected offline) never releases the interlock.
        self.mod.write_selection("speakersafetyd", self.cfg)
        self.legacy_dsp_ready.return_value = False
        with mock.patch("shutil.which", return_value="/usr/bin/amixer"), \
             mock.patch.object(self.mod, "switch_kernel_interlock") as switch_mock:
            rc = self.mod.main(["--config", str(self.cfg), "interlock-apply"])
        self.assertEqual(rc, 1)
        switch_mock.assert_not_called()


class LegacyDspTests(unittest.TestCase):
    """The legacy speaker DSP chain: filter rule -> graph -> FIRs -> named raw node -> volume lock."""

    CONF = """
monitor.alsa.rules = [
    {
        matches = [ { api.alsa.path = "~hw:AppleJ[0-9][0-9][0-9],1" } ]
        actions = { update-props = { node.name = "alsa_output.platform-sound.RawSpeakers" } }
    }
]
node.software-dsp.rules = [
    # speakers
    {
        matches = [ { api.alsa.path = "hw:AppleJ314,1" } ]
        actions = { create-filter = { filter-path = "/usr/share/asahi-audio/j314/graph.json", hide-parent = true } }
    }
]
wireplumber.components = [
    { name = device/asahi-lock-volume.lua, type = script/lua, provides = custom.asahi }
]
wireplumber.profiles = { main = { custom.asahi = required, node.software-dsp = required } }
"""
    GRAPH = """{
    "filter.graph": { "nodes": [
        { "type": "builtin", "label": "convolver", "name": "convLT",
          "config": { "filename": ["/usr/share/asahi-audio/j314/tweeters-48.wav"], "channel": 0, } },
        { "type": "builtin", "label": "copy", "name": "copy" },
    ] },
    "playback.props": { "target.object": "alsa_output.platform-sound.RawSpeakers" }
}"""

    def setUp(self):
        self.mod = load_tool()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sys = self.root / "sys/class/sound"
        for name in ("pcmC0D0p", "pcmC0D1p", "pcmC0D0c"):
            (self.sys / name).mkdir(parents=True)
        self.card = {"card": "0", "id": "AppleJ314", "interface_control": "dual"}
        self.conf = self.root / "usr/share/wireplumber/wireplumber.conf.d/99-asahi.conf"
        self.graph = self.root / "usr/share/asahi-audio/j314/graph.json"
        self.fir = self.root / "usr/share/asahi-audio/j314/tweeters-48.wav"
        self.lock = self.root / "usr/share/wireplumber/scripts/device/asahi-lock-volume.lua"
        for path, body in ((self.conf, self.CONF), (self.graph, self.GRAPH),
                           (self.fir, "RIFF"), (self.lock, "-- lock")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def problems(self):
        return self.mod.legacy_dsp_problems(self.card, root=self.root, sys_sound=self.sys)

    def test_complete_chain_has_no_problems(self):
        self.assertEqual(self.problems(), [])

    def test_no_speaker_graph_rule(self):
        self.conf.write_text(self.CONF.replace("create-filter", "update-props"), encoding="utf-8")
        self.assertRegex(" ".join(self.problems()), "no WirePlumber rule creates a speaker DSP graph")

    def test_graph_file_missing(self):
        self.graph.unlink()
        self.assertRegex(" ".join(self.problems()), "graph.json is not installed")

    def test_fir_missing(self):
        self.fir.unlink()
        self.assertRegex(" ".join(self.problems()), "needs missing files: .*tweeters-48.wav")

    def test_raw_speaker_node_rule_missing(self):
        self.conf.write_text(self.CONF.replace("RawSpeakers", "Other"), encoding="utf-8")
        self.assertRegex(" ".join(self.problems()), "targets alsa_output.platform-sound.RawSpeakers")

    def test_volume_lock_not_loaded(self):
        self.conf.write_text(self.CONF.replace("device/asahi-lock-volume.lua", "device/other.lua"),
                             encoding="utf-8")
        self.assertRegex(" ".join(self.problems()), "raw speaker volume lock")

    def test_volume_lock_not_required_by_the_profile(self):
        self.conf.write_text(self.CONF.replace("custom.asahi = required", "custom.asahi = disabled"),
                             encoding="utf-8")
        self.assertRegex(" ".join(self.problems()), "raw speaker volume lock")

    def test_volume_lock_profile_in_another_fragment(self):
        self.conf.write_text(self.CONF.replace("custom.asahi = required, ", ""), encoding="utf-8")
        self.assertRegex(" ".join(self.problems()), "raw speaker volume lock")
        (self.conf.parent / "98-profile.conf").write_text(
            "wireplumber.profiles = { main = { custom.asahi = required } }\n", encoding="utf-8")
        self.assertEqual(self.problems(), [])

    def test_software_dsp_not_required_by_the_profile(self):
        self.conf.write_text(self.CONF.replace(", node.software-dsp = required", ""), encoding="utf-8")
        self.assertRegex(" ".join(self.problems()), "does not require node.software-dsp")
        self.conf.write_text(self.CONF.replace("node.software-dsp = required", "node.software-dsp = disabled"),
                             encoding="utf-8")
        self.assertRegex(" ".join(self.problems()), "does not require node.software-dsp")

    def test_volume_lock_script_missing(self):
        self.lock.unlink()
        self.assertRegex(" ".join(self.problems()), "raw speaker volume lock")

    def test_other_board_has_no_graph(self):
        self.card["id"] = "AppleJ614"
        self.assertRegex(" ".join(self.problems()), "no WirePlumber rule creates a speaker DSP graph")

    def test_etc_fragment_overrides_same_named_share_fragment(self):
        etc = self.root / "etc/wireplumber/wireplumber.conf.d/99-asahi.conf"
        etc.parent.mkdir(parents=True)
        etc.write_text("monitor.alsa.rules = []\n", encoding="utf-8")
        self.assertNotEqual(self.problems(), [])

    def test_absolute_link_resolves_under_root_and_dangling_link_is_absent(self):
        frag = self.root / "usr/share/aurora-audio/legacy-speakers/90-aurora-legacy-speakers.conf"
        frag.parent.mkdir(parents=True)
        self.conf.rename(frag)
        link = self.root / "etc/wireplumber/wireplumber.conf.d/90-aurora-legacy-speakers.conf"
        link.parent.mkdir(parents=True)
        link.symlink_to("/usr/share/aurora-audio/legacy-speakers/90-aurora-legacy-speakers.conf")
        self.assertEqual(self.problems(), [])
        frag.unlink()
        self.assertRegex(" ".join(self.problems()), "no WirePlumber rule creates a speaker DSP graph")

    def frag(self, name, text, where="usr/share/wireplumber"):
        path = self.root / where / "wireplumber.conf.d" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_later_override_empties_the_graph_rules(self):
        self.frag("99-zz.conf", "override.node.software-dsp.rules = []\n")
        self.assertRegex(" ".join(self.problems()), "no WirePlumber rule creates a speaker DSP graph")

    def test_later_fragment_appends_rules(self):
        self.frag("99-zz.conf", "node.software-dsp.rules = []\nmonitor.alsa.rules = []\n")
        self.assertEqual(self.problems(), [])

    def test_later_alsa_rule_renames_the_speaker_pcm(self):
        self.frag("99-zz.conf", """monitor.alsa.rules = [
  { matches = [ { api.alsa.path = "hw:AppleJ314,1" } ]
    actions = { update-props = { node.name = "alsa_output.renamed" } } }
]""")
        self.assertRegex(" ".join(self.problems()), "targets alsa_output.platform-sound.RawSpeakers, but the WirePlumber rules name hw:AppleJ314,1 alsa_output.renamed")

    def test_earlier_rename_is_overridden_by_the_last_match(self):
        self.frag("10-aa.conf", """monitor.alsa.rules = [
  { matches = [ { api.alsa.path = "hw:AppleJ314,1" } ]
    actions = { update-props = { node.name = "alsa_output.renamed" } } }
]""")
        self.assertEqual(self.problems(), [])

    def test_rename_that_cannot_be_checked_refuses(self):
        self.frag("99-zz.conf", """monitor.alsa.rules = [
  { matches = [ { api.alsa.path = "hw:AppleJ314,1", media.class = "Audio/Sink" } ]
    actions = { update-props = { node.name = "alsa_output.maybe" } } }
]""")
        self.assertRegex(" ".join(self.problems()), "may rename hw:AppleJ314,1")

    def test_negated_match_does_not_apply(self):
        self.frag("99-zz.conf", """monitor.alsa.rules = [
  { matches = [ { api.alsa.path = "!hw:AppleJ314,1" } ]
    actions = { update-props = { node.name = "alsa_output.other" } } }
]""")
        self.assertEqual(self.problems(), [])

    def test_two_graphs_for_one_pcm_refuse(self):
        self.frag("99-zz.conf", """node.software-dsp.rules = [
  { matches = [ { api.alsa.path = "hw:AppleJ314,1" } ]
    actions = { create-filter = { filter-path = "/usr/share/asahi-audio/j314/other.json" } } }
]""")
        self.assertRegex(" ".join(self.problems()), "more than one speaker DSP graph")

    def test_main_config_is_the_base_of_the_merge(self):
        main = self.root / "usr/share/wireplumber/wireplumber.conf"
        main.write_text("wireplumber.profiles = { main = { node.software-dsp = disabled, custom.asahi = disabled } }\n",
                        encoding="utf-8")
        self.assertEqual(self.problems(), [])  # the fragment's required wins
        self.conf.write_text(self.CONF.replace("wireplumber.profiles = { main = { custom.asahi = required, node.software-dsp = required } }", ""),
                             encoding="utf-8")
        self.assertRegex(" ".join(self.problems()), "does not require node.software-dsp")

    def test_wireplumber_data_dirs_file_lists_the_service_dirs(self):
        # NixOS: the daemon's own XDG_DATA_DIRS (store paths), not /usr/share.
        store = self.root / "nix/store/xyz-wireplumber-configs/share"
        (store / "wireplumber").mkdir(parents=True)
        (self.root / "usr/share/wireplumber").rename(store / "wireplumber" / "x")
        (store / "wireplumber" / "x" / "wireplumber.conf.d").rename(store / "wireplumber" / "wireplumber.conf.d")
        (store / "wireplumber" / "x" / "scripts").rename(store / "wireplumber" / "scripts")
        self.assertRegex(" ".join(self.problems()), "no WirePlumber rule creates")
        listed = self.root / "etc/aurora/wireplumber-data-dirs"
        listed.parent.mkdir(parents=True, exist_ok=True)
        listed.write_text("/nix/store/xyz-wireplumber-configs/share:/nix/store/abc-wireplumber/share\n", encoding="utf-8")
        self.assertEqual(self.problems(), [])

    # Precedence, as native libwireplumber 0.5.19 resolves it: locations
    # apply from the lowest priority to the highest, each in name order, and
    # a same-named fragment in a higher location shadows the lower one.
    def test_higher_location_wins_over_a_later_name(self):
        self.frag("10-local.conf", "wireplumber.profiles = { main = { node.software-dsp = disabled } }\n",
                  where="etc/wireplumber")
        self.assertRegex(" ".join(self.problems()), "does not require node.software-dsp")

    def test_lower_location_cannot_undo_a_higher_one(self):
        self.frag("50-local.conf", "wireplumber.profiles = { main = { node.software-dsp = disabled } }\n",
                  where="etc/wireplumber")
        self.frag("90-pkg.conf", "wireplumber.profiles = { main = { node.software-dsp = required } }\n")
        self.assertRegex(" ".join(self.problems()), "does not require node.software-dsp")

    def test_same_name_in_a_higher_location_shadows_the_whole_file(self):
        self.frag("99-asahi.conf", "wireplumber.profiles = { main = { node.software-dsp = required } }\n",
                  where="etc/wireplumber")
        self.assertRegex(" ".join(self.problems()), "no WirePlumber rule creates a speaker DSP graph")

    def _passwd(self, user="alice", uid=1000):
        home = self.root / "home" / user
        pw = self.root / "etc/passwd"
        pw.parent.mkdir(parents=True, exist_ok=True)
        pw.write_text(f"root:x:0:0::/root:/bin/sh\n{user}:x:{uid}:{uid}::/home/{user}:/bin/sh\n", encoding="utf-8")
        return home

    def test_user_configuration_is_the_highest_location(self):
        self._passwd()
        self.assertEqual(self.problems(), [])
        self.frag("10-mine.conf", "override.node.software-dsp.rules = []\n", where="home/alice/.config/wireplumber")
        self.assertRegex(" ".join(self.problems()), "for alice: no WirePlumber rule creates a speaker DSP graph")

    def test_v2_runtime_links_in_the_user_configuration_are_not_checked(self):
        self._passwd()
        conf_d = self.root / "home/alice/.config/wireplumber/wireplumber.conf.d"
        conf_d.mkdir(parents=True)
        (conf_d / "59-sgv2-raw.conf").symlink_to("/run/speakerguardd-graph/raw/59-sgv2-raw.conf")
        target = self.root / "run/speakerguardd-graph/raw/59-sgv2-raw.conf"
        target.parent.mkdir(parents=True)
        target.write_text("override.node.software-dsp.rules = []\n", encoding="utf-8")
        self.assertEqual(self.problems(), [])

    def sessions(self, *extra):
        system = self.mod.wp_search_dirs(self.root)
        return mock.patch.object(self.mod, "wp_sessions", return_value=[(None, (system, system)), *extra])

    def test_a_session_that_cannot_be_checked_refuses(self):
        with self.sessions(("alice", None)):
            self.assertRegex(" ".join(self.problems()), "cannot check the WirePlumber configuration of alice")

    def test_session_with_its_own_wireplumber_config_dir(self):
        # The reviewers' reproducer: the session's WirePlumber reads only
        # WIREPLUMBER_CONFIG_DIR, where graph creation is off.
        self.frag("10-off.conf", "wireplumber.profiles = { main = { node.software-dsp = disabled } }\n"
                  "override.node.software-dsp.rules = []\n", where="opt/wp")
        env = {"WIREPLUMBER_CONFIG_DIR": "/opt/wp", "XDG_DATA_DIRS": "/usr/share"}
        with self.sessions(("alice", self.mod.wp_dirs_for_env(env, Path("/home/alice")))):
            text = " ".join(self.problems())
        self.assertRegex(text, "for alice: .*does not require node.software-dsp")
        self.assertNotRegex(text, r"card 0 \(AppleJ314\): ")  # the system default is complete

    def test_dangling_higher_link_shadows_nothing(self):
        # The valid lower-priority fragment that turns graphs off still
        # applies (native libwireplumber resolves disabled).
        self.frag("99-zz-off.conf", "wireplumber.profiles = { main = { node.software-dsp = disabled } }\n")
        conf_d = self.root / "etc/wireplumber/wireplumber.conf.d"
        conf_d.mkdir(parents=True)
        (conf_d / "99-zz-off.conf").symlink_to("/usr/share/gone/99-zz-off.conf")
        self.assertRegex(" ".join(self.problems()), "does not require node.software-dsp")

    def test_session_with_xdg_config_dirs(self):
        # The reviewers' reproducer: XDG_CONFIG_DIRS is a WirePlumber location.
        self.frag("10-off.conf", "wireplumber.profiles = { main = { node.software-dsp = disabled } }\n",
                  where="opt/xdg/wireplumber")
        env = {"XDG_CONFIG_DIRS": "/opt/xdg", "HOME": "/home/alice"}
        with self.sessions(("alice", self.mod.wp_dirs_for_env(env, None))):
            self.assertRegex(" ".join(self.problems()), "for alice: .*does not require node.software-dsp")

    def test_default_includes_etc_xdg(self):
        self.frag("10-off.conf", "wireplumber.profiles = { main = { node.software-dsp = disabled } }\n",
                  where="etc/xdg/wireplumber")
        self.assertRegex(" ".join(self.problems()), "does not require node.software-dsp")

    def test_wp_dirs_for_env(self):
        conf, data = self.mod.wp_dirs_for_env({"XDG_DATA_DIRS": "/nix/a/share:/nix/b/share"}, Path("/home/alice"))
        self.assertEqual(conf[:5], [Path("/home/alice/.config/wireplumber"), Path("/etc/xdg/wireplumber"),
                                    Path("/etc/wireplumber"), Path("/nix/a/share/wireplumber"),
                                    Path("/nix/b/share/wireplumber")])
        self.assertEqual(data[:3], [Path("/home/alice/.local/share/wireplumber"),
                                    Path("/nix/a/share/wireplumber"), Path("/nix/b/share/wireplumber")])
        conf, _ = self.mod.wp_dirs_for_env({"XDG_CONFIG_DIRS": "/x:/y", "XDG_CONFIG_HOME": "/c"}, None)
        self.assertEqual(conf[:4], [Path("/c/wireplumber"), Path("/x/wireplumber"), Path("/y/wireplumber"),
                                    Path("/etc/wireplumber")])
        conf, data = self.mod.wp_dirs_for_env({"WIREPLUMBER_CONFIG_DIR": "/opt/a:/opt/b",
                                               "WIREPLUMBER_DATA_DIR": "/opt/d"}, None)
        self.assertEqual((conf, data), ([Path("/opt/a"), Path("/opt/b")], [Path("/opt/d")]))

    def _live_sessions(self, run_cmd, processes):
        pw = [mock.Mock(pw_name="alice", pw_uid=1000, pw_dir="/home/alice"),
              mock.Mock(pw_name="pipewire", pw_uid=976, pw_dir="/var/lib/pipewire")]
        with mock.patch.object(self.mod, "run_cmd", side_effect=run_cmd), \
             mock.patch.object(self.mod.shutil, "which", return_value="/usr/bin/loginctl"), \
             mock.patch.object(self.mod, "_wireplumber_processes", return_value=processes), \
             mock.patch.object(self.mod, "_system_env", return_value={}), \
             mock.patch.object(self.mod, "_regular_users", return_value=[("alice", 1000, Path("/home/alice"))]), \
             mock.patch("pwd.getpwall", return_value=pw):
            return dict(self.mod.wp_sessions(None))

    @staticmethod
    def _run(manager_rc=0, manager_env="HOME=/home/alice\nXDG_CONFIG_HOME=/srv/alice-cfg\n", login_rc=0):
        def run_cmd(cmd, *a, **k):
            if cmd[:2] == ["loginctl", "list-users"]:
                return mock.Mock(returncode=login_rc, stdout="1000 alice no active\n", stderr="")
            if cmd[:3] == ["systemctl", "--user", "-M"]:
                return mock.Mock(returncode=manager_rc, stdout=manager_env, stderr="")
            return mock.Mock(returncode=1, stdout="", stderr="")
        return run_cmd

    def test_running_wireplumber_of_a_session(self):
        got = self._live_sessions(self._run(), [(41, 1000, {"WIREPLUMBER_CONFIG_DIR": "/opt/wp"})])
        self.assertEqual(got["alice (wireplumber pid 41)"][0], [Path("/opt/wp")])
        self.assertNotIn("alice", got)  # its running daemon is what counts

    def test_two_wireplumbers_of_one_user_are_both_checked(self):
        # The reviewers' reproducer: a second daemon of the same user.
        got = self._live_sessions(self._run(), [(41, 1000, {"WIREPLUMBER_CONFIG_DIR": "/opt/a"}),
                                                 (42, 1000, {"WIREPLUMBER_CONFIG_DIR": "/opt/b"})])
        self.assertEqual(got["alice (wireplumber pid 41)"][0], [Path("/opt/a")])
        self.assertEqual(got["alice (wireplumber pid 42)"][0], [Path("/opt/b")])
        self.frag("10-off.conf", "wireplumber.profiles = { main = { node.software-dsp = disabled } }\n",
                  where="opt/b")
        system = self.mod.wp_search_dirs(self.root)
        with self.sessions(("alice (wireplumber pid 41)", system and ([Path("/usr/share/wireplumber")], [Path("/usr/share/wireplumber")])),
                           ("alice (wireplumber pid 42)", ([Path("/opt/b"), Path("/usr/share/wireplumber")], [Path("/usr/share/wireplumber")]))):
            text = " ".join(self.problems())
        self.assertRegex(text, r"for alice \(wireplumber pid 42\): .*does not require node.software-dsp")
        self.assertNotRegex(text, r"pid 41\)")

    def test_running_system_wide_wireplumber(self):
        got = self._live_sessions(self._run(), [(77, 976, {"XDG_CONFIG_DIRS": "/etc/pw-xdg", "HOME": "/var/lib/pipewire"})])
        self.assertEqual(got["pipewire (wireplumber pid 77)"][0][:2],
                         [Path("/var/lib/pipewire/.config/wireplumber"), Path("/etc/pw-xdg/wireplumber")])

    def test_logged_in_session_from_its_service_manager(self):
        got = self._live_sessions(self._run(), [])
        self.assertEqual(got["alice"][0][0], Path("/srv/alice-cfg/wireplumber"))

    def test_sessions_that_cannot_be_read(self):
        self.assertIsNone(self._live_sessions(self._run(manager_rc=1), [])["alice"])
        self.assertIsNone(self._live_sessions(self._run(), [(41, 1000, None)])["alice (wireplumber pid 41)"])
        self.assertIsNone(self._live_sessions(self._run(login_rc=1), [])["logged-in sessions"])

    def test_wireplumber_processes(self):
        proc = self.root / "proc"
        (proc / "41").mkdir(parents=True)
        (proc / "41/status").write_text("Name:\twireplumber\nUid:\t1000\t1000\t1000\t1000\n", encoding="utf-8")
        (proc / "41/environ").write_bytes(b"XDG_CONFIG_HOME=/x\0WIREPLUMBER_CONFIG_DIR=/opt/wp\0")
        (proc / "42").mkdir()
        (proc / "42/status").write_text("Name:\twireplumber\nUid:\t976\t976\t976\t976\n", encoding="utf-8")
        (proc / "43").mkdir()
        (proc / "43/status").write_text("Name:\tpipewire\nUid:\t1000\t1000\t1000\t1000\n", encoding="utf-8")
        self.assertEqual(self.mod._wireplumber_processes(proc),
                         [(41, 1000, {"XDG_CONFIG_HOME": "/x", "WIREPLUMBER_CONFIG_DIR": "/opt/wp"}), (42, 976, None)])

    def test_ready_reports_every_problem_and_refuses(self):
        self.fir.unlink()
        err = io.StringIO()
        with mock.patch.object(self.mod, "find_speaker_cards", return_value=[self.card]), \
             mock.patch.object(self.mod, "WP_DIRS", (self.conf.parent.parent,)), \
             mock.patch.object(self.mod, "WP_DIRS_FILE", self.root / "absent"), \
             mock.patch.object(self.mod, "wp_sessions",
                               return_value=[(None, ([self.conf.parent.parent], [self.lock.parent.parent.parent]))]), \
             mock.patch.object(self.mod, "_under", lambda root, path: path), \
             mock.patch("sys.stderr", err):
            conf = self.CONF.replace("/usr/share/asahi-audio/j314/graph.json", str(self.graph))
            self.conf.write_text(conf, encoding="utf-8")
            self.graph.write_text(self.GRAPH.replace("/usr/share/asahi-audio/j314/tweeters-48.wav",
                                                     str(self.fir)), encoding="utf-8")
            self.assertFalse(self.mod.legacy_dsp_ready(self.sys))
        self.assertIn("needs missing files", err.getvalue())
        self.assertIn("keeping speakerguardd v2", err.getvalue())

    def test_parse_spa_json(self):
        data = self.mod.parse_spa_json(
            'a = 1  # comment\nb: "x\\"y" c { d = [ e, "f", ] } g = { h: true, },'
        )
        self.assertEqual(data, {"a": "1", "b": 'x"y', "c": {"d": ["e", "f"]}, "g": {"h": "true"}})
        with self.assertRaises(ValueError):
            self.mod.parse_spa_json('a = "unterminated')
        with self.assertRaises(ValueError):
            self.mod.parse_spa_json("a = [ b")


class LegacyDspPackageTests(unittest.TestCase):
    """aurora-audio-legacy-speakers: installed with speakersafetyd, linked in only while selected."""

    def setUp(self):
        self.mod = load_tool()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = self.root / "etc/aurora/speaker-stack.conf"
        self.fragment = self.root / "usr/share/aurora-audio/legacy-speakers/90-aurora-legacy-speakers.conf"
        self.fragment.parent.mkdir(parents=True)
        self.fragment.write_text("# fragment\n", encoding="utf-8")
        self.link = self.root / "etc/wireplumber/wireplumber.conf.d/90-aurora-legacy-speakers.conf"

    def tearDown(self):
        self.tmp.cleanup()

    def select(self, stack, *extra):
        return self.mod.main(["--config", str(self.cfg), "--root", str(self.root), "--distro", "alarm",
                              "select", stack, *extra])

    def test_install_asks_for_speakersafetyd_and_the_legacy_dsp(self):
        installed = set()

        def run_cmd(cmd, *a, **k):
            ok = cmd[:2] == ["pacman", "-Q"] and cmd[2] in installed
            return mock.Mock(returncode=0 if ok else 1, stdout="", stderr="")

        def run(cmd, *a, **k):
            installed.update(cmd[4:])
            return mock.Mock(returncode=0)

        with mock.patch.object(self.mod, "run_cmd", side_effect=run_cmd), \
             mock.patch.object(self.mod.shutil, "which", return_value="/usr/bin/pacman"), \
             mock.patch.object(self.mod.subprocess, "run", side_effect=run) as run_mock:
            self.mod.install_speakersafetyd("alarm")
        self.assertEqual(run_mock.call_args[0][0][-2:], ["speakersafetyd", "aurora-audio-legacy-speakers"])

    def test_install_fails_when_the_legacy_dsp_does_not_arrive(self):
        def run_cmd(cmd, *a, **k):
            ok = cmd[:2] == ["rpm", "-q"] and cmd[2] == "speakersafetyd"
            return mock.Mock(returncode=0 if ok else 1, stdout="", stderr="")

        with mock.patch.object(self.mod, "run_cmd", side_effect=run_cmd), \
             mock.patch.object(self.mod.shutil, "which", return_value="/usr/bin/dnf5"), \
             mock.patch.object(self.mod.subprocess, "run", return_value=mock.Mock(returncode=0)) as run_mock:
            with self.assertRaisesRegex(RuntimeError, "aurora-audio-legacy-speakers is not installed"):
                self.mod.install_speakersafetyd("fedora")
        self.assertEqual(run_mock.call_args[0][0][-1], "aurora-audio-legacy-speakers")

    def test_select_speakersafetyd_links_the_fragment_and_sgv2_unlinks_it(self):
        self.assertEqual(self.select("speakersafetyd", "--no-install", "--no-switch"), 0)
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(os.readlink(self.link), str(self.mod.LEGACY_DSP_FRAGMENT))
        # An upgrade keeps an explicit opt-out linked.
        self.mod.main(["--config", str(self.cfg), "--root", str(self.root), "migrate", "--on-upgrade"])
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(self.select("sgv2", "--no-switch"), 0)
        self.assertFalse(self.link.exists() or self.link.is_symlink())

    def test_migration_links_an_earlier_opt_out_when_the_package_is_there(self):
        self.mod.write_selection("speakersafetyd", self.cfg)
        rc = self.mod.main(["--config", str(self.cfg), "--root", str(self.root), "migrate", "--on-upgrade"])
        self.assertEqual(rc, 0)
        self.assertEqual(os.readlink(self.link), str(self.mod.LEGACY_DSP_FRAGMENT))

    def test_migration_tells_an_earlier_opt_out_how_to_get_the_speaker_dsp(self):
        self.fragment.unlink()
        self.mod.write_selection("speakersafetyd", self.cfg)
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            rc = self.mod.main(["--config", str(self.cfg), "--root", str(self.root), "migrate", "--on-upgrade"])
        self.assertEqual(rc, 0)
        self.assertFalse(self.link.is_symlink())
        self.assertIn("select speakersafetyd` to install it", err.getvalue())
        self.assertEqual(self.mod.read_selection(self.cfg), ("speakersafetyd", True))

    def test_default_migration_unlinks_the_fragment(self):
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(self.mod.LEGACY_DSP_FRAGMENT)
        self.mod.main(["--config", str(self.cfg), "--root", str(self.root), "migrate", "--on-upgrade"])
        self.assertFalse(self.link.is_symlink())

    def test_only_our_link_is_removed_and_a_foreign_file_is_refused(self):
        self.link.parent.mkdir(parents=True)
        self.link.write_text("# the user's own\n", encoding="utf-8")
        self.mod.disable_legacy_dsp(root=self.root)
        self.assertTrue(self.link.is_file())
        with self.assertRaisesRegex(RuntimeError, "not aurora-speaker-stack's link"):
            self.mod.enable_legacy_dsp(root=self.root)

    def test_without_the_package_nothing_is_linked(self):
        self.fragment.unlink()
        self.assertFalse(self.mod.enable_legacy_dsp(root=self.root))
        self.assertFalse(self.link.is_symlink())

    def _live_select(self, ready, restart_rc=0, helper=None, stop_rc=0):
        live_fragment = self.fragment
        live_link = self.link
        self.calls = []

        def fake_run(cmd, check=False, env=None):
            self.calls.append((list(cmd), live_link.is_symlink()))
            if cmd == ["systemctl", "restart", "speakersafetyd.service"]:
                return mock.Mock(returncode=restart_rc, stdout="", stderr="failed" if restart_rc else "")
            if helper and cmd == [helper, "session-stop"]:
                return mock.Mock(returncode=stop_rc, stdout="", stderr="pipewire.service stuck" if stop_rc else "")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(self.mod, "LEGACY_DSP_FRAGMENT", live_fragment), \
             mock.patch.object(self.mod, "LEGACY_DSP_LINK", live_link), \
             mock.patch.object(self.mod, "find_speaker_cards",
                               return_value=[{"card": "0", "id": "AppleJ314", "interface_control": "dual"}]), \
             mock.patch.object(self.mod, "install_speakersafetyd"), \
             mock.patch.object(self.mod, "legacy_dsp_ready", return_value=ready), \
             mock.patch.object(self.mod, "find_provision_helper", return_value=helper), \
             mock.patch.object(self.mod, "switch_kernel_interlock", return_value=True) as self.switch_mock, \
             mock.patch.object(self.mod, "systemd_running", return_value=True), \
             mock.patch("shutil.which", return_value="/usr/bin/systemctl"), \
             mock.patch.object(self.mod, "run_cmd", side_effect=fake_run), \
             mock.patch.object(self.mod, "mask_units") as self.mask_mock, \
             mock.patch.object(self.mod, "unmask_and_preset_units"), \
             mock.patch.object(self.mod, "install_speakersafetyd_dropin"), \
             mock.patch.object(self.mod, "remove_speakersafetyd_dropin"):
            return self.mod.main(["--config", str(self.cfg), "--distro", "alarm", "select", "speakersafetyd"])

    def test_live_refusal_takes_back_the_link_it_made(self):
        self.assertEqual(self._live_select(ready=False), 1)
        self.assertFalse(self.link.is_symlink())
        self.assertFalse(self.cfg.exists())

    def test_live_refusal_keeps_a_link_that_was_already_there(self):
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(self.fragment)
        self.assertEqual(self._live_select(ready=False), 1)
        self.assertTrue(self.link.is_symlink())

    def test_live_session_stop_failure_changes_nothing(self):
        helper = "/usr/libexec/speakerguardd-v2/speakerguardd-provision"
        self.assertEqual(self._live_select(ready=True, helper=helper, stop_rc=1), 1)
        self.assertFalse(self.link.is_symlink())
        self.assertFalse(self.cfg.exists())
        self.switch_mock.assert_not_called()
        self.mask_mock.assert_not_called()
        cmds = [c for c, _ in self.calls]
        self.assertNotIn([helper, "deactivate", "--graph-unit", "speakerguardd-v2-graph.service"], cmds)
        # What did stop starts again, after the link is gone.
        self.assertIn(([helper, "session-start"], False), self.calls)

    def test_live_session_stop_success_switches(self):
        helper = "/usr/libexec/speakerguardd-v2/speakerguardd-provision"
        self.assertEqual(self._live_select(ready=True, helper=helper, stop_rc=0), 0)
        self.assertTrue(self.link.is_symlink())
        self.switch_mock.assert_called_once_with("speakersafetyd")
        self.assertEqual([c for c, _ in self.calls][-1], [helper, "session-start"])

    def test_live_select_links_and_restart_failure_unlinks(self):
        self.assertEqual(self._live_select(ready=True), 0)
        self.assertTrue(self.link.is_symlink())
        self.link.unlink()
        self.assertEqual(self._live_select(ready=True, restart_rc=1), 1)
        self.assertFalse(self.link.is_symlink())


if __name__ == "__main__":
    unittest.main()
