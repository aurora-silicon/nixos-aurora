#!/usr/bin/env python3
"""Unit tests for Aurora's Apple Silicon Waydroid patches."""
import os
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock


def _make_elf64(aligns, endian="<"):
    e_phoff = 64
    e_phentsize = 56
    e_phnum = len(aligns)
    ident = b"\x7fELF\x02" + (b"\x01" if endian == "<" else b"\x02") + b"\x01" + b"\x00" * 9
    ehdr = bytearray(48)
    struct.pack_into(endian + "Q", ehdr, 16, e_phoff)
    struct.pack_into(endian + "HH", ehdr, 38, e_phentsize, e_phnum)
    phdrs = bytearray()
    for align in aligns:
        phdr = bytearray(e_phentsize)
        struct.pack_into(endian + "I", phdr, 0, 1)  # PT_LOAD
        struct.pack_into(endian + "Q", phdr, 48, align)
        phdrs.extend(phdr)
    return ident + bytes(ehdr) + bytes(phdrs)


def _install_stub_modules():
    sys.modules.setdefault("gbinder", types.ModuleType("gbinder"))
    if "dbus" not in sys.modules:
        dbus_mod = types.ModuleType("dbus")
        dbus_ml = types.ModuleType("dbus.mainloop")
        dbus_glib = types.ModuleType("dbus.mainloop.glib")
        dbus_exc = types.ModuleType("dbus.exceptions")
        dbus_svc = types.ModuleType("dbus.service")
        dbus_exc.DBusException = Exception
        dbus_exc.NameExistsException = Exception
        dbus_svc.Object = object
        dbus_svc.method = lambda *a, **kw: (lambda fn: fn)
        dbus_svc.signal = lambda *a, **kw: (lambda fn: fn)
        dbus_mod.DBusException = Exception
        dbus_mod.mainloop = dbus_ml
        dbus_mod.exceptions = dbus_exc
        dbus_mod.service = dbus_svc
        dbus_ml.glib = dbus_glib
        sys.modules["dbus"] = dbus_mod
        sys.modules["dbus.mainloop"] = dbus_ml
        sys.modules["dbus.mainloop.glib"] = dbus_glib
        sys.modules["dbus.exceptions"] = dbus_exc
        sys.modules["dbus.service"] = dbus_svc
    if "gi" not in sys.modules:
        gi_mod = types.ModuleType("gi")
        gi_repo = types.ModuleType("gi.repository")
        gi_repo.GLib = types.SimpleNamespace()
        gi_mod.repository = gi_repo
        sys.modules["gi"] = gi_mod
        sys.modules["gi.repository"] = gi_repo


def _load_modules():
    _install_stub_modules()
    import tools.config
    import tools.helpers.drivers as drivers
    import tools.helpers.gpu as gpu
    import tools.helpers.images as images
    import tools.helpers.lxc as lxc
    return tools.config, gpu, lxc, images, drivers


