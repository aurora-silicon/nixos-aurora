# SPDX-License-Identifier: GPL-2.0-only
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import desktop

loader = importlib.machinery.SourceFileLoader('click', str(ROOT / 'aurora-trackpad-click'))
click = importlib.util.module_from_spec(importlib.util.spec_from_loader('click', loader))
loader.exec_module(click)
shared = click.trackpad


class Hardware(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shared.PARAMS = self.root / 'parameters'
        shared.STATE = self.root / 'state'
        shared.DRIVERS = self.root / 'drivers'
        shared.STATE.mkdir()
        shared.PARAMS.mkdir()
        for key, val in dict(haptic_press='Y', haptic_click_level='medium', haptic_silent='N',
                             haptic_deep_threshold='500', haptic_deep_keycode='358').items():
            (shared.PARAMS / key).write_text(val + '\n')
        for driver, name in [('magicmouse', 'pad'), ('hid-apple-mtp-haptic', 'actuator')]:
            (shared.DRIVERS / driver).mkdir(parents=True)
            (self.root / name).mkdir()
            (shared.DRIVERS / driver / '1:2').symlink_to(self.root / name)
        node = self.root / 'pad/input/input4'
        self.caps = node / 'capabilities'
        self.caps.mkdir(parents=True)
        (node / 'event7').mkdir()
        (self.caps / 'abs').write_text('400000000000000')
        (self.caps / 'ff').write_text('8000 0')
        self.force = self.root / 'pad/input/input5'
        (self.force / 'capabilities').mkdir(parents=True)
        (self.force / 'name').write_text('Apple MTP multi-touch Force Click\n')
        (self.force / 'capabilities/key').write_text('4000000000 0 0 0 0 0')

    def test_presets_and_silent_are_independent(self):
        self.assertEqual(click.probe(), dict(devices=['event7'], keycode=358,
                                              level='medium', silent='N'))
        self.assertFalse(list(shared.STATE.iterdir()))
        for level in shared.LEVELS:
            shared.change(level)
            self.assertEqual((shared.STATE / 'level').read_text(), f'.AURORA_CLICK_LEVEL={level}\n')
            for silent in ['Y', 'N']:
                click.silent(silent)
                self.assertEqual(click.probe()['silent'], silent)
                self.assertEqual(click.probe()['level'], level)
                self.assertEqual((shared.STATE / 'silent').read_text(), f'{silent}\n')
                self.assertEqual((shared.PARAMS / 'haptic_press').read_text(), 'Y\n')
                self.assertEqual((shared.PARAMS / 'haptic_deep_keycode').read_text(), '358\n')

    def test_missing_optional_capabilities(self):
        (shared.PARAMS / 'haptic_silent').unlink()
        (self.force / 'capabilities/key').write_text('0')
        self.assertEqual(click.probe(), dict(devices=['event7'], level='medium'))
        with self.assertRaises(OSError):
            click.silent('Y')
        shared.change('firm')

    def test_invalid_input_and_unsupported_devices(self):
        for key, value in [('silent', 'yes'), ('level', '0'), ('level', 'firm\n'),
                           ('../level', 'firm'), ('keycode', '358'), ('silent', 'N\nX=1')]:
            with self.assertRaises(ValueError):
                click.main([key, value])
        for path, value in [(shared.PARAMS / 'haptic_press', 'N'), (self.caps / 'ff', '0'),
                            (self.caps / 'abs', '0'), (shared.PARAMS / 'haptic_click_level', '0')]:
            old = path.read_text()
            path.write_text(value)
            with self.assertRaises(OSError):
                shared.change('light')
            path.write_text(old)
        (shared.DRIVERS / 'hid-apple-mtp-haptic/1:2').unlink()
        with self.assertRaises(OSError):
            click.probe()
        self.assertFalse(list(shared.STATE.iterdir()))

    def test_failure_restores_driver_and_previous_file(self):
        shared.change('firm')
        with mock.patch.object(os, 'replace', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                shared.change('light')
        self.assertEqual(click.probe()['level'], 'firm')
        self.assertEqual((shared.STATE / 'level').read_text(), '.AURORA_CLICK_LEVEL=firm\n')
        self.assertEqual(list(shared.STATE.iterdir()), [shared.STATE / 'level'])
        with mock.patch.object(click, 'probe', side_effect=[click.probe(), {'silent': 'N'}]):
            with self.assertRaises(OSError):
                click.silent('Y')
        self.assertEqual(click.probe()['silent'], 'N')
        self.assertFalse((shared.STATE / 'silent').exists())

    def test_replay_contract(self):
        rules = (ROOT / '65-aurora-trackpad-level.rules').read_text()
        self.assertIn('ACTION=="add|bind"', rules)
        self.assertIn('TEST=="../of_node/actuator"', rules)
        self.assertIn('parameters/haptic_press}=="Y"', rules)
        self.assertIn('RUN+="@helper@ --restore"', rules)
        click.main(['--restore'])
        click.main(['light'])
        click.main(['silent-Y'])
        (shared.PARAMS / 'haptic_silent').write_text('N')
        (shared.PARAMS / 'haptic_click_level').write_text('medium')
        click.main(['--restore'])
        self.assertEqual(click.probe()['silent'], 'Y')
        self.assertEqual(click.probe()['level'], 'light')
        (shared.STATE / 'silent').write_text('N\nY\n')
        with self.assertRaises(ValueError):
            click.main(['--restore'])
        self.assertEqual(click.probe()['silent'], 'Y')
        (shared.PARAMS / 'haptic_silent').unlink()
        click.main(['--restore'])
        for arg in ('silent-yes', 'force-info', 'force-f13', 'haptic_press', '../firm', '0'):
            with self.assertRaises(ValueError):
                click.main([arg])
        policy = ElementTree.parse(ROOT / 'org.aurorasilicon.trackpad.policy')
        self.assertEqual(policy.findtext('.//allow_inactive'), 'no')
        self.assertEqual(policy.findtext('.//allow_any'), 'no')
        self.assertEqual(policy.findtext('.//allow_active'), 'yes')


class Desktop(unittest.TestCase):
    def test_device_selection_and_denial(self):
        with mock.patch.object(subprocess, 'check_output', return_value=b'{"level":"firm","devices":["event7"]}'), \
                mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 126)) as run:
            self.assertEqual(desktop.update('event3', 'level', 'light'), {})
            self.assertEqual(desktop.update('event7'), dict(level='firm'))
            run.assert_not_called()
            self.assertEqual(desktop.update('event7', 'level', 'light'), dict(level='firm', error='permission'))
            run.assert_called_once_with([desktop.PKEXEC, '--disable-internal-agent', desktop.HELPER, 'light'])

    def test_preserves_other_shortcuts(self):
        bus = mock.Mock()
        keys = [([0x10000057, 0, 0, 0],), ([65, 66, 0, 0],)]
        bus.shortcutKeys.side_effect = lambda action: list(keys)
        bus.setForeignShortcutKeys.side_effect = lambda action, new: keys.__setitem__(slice(None), new)
        before = list(keys)
        self.assertEqual(desktop.shortcut(bus, 'overview'), 'overview')
        self.assertEqual(keys, before + [desktop.INFO])
        self.assertEqual(desktop.shortcut(bus, 'disabled'), 'disabled')
        self.assertEqual(keys, before)
        bus.globalShortcutAvailable.return_value = False
        self.assertEqual(desktop.shortcut(bus, 'overview'), 'custom')
        self.assertEqual(bus.setForeignShortcutKeys.call_count, 2)

    def test_shared_f13_key(self):
        bus = mock.Mock()
        bus.shortcutKeys.return_value = [desktop.F13]
        self.assertEqual(desktop.shortcut(bus, key=desktop.F13), 'overview')
        self.assertEqual(desktop.shortcut(bus, key=desktop.INFO), 'disabled')
        bus.setForeignShortcutKeys.assert_not_called()

    def test_missing_overview_action(self):
        bus = mock.Mock()
        bus.shortcutKeys.return_value = []
        with self.assertRaises(ValueError):
            desktop.shortcut(bus, 'overview')
