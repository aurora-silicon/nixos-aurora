"""Derive the U-Boot source key from the pinned GitHub source archive."""
from datetime import datetime, timezone
from pathlib import Path
import re
import sys
import tarfile


def source_key(archive, commit):
    with tarfile.open(fileobj=archive) as source:
        root = source.next()
        if (not re.fullmatch('[0-9a-f]{40}', commit)
                or source.pax_headers.get('comment') != commit
                or not root or not root.isdir() or root.name != 'u-boot-' + commit):
            raise ValueError('U-Boot archive does not match the pinned commit')
        epoch = int(root.mtime)
    stamp = datetime.fromtimestamp(epoch, timezone.utc).strftime('%Y%m%d%H%M%S')
    return epoch, f'-aurora-src.{stamp}-g{commit[:12]}'


if __name__ == '__main__':
    with open(sys.argv[1], 'rb') as archive:
        epoch, key = source_key(archive, sys.argv[2])
    Path('.scmversion').write_text(key + '\n')
    print(epoch)
