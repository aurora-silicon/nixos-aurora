"""Checks for NixOS kernel ccache, parallel prepare/verify, and nproc cores."""
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MARKER = b'~Module signature appended~\n'


def _sign_ko(body: bytes, cert_pem: Path, key_pem: Path, tmp: Path) -> bytes:
    body_file = tmp / 'body.bin'
    sig_file = tmp / 'sig.der'
    body_file.write_bytes(body)
    subprocess.run(
        [
            'openssl', 'cms', '-sign', '-nocerts', '-noattr', '-binary',
            '-in', str(body_file), '-inkey', str(key_pem), '-signer', str(cert_pem),
            '-outform', 'DER', '-out', str(sig_file), '-md', 'sha256',
        ],
        check=True,
        capture_output=True,
    )
    sig = sig_file.read_bytes()
    # struct module_signature: 8 zero/info bytes + big-endian uint32 sig_len.
    header = struct.pack('>8sI', b'\x00\x00\x02\x00\x00\x00\x00\x00', len(sig))
    return body + sig + header + MARKER


class KernelBuildCacheTests(unittest.TestCase):
    def test_checks_workflow_uses_nproc_sandbox_path_and_kernel_ccache(self):
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        hardware = workflow.split('  hardware:\n', 1)[1].split('  pool:\n', 1)[0]

        self.assertIn('extra-sandbox-paths = /var/cache/aurora-ccache?', hardware)
        self.assertIn('cores=$(nproc)', hardware)
        self.assertIn('if [[ $PACKAGE == firefox ]]; then', hardware)
        self.assertIn('echo "Build parallelism: $cores cores (nproc=$(nproc))"', hardware)
        self.assertIn('nix build --max-jobs 1 --cores "$cores"', hardware)

        self.assertIn('sudo mkdir -p /var/cache/aurora-ccache && sudo chmod 1777 /var/cache/aurora-ccache', hardware)
        self.assertIn('sudo chmod -R a+rwX /var/cache/aurora-ccache && sudo chmod 1777 /var/cache/aurora-ccache', hardware)

        expected_key = (
            "nix-kernel-ccache-v1-${{ matrix.package }}-${{ runner.arch }}-"
            "${{ hashFiles('kernel/config', 'kernel/nixos.config', 'flake.lock') }}-${{ github.run_id }}"
        )
        expected_restore_1 = (
            "nix-kernel-ccache-v1-${{ matrix.package }}-${{ runner.arch }}-"
            "${{ hashFiles('kernel/config', 'kernel/nixos.config', 'flake.lock') }}-"
        )
        expected_restore_2 = "nix-kernel-ccache-v1-${{ matrix.package }}-${{ runner.arch }}-"
        self.assertIn('uses: actions/cache/restore@0057852bfaa89a56745cba8c7296529d2fc39830', hardware)
        self.assertIn(f'key: {expected_key}', hardware)
        self.assertIn(expected_restore_1, hardware)
        self.assertIn(expected_restore_2, hardware)

        self.assertIn('uses: actions/cache/save@0057852bfaa89a56745cba8c7296529d2fc39830', hardware)
        self.assertIn(
            "if: success() && (matrix.package == 'kernel' || matrix.package == 'kernel-edge') "
            "&& github.ref == 'refs/heads/main' && github.event_name != 'pull_request'",
            hardware,
        )
        self.assertIn('du -sh /var/cache/aurora-ccache', hardware)

    def test_kernel_nix_and_overlay_wire_conditional_ccache_and_parallel_prepare(self):
        overlay = (ROOT / 'overlay.nix').read_text()
        self.assertRegex(
            overlay,
            r'inherit \(final\)[^;]*\bwriteShellScriptBin\b[^;]*\bccache\b',
        )

        kernel_nix = (ROOT / 'pkgs/kernel.nix').read_text()
        self.assertIn('writeShellScriptBin, ccache,', kernel_nix)
        self.assertIn('auroraKernelCc = writeShellScriptBin "aurora-kernel-cc"', kernel_nix)
        self.assertIn('if [ -d /var/cache/aurora-ccache ] && [ -w /var/cache/aurora-ccache ]; then', kernel_nix)
        for setting in (
            'export CCACHE_DIR=/var/cache/aurora-ccache',
            'export CCACHE_MAXSIZE=5G',
            'export CCACHE_COMPRESSION=true',
            'export CCACHE_COMPRESSIONLEVEL=6',
            'export CCACHE_COMPILERCHECK=content',
            'export CCACHE_NOHASHDIR=true',
            'export CCACHE_BASEDIR="\'\'${NIX_BUILD_TOP:-/build}"',
            'export CCACHE_SLOPPINESS=time_macros,include_file_mtime,include_file_ctime,random_seed',
            'export CCACHE_UMASK=000',
            'exec ${ccache}/bin/ccache ${llvmPackages.clang-unwrapped}/bin/clang "$@"',
            'exec ${llvmPackages.clang-unwrapped}/bin/clang "$@"',
        ):
            self.assertIn(setting, kernel_nix)
        self.assertIn('"CC=${auroraKernelCc}/bin/aurora-kernel-cc"', kernel_nix)
        self.assertIn('make -j"$NIX_BUILD_CORES" "\'\'${makeFlags[@]}" prepare', kernel_nix)
        self.assertIn('xargs -0 -r -P "\'\'${NIX_BUILD_CORES:-1}"', kernel_nix)

        # Verify checks/kernel-overrides.nix make() stub accepts leading -j flags.
        overrides_check = (ROOT / 'checks/kernel-overrides.nix').read_text()
        self.assertIn('while [[ $# -gt 1 && $1 == -* ]]; do', overrides_check)

    @unittest.skipUnless(shutil.which('openssl'), 'openssl not installed')
    def test_parallel_postinstall_signature_verifier_checks_signed_and_bad_modules(self):
        kernel_nix = (ROOT / 'pkgs/kernel.nix').read_text()
        m = re.search(
            r'(verify_dir=\$\(mktemp -d.*?if \(\( bad > 0 \)\);\s*then\s*exit 1\s*fi)',
            kernel_nix,
            re.S,
        )
        self.assertIsNotNone(m, 'could not extract parallel signature verify block from pkgs/kernel.nix')
        # Unescape Nix indented-string ''${ -> ${.
        snippet = m.group(1).replace("''${", "${")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            key_pem = tmp / 'key.pem'
            cert_pem = tmp / 'cert.pem'
            cert_der = tmp / 'signing_key.x509'
            subprocess.run(
                [
                    'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                    '-keyout', str(key_pem), '-out', str(cert_pem),
                    '-subj', '/CN=Aurora Test Signing Key', '-days', '1',
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ['openssl', 'x509', '-in', str(cert_pem), '-outform', 'DER', '-out', str(cert_der)],
                check=True,
                capture_output=True,
            )

            moddir = tmp / 'modules'
            moddir.mkdir()
            for i in range(20):
                ko_bytes = _sign_ko(f'module payload {i}\n'.encode() * 64, cert_pem, key_pem, tmp)
                (moddir / f'mod_{i:02d}.ko').write_bytes(ko_bytes)

            work_tmp = tmp / 'work_tmp'
            work_tmp.mkdir()
            script = (
                'set -eu\n'
                f'openssl={shutil.which("openssl")}\n'
                f'cert={cert_der}\n'
                f'moddir={moddir}\n'
                f'TMPDIR={work_tmp}\n'
                'NIX_BUILD_CORES=4\n'
                + snippet
                + '\n'
            )

            # All 20 valid modules should pass with exact count.
            ok = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn(': 20, other: 0', ok.stdout)
            self.assertEqual(list(work_tmp.iterdir()), [], 'verify_dir was not cleaned up')

            # Add 1 unsigned module and 1 tampered module -> must fail with bad == 2.
            (moddir / 'unsigned.ko').write_bytes(b'unsigned module data')
            tampered = bytearray(_sign_ko(b'tampered payload' * 32, cert_pem, key_pem, tmp))
            tampered[0] ^= 0xFF
            (moddir / 'tampered.ko').write_bytes(bytes(tampered))

            fail = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
            self.assertNotEqual(fail.returncode, 0)
            self.assertIn(': 20, other: 2', fail.stdout)
            self.assertIn('module not signed by the built-in certificate:', fail.stderr)
            self.assertIn('unsigned.ko', fail.stderr)
            self.assertIn('tampered.ko', fail.stderr)
            self.assertEqual(list(work_tmp.iterdir()), [], 'verify_dir was not cleaned up on failure')


if __name__ == '__main__':
    unittest.main()
