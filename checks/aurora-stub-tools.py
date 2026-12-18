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
