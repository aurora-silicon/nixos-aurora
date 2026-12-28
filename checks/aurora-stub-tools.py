machine.start()
machine.wait_for_unit("multi-user.target")

# Boot cleanly with zero failed units.
failed = machine.succeed("systemctl --failed --no-legend").strip()
assert failed == "", f"unexpected failed units: {failed}"

# Resolve the packaged aurora-stub-tools store path from the system profile.
store = machine.succeed(
    'dirname "$(dirname "$(readlink -f /run/current-system/sw/bin/aurora-stub)")"'
).strip()
assert store.startswith("/nix/store/"), f"unexpected store path: {store}"

# Verify /etc/aurora/channel pins the beta channel.
channel = machine.succeed("cat /etc/aurora/channel")
assert channel == "beta\n", f"unexpected /etc/aurora/channel: {channel!r}"

# Verify aurora-stub-finish.service is wired into multi-user.target, points at
# the packaged store binary, preserves both guards, and stays inert on a normal
# boot without staged upgrade state or Apple device-tree properties.
machine.succeed(
    "test -L /etc/systemd/system/multi-user.target.wants/aurora-stub-finish.service"
)
props = {}
for line in machine.succeed(
    "systemctl show -p LoadState -p ActiveState -p ConditionResult aurora-stub-finish.service"
).strip().splitlines():
    if "=" in line:
        k, v = line.split("=", 1)
        props[k] = v
assert props.get("LoadState") == "loaded", f"unexpected unit properties: {props}"
assert props.get("ActiveState") == "inactive", f"unit should stay inert: {props}"
assert props.get("ConditionResult") == "no", f"conditions should guard unit: {props}"

unit_cat = machine.succeed("systemctl cat aurora-stub-finish.service")
assert f"ExecStart={store}/bin/aurora-stub finish-upgrade" in unit_cat, unit_cat
assert "ConditionPathExistsGlob=/var/lib/aurora-stub/*.upgrade-state.json" in unit_cat, unit_cat
assert "ConditionPathExists=/proc/device-tree/chosen/apfs-preboot-uuid" in unit_cat, unit_cat

# Explicit start while conditions are unmet stays skipped and leaves 0 failed units.
machine.succeed("systemctl start aurora-stub-finish.service")
assert machine.succeed("systemctl --failed --no-legend").strip() == ""
assert (
    machine.succeed("systemctl show -p ConditionResult --value aurora-stub-finish.service").strip()
    == "no"
)

# Verify the 11 normalized 0444 root:root regular trust files in the Nix store.
expected_trust = sorted([
    "root-ed25519.der",
    "root-mldsa87.der",
    "root-pins.sha384",
    "beta.pub",
    "beta-mldsa65.der",
    "beta-subkey-cert.txt",
    "beta-subkey-cert.root-ed25519.sig",
    "beta-subkey-cert.root-mldsa87.sig",
    "revoked-subkeys.txt",
    "revoked-subkeys.root-ed25519.sig",
    "revoked-subkeys.root-mldsa87.sig",
])
raw_entries = machine.succeed(
    f"find {store}/share/aurora-stub/keys/stage1-metadata -mindepth 1 -maxdepth 1 "
    "-printf '%f %y %m %U:%G\\n' | sort"
).strip().splitlines()
assert len(raw_entries) == 11, f"expected 11 trust files, got {raw_entries}"
seen_names = []
for entry in raw_entries:
    name, ftype, mode, owner = entry.split(" ")
    assert ftype == "f", f"{name} is not a regular file (type={ftype})"
    assert mode == "444", f"{name} has mode {mode}, expected 444"
    assert owner == "0:0", f"{name} has owner {owner}, expected 0:0"
    seen_names.append(name)
assert sorted(seen_names) == expected_trust, f"trust file mismatch: {seen_names}"

# Verify both shipped Recovery shell helpers preserve plain #!/bin/sh.
for helper_name in ("aurora-stage1-enrol.sh", "aurora-auth-pty.sh"):
    helper_path = f"{store}/lib/aurora/{helper_name}"
    machine.succeed(f"test -f {helper_path} && test -x {helper_path}")
    shebang = machine.succeed(f"head -n 1 {helper_path}")
    assert shebang == "#!/bin/sh\n", f"{helper_path} has wrong shebang: {shebang!r}"

