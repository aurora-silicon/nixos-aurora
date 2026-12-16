import io
from pathlib import Path
import runpy
import tarfile
import unittest


source_key = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'pkgs/uboot-source.py'))['source_key']


class UBootSourceTests(unittest.TestCase):
    commit = '1a09488a581da791e2acb853dc8934cf9394049d'

    def archive(self, comment):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w:gz', pax_headers={'comment': comment}) as archive:
            info = tarfile.TarInfo('u-boot-' + self.commit)
            info.type = tarfile.DIRTYPE
            info.mtime = 1797341643
            archive.addfile(info)
        data.seek(0)
        return data

    def test_key_uses_archive_time_and_pinned_revision(self):
        self.assertEqual(source_key(self.archive(self.commit), self.commit),
                         (1797341643, '-aurora-src.20261215133403-g1a09488a581d'))

    def test_wrong_archive_comment_or_directory(self):
        for commit in (self.commit, '0' * 40):
            with self.subTest(commit=commit), self.assertRaisesRegex(ValueError, 'pinned commit'):
                source_key(self.archive('0' * 40), commit)
