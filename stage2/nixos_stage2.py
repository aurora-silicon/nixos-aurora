#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Trial-then-commit Stage 2 updates for NixOS generations.

The trial, verification and commit logic is fedora-aurora's bootchain.py,
copied unchanged beside this file (provenance.json). This adapter supplies
only what differs on NixOS:

- The Stage 2 is built and checked with the system (modules/installed.nix),
  so the installer takes that file instead of composing one from /boot.
- The kernels that must keep booting with the shared device trees are those
  of the generations GRUB lists. Each NixOS generation declares its kernel's
  DT ABI generation in `aurora-dtb-abi`; one without the file has the
  generation of another listed generation with the same kernel, or 1, as
  bootchain.py counts kernels from before the marker.
- The newest bootloader install decides the trial: an armed candidate that
  never booted is withdrawn when a later install selects other bytes.
- Receipts name the candidate's SHA-256 where Fedora names the kernel.
- The built image goes through bootchain.py's sign() (aurora-secboot's
  stage2 hook) before anything is compared or written, so receipts and
  trials name the signed bytes.

Attempts per candidate image and staging on a trial boot after its commit
come from bootchain.py itself (fedora-aurora#207), as do the checks that a
Stage 2 goes only to the file this boot's Stage 1 loads and never takes the
running Stage 2 back to an older aura (fedora-aurora#452). install applies
them to the direct replacement too.

  nixos_stage2.py [--boot-file boot.bin|boot-ctxr.bin] install|check|commit|guard

--boot-file (aurora.stage2.bootFile) names the m1n1/ file the enrolled
Stage 1 loads when that is not the packaged one, such as an older Mach-O
install that still loads boot.bin. It is a checked destination only: the
file must exist, boot-ctxr.bin needs a CTXR selection, Stage 1 must trial
(1.0.0b4 on), so the previous image stays live until the trial commits, and
bootchain.py's Stage 1 check must show this boot loaded that file.
Every other input comes from the environment (see main()); the shell entry
points in scripts/install-stage2.sh and modules/installed.nix set them.
"""
import argparse
from dataclasses import dataclass
import fcntl
import glob
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

_spec = importlib.util.spec_from_file_location('bootchain', Path(__file__).resolve().with_name('bootchain.py'))
bootchain = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bootchain)
Refused = bootchain.Refused


def _bootchain_print(message, *args, **kwargs):
    # Fedora hardcodes a retry instruction around retry_command in both
    # commit() and stage_trial(). NixOS records attempts by image digest
    # and has no retry mode. Only adapt those two suffixes in our private
    # bootchain module, leaving the vendored transaction logic untouched.
    retry = f"stopped before unlocking the disk, run {bootchain.Update.retry_command!r} to try it once more"
    for suffix in (f" (if the trial {retry})", f"; if that trial {retry}"):
        if isinstance(message, str) and message.endswith(suffix):
            message = (message.removesuffix(suffix) + ". A new trial requires a different Stage 2 image. "
                       "Check the logs with 'journalctl -u aurora-stage2-commit -u aurora-stage2-guard'.")
            break
    print(message, *args, **kwargs)


bootchain.print = _bootchain_print


def read_generation(path):
    """A declared DT ABI generation, in bootchain's format; None if undeclared."""
    try:
        value = path.read_text(encoding='ascii')
    except FileNotFoundError:
        return None
    if not re.fullmatch(r'(0|[1-9][0-9]*)\n?', value):
        raise Refused(f'invalid DT ABI generation in {path}')
    return int(value)


@dataclass(frozen=True)
class Entry:
    """A NixOS configuration GRUB lists."""
    toplevel: Path
    profile: Path = None
    number: int = None


ALLOW_DOWNGRADE_FLAG = '/var/lib/aurora-stage2/allow-downgrade'
BOOT_FILES = ('boot.bin', 'boot-ctxr.bin')


def mirror_identity(root, env):
    """Run the new generation's mirror before the first boot of a changed Stage 2."""
    # Image assembly can see the build host's driver. Never use it to set
    # the identity in a factory image or an alternate root.
    if root != Path('/') or env.get('AURORA_DEVICE_TREE_ESP') or not Path('/run/systemd/system').is_dir():
        return
    if not glob.glob('/sys/bus/platform/devices/*.sep/diag/os_identity'):
        return
    # A boot-only rebuild does not activate the new units. Use the helper
    # from this closure directly, without starting the once-per-boot loader.
    subprocess.run([env['AURORA_SEP_MIRROR']], check=True, timeout=90)


class NixosUpdate(bootchain.Update):
    def __init__(self, root=Path('/'), env=None, allow_downgrade=False, boot_file=None):
        super().__init__(root, env, allow_downgrade)
        if boot_file is not None and boot_file not in BOOT_FILES:
            raise Refused(f'invalid Stage 2 boot filename: {boot_file!r}')
        # Only the command line names it: an inherited environment variable
        # must not move installs, trials and commits to another file.
        self.boot_file = boot_file
        self._generations = None
        # nixos-rebuild runs the bootloader install under systemd-run, which drops
        # the caller's environment, so a one-run downgrade is a flag file that
        # install consumes: `sudo touch /var/lib/aurora-stage2/allow-downgrade`.
        self.downgrade_flag = self.path(ALLOW_DOWNGRADE_FLAG)
        if self.env.get('AURORA_STAGE2_ALLOW_DOWNGRADE') == '1' or self.downgrade_flag.is_file():
            self.allow_downgrade = True

    def downgrade_hold(self, payload):
        reason = super().downgrade_hold(payload)
        return reason and reason.replace(
            "run 'sudo update-aura --allow-downgrade' once to allow it",
            f"run 'sudo touch {ALLOW_DOWNGRADE_FLAG}' and rebuild once to allow it")

    def consume_downgrade_flag(self):
        if self.downgrade_flag.is_file():
            self.downgrade_flag.unlink()

    def wait_for_trial_probes(self):
        # A manually armed trial may have no updater guard to end the wait.
        trial = self.chosen('aurora,trial')
        if not trial:
            return
        try:
            _, candidate, receipt, marker, relative = self.trial_paths()
            if trial != relative or self.marker(marker) != ('spent', relative):
                return
            owned = self.armed_trial(candidate, receipt, relative)
        except (Refused, OSError, ValueError, KeyError, subprocess.SubprocessError):
            # The locked commit still reports any invalid trial state.
            return
        if owned is not None:
            self.wait_probe()

    def aura_path(self):
        if self.env.get('AURORA_STAGE2_DIR'):
            return self.path(self.env['AURORA_STAGE2_DIR']) / 'aura.bin'
        return super().aura_path()

    def boot_name(self, default):
        """The m1n1/ file the Stage 2 goes to: `default`, or the checked --boot-file."""
        if self.boot_file is None:
            return default
        if self.boot_file == 'boot-ctxr.bin' and not self.ctxr_board():
            raise Refused('--boot-file boot-ctxr.bin needs a CTXR selection (an aura without the monitor '
                          'on a Mach-O Mac), and this Mac has none: its Stage 1 loads the combined '
                          'boot.bin, which would no longer be refreshed')
        return self.boot_file

    def target(self):
        if self.boot_file is None:
            return super().target()
        name = self.env.get('TARGET')
        if not name:
            raise Refused('the entry point has not mounted a target ESP')
        return self.path(name).with_name(self.boot_name(None))

    def check_boot_file(self, target):
        """Refuse an explicit --boot-file this boot cannot vouch for, before any write.

        bootchain.py's stage1_hold() then decides whether this boot shows
        that Stage 1 loads it; a hold keeps the ESP as it is.
        """
        if self.boot_file is None:
            return
        relative = self.esp_relative(target)
        if target.is_symlink() or not target.is_file():
            raise Refused(f'--boot-file {self.boot_file}: {relative} does not exist, so the enrolled '
                          'Stage 1 does not load it')
        if not self.supports_trial():
            version = self.stage1_version()[0] or 'of unknown version'
            raise Refused(f'--boot-file {self.boot_file} needs aura Stage 1 1.0.0b4 or later, which '
                          'trials the new image and keeps the previous one live until the trial commits; '
                          f'Stage 1 {version} would have {relative} replaced directly')

    def stage1_hold(self, target):
        hold = super().stage1_hold(target)
        if hold is not None or self.boot_file is None:
            return hold
        # For an explicit --boot-file on Stage 1 b4-b11 (which does not record a
        # loaded-image digest), require positive matching version evidence rather
        # than letting a missing running version or untagged/empty target pass.
        version, aura = self.stage1_version()
        release = bootchain.aura_release(version, aura)
        if not self.stage1_loaded() and release is not None and bootchain.TRIAL_STAGE1 <= release < bootchain.RECORDING_STAGE1:
            relative = self.esp_relative(target)
            running, built = self.stage2_version()[0], bootchain.aura_tag(target.read_bytes())
            if not running:
                return (f'Stage 1 {version} does not record what it loaded and this boot has no '
                        f'running Stage 2 version, so it cannot be shown to load {relative}')
            if not built:
                return (f'Stage 1 {version} does not record what it loaded and {relative} has no '
                        f'aura version tag, so it cannot be shown to load {relative}')
            if running != built:
                return (f'Stage 2 {running} booted, but {relative} holds aura {built}, '
                        f'so Stage 1 {version} loads another file')
        return None

    def check_other_trial(self, target):
        """Refuse switching Stage 2 destinations while an updater-owned trial for another destination is active."""
        esp = self.path(self.env.get('ESP_ROOT', '/boot/efi'))
        marker = esp / 'aura-try'
        if not marker.exists() and not marker.is_symlink():
            return
        try:
            current = self.marker(marker)
        except Refused:
            return
        if not current:
            return
        state, marked = current
        def rel(path):
            return path.relative_to(esp).as_posix() if path.is_relative_to(esp) else str(path)
        target_relative = rel(target.with_name(target.name + '.next'))
        if marked == target_relative:
            return
        for name in BOOT_FILES:
            other_candidate = target.with_name(name + '.next')
            other_relative = rel(other_candidate)
            if marked != other_relative:
                continue
            other_receipt = other_candidate.with_name(other_candidate.name + '.json')
            if not (other_receipt.is_file() or self.has_pending_attempt(other_candidate, other_relative)):
                return
            if state == 'armed':
                raise Refused(
                    f'a Stage 2 trial for {other_relative} is armed on the ESP; '
                    f'reboot to finish it or withdraw it under its current bootFile '
                    f'before switching Stage 2 to {rel(target)}'
                )
            if state == 'spent' and self.chosen('aurora,trial') == other_relative:
                raise Refused(
                    f'a Stage 2 trial for {other_relative} is running and uncommitted; '
                    f'wait for it to commit or reboot before switching Stage 2 to {rel(target)}'
                )
            return

    # Generations the active bootloader lists, matching install-grub.pl or
    # systemd-boot-builder.py.

    def bootloader(self):
        return self.env.get('AURORA_BOOTLOADER', 'grub')

    def profiles(self):
        base = self.path(self.env.get('AURORA_SYSTEM_PROFILES', '/nix/var/nix/profiles'))
        yield base / 'system'
        named = base / 'system-profiles'
        if named.is_dir():
            if self.bootloader() == 'systemd-boot':
                yield from sorted(p for p in named.iterdir() if not p.name.endswith('-link'))
            else:
                yield from sorted(p for p in named.iterdir() if re.fullmatch(r'[A-Za-z0-9_]+', p.name))

    def eligible(self, link):
        if self.bootloader() == 'systemd-boot':
            return (link / 'boot.json').is_file()
        return (link / 'nixos-version').exists()

    def retained(self):
        limit = int(self.env.get('AURORA_CONFIGURATION_LIMIT', '100'))
        is_systemd_boot = self.bootloader() == 'systemd-boot'
        entries = {}

        def add(name, entry):
            entries[name] = entry
            for special in sorted((entry.toplevel / 'specialisation').glob('*')):
                entries[f'{name}/{special.name}'] = Entry(special, entry.profile, entry.number)
            if is_systemd_boot:
                boot_json = entry.toplevel / 'boot.json'
                if boot_json.is_file():
                    try:
                        doc = json.loads(boot_json.read_text(encoding='utf-8'))
                    except (OSError, ValueError):
                        doc = None
                    specs = doc.get('org.nixos.specialisation.v1') if isinstance(doc, dict) else None
                    if isinstance(specs, dict):
                        for spec_name, child in sorted(specs.items()):
                            key = f'{name}/{spec_name}'
                            if key in entries or not isinstance(child, dict):
                                continue
                            main = child.get('org.nixos.bootspec.v1')
                            toplevel = main.get('toplevel') if isinstance(main, dict) else None
                            if isinstance(toplevel, str) and toplevel:
                                entries[key] = Entry(self.path(toplevel), entry.profile, entry.number)

        for profile in self.profiles():
            links = []
            for link in profile.parent.glob(glob.escape(profile.name) + '-*-link'):
                match = re.fullmatch(re.escape(profile.name) + r'-([0-9]+)-link', link.name)
                if match:
                    links.append((int(match[1]), link))
            for count, (number, link) in enumerate(sorted(links, reverse=True)):
                # Both loaders count skipped entries toward the limit. GRUB's
                # configurationLimit = 0 emits zero historical entries, whereas
                # systemd-boot maps null (unlimited) to 0.
                if is_systemd_boot:
                    if limit > 0 and count >= limit:
                        break
                elif count >= limit:
                    break
                if self.eligible(link):
                    add(f'{profile.name}-{number}', Entry(link, profile, number))
        toplevel = self.env.get('AURORA_TOPLEVEL', '')
        if toplevel:
            installing = self.path(toplevel)
            if not any(os.path.realpath(e.toplevel) == os.path.realpath(installing) for e in entries.values()):
                add('the configuration being installed', Entry(installing))
        return entries

    def generations(self):
        if self._generations is not None:
            return self._generations
        entries = self.retained()
        declared = {name: read_generation(entry.toplevel / 'aurora-dtb-abi') for name, entry in entries.items()}
        kernels = {name: os.path.realpath(entry.toplevel / 'kernel') for name, entry in entries.items()}
        # A generation built before the declaration existed boots the same
        # kernel, device trees included, as any generation that shares its
        # store path, so it shares that kernel's generation.
        known = {}
        for name, value in declared.items():
            if value is not None:
                known.setdefault(kernels[name], []).append(value)
        self._generations = {name: value if value is not None else min(known.get(kernels[name], [1]))
                             for name, value in declared.items()}
        return self._generations

    # bootchain.Update's commit-time recheck asks for these.

    def kernel_images(self):
        return {name: entry.toplevel for name, entry in self.retained().items()}

    def generation(self, version):
        return self.generations()[version]

    def stage2_generation(self):
        directory = self.path(self.env['AURORA_STAGE2_DIR'])
        value = read_generation(directory / 'dtb-abi')
        return 0 if value is None else value

    def check_generations(self):
        selected = self.stage2_generation()
        self.selected_generation = selected
        entries = self.retained()
        older = [(name, value) for name, value in self.generations().items() if value < selected]
        if not older:
            return
        listing = ', '.join(f'{name} (generation {value})' for name, value in older)
        commands = []
        for profile in sorted({entries[name].profile for name, _ in older if entries[name].profile}):
            numbers = sorted({entries[name].number for name, _ in older if entries[name].profile == profile})
            commands.append(f'sudo nix-env --profile {profile} --delete-generations '
                            + ' '.join(map(str, numbers)))
        removal = (f'remove them with `{"; ".join(commands)}`' if commands
                   else 'install a configuration whose kernel declares it')
        loader = 'systemd-boot' if self.bootloader() == 'systemd-boot' else 'GRUB'
        raise Refused(f'this Stage 2 uses DT ABI generation {selected}, but {loader} still lists {listing}, '
                      'whose kernels need an older generation. Stage 2 and the boot menu are kept. '
                      f'After checking that a configuration you keep boots, {removal} '
                      'and run `sudo nixos-rebuild boot` again. No generation is removed automatically.')

    # The trial, as bootchain.Update stages it.

    def withdraw(self, digest):
        """Disarm this ESP's own untried candidate unless it is `digest`.

        Returns True when that candidate is already armed. 'armed' on the
        ESP means Stage 1 never spent the marker, so the candidate never
        booted, and its attempt record goes with it.
        """
        marker = self.path(self.env['ESP_ROOT']) / 'aura-try'
        if not marker.exists() and not marker.is_symlink():
            return False
        target, candidate, receipt, marker, relative = self.trial_paths()
        if self.marker(marker) != ('armed', relative):
            return False
        details = json.loads(receipt.read_text())
        if details.get('sha256') == digest:
            return True
        marker.unlink()
        bootchain.sync_dir(marker.parent)
        self.flush_esp()
        self.validate_version(details['kernel'])
        (self.path('/var/lib/aurora-stage2/attempts') / details['kernel']).unlink(missing_ok=True)
        candidate.unlink(missing_ok=True)
        receipt.unlink(missing_ok=True)
        bootchain.sync_dir(target.parent)
        print(f'Withdrew the untried Stage 2 trial {relative}: this install selects another image')
        return False

    def stage_trial(self, selected, payload):
        # bootchain.py withdraws an armed candidate that fails its Stage 1 or downgrade check.
        if self.withdraw(selected) and self.stage2_hold(self.target(), payload) is None:
            print(f'Stage 2 trial {selected} is already armed')
            return
        super().stage_trial(selected, payload)

    def replace(self, target, previous, payload):
        """bootchain.Update.apply's direct replacement, for Stage 1 without aura-try."""
        fd, name = tempfile.mkstemp(prefix=f'.{target.name}.', dir=target.parent)
        staged = Path(name)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(payload)
                stream.flush()
                os.fchmod(stream.fileno(), 0o644)
                os.fsync(stream.fileno())
            if staged.read_bytes() != payload:
                raise Refused('the copy written to the ESP does not verify')
            if previous is not None:
                bootchain.replace_file(target.with_name(target.name + '.old'), previous)
            os.replace(staged, target)
            bootchain.sync_dir(target.parent)
        finally:
            staged.unlink(missing_ok=True)
        print(f'Stage 2 updated at {target}; the previous one is m1n1/{target.name}.old')

    # Entry points.

    def selected_source(self):
        """The Stage 2 file this Mac takes from the build, as install-stage2.sh selects it."""
        directory = self.path(self.env['AURORA_STAGE2_DIR'])
        board = self.ctxr_board()
        if board:
            return directory / 'ctxr' / f'boot-ctxr-{board.removeprefix("apple,")}.bin', self.boot_name('boot-ctxr.bin')
        return directory / 'boot.bin', self.boot_name('boot.bin')

    def check(self):
        """Before a switch: refuse a Stage 2 change the listed generations cannot boot."""
        source, name = self.selected_source()
        target = self.path(self.env.get('ESP_ROOT', '/boot/efi')) / 'm1n1' / name
        self.check_other_trial(target)
        if not source.is_file():
            return  # The installer only warns; nothing is written.
        self.check_boot_file(target)
        payload = source.read_bytes()
        try:
            # The bytes install would write; a signing failure is install's to report.
            payload = self.sign(payload)
        except Refused:
            pass
        try:
            if target.read_bytes() == payload:
                return
        except OSError:
            pass
        if target.is_file() and self.stage2_hold(target, payload):
            return  # install leaves the ESP Stage 2 as it is, so no generation loses its trees.
        self.check_generations()

    def install(self):
        payload = self.path(self.env['AURORA_STAGE2_SOURCE']).read_bytes()
        if hashlib.sha256(payload).hexdigest() != self.env.get('AURORA_STAGE2_SHA256'):
            raise Refused('the Stage 2 input does not match its digest')
        # The built image as aurora-secboot's stage2 hook returns it: signed with the owner's
        # Stage 2 key when signing is on (AURORA_STAGE2_SIGNER), else unchanged. The signature is
        # deterministic, so reinstalling the same image with the same key writes nothing.
        payload = self.sign(payload)
        digest = hashlib.sha256(payload).hexdigest()
        target = self.target()
        if target.is_symlink():
            raise Refused('Stage 2 target is a symlink')
        self.check_boot_file(target)
        self.check_other_trial(target)
        previous = target.read_bytes() if target.exists() else None
        if previous == payload:
            # Back to the live image: a newer candidate must not boot instead.
            self.withdraw(digest)
            return
        if previous is not None and (hold := self.stage2_hold(target, payload)):
            # The ESP stays as it is, so the DT ABI check of the listed generations
            # does not apply; keep() still refuses a kernel the held image can't boot.
            self.selected_generation = self.stage2_generation()
            if self.supports_trial():
                self.stage_trial(digest, payload)  # Withdraws a stale armed candidate, then keeps.
            else:
                self.keep(digest, target, hold)
            return
        self.check_generations()
        mirror_identity(self.root, self.env)
        if previous is not None and self.supports_trial():
            self.stage_trial(digest, payload)
        else:
            self.verify_sep_identity_mirror(target)
            self.replace(target, previous, payload)
        self.consume_downgrade_flag()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--boot-file', choices=BOOT_FILES,
                        help='the m1n1/ file the enrolled Stage 1 loads, when it is not the packaged one')
    parser.add_argument('mode', choices=('install', 'check', 'commit', 'guard'))
    args = parser.parse_args(argv)
    env = dict(os.environ)
    if env.get('AURORA_STAGE2_DIR'):
        aura_bin = env['AURORA_STAGE2_DIR'] + '/aura.bin'
        env.setdefault('AURORA_MONITOR_FREE_MARKER', env['AURORA_STAGE2_DIR'] + '/monitor-free')
        env['AURA'] = aura_bin
        env['M1N1'] = aura_bin
    kept = {
        'install': 'the ESP Stage 2 was left unchanged',
        'check': 'the boot menu and Stage 2 were left unchanged',
        'commit': 'the live Stage 2 and the trial evidence were kept',
        'guard': 'the trial was left as it is',
    }[args.mode]
    try:
        root = Path(env.get('AURORA_STAGE2_ROOT', '/'))
        if args.mode == 'commit':
            # Wait before locking so the guard can recover a trial that never settles.
            NixosUpdate(root, env, boot_file=args.boot_file).wait_for_trial_probes()
        # One lock for bootloader installs and the boot-time services.
        lock = Path(env.get('AURORA_STAGE2_LOCK', '/run/lock/aurora-stage2.lock'))
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open('a') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            update = NixosUpdate(root, env, boot_file=args.boot_file)
            getattr(update, args.mode)()
    except (Refused, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f'aurora-stage2 {args.mode}: {error}; {kept}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
