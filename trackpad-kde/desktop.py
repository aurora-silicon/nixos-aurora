# SPDX-License-Identifier: GPL-2.0-only
"""Unprivileged KCM bridge. Only explicit hardware writes use pkexec."""

import json
import subprocess
import sys

import dbus

HELPER = '@helper@'
PKEXEC = '@pkexec@'
# Linux input-event-codes.h -> Qt::Key. Use only the shared helper's keys.
KEY_INFO, KEY_F13 = 0x166, 183
INFO = ([0x0100011b, 0, 0, 0],)  # Qt::Key_Info in KGlobalAccel's (ai) format
F13 = ([0x0100003c, 0, 0, 0],)
OVERVIEW = ['kwin', 'Overview', '', '']


def shortcut(bus, selection=None, key=INFO):
    # Keep every other shortcut, including multi-key sequences. Do not take
    # a key assigned to another action in System Settings > Shortcuts.
    keys = list(bus.shortcutKeys(OVERVIEW))
    bound = key in keys
    if not bound and not bus.globalShortcutAvailable(key, ''):
        return 'custom'
    if selection is not None and bound != (selection == 'overview'):
        if selection == 'overview':
            keys.append(key)
        else:
            keys.remove(key)
        bus.setForeignShortcutKeys(OVERVIEW, keys)
        if (key in bus.shortcutKeys(OVERVIEW)) != (selection == 'overview'):
            raise ValueError('Shortcut was not applied')
        bound = selection == 'overview'
    return 'overview' if bound else 'disabled'


def read(device):
    state = json.loads(subprocess.check_output([HELPER, '--probe']))
    if device not in state.pop('devices'):
        return {}
    return state


def update(device, setting=None, value=None):
    state = read(device)
    if not state:
        return {}
    if setting in ('level', 'silent') and setting in state:
        command = value if setting == 'level' else 'silent-' + value
        try:
            status = subprocess.run([PKEXEC, '--disable-internal-agent', HELPER, command]).returncode
        except OSError:
            status = 127  # The administrator may disable the pkexec wrapper.
        state = read(device)
        if status or state.get(setting) != value:
            state['error'] = 'permission' if status in (126, 127) else 'write'
    if state.get('keycode') in (KEY_INFO, KEY_F13):
        try:
            accel = dbus.SessionBus().get_object('org.kde.kglobalaccel', '/kglobalaccel')
            bus = dbus.Interface(accel, 'org.kde.KGlobalAccel')
            action = value if setting == 'force' and value in ('disabled', 'overview') else None
            state['force'] = shortcut(bus, action, INFO if state['keycode'] == KEY_INFO else F13)
        except (dbus.DBusException, ValueError):
            state.setdefault('error', 'shortcut')
    return state


if __name__ == '__main__':
    try:
        print(json.dumps(update(*sys.argv[1:])))
    except (OSError, subprocess.CalledProcessError, ValueError):
        print('{}')