# Verify system PATH discovery and bare-PATH execution via the wrappers.
machine.succeed("command -v aurora-upgrade aurora-stub apfuse aurora-esp-check")
for want_rc, banner, cmd in [
    (0, "usage: aurora-upgrade", "/run/current-system/sw/bin/aurora-upgrade --help"),
    (0, "usage:", "/run/current-system/sw/bin/aurora-esp-check --help"),
    (2, "usage: aurora-stub <command>", "/run/current-system/sw/bin/aurora-stub --help"),
    (2, "usage: apfuse <command>", "/run/current-system/sw/bin/apfuse --help"),
]:
    rc, out = machine.execute(f"env -i PATH=/nonexistent {cmd} 2>&1")
    assert rc == want_rc, f"{cmd} exited {rc}, expected {want_rc}: {out}"
    assert banner in out, f"{cmd} missing {banner!r}: {out}"

# Verify aurora-upgrade's wrapper suffixes PATH with all required sibling and
# system tools while preserving caller PATH precedence.
import re

wrapper_text = machine.succeed(f"cat {store}/bin/aurora-upgrade")
wrapper_bins = re.findall(r"/nix/store/[^'\":\s]+/bin", wrapper_text)
assert f"{store}/bin" in wrapper_bins, f"store bin missing from wrapper: {wrapper_text}"
wrapped_path = ":".join(dict.fromkeys(wrapper_bins))
machine.succeed(
    f"env -i PATH='{wrapped_path}' /bin/sh -c "
    "'for t in aurora-stub apfuse aurora-bless aurora-nvram zstd curl sfdisk; do "
    'command -v "$t" >/dev/null || { echo "missing $t" >&2; exit 1; }; '
    "done'"
)

# Verify caller PATH overrides still win over --suffix PATH.
machine.succeed("mkdir -p /tmp/override-bin")
machine.succeed(
    "cat > /tmp/override-bin/curl <<'EOF'\n"
    "#!/bin/sh\n"
    "echo OVERRIDE_CURL_INVOKED >&2\n"
    "exit 99\n"
    "EOF\n"
    "chmod 0755 /tmp/override-bin/curl"
)
rc_ov, out_ov = machine.execute(
    "env -i PATH=/tmp/override-bin /run/current-system/sw/bin/aurora-stub upgrade-aura --list 2>&1"
)
assert rc_ov == 1, f"override probe exited {rc_ov}, expected 1: {out_ov}"
assert "OVERRIDE_CURL_INVOKED" in out_ov, f"caller PATH override did not win: {out_ov}"

# Verify unmodified bare-PATH upgrade-aura --list authenticates the 11 normalized
# 0444 store trust files with store OpenSSL (hybrid::load succeeds) and reaches
# wrapped runtime curl (failing closed with rc=1 only because the VM is offline).
rc_list, out_list = machine.execute(
    "env -i PATH=/nonexistent /run/current-system/sw/bin/aurora-stub upgrade-aura --list 2>&1"
)
assert rc_list == 1, f"upgrade-aura --list exited {rc_list}, expected 1 offline: {out_list}"
assert "Configured channel: beta" in out_list, out_list
assert "no verified Stage 1 releases available" in out_list, out_list
assert (
    "stable: unavailable (refusing: no packaged signing key pin for the stable Stage 1 channel)"
    in out_list
), out_list
beta_lines = [line for line in out_list.splitlines() if line.startswith("beta:")]
assert len(beta_lines) == 1, f"expected single beta line: {out_list}"
beta_lower = beta_lines[0].lower()
assert "curl" in beta_lower, f"beta line did not reach wrapped curl after hybrid::load: {beta_lines[0]}"
for forbidden in (
    "no such file",
    "invalid packaged",
    "cannot open packaged",
    "openssl",
    "certificate",
    "revok",
):
    assert forbidden not in beta_lower, f"unexpected trust/wrapper error ({forbidden}): {beta_lines[0]}"

# Verify the deferrable login upgrade offer wired by modules/hardware.nix:
# silent on non-Apple VM boot with zero leaked shell symbols, handles canonical
# (aurora,*) and legacy (asahi,*) DT keys, offers one-shot upgrade on Asahi 13.5 /
# Gravity 26.6.2, offers Stage 1 upgrade on 27.2+b17/b21.2/v1.4.14, guides
# NixOS Stage 2 update when Stage 1 is b23 but Stage 2 is stale/missing, stays
# silent when Stage 1+2 are both b23, honors permanent and timed deferrals
# (including for blocked system firmware), and never uses "convert" wording.
quiet_vm = machine.succeed(
    "bash -ilc 'type aura_ge_b23 >/dev/null 2>&1 && echo LEAK_FN; "
    "test -n \"${os_fw:-}\" && echo LEAK_VAR; true' 2>&1"
)
assert "Aurora Linux" not in quiet_vm, f"non-Apple VM should not print offer: {quiet_vm}"
assert "LEAK_" not in quiet_vm, f"login offer leaked shell symbols: {quiet_vm}"

