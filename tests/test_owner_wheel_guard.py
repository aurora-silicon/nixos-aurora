import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = load_module("check_owner_wheel", ROOT / "scripts/check-owner-wheel.py")
follow_channel = load_module("follow_channel_wheel", ROOT / "scripts/follow-channel.py")


class OwnerWheelGuardTests(unittest.TestCase):
    def _fixture(self, group: str, shadow: str = "root:!:1::::::\n", passwd: str = ""):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        d = Path(td.name)
        (d / "group").write_text(group, encoding="utf-8")
        (d / "shadow").write_text(shadow, encoding="utf-8")
        (d / "passwd").write_text(passwd, encoding="utf-8")
        return d / "group", d / "passwd", d / "shadow"

    def test_fresh_image_without_wheel_members_passes(self):
        g, p, s = self._fixture("wheel:x:1:\nusers:x:100:\n")
        ok, msg = guard.check(
            {"mutableUsers": True, "declaredUsers": ["root"], "declaredWheelMembers": []},
            group_path=g, passwd_path=p, shadow_path=s, env={},
        )
        self.assertTrue(ok, msg)

    def test_imperative_owner_with_empty_owner_nix_passes(self):
        g, p, s = self._fixture("wheel:x:1:alice\nusers:x:100:\n")
        ok, msg = guard.check(
            {"mutableUsers": True, "declaredUsers": ["root", "sshd"], "declaredWheelMembers": []},
            group_path=g, passwd_path=p, shadow_path=s, env={},
        )
        self.assertTrue(ok, msg)

    def test_imperative_owner_plus_unrelated_declarative_guest_passes(self):
        g, p, s = self._fixture("wheel:x:1:alice\nusers:x:100:\n")
        ok, msg = guard.check(
            {"mutableUsers": True, "declaredUsers": ["root", "guest"], "declaredWheelMembers": []},
            group_path=g, passwd_path=p, shadow_path=s, env={},
        )
        self.assertTrue(ok, msg)

    def test_declaring_only_wheel_owner_without_wheel_is_refused(self):
        g, p, s = self._fixture("wheel:x:1:alice\nusers:x:100:\n")
        ok, msg = guard.check(
            {"mutableUsers": True, "declaredUsers": ["root", "alice"], "declaredWheelMembers": []},
            group_path=g, passwd_path=p, shadow_path=s, env={},
        )
        self.assertFalse(ok)
        self.assertIn("alice", msg)
        self.assertIn('extraGroups = [ "wheel" ]', msg)

    def test_declaring_owner_with_wheel_passes(self):
        g, p, s = self._fixture("wheel:x:1:alice\nusers:x:100:\n")
        ok, msg = guard.check(
            {"mutableUsers": True, "declaredUsers": ["root", "alice"], "declaredWheelMembers": ["alice"]},
            group_path=g, passwd_path=p, shadow_path=s, env={},
        )
        self.assertTrue(ok, msg)

    def test_immutable_users_without_declared_wheel_is_refused(self):
        g, p, s = self._fixture("wheel:x:1:alice\nusers:x:100:\n")
        ok, msg = guard.check(
            {"mutableUsers": False, "declaredUsers": ["root", "bob"], "declaredWheelMembers": []},
            group_path=g, passwd_path=p, shadow_path=s, env={},
        )
        self.assertFalse(ok)
        self.assertIn("mutableUsers is false", msg)

    def test_unlocked_root_or_custom_sudo_or_override_passes(self):
        cfg = {"mutableUsers": True, "declaredUsers": ["root", "alice"], "declaredWheelMembers": []}
        g, p, s = self._fixture("wheel:x:1:alice\n", shadow="root:$y$j9T$hash:1::::::\n")
        self.assertTrue(guard.check(cfg, group_path=g, passwd_path=p, shadow_path=s, env={})[0])

        g2, p2, s2 = self._fixture("wheel:x:1:alice\n")
        self.assertTrue(guard.check({**cfg, "hasRootPassword": True}, group_path=g2, passwd_path=p2, shadow_path=s2, env={})[0])
        self.assertTrue(guard.check({**cfg, "hasCustomSudo": True}, group_path=g2, passwd_path=p2, shadow_path=s2, env={})[0])
        self.assertTrue(guard.check(cfg, group_path=g2, passwd_path=p2, shadow_path=s2, env={"AURORA_ALLOW_NO_WHEEL": "1"})[0])

    def test_primary_group_wheel_is_detected(self):
        g, p, s = self._fixture("wheel:x:1:\n", passwd="alice:x:1000:1::/home/alice:/bin/bash\n")
        ok, _ = guard.check(
            {"mutableUsers": True, "declaredUsers": ["root", "alice"], "declaredWheelMembers": []},
            group_path=g, passwd_path=p, shadow_path=s, env={},
        )
        self.assertFalse(ok)

    def test_firstboot_module_wires_preswitch_guard(self):
        text = (ROOT / "modules/firstboot.nix").read_text(encoding="utf-8")
        self.assertIn("system.preSwitchChecks.aurora-owner-wheel", text)
        self.assertIn("scripts/check-owner-wheel.py", text)
        # Must not treat nixpkgs' built-in root/wheel sudo rules or configFile as custom sudo.
        code_lines = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("security.sudo.configFile", code_lines)
        self.assertIn('u != "root"', text)
        self.assertIn('g != "wheel"', text)
        self.assertIn('!(lib.hasPrefix "!" h)', text)

    def test_docs_and_readme_warn_about_wheel_in_owner_nix(self):
        ane = (ROOT / "docs/ane.md").read_text(encoding="utf-8")
        self.assertIn('"wheel"', ane)
        self.assertIn('"accel"', ane)
        modules_doc = (ROOT / "docs/modules.md").read_text(encoding="utf-8")
        self.assertIn('"wheel"', modules_doc)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rev = "a" * 40
            (d / "flake.nix").write_text(f'inputs.aurora.url = "github:aurora-silicon/nixos-aurora/{rev}";\n')
            (d / "flake.lock").write_text(json.dumps({
                "nodes": {
                    "root": {"inputs": {"aurora": "aurora"}},
                    "aurora": {"locked": {"type": "github", "owner": "aurora-silicon", "repo": "nixos-aurora", "rev": rev}},
                },
                "root": "root",
            }))
            follow_channel.follow(d, rev, "testing")
            readme = (d / "README").read_text(encoding="utf-8")
            self.assertIn('extraGroups = [ "wheel" ]', readme)
            self.assertIn('programs.steam.enable = true;', readme)


if __name__ == "__main__":
    unittest.main()
