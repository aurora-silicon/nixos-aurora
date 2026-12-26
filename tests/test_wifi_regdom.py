"""Wi-Fi regulatory domain setup from system timezone when cfg80211 is world 00."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import stat
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = ROOT / 'modules'
SCRIPT = PLATFORM / 'aurora-wifi-regdom'


def load_helper():
    loader = importlib.machinery.SourceFileLoader('aurora_wifi_regdom', str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def make_fake_iw(directory: Path, global_cc: str, log_path: Path, *, phy_cc: str = 'US') -> str:
    iw = directory / 'iw'
    iw.write_text(
        '#!/bin/sh\n'
        f'printf "%s\\n" "$*" >> "{log_path}"\n'
        'if [ "$1" = reg ] && [ "$2" = get ]; then\n'
        '  cat <<EOF\n'
        'global\n'
        f'country {global_cc}: DFS-UNSET\n'
        '\t(2402 - 2472 @ 40), (N/A, 20), (N/A)\n'
        '\n'
        'phy#0 (self-managed)\n'
        f'country {phy_cc}: DFS-FCC\n'
        '\t(5925 - 7125 @ 320), (N/A, 30), (N/A)\n'
        'EOF\n'
        '  exit 0\n'
        'fi\n'
        'if [ "$1" = reg ] && [ "$2" = set ]; then\n'
        '  exit 0\n'
        'fi\n'
        'exit 1\n',
        encoding='utf-8',
    )
    iw.chmod(iw.stat().st_mode | stat.S_IXUSR)
    return str(iw)


def make_fake_nmcli(directory: Path, state: str | None) -> str:
    """Fake `nmcli device show`; state None means NetworkManager isn't running."""
    nmcli = directory / 'nmcli'
    if state is None:
        body = 'exit 8\n'
    else:
        body = f'printf "ethernet\\n100 (connected)\\n\\nwifi\\n{state}\\n"\n'
    nmcli.write_text('#!/bin/sh\n' + body, encoding='utf-8')
    nmcli.chmod(nmcli.stat().st_mode | stat.S_IXUSR)
    return str(nmcli)


def make_zoneinfo(directory: Path) -> Path:
    zi = directory / 'usr' / 'share' / 'zoneinfo'
    (zi / 'Australia').mkdir(parents=True)
    (zi / 'Europe').mkdir(parents=True)
    (zi / 'America').mkdir(parents=True)
    (zi / 'Asia').mkdir(parents=True)
    (zi / 'Etc').mkdir(parents=True)
    (zi / 'US').mkdir(parents=True)
    (zi / 'Australia' / 'Sydney').write_bytes(b'TZif2')
    (zi / 'Europe' / 'Berlin').write_bytes(b'TZif2')
    os.symlink('Berlin', zi / 'Europe' / 'Stockholm')
    (zi / 'America' / 'New_York').write_bytes(b'TZif2')
    os.symlink('../America/New_York', zi / 'US' / 'Eastern')
    (zi / 'Asia' / 'Tokyo').write_bytes(b'TZif2')
    (zi / 'Etc' / 'UTC').write_bytes(b'TZif2')
    os.symlink('../Europe/Berlin', zi / 'CET')

    (zi / 'zone.tab').write_text(
        '# comment\n'
        'AU\t-3352+15113\tAustralia/Sydney\tNew South Wales\n'
        'DE\t+5230+01322\tEurope/Berlin\tmost of Germany\n'
        'SE\t+5920+01803\tEurope/Stockholm\n'
        'US\t+404251-0740023\tAmerica/New_York\tEastern\n'
        'JP\t+353916+1394441\tAsia/Tokyo\n',
        encoding='utf-8',
    )
    (zi / 'zone1970.tab').write_text(
        '# comment\n'
        'AU\t-3352+15113\tAustralia/Sydney\tNew South Wales\n'
        'DE,DK,NO,SE,SJ\t+5230+01322\tEurope/Berlin\tmost of Germany\n'
        'US\t+404251-0740023\tAmerica/New_York\tEastern\n'
        'JP,AU\t+353916+1394441\tAsia/Tokyo\n',
        encoding='utf-8',
    )
    return zi


class WifiRegdomTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_helper()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mod.ARCH_CONFIG = self.root / "wireless-regdom"
        self.ctl = self.root / 'systemctl'
        self.ctl.write_text('#!/bin/sh\necho inactive\n')
        self.ctl.chmod(0o755)
        self.mod.SYSTEMCTL_BIN = str(self.ctl)
        self.zi = make_zoneinfo(self.root)
        self.etc = self.root / 'etc'
        self.etc.mkdir()
        self.sys_wifi = self.root / 'sys_ieee80211'
        (self.sys_wifi / 'phy0').mkdir(parents=True)
        self.override = self.etc / 'aurora' / 'wifi-regdom'
        self.log = self.root / 'iw.log'
        # As in sysfs: both the interface and its phy are symlinks.
        self.wlan = self.root / 'devices' / 'wlan0'
        self.wlan.mkdir(parents=True)
        os.symlink(self.sys_wifi / 'phy0', self.wlan / 'phy80211')
        self.mod.SYS_NET = self.root / 'sys_net'
        self.mod.SYS_NET.mkdir()
        os.symlink(self.wlan, self.mod.SYS_NET / 'wlan0')
        self.set_wifi('down', '30 (disconnected)')

    def tearDown(self):
        self.tmp.cleanup()

    def set_wifi(self, operstate: str, nm_state: str | None):
        (self.wlan / 'operstate').write_text(operstate + '\n')
        self.mod.NMCLI_BIN = make_fake_nmcli(self.root, nm_state)

    def iw_calls(self, global_cc='00'):
        lt = self.set_localtime('../usr/share/zoneinfo/Australia/Sydney')
        iw = make_fake_iw(self.root, global_cc, self.log)
        self.log.unlink(missing_ok=True)
        self.assertEqual(self.mod.run(
            sys_ieee80211=self.sys_wifi,
            localtime=lt,
            zoneinfo=self.zi,
            override=self.override,
            iw_bin=iw,
        ), 0)
        return self.log.read_text().splitlines()

    def set_localtime(self, rel_target: str):
        lt = self.etc / 'localtime'
        if lt.is_symlink() or lt.exists():
            lt.unlink()
        os.symlink(rel_target, lt)
        return lt

    def test_sets_country_from_relative_localtime_when_global_is_00(self):
        lt = self.set_localtime('../usr/share/zoneinfo/Australia/Sydney')
        iw = make_fake_iw(self.root, '00', self.log, phy_cc='US')
        rc = self.mod.run(
            sys_ieee80211=self.sys_wifi,
            localtime=lt,
            zoneinfo=self.zi,
            override=self.override,
            iw_bin=iw,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(self.log.read_text().splitlines(), ['reg get', 'reg set AU'])

    def test_preserves_link_timezone_country_before_realpath(self):
        # Europe/Stockholm symlinks to Europe/Berlin; zone.tab maps it to SE, not DE.
        lt = self.set_localtime('../usr/share/zoneinfo/Europe/Stockholm')
        self.assertEqual(self.mod.timezone_to_country(lt, self.zi), 'SE')
        # Asia/Tokyo is JP in zone.tab even though zone1970.tab lists JP,AU.
        lt = self.set_localtime('../usr/share/zoneinfo/Asia/Tokyo')
        self.assertEqual(self.mod.timezone_to_country(lt, self.zi), 'JP')
        # An alias alone is not a location selected in setup.
        lt = self.set_localtime('../usr/share/zoneinfo/US/Eastern')
        self.assertIsNone(self.mod.timezone_to_country(lt, self.zi))
        # CET symlinks to multi-country Europe/Berlin and is not in zone.tab -> unset.
        lt = self.set_localtime('../usr/share/zoneinfo/CET')
        self.assertIsNone(self.mod.timezone_to_country(lt, self.zi))
        # UTC leaves regulatory domain unset.
        lt = self.set_localtime('../usr/share/zoneinfo/Etc/UTC')
        self.assertIsNone(self.mod.timezone_to_country(lt, self.zi))

    def test_does_not_overwrite_externally_set_global_regdom(self):
        lt = self.set_localtime('../usr/share/zoneinfo/Australia/Sydney')
        iw = make_fake_iw(self.root, 'DE', self.log)
        rc = self.mod.run(
            sys_ieee80211=self.sys_wifi,
            localtime=lt,
            zoneinfo=self.zi,
            override=self.override,
            iw_bin=iw,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(self.log.read_text().splitlines(), ['reg get'])

    def test_preserves_manual_country_matching_previous_helper_value(self):
        lt = self.set_localtime('../usr/share/zoneinfo/Australia/Sydney')
        iw = make_fake_iw(self.root, '00', self.log)
        self.assertEqual(self.mod.run(
            sys_ieee80211=self.sys_wifi,
            localtime=lt,
            zoneinfo=self.zi,
            override=self.override,
            iw_bin=iw,
        ), 0)
        self.assertEqual(self.log.read_text().splitlines(), ['reg get', 'reg set AU'])

        # A manual selection of AU is indistinguishable from the helper's AU.
        lt = self.set_localtime('../usr/share/zoneinfo/Europe/Berlin')
        iw = make_fake_iw(self.root, 'AU', self.log)
        self.assertEqual(self.mod.run(
            sys_ieee80211=self.sys_wifi,
            localtime=lt,
            zoneinfo=self.zi,
            override=self.override,
            iw_bin=iw,
        ), 0)
        self.assertEqual(self.log.read_text().splitlines(), ['reg get', 'reg set AU', 'reg get'])

    def test_override_file_explicit_country_and_disable(self):
        lt = self.set_localtime('../usr/share/zoneinfo/Etc/UTC')
        self.override.parent.mkdir(parents=True)
        self.override.write_text('# explicit override\ngb\n', encoding='utf-8')
        iw = make_fake_iw(self.root, 'AU', self.log)
        rc = self.mod.run(
            sys_ieee80211=self.sys_wifi,
            localtime=lt,
            zoneinfo=self.zi,
            override=self.override,
            iw_bin=iw,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(self.log.read_text().splitlines(), ['reg get', 'reg set GB'])

        # Disabling via "none" skips iw entirely.
        self.log.unlink()
        self.override.write_text('none\n', encoding='utf-8')
        lt = self.set_localtime('../usr/share/zoneinfo/Australia/Sydney')
        rc = self.mod.run(
            sys_ieee80211=self.sys_wifi,
            localtime=lt,
            zoneinfo=self.zi,
            override=self.override,
            iw_bin=iw,
        )
        self.assertEqual(rc, 0)
        self.assertFalse(self.log.exists())

    def test_connected_wifi_keeps_country(self):
        # Without NetworkManager the kernel's operstate alone must do.
        for operstate, nm_state in (('up', '100 (connected)'), ('up', None), ('dormant', None)):
            with self.subTest(operstate=operstate, nm_state=nm_state):
                self.set_wifi(operstate, nm_state)
                self.assertEqual(self.iw_calls(), ['reg get'])

    def test_joining_wifi_keeps_country(self):
        for nm_state in ('40 (connecting (prepare))', '50 (connecting (configuring))',
                         '60 (connecting (need authentication))', '110 (deactivating)'):
            with self.subTest(nm_state=nm_state):
                self.set_wifi('down', nm_state)
                self.assertEqual(self.iw_calls(), ['reg get'])

    def test_unknown_networkmanager_state_keeps_country(self):
        self.set_wifi('down', None)
        Path(self.mod.NMCLI_BIN).write_text('#!/bin/sh\nexit 1\n')
        self.assertEqual(self.iw_calls(), ['reg get'])

    def test_disconnected_wifi_gets_country(self):
        # None: the run at boot, before NetworkManager.
        for nm_state in ('20 (unavailable)', '30 (disconnected)', '120 (connection failed)', None):
            with self.subTest(nm_state=nm_state):
                self.set_wifi('down', nm_state)
                self.assertEqual(self.iw_calls(), ['reg get', 'reg set AU'])
        self.mod.NMCLI_BIN = str(self.root / 'no-nmcli')
        self.assertEqual(self.iw_calls(), ['reg get', 'reg set AU'])

    def test_explicit_override_waits_for_disconnect(self):
        self.override.parent.mkdir(parents=True)
        self.override.write_text('GB\n', encoding='utf-8')
        self.set_wifi('up', '100 (connected)')
        self.assertEqual(self.iw_calls('AU'), ['reg get'])
        self.set_wifi('down', '30 (disconnected)')
        self.assertEqual(self.iw_calls('AU'), ['reg get', 'reg set GB'])

    def test_no_wifi_phy_is_noop(self):
        empty_sys = self.root / 'no_wifi'
        empty_sys.mkdir()
        lt = self.set_localtime('../usr/share/zoneinfo/Australia/Sydney')
        iw = make_fake_iw(self.root, '00', self.log)
        rc = self.mod.run(
            sys_ieee80211=empty_sys,
            localtime=lt,
            zoneinfo=self.zi,
            override=self.override,
            iw_bin=iw,
        )
        self.assertEqual(rc, 0)
        self.assertFalse(self.log.exists())

    def test_arch_setting_takes_priority(self):
        for setting in ['WIRELESS_REGDOM="DE"', 'export WIRELESS_REGDOM=DE', 'WIRELESS_REGDOM=00']:
            self.mod.ARCH_CONFIG.write_text(setting)
            self.assertEqual(self.iw_calls(), ['reg get'])
        self.mod.ARCH_CONFIG.write_text('#WIRELESS_REGDOM="DE"')
        self.assertEqual(self.iw_calls(), ['reg get', 'reg set AU'])

    def test_no_change_while_iwd_runs(self):
        self.ctl.write_text('#!/bin/sh\necho active\n')
        self.assertEqual(self.iw_calls(), ['reg get'])

    def test_unresolved_or_conflicting_location(self):
        lt = self.set_localtime('../usr/share/zoneinfo/Australia/Sydney')
        with (self.zi / 'zone.tab').open('a') as f:
            f.write('NZ\t-3352+15113\tAustralia/Sydney\n')
        self.assertIsNone(self.mod.timezone_to_country(lt, self.zi))
        (self.zi / 'zone.tab').unlink()
        self.assertIsNone(self.mod.timezone_to_country(lt, self.zi))

    def test_packaging(self):
        module = (PLATFORM / 'wifi-regdom.nix').read_text()
        self.assertIn('./wifi-regdom.nix', (PLATFORM / 'aurora.nix').read_text())
        self.assertIn('before = [ "NetworkManager.service" "iwd.service" ]', module)
        self.assertIn('OnUnitInactiveSec = "1min"', module)
        self.assertIn('SYSTEMD_WANTS', module)
        self.assertEqual(str(self.mod.ZONEINFO), '/etc/zoneinfo')


if __name__ == '__main__':
    unittest.main()
