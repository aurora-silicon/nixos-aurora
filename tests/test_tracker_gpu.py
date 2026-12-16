"""Exercise both GPU interfaces used by the source tracker."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import trackerlib  # noqa: E402


@unittest.skipUnless(shutil.which('clang'), 'clang is required for the UAPI comparison')
class TrackerGpuTests(unittest.TestCase):
    HEADER = '#define CMD 1\nstruct cmd { unsigned int field; };\n'

    def compare(self, kernel=None, mesa=None, legacy=HEADER):
        with tempfile.TemporaryDirectory() as temp:
            k, m = Path(temp) / 'kernel', Path(temp) / 'mesa'
            for root, old, new in ((k, self.HEADER, kernel), (m, legacy, mesa)):
                root.mkdir()
                (root / 'asahi_drm.h').write_text(old)
                if new is not None:
                    (root / 'aurora_drm.h').write_text(new)
            return trackerlib.gpu_uapi_report(k, m)

    def test_old_pair(self):
        self.assertTrue(self.compare()['compatible'])

    def test_both_interfaces(self):
        result = self.compare(self.HEADER, self.HEADER)
        self.assertTrue(result['compatible'], result)
        self.assertEqual(result['compared'], {'constants': 2, 'structs': 2})

    def test_one_sided_or_empty(self):
        for k, m in ((None, self.HEADER), (self.HEADER, None), ('', self.HEADER)):
            with self.subTest(kernel=k, mesa=m):
                report = self.compare(k, m)
                self.assertFalse(report['compatible'])
                self.assertIn('aurora_drm.h', report['conflicts'][0])

    def test_conflicts_in_either_interface(self):
        for changed in (self.HEADER.replace('1', '2'), self.HEADER.replace('int', 'long long')):
            with self.subTest(header=changed):
                result = self.compare(self.HEADER, changed)
                self.assertFalse(result['compatible'])
                self.assertIn('aurora_drm.h', result['conflicts'][0])
                self.assertFalse(self.compare(self.HEADER, self.HEADER, legacy=changed)['compatible'])
