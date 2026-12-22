"""Checks for NixOS kernel ccache, parallel prepare, and nproc cores."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class KernelBuildCacheTests(unittest.TestCase):
    def test_checks_workflow_uses_nproc_sandbox_path_and_kernel_ccache(self):
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        hardware = workflow.split('  hardware:\n', 1)[1].split('  pool:\n', 1)[0]

        self.assertIn('extra-sandbox-paths = /var/cache/aurora-ccache?', hardware)
        self.assertIn('cores=$(nproc)', hardware)
        self.assertIn('if [[ $PACKAGE == firefox ]]; then', hardware)
        self.assertIn('echo "Build parallelism: $cores cores (nproc=$(nproc))"', hardware)
        self.assertIn('nix build --max-jobs 1 --cores "$cores"', hardware)

        # A directory the runner does not own makes tar fail on restore.
        self.assertIn('sudo install -d -m 1777 -o "$(id -u)" -g "$(id -g)" /var/cache/aurora-ccache', hardware)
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
            "if: success() && contains(fromJSON('[\"kernel\",\"kernel-edge\",\"mesa\",\"graphics\",\"flatpak-gl\"]'), matrix.package) "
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
        # A store path in the compiler arguments changes every cache key.
        self.assertIn('set -- "\'\'${@//"$AURORA_KERNEL_SOURCE"/"$AURORA_KERNEL_SOURCE_LINK"}"', kernel_nix)
        self.assertNotIn('export CCACHE_BASEDIR', kernel_nix)
        self.assertIn('ln -s -- "$PWD" "$AURORA_KERNEL_SOURCE_LINK"', kernel_nix)
        self.assertIn('auroraKernelCc = writeShellScriptBin "aurora-kernel-cc"', kernel_nix)
        self.assertIn('if [ -d /var/cache/aurora-ccache ] && [ -w /var/cache/aurora-ccache ]; then', kernel_nix)
        for setting in (
            'export CCACHE_DIR=/var/cache/aurora-ccache',
            'export CCACHE_MAXSIZE=5G',
            'export CCACHE_COMPRESSION=true',
            'export CCACHE_COMPRESSIONLEVEL=6',
            'export CCACHE_COMPILERCHECK=content',
            'export CCACHE_NOHASHDIR=true',
            'export CCACHE_SLOPPINESS=time_macros,include_file_mtime,include_file_ctime,random_seed',
            'export CCACHE_UMASK=000',
            'exec ${ccache}/bin/ccache ${llvmPackages.clang-unwrapped}/bin/clang "$@"',
            'exec ${llvmPackages.clang-unwrapped}/bin/clang "$@"',
        ):
            self.assertIn(setting, kernel_nix)
        self.assertIn('"CC=${auroraKernelCc}/bin/aurora-kernel-cc"', kernel_nix)
        self.assertIn('make -j"$NIX_BUILD_CORES" "\'\'${makeFlags[@]}" prepare', kernel_nix)

        # Verify checks/kernel-overrides.nix make() stub accepts leading -j flags.
        overrides_check = (ROOT / 'checks/kernel-overrides.nix').read_text()
        self.assertIn('while [[ $# -gt 1 && $1 == -* ]]; do', overrides_check)


if __name__ == '__main__':
    unittest.main()
