"""Real PAM and LUKS software lifecycle; no initrd/Apple hardware qualification."""
import json
import re
import shlex

machine.start()
machine.wait_for_unit("multi-user.target")
state = "/var/lib/aurora/firstboot"
boot = "/boot/omarchy"
device = "/var/lib/rekey-fixture.img"
partition = "11111111-2222-4333-8444-555555555555"
owner_password = "fixture-owner-password"
other_password = "fixture-existing-slot-password"
hook_env = "AURORA_UNIX_CHKPWD=/run/current-system/sw/bin/unix_chkpwd "


def authenticate(password, success=True):
    command = "printf '%s\\n' " + shlex.quote(password)
    command += " | " + hook_env + "pamtester aurora-fixture owner authenticate"
    return (machine.succeed if success else machine.fail)(command)


def unlock(password, success=True):
    command = "printf %s " + shlex.quote(password)
    command += " | cryptsetup open --test-passphrase --key-file=- " + device
    return (machine.succeed if success else machine.fail)(command)


def metadata():
    return json.loads(machine.succeed("cryptsetup luksDump --dump-json-metadata " + device))


def owner_systemctl(args):
    command = "XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user " + args
    return "su -l owner --shell /bin/sh -c " + shlex.quote(command)


def dialogs():
    return machine.succeed("cat /tmp/recovery-key-dialog.args 2>/dev/null || true").splitlines()


machine.succeed(f"install -d -m 0700 {state} {boot} /etc/nixos /dev/disk/by-partuuid")
machine.succeed(f"truncate -s 64M {device}")
machine.succeed(f"printf fixture-temporary-key > {state}/luks-key")
machine.succeed(f"chmod 0600 {state}/luks-key; cp {state}/luks-key {boot}/luks-key")
# A test-only copy proves retirement invalidates the credential, not just its files.
machine.succeed(f"cp {state}/luks-key /root/original-fixture-key")
machine.succeed(f"cryptsetup luksFormat --batch-mode --type luks2 --pbkdf pbkdf2 --pbkdf-force-iterations 1000 --key-file {state}/luks-key {device}")
machine.succeed(f"ln -s {device} /dev/disk/by-partuuid/{partition}")
uuid = machine.succeed("cryptsetup luksUUID " + device).strip()
machine.succeed("printf %s " + shlex.quote(f"format=1\nphase=configured\npartition={partition}\nluks_uuid={uuid}\n") + f" > {boot}/encrypt.state")
machine.succeed(f"cryptsetup luksHeaderBackup {device} --header-backup-file {boot}/luks-header-before-recovery.bin")
machine.succeed(f"touch {state}/desktop")
machine.succeed("printf '%s\\n' '{ ... }: {}' > /etc/nixos/owner.nix")

with subtest("only a real owner password crosses the PAM handoff"):
    machine.fail("pamtester aurora-gate owner authenticate")
    machine.succeed("pamtester aurora-gate setup authenticate")
    authenticate("wrong-fixture-password", success=False)
    machine.fail("test -e /run/aurora-firstboot/password")
    assert set(metadata()["keyslots"]) == {"0"}

with subtest("an occupied owner slot is never replaced implicitly"):
    machine.succeed("printf %s " + shlex.quote(other_password) + f" | cryptsetup luksAddKey --batch-mode --pbkdf pbkdf2 --pbkdf-force-iterations 1000 --key-slot 1 --key-file {state}/luks-key {device} -")
    authenticate(owner_password)
    machine.wait_for_file("/run/aurora-firstboot/password")
    machine.succeed("test $(stat -c %a /run/aurora-firstboot) = 700")
    machine.succeed("test $(stat -c %a /run/aurora-firstboot/password) = 600")
    machine.succeed("touch /run/allow-rekey-fixture")
    machine.wait_until_succeeds("systemctl is-failed aurora-disk-rekey.service")
    machine.fail(f"test -e {state}/disk-rekeyed")
    machine.succeed(f"test -f {state}/luks-key && test -f {boot}/luks-key")
    machine.succeed(f"cryptsetup open --test-passphrase --key-file /root/original-fixture-key {device}")
    unlock(other_password)
    unlock(owner_password, success=False)
    # The refused rekey made no recovery key either.
    assert set(metadata()["keyslots"]) == {"0", "1"}
    machine.fail(f"ls {state}/recovery-key*")
    machine.succeed("grep -Fx '{ ... }: {}' /etc/nixos/owner.nix")
    machine.fail("test -e /run/aurora-firstboot/password")
    # Reset only the disposable fixture's occupied slot, on its temporary key's authority.
    machine.succeed(f"cryptsetup luksKillSlot --batch-mode --key-file {state}/luks-key {device} 1")
    machine.succeed("systemctl reset-failed aurora-disk-rekey.service")

with subtest("verified owner password replaces and retires the temporary key"):
    authenticate(owner_password)
    machine.wait_for_file(state + "/disk-rekeyed")
    machine.wait_until_succeeds("test $(systemctl show -P Result aurora-disk-rekey.service) = success")
    unlock(owner_password)
    # Slot 1 is the owner's password, slot 2 the recovery key.
    assert set(metadata()["keyslots"]) == {"1", "2"}
    machine.fail(f"cryptsetup open --test-passphrase --key-file /root/original-fixture-key {device}")
    for path in [state + "/luks-key", boot + "/luks-key", boot + "/luks-header-before-recovery.bin", "/run/aurora-firstboot/password"]:
        machine.fail("test -e " + path)
    machine.succeed(f"grep -Fx phase=finished {boot}/encrypt.state")
    machine.succeed("grep -F 'aurora.firstboot.passwordHooks = false;' /etc/nixos/owner.nix")
    machine.succeed("pamtester aurora-gate owner authenticate")

