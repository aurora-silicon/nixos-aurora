"""Offline regression: staging a pin cannot make --check claim it is active."""
from pathlib import Path
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import contextlib
import io
import sys
import tempfile

# Validation must not add __pycache__ files to the installed package output.
sys.dont_write_bytecode = True

spec = spec_from_loader('fetch', SourceFileLoader('fetch', sys.argv[1]))
f = module_from_spec(spec)
spec.loader.exec_module(f)
with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    dt = root / 'sys/firmware/devicetree/base'
    dt.mkdir(parents=True)
    (dt / 'compatible').write_bytes(b'apple,t8112\0')
    # No firmware bytes: the test substitutes only verification and checks
    # which paths the installed tool reads and writes.
    f.verify = lambda data, size, sha: None
    _, name, size, sha = f.FETCH['apple,t8112'][:4]
    staged = root / 'var/lib/aurora/ane-firmware' / name
    # Exercise the real destination/atomic-install code with synthetic input;
    # these replacements ensure that no network or Apple payload is involved.
    (dt / 'chosen').mkdir()
    (dt / 'chosen/asahi,os-fw-version').write_bytes(b'13.5\0')
    f.fetch_member = lambda url, member: b'test placeholder'
    f.im4p_payload = lambda blob: blob
    assert f.main(['--root', str(root)]) == 0
    assert staged.read_bytes() == b'test placeholder'
    assert not (root / 'usr/lib/firmware').exists()
    assert f.VENDOR == 'run/aurora-firmware/vendorfw'
    missing_err = io.StringIO()
    with contextlib.redirect_stderr(missing_err):
        assert f.main(['--root', str(root), '--check']) == 1
    assert 'aurora.ane.firmwarePackage' in missing_err.getvalue()
    assert 'rebuild NixOS' in missing_err.getvalue()
    active = root / 'run/current-system/firmware' / name
    active.parent.mkdir(parents=True)
    active.write_bytes(b'test placeholder')
    assert f.main(['--root', str(root), '--check']) == 0
    # A wrong-pin active image must fail --check and direct the owner to rebuild NixOS.
    def verify(data, size, sha):
        if data.startswith(b'conflicting'):
            raise f.Refuse('wrong pin')
    f.verify = verify
    active.write_bytes(b'conflicting active')
    mismatch_err = io.StringIO()
    with contextlib.redirect_stderr(mismatch_err):
        assert f.main(['--root', str(root), '--check']) == 1
    assert 'aurora.ane.firmwarePackage' in mismatch_err.getvalue()
    assert 'rebuild NixOS' in mismatch_err.getvalue()
    active.write_bytes(b'test placeholder')
    assert f.main(['--root', str(root), '--check']) == 0
    # Detect an earlier vendor image before accepting the store fallback.
    vendor = root / f.VENDOR / name
    vendor.parent.mkdir(parents=True)
    vendor.write_bytes(b'conflicting placeholder')
    with contextlib.redirect_stderr(io.StringIO()):
        assert f.main(['--root', str(root), '--check']) == 1
print('NixOS staged, activated, and shadowed firmware checks: PASS')
