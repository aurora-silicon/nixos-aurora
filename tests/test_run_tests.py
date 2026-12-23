"""scripts/run-tests runs what unittest discovery finds, and fails when a test fails or is missing."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PASS = 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\n'
FAIL = 'import unittest\nclass T(unittest.TestCase):\n    def test_c(self): self.fail("the reason")\n'


class RunTests(unittest.TestCase):
    def run_script(self, files):
        with tempfile.TemporaryDirectory() as directory:
            for name, text in files.items():
                path = Path(directory, name)
                path.parent.mkdir(exist_ok=True)
                path.write_text(text)
            result = subprocess.run([sys.executable, ROOT / 'scripts/run-tests', directory],
                                    capture_output=True, text=True)
        return result.returncode, result.stdout + result.stderr

    def test_a_pass_reports_every_file_in_order(self):
        status, output = self.run_script({'test_b.py': PASS, 'test_a.py': PASS, 'helper.py': FAIL})
        self.assertEqual(status, 0, output)
        self.assertLess(output.index('test_a.py'), output.index('test_b.py'))
        self.assertIn('Ran 4 of 4 tests from 2 files', output)

    def test_a_failure_shows_its_output(self):
        status, output = self.run_script({'test_a.py': PASS, 'test_b.py': FAIL})
        self.assertEqual(status, 1)
        self.assertIn('AssertionError: the reason', output)
        self.assertIn('Failed: test_b.py', output)

    def test_a_file_that_cannot_be_imported_fails(self):
        status, output = self.run_script({'test_a.py': PASS, 'test_b.py': 'import no_such_module\n'})
        self.assertEqual(status, 1)
        self.assertIn("No module named 'no_such_module'", output)

    def test_a_test_that_discovery_finds_elsewhere_must_run_too(self):
        status, output = self.run_script({'test_a.py': PASS, 'more/__init__.py': '', 'more/test_b.py': PASS})
        self.assertEqual(status, 1)
        self.assertIn('Ran 2 of 4 tests', output)

    def test_a_directory_without_tests_fails(self):
        self.assertNotEqual(self.run_script({'helper.py': PASS})[0], 0)


if __name__ == '__main__':
    unittest.main()