with subtest("the recovery key opens the disk and is handed to the owner's session only"):
    recovery_key = state + "/recovery-key"
    key = machine.succeed("cat " + recovery_key)
    assert re.fullmatch(r"([A-HJ-NP-Z2-9]{4}-){5}[A-HJ-NP-Z2-9]{4}", key), key
    machine.succeed(f"test $(stat -c %a {recovery_key}) = 600")
    machine.succeed(f"cryptsetup open --test-passphrase --key-slot 2 --key-file {recovery_key} {device}")
    machine.fail(f"cryptsetup open --test-passphrase --key-slot 1 --key-file {recovery_key} {device}")
    # A test-only copy proves the key itself stays valid once its stored copies are gone.
    machine.succeed(f"cp {recovery_key} /root/recovery-key-copy")
    machine.succeed(f"test $(cat {recovery_key}-user) = owner")
    # The rekey started the system units (NixOS declares them; the program does not enable them).
    machine.wait_for_file("/run/aurora-recovery-key/key")
    machine.wait_until_succeeds("systemctl is-active aurora-recovery-key-done.path")
    machine.succeed("test \"$(stat -c '%U %a' /run/aurora-recovery-key)\" = 'owner 700'")
    machine.succeed("test \"$(stat -c '%U %a' /run/aurora-recovery-key/key)\" = 'owner 400'")
    machine.succeed(f"cmp {recovery_key} /run/aurora-recovery-key/key")
    machine.fail("test -e /run/aurora-recovery-key/acknowledged")
    machine.fail(f"test -e {state}/recovery-key-shown")

with subtest("the owner's session offers the key once per session until it is confirmed"):
    uid = machine.succeed("id -u owner").strip()
    machine.succeed("loginctl enable-linger owner")
    machine.wait_for_unit(f"user@{uid}.service")
    # A lingering manager never reaches graphical-session.target, which
    # starts the path unit in a desktop session; start it by hand.
    machine.succeed(owner_systemctl("start aurora-recovery-key-show.path"))
    machine.wait_until_succeeds(owner_systemctl("is-active aurora-recovery-key-show.service"))
    # "Later": the key stays, and the session does not ask again.
    machine.sleep(2)
    assert len(dialogs()) == 1, dialogs()
    machine.fail("test -e /run/aurora-recovery-key/acknowledged")
    machine.succeed(f"test -f {recovery_key} && test -f /run/aurora-recovery-key/key")
    machine.fail(f"test -e {state}/recovery-key-shown")
    # The next session asks again, and the owner confirms.
    machine.succeed(owner_systemctl("stop aurora-recovery-key-show.path aurora-recovery-key-show.service"))
    machine.succeed("echo confirm > /tmp/recovery-key-answer")
    machine.succeed(owner_systemctl("start aurora-recovery-key-show.path"))
    machine.wait_for_file(state + "/recovery-key-shown")
    assert len(dialogs()) == 2, dialogs()
    assert all("--text-info" in line for line in dialogs()), dialogs()
    # The key reaches the dialog on stdin, never on a command line.
    assert all(key not in line for line in dialogs()), dialogs()
    assert machine.succeed("cat /tmp/recovery-key-dialog.text").count(key) == 2

with subtest("once confirmed, every stored copy is gone and the key is never offered again"):
    machine.succeed(f"grep -Fx shown {state}/recovery-key-shown")
    for path in [recovery_key, recovery_key + "-user", recovery_key + ".new", "/run/aurora-recovery-key"]:
        machine.fail("test -e " + path)
    assert set(metadata()["keyslots"]) == {"1", "2"}
    machine.succeed(f"cryptsetup open --test-passphrase --key-slot 2 --key-file /root/recovery-key-copy {device}")
    machine.succeed("systemctl start aurora-recovery-key.service")
    assert machine.succeed("systemctl show -P ConditionResult aurora-recovery-key.service").strip() == "no"
    machine.fail("test -e /run/aurora-recovery-key")
    machine.succeed(owner_systemctl("stop aurora-recovery-key-show.path aurora-recovery-key-show.service"))
    machine.succeed(owner_systemctl("start aurora-recovery-key-show.path"))
    machine.sleep(2)
    machine.fail(owner_systemctl("is-active aurora-recovery-key-show.service"))
    assert len(dialogs()) == 2, dialogs()

with subtest("completed hooks are inert and repeated service starts are idempotent"):
    before = machine.succeed("sha256sum " + device)
    authenticate(owner_password)
    authenticate("wrong-fixture-password", success=False)
    machine.succeed("systemctl start aurora-disk-rekey.service")
    machine.fail("test -e /run/aurora-firstboot/password")
    assert machine.succeed("sha256sum " + device) == before

with subtest("rekey cleanup preserves a hand-edited machine configuration"):
    edited = '{ ... }: { networking.hostName = "fixture-custom"; }'
    machine.succeed("printf '%s\\n' " + shlex.quote(edited) + " > /etc/nixos/owner.nix")
    # Simulate a delayed pre-completion handoff arriving after a successful
    # rekey. The finished journal must prevent any new keyslot operation.
    machine.succeed("printf %s " + shlex.quote(owner_password) + " > /run/aurora-firstboot/password")
    machine.succeed("systemctl start aurora-disk-rekey.service")
    assert machine.succeed("cat /etc/nixos/owner.nix").strip() == edited
    assert machine.succeed("sha256sum " + device) == before
    machine.fail("test -e /run/aurora-firstboot/password")
    machine.fail(f"test -e {state}/recovery-key || test -e /run/aurora-recovery-key")
