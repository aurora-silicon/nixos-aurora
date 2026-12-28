"""Unit tests for modules/aurora-sshd-firewall.sh and SSH firewall module wiring."""
from pathlib import Path
import json
import os
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'modules' / 'aurora-sshd-firewall.sh'
MODULE = ROOT / 'modules' / 'aurora.nix'
OPTIONS_DOC = ROOT / 'docs' / 'options.md'


def write_executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class SshdFirewallScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bindir = self.root / 'bin'
        self.bindir.mkdir()
        self.state = self.root / 'state.json'
        self.state.write_text(json.dumps({
            'iptables': {'chain': True, 'rules': []},
            'ip6tables': {'chain': True, 'rules': []},
            'nft': {'set': True, 'elements': []},
            'firewalld': {'running': False, 'ports': []},
            'sshd_active': False,
            'calls': [],
        }))

        self._install_mock_iptables('iptables')
        self._install_mock_iptables('ip6tables')
        self._install_mock_nft()
        self._install_mock_firewall_cmd()
        self._install_mock_systemctl()

    def _install_mock_iptables(self, name: str) -> None:
        write_executable(
            self.bindir / name,
            f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
state_path = Path({str(self.state)!r})
data = json.loads(state_path.read_text())
args = sys.argv[1:]
data['calls'].append([{name!r}] + args)
if args and args[0] == '-w':
    args = args[1:]
tbl = data[{name!r}]
if args == ['-nL', 'nixos-fw']:
    state_path.write_text(json.dumps(data))
    sys.exit(0 if tbl['chain'] else 1)
if len(args) >= 2 and args[0] in ('-C', '-I', '-D') and args[1] == 'nixos-fw':
    op = args[0]
    rule = ' '.join(args[2:])
    if op == '-C':
        ok = rule in tbl['rules']
        state_path.write_text(json.dumps(data))
        sys.exit(0 if ok else 1)
    if op == '-I':
        tbl['rules'].insert(0, rule)
        state_path.write_text(json.dumps(data))
        sys.exit(0)
    if op == '-D':
        if rule in tbl['rules']:
            tbl['rules'].remove(rule)
            state_path.write_text(json.dumps(data))
            sys.exit(0)
        state_path.write_text(json.dumps(data))
        sys.exit(1)
state_path.write_text(json.dumps(data))
sys.exit(2)
""",
        )

    def _install_mock_nft(self) -> None:
        write_executable(
            self.bindir / 'nft',
            f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
state_path = Path({str(self.state)!r})
data = json.loads(state_path.read_text())
args = sys.argv[1:]
data['calls'].append(['nft'] + args)
nft = data['nft']
if args == ['list', 'set', 'inet', 'nixos-fw', 'temp-ports']:
    state_path.write_text(json.dumps(data))
    sys.exit(0 if nft['set'] else 1)
if len(args) == 6 and args[:5] == ['add', 'element', 'inet', 'nixos-fw', 'temp-ports']:
    elem = args[5]
    if elem not in nft['elements']:
        nft['elements'].append(elem)
    state_path.write_text(json.dumps(data))
    sys.exit(0)
if len(args) == 6 and args[:5] == ['delete', 'element', 'inet', 'nixos-fw', 'temp-ports']:
    elem = args[5]
    if elem in nft['elements']:
        nft['elements'].remove(elem)
        state_path.write_text(json.dumps(data))
        sys.exit(0)
    state_path.write_text(json.dumps(data))
    sys.exit(1)
state_path.write_text(json.dumps(data))
sys.exit(2)
""",
        )

    def _install_mock_firewall_cmd(self) -> None:
        write_executable(
            self.bindir / 'firewall-cmd',
            f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
state_path = Path({str(self.state)!r})
data = json.loads(state_path.read_text())
args = sys.argv[1:]
data['calls'].append(['firewall-cmd'] + args)
fwd = data['firewalld']
if args == ['--state']:
    state_path.write_text(json.dumps(data))
    sys.exit(0 if fwd['running'] else 252)
if '--permanent' in args:
    state_path.write_text(json.dumps(data))
    sys.exit(99)
for arg in args:
    if arg.startswith('--add-port='):
        port = arg.split('=', 1)[1]
        if port not in fwd['ports']:
            fwd['ports'].append(port)
        state_path.write_text(json.dumps(data))
        sys.exit(0)
    if arg.startswith('--remove-port='):
        port = arg.split('=', 1)[1]
        if port in fwd['ports']:
            fwd['ports'].remove(port)
            state_path.write_text(json.dumps(data))
            sys.exit(0)
        state_path.write_text(json.dumps(data))
        sys.exit(1)
state_path.write_text(json.dumps(data))
sys.exit(2)
""",
        )

    def _install_mock_systemctl(self) -> None:
        write_executable(
            self.bindir / 'systemctl',
            f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
state_path = Path({str(self.state)!r})
data = json.loads(state_path.read_text())
args = sys.argv[1:]
data['calls'].append(['systemctl'] + args)
state_path.write_text(json.dumps(data))
if args == ['is-active', '--quiet', 'sshd.service']:
    sys.exit(0 if data['sshd_active'] else 3)
sys.exit(2)
""",
        )

    def read_state(self) -> dict:
        return json.loads(self.state.read_text())

    def update_state(self, **updates) -> None:
        data = self.read_state()
        for key, value in updates.items():
            data[key] = value
        self.state.write_text(json.dumps(data))

    def run_helper(self, *args: str) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env['AURORA_SSHD_FIREWALL_PATH'] = f'{self.bindir}:/usr/bin:/bin'
        return subprocess.run(
            ['/bin/bash', str(SCRIPT), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_bash_syntax(self):
        res = subprocess.run(['/bin/bash', '-n', str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_iptables_open_idempotent_and_close(self):
        expected = '-p tcp --dport 22 -j nixos-fw-accept'
        res = self.run_helper('--backend', 'iptables', 'open', '22')
        self.assertEqual(res.returncode, 0, res.stderr)
        st = self.read_state()
        self.assertEqual(st['iptables']['rules'], [expected])
        self.assertEqual(st['ip6tables']['rules'], [expected])

        # Opening a second time must not duplicate the rule.
        res = self.run_helper('--backend', 'iptables', 'open', '22')
        self.assertEqual(res.returncode, 0, res.stderr)
        st = self.read_state()
        self.assertEqual(st['iptables']['rules'], [expected])
        self.assertEqual(st['ip6tables']['rules'], [expected])

        # Close removes even duplicate entries cleanly.
        self.update_state(iptables={'chain': True, 'rules': [expected, expected]})
        res = self.run_helper('--backend', 'iptables', 'close', '22')
        self.assertEqual(res.returncode, 0, res.stderr)
        st = self.read_state()
        self.assertEqual(st['iptables']['rules'], [])
        self.assertEqual(st['ip6tables']['rules'], [])

        # Closing when already absent is a no-op.
        res = self.run_helper('--backend', 'iptables', 'close', '22')
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_iptables_skips_missing_ipv6_or_stopped_firewall(self):
        self.update_state(ip6tables={'chain': False, 'rules': []})
        res = self.run_helper('--backend', 'iptables', 'open', '22', '2222')
        self.assertEqual(res.returncode, 0, res.stderr)
        st = self.read_state()
        self.assertEqual(
            st['iptables']['rules'],
            ['-p tcp --dport 2222 -j nixos-fw-accept', '-p tcp --dport 22 -j nixos-fw-accept'],
        )
        self.assertEqual(st['ip6tables']['rules'], [])

        self.update_state(iptables={'chain': False, 'rules': []})
        res = self.run_helper('--backend', 'iptables', 'open', '22')
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_sync_follows_sshd_service_state(self):
        # sshd inactive -> sync leaves firewall closed.
        res = self.run_helper('--backend', 'iptables', 'sync', '22')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_state()['iptables']['rules'], [])

        # sshd active -> sync opens port 22.
        self.update_state(sshd_active=True)
        res = self.run_helper('--backend', 'iptables', 'sync', '22')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(
            self.read_state()['iptables']['rules'],
            ['-p tcp --dport 22 -j nixos-fw-accept'],
        )

    def test_nftables_open_close_and_stopped_firewall(self):
        res = self.run_helper('--backend', 'nftables', 'open', '22', '2222')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_state()['nft']['elements'], ['{ tcp . 22 }', '{ tcp . 2222 }'])

        res = self.run_helper('--backend', 'nftables', 'close', '22')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_state()['nft']['elements'], ['{ tcp . 2222 }'])

        self.update_state(nft={'set': False, 'elements': []})
        res = self.run_helper('--backend', 'nftables', 'open', '22')
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_firewalld_open_close_runtime_only(self):
        self.update_state(firewalld={'running': True, 'ports': []})
        res = self.run_helper('--backend', 'firewalld', 'open', '22')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_state()['firewalld']['ports'], ['22/tcp'])

        res = self.run_helper('--backend', 'firewalld', 'close', '22')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_state()['firewalld']['ports'], [])

        # Stopped firewalld is ignored cleanly.
        self.update_state(firewalld={'running': False, 'ports': []})
        res = self.run_helper('--backend', 'firewalld', 'open', '22')
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_backend_autodetect(self):
        # Prefers firewalld if running, else nftables if temp-ports exists, else iptables.
        self.update_state(firewalld={'running': True, 'ports': []})
        self.assertEqual(self.run_helper('open', '22').returncode, 0)
        self.assertEqual(self.read_state()['firewalld']['ports'], ['22/tcp'])

        self.update_state(firewalld={'running': False, 'ports': []})
        self.assertEqual(self.run_helper('open', '22').returncode, 0)
        self.assertEqual(self.read_state()['nft']['elements'], ['{ tcp . 22 }'])

        self.update_state(nft={'set': False, 'elements': []})
        self.assertEqual(self.run_helper('open', '22').returncode, 0)
        self.assertEqual(
            self.read_state()['iptables']['rules'],
            ['-p tcp --dport 22 -j nixos-fw-accept'],
        )

    def test_rejects_invalid_inputs(self):
        for bad in (
            ('--backend', 'iptables', 'open', '0'),
            ('--backend', 'iptables', 'open', '65536'),
            ('--backend', 'iptables', 'open', 'ssh'),
            ('--backend', 'iptables', 'bogus', '22'),
            ('--backend', 'bogus', 'open', '22'),
        ):
            res = self.run_helper(*bad)
            self.assertEqual(res.returncode, 2, f'expected exit 2 for {bad}: {res.stderr}')

    def test_module_path_substitution_and_docs_match(self):
        script_text = SCRIPT.read_text()
        module_text = MODULE.read_text()
        docs_text = OPTIONS_DOC.read_text()
        self.assertIn(
            'export PATH="${AURORA_SSHD_FIREWALL_PATH:-/usr/sbin:/usr/bin}"',
            script_text,
        )
        self.assertIn(
            "''export PATH=\"''${AURORA_SSHD_FIREWALL_PATH:-/usr/sbin:/usr/bin}\"''",
            module_text,
        )
        self.assertIn(
            'Start the OpenSSH server and generate its host keys at boot, and open\n'
            'its configured firewall ports by default. When false, manual or socket\n'
            'activation remains available and the firewall opens the SSH ports only\n'
            'while `sshd.service` is running unless `services.openssh.openFirewall`\n'
            'is set explicitly.',
            docs_text,
        )


if __name__ == '__main__':
    unittest.main()
