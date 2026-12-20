# SPDX-License-Identifier: GPL-2.0-only
"""Run with dbus-run-session to check the KGlobalAccel v2 wire format."""

import subprocess
import sys
from pathlib import Path

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import desktop

INTERFACE = 'org.kde.KGlobalAccel'
NAME = 'org.kde.kglobalaccel'
PATH = '/kglobalaccel'


class Accel(dbus.service.Object):
    keys = [([0x10000057, 0, 0, 0],)]  # Meta+W

    @dbus.service.method(INTERFACE, in_signature='as', out_signature='a(ai)')
    def shortcutKeys(self, action):
        assert action == desktop.OVERVIEW
        return self.keys

    @dbus.service.method(INTERFACE, in_signature='(ai)s', out_signature='b')
    def globalShortcutAvailable(self, key, component):
        assert key == desktop.INFO
        return key not in self.keys

    @dbus.service.method(INTERFACE, in_signature='asa(ai)', out_signature='')
    def setForeignShortcutKeys(self, action, keys):
        assert action == desktop.OVERVIEW
        self.keys = keys


if __name__ == '__main__':
    if len(sys.argv) == 2:
        DBusGMainLoop(set_as_default=True)
        name = dbus.service.BusName(NAME, bus=dbus.SessionBus(), do_not_queue=True)
        accel = Accel(name, PATH)
        print('ready', flush=True)
        GLib.MainLoop().run()
    else:
        bus = dbus.SessionBus()
        assert not bus.name_has_owner(NAME), 'Use a private dbus-run-session'
        with subprocess.Popen([sys.executable, '-B', __file__, 'server'],
                              stdout=subprocess.PIPE, text=True) as proc:
            try:
                assert proc.stdout.readline().strip() == 'ready'
                proxy = dbus.Interface(bus.get_object(NAME, PATH), INTERFACE)
                assert desktop.shortcut(proxy) == 'disabled'
                assert desktop.shortcut(proxy, 'overview') == 'overview'
                assert desktop.shortcut(proxy) == 'overview'
                assert desktop.shortcut(proxy, 'disabled') == 'disabled'
                assert proxy.shortcutKeys(desktop.OVERVIEW) == Accel.keys
            finally:
                proc.terminate()
