"""Apple GPU render-node readiness helper and NixOS module wiring."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'
SCRIPT = MODULES / 'aurora-gpu-ready.sh'


class GpuReadyScriptTests(unittest.TestCase):
    def make_stubs(self, root: Path, *, resolve_modules='aurora', blacklist_conf='',
                   udevadm_rc=0):
        bin_dir = root / 'bin'
        bin_dir.mkdir()
        modprobe_log = root / 'modprobe.log'
        udevadm_log = root / 'udevadm.log'

        modprobe = bin_dir / 'modprobe'
        modprobe.write_text(f'''#!/bin/bash
set -eu
case "${{1:-}}" in
  -c)
    cat <<'EOF'
{blacklist_conf}
EOF
    ;;
  -R)
    printf '%s\\n' {resolve_modules!r}
    ;;
  -b)
    printf '%s\\n' "$*" >> {str(modprobe_log)!r}
    ;;
  *)
    printf '%s\\n' "$*" >> {str(modprobe_log)!r}
    ;;
esac
''')
        modprobe.chmod(0o755)

        udevadm = bin_dir / 'udevadm'
        udevadm.write_text(f'''#!/bin/bash
set -eu
printf '%s\\n' "$*" >> {str(udevadm_log)!r}
exit {udevadm_rc}
''')
        udevadm.chmod(0o755)
        return modprobe, udevadm, modprobe_log, udevadm_log

    def run_helper(self, root: Path, *, modprobe: Path, udevadm: Path,
                   cmdline_text='', timeout='2', poll='0.02'):
        sysfs = root / 'sys'
        dev = root / 'dev'
        cmdline = root / 'cmdline'
        cmdline.write_text(cmdline_text)
        env = dict(
            os.environ,
            AURORA_GPU_SYSFS=str(sysfs),
            AURORA_GPU_DEV=str(dev),
            AURORA_GPU_CMDLINE=str(cmdline),
            AURORA_GPU_TIMEOUT=timeout,
            AURORA_GPU_POLL_INTERVAL=poll,
            AURORA_GPU_MODPROBE=str(modprobe),
            AURORA_GPU_UDEVADM=str(udevadm),
        )
        start = time.monotonic()
        proc = subprocess.run(
            ['bash', str(SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc, time.monotonic() - start

    def test_waits_for_async_render_node_and_triggers_modprobe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            modalias = 'of:NgpuT<NULL>Capple,agx-t6030Capple,agx-g15xCapple,agx-g15s'
            gpu_dev = root / 'sys/bus/platform/devices/292400000.gpu'
            gpu_dev.mkdir(parents=True)
            (gpu_dev / 'modalias').write_text(modalias + '\n')
            (root / 'dev/dri').mkdir(parents=True)
            modprobe, udevadm, modprobe_log, udevadm_log = self.make_stubs(root)

            def publish_later():
                time.sleep(0.15)
                (gpu_dev / 'drm/renderD128').mkdir(parents=True)
                (root / 'dev/dri/renderD128').touch()

            worker = threading.Thread(target=publish_later)
            worker.start()
            try:
                proc, elapsed = self.run_helper(
                    root, modprobe=modprobe, udevadm=udevadm, timeout='3'
                )
            finally:
                worker.join()

            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertGreaterEqual(elapsed, 0.12)
            self.assertIn(f'-b {modalias}', modprobe_log.read_text())
            self.assertRegex(
                udevadm_log.read_text().strip(),
                rf'^wait --timeout=\d+ {re.escape(str(root / "dev/dri/renderD128"))}$',
            )

    def test_no_apple_gpu_node_exits_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = root / 'sys/bus/platform/devices/virtio-mmio.0'
            other.mkdir(parents=True)
            (other / 'modalias').write_text('of:Nvirtio_mmioT<NULL>Cvirtio,mmio\n')
            modprobe, udevadm, modprobe_log, udevadm_log = self.make_stubs(root)

            proc, elapsed = self.run_helper(
                root, modprobe=modprobe, udevadm=udevadm, timeout='5'
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertLess(elapsed, 2.5)  # half of the timeout: it did not wait
            self.assertFalse(modprobe_log.exists())
            self.assertFalse(udevadm_log.exists())

    def test_blacklisted_gpu_module_exits_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gpu_dev = root / 'sys/bus/platform/devices/292400000.gpu'
            gpu_dev.mkdir(parents=True)
            (gpu_dev / 'modalias').write_text('of:NgpuT<NULL>Capple,agx-t6030\n')
            modprobe, udevadm, modprobe_log, udevadm_log = self.make_stubs(root)

            proc, elapsed = self.run_helper(
                root, modprobe=modprobe, udevadm=udevadm,
                cmdline_text='quiet modprobe.blacklist=aurora', timeout='5'
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertLess(elapsed, 2.5)  # half of the timeout: it did not wait
            self.assertFalse(modprobe_log.exists())
            self.assertFalse(udevadm_log.exists())

    def test_missing_render_node_times_out_cleanly_with_exit_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gpu_dev = root / 'sys/bus/platform/devices/292400000.gpu'
            gpu_dev.mkdir(parents=True)
            (gpu_dev / 'modalias').write_text('of:NgpuT<NULL>Capple,agx-t6030\n')
            modprobe, udevadm, _, _ = self.make_stubs(root)

            proc, elapsed = self.run_helper(
                root, modprobe=modprobe, udevadm=udevadm, timeout='0.25', poll='0.02'
            )
            self.assertEqual(proc.returncode, 0)
            self.assertGreaterEqual(elapsed, 0.22)
            self.assertIn('timed out', proc.stderr)


class GpuReadyModuleWiringTests(unittest.TestCase):
    def test_gpu_ready_and_hardware_modules_wire_gpu_ready(self):
        self.assertIn('./gpu-ready.nix', (MODULES / 'aurora.nix').read_text())
        for name in ('gpu-ready.nix', 'hardware.nix'):
            with self.subTest(module=name):
                text = (MODULES / name).read_text()
                self.assertIn('builtins.readFile ./aurora-gpu-ready.sh', text)
                self.assertIn('systemd.services.aurora-gpu-ready =', text)
                self.assertIn('systemd.services.plasmalogin = lib.mkIf plasmaLogin gpuReadyGate;', text)
                self.assertIn('systemd.services.display-manager = lib.mkIf (dmEnabled && !plasmaLogin) gpuReadyGate;', text)
                self.assertIn('systemd.services.greetd = lib.mkIf greetdEnabled gpuReadyGate;', text)


if __name__ == '__main__':
    unittest.main()