machine.succeed(
    "mkdir -p /tmp/dt-asahi /tmp/dt-gravity /tmp/dt-canon-b17 /tmp/dt-b212 "
    "/tmp/dt-asahi272 /tmp/dt-s2-stale /tmp/dt-s2-missing /tmp/dt-uptodate "
    "/tmp/dt-sysfw-canon /tmp/offer-state"
)
machine.succeed(
    "printf '13.5\\0' > /tmp/dt-asahi/asahi,os-fw-version && "
    "printf '27.2\\0' > /tmp/dt-asahi/asahi,system-fw-version && "
    "printf 'v1.4.14\\0' > /tmp/dt-asahi/asahi,m1n1-stage1-version"
)
asahi_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-asahi AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "sudo aurora-stub upgrade-stub --version beta" in asahi_out, asahi_out
assert "keeps your configured channel unchanged" in asahi_out, asahi_out
assert "Stage 2 may arm independently" in asahi_out, asahi_out
assert "v1.0.0b23" in asahi_out, asahi_out
assert "Nothing runs automatically" in asahi_out, asahi_out
assert "convert" not in asahi_out.lower(), asahi_out

machine.succeed(
    "printf '26.6.2\\0' > /tmp/dt-gravity/asahi,os-fw-version && "
    "printf '27.2.1\\0' > /tmp/dt-gravity/asahi,system-fw-version"
)
grav_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-gravity AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "sudo aurora-stub upgrade-stub --version beta" in grav_out, grav_out
assert "convert" not in grav_out.lower(), grav_out

# Permanent and timed deferrals: future timestamp suppresses, expired timestamp re-shows.
machine.succeed("touch /tmp/offer-state/user-defer")
deferred_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-asahi AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "Aurora Linux" not in deferred_out, f"deferred offer should be silent: {deferred_out}"
machine.succeed("rm -f /tmp/offer-state/user-defer")

machine.succeed("echo $(( $(date +%s) + 3600 )) > /tmp/offer-state/offer-deferred")
future_defer_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-asahi AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "Aurora Linux" not in future_defer_out, f"future timed deferral should be silent: {future_defer_out}"

machine.succeed("echo $(( $(date +%s) - 60 )) > /tmp/offer-state/offer-deferred")
expired_defer_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-asahi AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "sudo aurora-stub upgrade-stub --version beta" in expired_defer_out, f"expired deferral should show offer: {expired_defer_out}"
machine.succeed("rm -f /tmp/offer-state/offer-deferred")

# Canonical-only aurora,* keys on 27.2 + b17 offer upgrade-aura.
machine.succeed(
    "printf '27.2\\0' > /tmp/dt-canon-b17/aurora,os-fw-version && "
    "printf '27.2\\0' > /tmp/dt-canon-b17/aurora,system-fw-version && "
    "printf '1.0.0b17\\0' > /tmp/dt-canon-b17/aurora,aura-stage1-version"
)
b17_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-canon-b17 AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "sudo aurora-stub upgrade-aura --version beta" in b17_out, b17_out
assert "keeps your configured channel unchanged" in b17_out, b17_out
assert "Stage 2 may arm independently" in b17_out, b17_out
assert "1.0.0b17" in b17_out, b17_out

# Point release 1.0.0b21.2 (and git suffix) must still offer upgrade-aura.
machine.succeed(
    "printf '27.2\\0' > /tmp/dt-b212/asahi,os-fw-version && "
    "printf '1.0.0b21.2-3-gabcdef12\\0' > /tmp/dt-b212/aurora,aura-stage1-version"
)
b212_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-b212 AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "sudo aurora-stub upgrade-aura --version beta" in b212_out, b212_out
assert "1.0.0b21.2-3-gabcdef12" in b212_out, b212_out

# Asahi v1.4.14 on 27.2 (legacy m1n1-stage1-version only) shows v1.4.14 and offers upgrade-aura.
machine.succeed(
    "printf '27.2\\0' > /tmp/dt-asahi272/asahi,os-fw-version && "
    "printf 'v1.4.14\\0' > /tmp/dt-asahi272/asahi,m1n1-stage1-version"
)
asahi272_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-asahi272 AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "sudo aurora-stub upgrade-aura --version beta" in asahi272_out, asahi272_out
assert "v1.4.14" in asahi272_out and "unknown" not in asahi272_out, asahi272_out

