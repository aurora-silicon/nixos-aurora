"""scripts/build-small.py and the checks.yml job that uploads what it builds."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), ROOT / f'scripts/{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


small = load('build-small')


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.commands, self.broken, self.reused = [], {}, set()

    def command(self, args, **options):
        self.commands.append(args)
        text = ' '.join(args)
        if 'reuse-pr-build.py' in text:
            return subprocess.CompletedProcess(args, 0, f'reused={str(args[-1] in self.reused).lower()}\n')
        for package, step in self.broken.items():
            if step in text and package in text:
                raise subprocess.CalledProcessError(1, args)
        if args[:2] == ['nix', 'build']:
            name = re.search(r'linux\.([a-z0-9-]+)\^', text)[1]
            return subprocess.CompletedProcess(args, 0, json.dumps([{'outputs': {'out': '/nix/store/' + name}}]))
        if args[:2] == ['nix', 'path-info']:
            options['stdout'].write('{}')
        if 'export-cache' in text:
            Path(args[2]).mkdir()
        return subprocess.CompletedProcess(args, 0)

    def main(self, *packages, **environment):
        output, summary = self.root / 'output', self.root / 'summary'
        env = {'GITHUB_OUTPUT': str(output), 'GITHUB_STEP_SUMMARY': str(summary), **environment}
        log = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(subprocess, 'run', self.command), \
                mock.patch('sys.argv', ['build-small.py', '--output', str(self.root / 'small'), *packages]), \
                contextlib.redirect_stdout(log):
            status = small.main()
        self.summary, self.log = summary.read_text(), log.getvalue()
        return status, output.read_text()

    def files(self, number):
        return sorted(path.name for path in (self.root / 'small' / str(number)).iterdir())

    def test_each_package_gets_its_own_directory_and_line(self):
        status, output = self.main('nvram', 'sep')
        self.assertEqual((status, output), (0, 'name1=nvram\nname2=sep\n'))
        for number in (1, 2):
            self.assertEqual(self.files(number), ['build.json', 'cache', 'closure.json'])
        self.assertIn('| nvram | built | 0 |\n| sep | built | 0 |\n', self.summary)

    def test_a_failure_at_any_step_fails_the_job_but_not_the_others(self):
        for step in ('prefetch-sources', 'nix build', 'nix path-info', 'nix store verify', 'export-cache'):
            with self.subTest(step):
                self.broken = {'sep': step}
                status, output = self.main('nvram', 'sep', 'xart')
                self.assertEqual((status, output), (1, 'name1=nvram\nname3=xart\n'))
                self.assertFalse((self.root / 'small/2').exists())
                self.assertIn('| sep | FAILED |', self.summary)
                self.assertIn('::error::sep failed', self.log)
                for path in ('small', 'output', 'summary'):
                    target = self.root / path
                    shutil.rmtree(target) if target.is_dir() else target.unlink()

    def test_a_reused_package_is_not_built(self):
        self.reused = {'sep'}
        status, output = self.main('nvram', 'sep', REUSE_SOURCE='{}')
        self.assertEqual((status, output), (0, 'name1=nvram\nname2=sep\n'))
        self.assertFalse([c for c in self.commands if c[0] == 'nix' and 'linux.sep' in ' '.join(c)])
        self.assertIn('| sep | taken over from the pull request |', self.summary)

    def test_a_fork_exports_nothing(self):
        self.assertEqual(self.main('nvram', EXPORT='false')[0], 0)
        self.assertEqual(self.files(1), ['build.json', 'closure.json'])

    def test_only_package_names_reach_a_command(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.main('nvram;id')
        self.assertEqual(self.commands, [])


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / '.github/workflows/checks.yml').read_text()
        self.job = self.text.split('\n  small:\n', 1)[1]

    def test_every_package_of_a_full_job_is_uploaded_under_its_own_name(self):
        batch = load('ci-plan').BATCH
        for number in range(1, batch + 1):
            self.assertIn(f"""      - id: upload{number}
        if: "!cancelled() && steps.small.outputs.name{number} != ''"
""", self.job)
            self.assertIn(f'name: "nix-${{{{ steps.small.outputs.name{number} }}}}-closure", path: small/{number},',
                          self.job)
        self.assertEqual(self.job.count('- id: upload'), batch)
        self.assertIn(f'range(1; {batch + 1})', self.job)

    @unittest.skipUnless(shutil.which('jq'), 'needs jq')
    def test_the_signed_list_names_every_artifact_with_its_digest(self):
        script = self.job.split('name: List the artifact digests\n')[1].split('run: |\n')[1].split('\n        #')[0]
        script = '\n'.join(line[10:] for line in script.splitlines())
        uploads = {'upload1': {'outputs': {'artifact-digest': 'a' * 64}}, 'upload2': {'outputs': {}},
                   'upload3': {'outputs': {'artifact-digest': 'b' * 64}}, 'small': {'outputs': {}}}
        for names, status in (({'name1': 'nvram', 'name3': 'sep'}, 0), ({'name1': 'nvram', 'name2': 'sep'}, 1),
                              ({'name1': 'nvram'}, 1)):
            with self.subTest(names), tempfile.TemporaryDirectory() as directory:
                result = subprocess.run(['bash', '-eo', 'pipefail', '-c', script], cwd=directory, text=True,
                                        capture_output=True, env={**os.environ, 'NAMES': json.dumps(names),
                                                                  'UPLOADS': json.dumps(uploads), 'PACKAGES': 'nvram sep'})
                self.assertEqual(result.returncode != 0, bool(status), result.stderr)
                if not status:
                    self.assertEqual((Path(directory) / 'digests.txt').read_text(),
                                     f'{"a" * 64}  nix-nvram-closure.zip\n{"b" * 64}  nix-sep-closure.zip\n')

    def test_only_main_takes_builds_over_and_only_the_repository_signs(self):
        self.assertIn("REUSE_SOURCE: ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' && ", self.job)
        own = "(github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository)"
        self.assertIn(f'if: success() && {own}\n', self.job)


if __name__ == '__main__':
    unittest.main()