class WaydroidAuroraPatchTests(unittest.TestCase):
    def test_gpu_maps_apple_silicon_drm_drivers_to_aurora(self):
        _, gpu, _, _, _ = _load_modules()
        args = types.SimpleNamespace()
        for drv in (
            "drm_aurora",
            "aurora",
            "aurora-agx",
            "aurora-g15",
            "aurora-g16",
            "aurora-g18",
            "asahi",
        ):
            with mock.patch.object(gpu, "getKernelDriver", return_value=drv):
                self.assertEqual(gpu.getVulkanDriver(args, "renderD128"), "aurora", drv)
        with mock.patch.object(gpu, "getKernelDriver", return_value="amdgpu"):
            self.assertEqual(gpu.getVulkanDriver(args, "renderD128"), "radeon")
        with mock.patch.object(gpu, "getKernelDriver", return_value="unknown"):
            self.assertEqual(gpu.getVulkanDriver(args, "renderD128"), "")

    def test_elf_load_alignment_and_rootfs_symlink_confinement(self):
        _, _, lxc, _, _ = _load_modules()
        with tempfile.TemporaryDirectory() as tmp:
            rootfs = os.path.join(tmp, "rootfs")
            os.makedirs(os.path.join(rootfs, "system/bin/bootstrap"), exist_ok=True)
            elf4k = os.path.join(rootfs, "system/bin/init")
            with open(elf4k, "wb") as f:
                f.write(_make_elf64([4096, 65536]))
            os.symlink("/system/bin/init", os.path.join(rootfs, "init"))
            os.symlink("/apex/com.android.runtime/bin/linker64",
                       os.path.join(rootfs, "system/bin/linker64"))
            outside = os.path.join(tmp, "outside.elf")
            with open(outside, "wb") as f:
                f.write(_make_elf64([16384]))
            os.symlink("../../../outside.elf", os.path.join(rootfs, "system/bin/escape"))

            self.assertIsNone(lxc._resolve_in_rootfs(rootfs, "system/bin/linker64"))
            self.assertEqual(lxc._resolve_in_rootfs(rootfs, "init"), os.path.realpath(elf4k))
            self.assertEqual(lxc.elf_min_load_align(elf4k), 4096)
            self.assertIsNone(lxc._resolve_in_rootfs(rootfs, "system/bin/escape"))

    def test_userpages_auto_detection_and_overrides(self):
        cfg_mod, _, lxc, _, _ = _load_modules()
        with tempfile.TemporaryDirectory() as tmp:
            rootfs = os.path.join(tmp, "rootfs")
            os.makedirs(os.path.join(rootfs, "system/bin/bootstrap"), exist_ok=True)
            cfg_path = os.path.join(tmp, "waydroid.cfg")
            args = types.SimpleNamespace(config=cfg_path, work=tmp, log=os.path.join(tmp, "log"))

            fake_up = os.path.join(tmp, "userpages")
            with open(fake_up, "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(fake_up, 0o755)

            linker = os.path.join(rootfs, "system/bin/bootstrap/linker64")
            with open(linker, "wb") as f:
                f.write(_make_elf64([4096]))

            env_patch = dict(os.environ)
            env_patch.pop("AURORA_USERPAGES_LAUNCHER", None)
            with mock.patch.dict(cfg_mod.defaults, {"rootfs": rootfs, "userpages_launcher": fake_up}), \
                 mock.patch.dict(os.environ, env_patch, clear=True):
                with mock.patch.object(lxc, "host_page_size", return_value=4096):
                    self.assertEqual(
                        lxc.wrap_userpages_command(args, ["lxc-start", "-n", "waydroid"]),
                        ["lxc-start", "-n", "waydroid"],
                    )
                with mock.patch.object(lxc, "host_page_size", return_value=16384):
                    self.assertEqual(
                        lxc.wrap_userpages_command(args, ["lxc-start", "-n", "waydroid"]),
                        [fake_up, "4k", "lxc-start", "-n", "waydroid"],
                    )
                with open(linker, "wb") as f:
                    f.write(_make_elf64([16384, 65536]))
                with mock.patch.object(lxc, "host_page_size", return_value=16384):
                    self.assertEqual(
                        lxc.wrap_userpages_command(args, ["lxc-start", "-n", "waydroid"]),
                        ["lxc-start", "-n", "waydroid"],
                    )
                with open(cfg_path, "w") as f:
                    f.write("[waydroid]\nuser_pagesize = 4k\n")
                with mock.patch.object(lxc, "host_page_size", return_value=16384):
                    self.assertEqual(
                        lxc.wrap_userpages_command(args, ["lxc-attach", "-n", "waydroid"]),
                        [fake_up, "4k", "lxc-attach", "-n", "waydroid"],
                    )
                with open(linker, "wb") as f:
                    f.write(_make_elf64([4096]))
                with open(cfg_path, "w") as f:
                    f.write("[waydroid]\nuser_pagesize = native\n")
                with mock.patch.object(lxc, "host_page_size", return_value=16384):
                    self.assertEqual(
                        lxc.wrap_userpages_command(args, ["lxc-start"]),
                        ["lxc-start"],
                    )
                with open(cfg_path, "w") as f:
                    f.write("[waydroid]\nuser_pagesize = auto\n")
                with open(fake_up, "w") as f:
                    f.write("#!/bin/sh\necho 'user4k=off' >&2\nexit 1\n")
                with mock.patch.object(lxc, "host_page_size", return_value=16384):
                    with self.assertRaises(OSError) as ctx:
                        lxc.wrap_userpages_command(args, ["lxc-start"])
                    self.assertIn("user4k=off", str(ctx.exception))
                with mock.patch.dict(cfg_mod.defaults, {"userpages_launcher": "/nonexistent/userpages"}), \
                     mock.patch("shutil.which", return_value=None), \
                     mock.patch.object(lxc, "host_page_size", return_value=16384):
                    with self.assertRaises(OSError) as ctx:
                        lxc.wrap_userpages_command(args, ["lxc-start"])
                    self.assertIn("aurora-userpages", str(ctx.exception))

    def test_start_and_attach_wrap_with_userpages(self):
        cfg_mod, _, lxc, _, _ = _load_modules()
        with tempfile.TemporaryDirectory() as tmp:
            rootfs = os.path.join(tmp, "rootfs")
            os.makedirs(os.path.join(rootfs, "system/bin"), exist_ok=True)
            with open(os.path.join(rootfs, "system/bin/init"), "wb") as f:
                f.write(_make_elf64([4096]))
            fake_up = os.path.join(tmp, "userpages")
            with open(fake_up, "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(fake_up, 0o755)
            args = types.SimpleNamespace(
                config=os.path.join(tmp, "waydroid.cfg"),
                work=tmp,
                log=os.path.join(tmp, "log"),
            )
            env_patch = dict(os.environ)
            env_patch.pop("AURORA_USERPAGES_LAUNCHER", None)
            ran = []
            with mock.patch.dict(cfg_mod.defaults, {"rootfs": rootfs, "userpages_launcher": fake_up}), \
                 mock.patch.dict(os.environ, env_patch, clear=True), \
                 mock.patch.object(lxc, "host_page_size", return_value=16384), \
                 mock.patch.object(lxc, "wait_for_running"), \
                 mock.patch("tools.helpers.run.user", side_effect=lambda a, c, **kw: ran.append(list(c))):
                lxc.start(args)
            self.assertEqual(ran[0][:3], [fake_up, "4k", "lxc-start"])

            attach_cmds = []

            class FakeProc:
                returncode = 0

                def communicate(self):
                    return (b"export CLASSPATH /system/framework/foo.jar\n", b"")

            ok_probe = lxc.subprocess.CompletedProcess([fake_up, "4k", "true"], 0, b"", b"")
            with mock.patch.dict(cfg_mod.defaults, {"rootfs": rootfs, "userpages_launcher": fake_up}), \
                 mock.patch.dict(os.environ, env_patch, clear=True), \
                 mock.patch.object(lxc, "host_page_size", return_value=16384), \
                 mock.patch.object(lxc.subprocess, "run", return_value=ok_probe), \
                 mock.patch.object(
                     lxc.subprocess,
                     "Popen",
                     side_effect=lambda c, **kw: (attach_cmds.append(list(c)), FakeProc())[1],
                 ):
                opts = lxc.android_env_attach_options(args)
            self.assertIn("CLASSPATH=/system/framework/foo.jar", opts)
            self.assertEqual(attach_cmds[0][:3], [fake_up, "4k", "lxc-attach"])

    def test_system_vendor_overlays_layering_and_empty_skip(self):
        cfg_mod, _, _, images, _ = _load_modules()
        with tempfile.TemporaryDirectory() as tmp:
            sys_ov = os.path.join(tmp, "sys_vendor_ov")
            os.makedirs(os.path.join(sys_ov, "lib64"))
            empty_ov = os.path.join(tmp, "empty_vendor_ov")
            os.makedirs(empty_ov)
            cfg_path = os.path.join(tmp, "waydroid.cfg")
            args = types.SimpleNamespace(config=cfg_path, work=tmp)
            session = {
                "user_name": "aurora",
                "user_id": "1000",
                "group_id": "1000",
                "waydroid_data": tmp,
                "background_start": "false",
                "lcd_density": "0",
            }
            with open(os.path.join(tmp, "waydroid_base.prop"), "w") as f:
                f.write("ro.hardware.vulkan=aurora\n")

            overlay_calls = []

            def fake_mount_overlay(a, lowers, dest, upper_dir=None, work_dir=None, **kw):
                overlay_calls.append((list(lowers), dest, upper_dir, work_dir))

            with mock.patch.dict(
                cfg_mod.defaults,
                {
                    "rootfs": os.path.join(tmp, "rootfs"),
                    "overlay": os.path.join(tmp, "overlay"),
                    "overlay_rw": os.path.join(tmp, "overlay_rw"),
                    "overlay_work": os.path.join(tmp, "overlay_work"),
                    "system_vendor_overlays": [sys_ov, empty_ov, os.path.join(tmp, "missing")],
                },
            ), mock.patch("tools.helpers.mount.mount"), \
                mock.patch("tools.helpers.mount.mount_overlay", side_effect=fake_mount_overlay), \
                mock.patch("tools.helpers.mount.ismount", return_value=False), \
                mock.patch("tools.helpers.mount.bind"), \
                mock.patch("tools.helpers.mount.bind_file"):
                with open(cfg_path, "w") as f:
                    f.write("[waydroid]\nmount_overlays = True\n")
                images.mount_rootfs(args, tmp, session)
                self.assertEqual(
                    overlay_calls[-1][0],
                    [
                        os.path.join(tmp, "overlay") + "/vendor",
                        sys_ov,
                        os.path.join(tmp, "rootfs") + "/vendor",
                    ],
                )
                self.assertIsNotNone(overlay_calls[-1][2])

                overlay_calls.clear()
                with open(cfg_path, "w") as f:
                    f.write("[waydroid]\nmount_overlays = False\n")
                images.mount_rootfs(args, tmp, session)
                self.assertEqual(len(overlay_calls), 1)
                self.assertEqual(overlay_calls[0][0], [sys_ov, os.path.join(tmp, "rootfs") + "/vendor"])
                self.assertIsNone(overlay_calls[0][2])

                overlay_calls.clear()
                with mock.patch.dict(cfg_mod.defaults, {"system_vendor_overlays": [empty_ov]}):
                    images.mount_rootfs(args, tmp, session)
                self.assertEqual(overlay_calls, [])

    def test_binder_probe_skips_remount_and_links_allocated_nodes_only(self):
        _, _, _, _, drivers = _load_modules()
        args = types.SimpleNamespace()
        ran = []

        def fake_run(a, cmd, **kw):
            ran.append(list(cmd))
            return 0

        def fake_exists(path):
            return path == "/dev/binderfs/binder-control" or path.startswith("/dev/binderfs/anbox-")

        with mock.patch.object(drivers, "isBinderfsLoaded", return_value=True), \
             mock.patch.object(drivers, "allocBinderNodes") as m_alloc, \
             mock.patch("os.path.exists", side_effect=fake_exists), \
             mock.patch("tools.helpers.run.user", side_effect=fake_run):
            drivers.probeBinderDriver(args)

        m_alloc.assert_called_once_with(args, ["anbox-binder", "anbox-vndbinder", "anbox-hwbinder"])
        self.assertEqual(
            ran,
            [
                ["ln", "-sfn", "/dev/binderfs/anbox-binder", "/dev/anbox-binder"],
                ["ln", "-sfn", "/dev/binderfs/anbox-vndbinder", "/dev/anbox-vndbinder"],
                ["ln", "-sfn", "/dev/binderfs/anbox-hwbinder", "/dev/anbox-hwbinder"],
            ],
        )


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: test-waydroid.py <waydroid-source-dir>")
    src_dir = os.path.abspath(sys.argv.pop(1))
    sys.path.insert(0, src_dir)
    unittest.main(verbosity=2)


if __name__ == "__main__":
    main()
