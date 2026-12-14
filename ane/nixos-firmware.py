"""Keep downloaded bytes local; hardware.firmware publishes only owner inputs."""
from pathlib import Path


def replace_required(text, old, new):
    assert old in text, f"expected pattern not found in omarchy-ane-firmware-fetch: {old!r}"
    return text.replace(old, new)


p = Path('packaging/omarchy-ane-firmware-fetch')
s = p.read_text()
# Fetch and diagnostics use the staging tree. Checks must inspect the activated
# firmware tree instead: a staged file alone cannot be loaded by the kernel.
s = replace_required(s, 'usr/lib/firmware', 'var/lib/aurora/ane-firmware')
# Diagnostics in vendor_copy/loader_copy describe the active fallback.
s = replace_required(s, "root / 'var/lib/aurora/ane-firmware' / name",
                     "root / 'run/current-system/firmware' / name")
s = replace_required(s, 'VENDOR = "var/lib/aurora/ane-firmware/vendor"',
                     'VENDOR = "run/aurora-firmware/vendorfw"')
a = s.index('def check(root):')
s = s[:a] + replace_required(s[a:], 'dest = root / "var/lib/aurora/ane-firmware" / name',
                             'dest = root / "run/current-system/firmware" / name')
nixos_hint = 'Fetch firmware, configure aurora.ane.firmwarePackage, then rebuild NixOS'
s = replace_required(s, 'is missing. Run: sudo omarchy-ane-firmware-fetch',
                     f'is missing. {nixos_hint}')
s = replace_required(s, '{e}. Run: sudo omarchy-ane-firmware-fetch',
                     f'{{e}}. {nixos_hint}')
s = replace_required(s, 'then reboot.',
                     'then configure aurora.ane.firmwarePackage and rebuild NixOS.')
p.write_text(s)