# Stage 1 b23 + known stale Stage 2 b22.1 follows managed/custom NixOS update
# paths and only suggests restarting if the updater armed a next-boot trial.
machine.succeed(
    "printf '27.2\\0' > /tmp/dt-s2-stale/aurora,os-fw-version && "
    "printf '27.2\\0' > /tmp/dt-s2-stale/aurora,system-fw-version && "
    "printf '1.0.0b23\\0' > /tmp/dt-s2-stale/aurora,aura-stage1-version && "
    "printf '1.0.0b22.1\\0' > /tmp/dt-s2-stale/aurora,aura-stage2-version"
)
s2_stale_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-s2-stale AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "Stage 2 update needed" in s2_stale_out, s2_stale_out
assert "1.0.0b22.1" in s2_stale_out, s2_stale_out
assert "sudo aurora-update" in s2_stale_out, s2_stale_out
assert "custom flake input" in s2_stale_out, s2_stale_out
assert "next-boot trial" in s2_stale_out, s2_stale_out
assert "aurora-stage2-commit.service" in s2_stale_out, s2_stale_out
assert "upgrade-aura" not in s2_stale_out, s2_stale_out
assert "nixos-rebuild" not in s2_stale_out, s2_stale_out
assert "reboot" not in s2_stale_out.lower(), s2_stale_out

# Stage 1 b23 with unavailable/missing Stage 2 reports version cannot be
# determined and suggests inspecting the boot configuration, with NO privileged
# command, update command, reboot, or restart instruction.
machine.succeed(
    "printf '27.2\\0' > /tmp/dt-s2-missing/aurora,os-fw-version && "
    "printf '1.0.0b23\\0' > /tmp/dt-s2-missing/aurora,aura-stage1-version"
)
s2_missing_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-s2-missing AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "unavailable" in s2_missing_out.lower(), s2_missing_out
assert "cannot be determined" in s2_missing_out.lower(), s2_missing_out
assert "boot configuration" in s2_missing_out.lower(), s2_missing_out
for forbidden in ("sudo", "nixos-rebuild", "aurora-update", "update-aura", "upgrade-aura", "reboot", "restart"):
    assert forbidden not in s2_missing_out.lower(), f"unexpected {forbidden!r} in missing-Stage-2 output: {s2_missing_out}"

# Matched 27.2 + b23 Stage 1 + b23 Stage 2 is silent.
machine.succeed(
    "printf '27.2\\0' > /tmp/dt-uptodate/aurora,os-fw-version && "
    "printf '27.2\\0' > /tmp/dt-uptodate/aurora,system-fw-version && "
    "printf '1.0.0b23\\0' > /tmp/dt-uptodate/aurora,aura-stage1-version && "
    "printf '1.0.0b23\\0' > /tmp/dt-uptodate/aurora,aura-stage2-version"
)
up_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-uptodate AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "Aurora Linux" not in up_out, f"up-to-date b23/b23 host should be silent: {up_out}"

# Canonical firmware floor check: sysfw < 27.2 advises macOS update and respects deferral.
machine.succeed(
    "printf '26.6.2\\0' > /tmp/dt-sysfw-canon/aurora,os-fw-version && "
    "printf '26.6.2\\0' > /tmp/dt-sysfw-canon/aurora,system-fw-version"
)
sysfw_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-sysfw-canon AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "Update macOS first" in sysfw_out, sysfw_out
assert "sudo aurora-stub upgrade-stub --version beta" in sysfw_out, sysfw_out
assert "keeps your configured channel unchanged" in sysfw_out, sysfw_out
assert "Stage 2 may arm independently" in sysfw_out, sysfw_out
assert "26.6.2" in sysfw_out, sysfw_out

machine.succeed("touch /tmp/offer-state/user-defer")
sysfw_deferred_out = machine.succeed(
    "AURORA_OFFER_CHOSEN_DIR=/tmp/dt-sysfw-canon AURORA_OFFER_STATE_DIR=/tmp/offer-state "
    "AURORA_OFFER_USER_DEFER=/tmp/offer-state/user-defer bash -ilc 'true'"
)
assert "Aurora Linux" not in sysfw_deferred_out, f"deferred sysfw notice should be silent: {sysfw_deferred_out}"
machine.succeed("rm -f /tmp/offer-state/user-defer")
