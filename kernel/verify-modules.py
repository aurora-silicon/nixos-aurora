#!/usr/bin/env python3
"""Verify the modules NixOS ships against the certificates in its arm64 Image."""
import base64
import gzip
import lzma
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

MARKER = b'~Module signature appended~\n'


def certificates(data):
    """Read the concatenated DER sequences written by nixpkgs."""
    data = memoryview(data)
    while data:
        if len(data) < 2 or data[0] != 0x30:
            raise ValueError('invalid certificate sequence')
        size = data[1]
        offset = 2
        if size & 0x80:
            count = size & 0x7f
            if not 1 <= count <= 4:
                raise ValueError('invalid certificate length')
            offset += count
            size = int.from_bytes(data[2:offset], 'big')
        if not size or offset + size > len(data):
            raise ValueError('truncated certificate')
        yield data[:offset + size]
        data = data[offset + size:]


def read_module(path):
    if path.suffix == '.xz':
        return lzma.decompress(path.read_bytes())
    if path.suffix == '.gz':
        return gzip.decompress(path.read_bytes())
    if path.suffix == '.zst':
        return subprocess.check_output(['zstd', '-dc', path])
    return path.read_bytes()


def verify(image, root, openssl, one_certificate=False):
    bundle = (root / 'modules.cer').read_bytes()
    if not bundle or bundle not in image.read_bytes():
        raise ValueError('module certificates missing from kernel image')
    # build.nix concatenates in modules.order order. aggregateModules appends
    # external certificates in depmod order after those in-tree entries.
    order = (root / 'modules.order').read_text().splitlines()
    installed = [line.split(':', 1)[0] for line in (root / 'modules.dep').read_text().splitlines()]
    # buildEnv may symlink entire subdirectories. Reject unindexed modules too.
    present = {str((Path(directory) / name).relative_to(root))
               for directory, _, files in os.walk(root, followlinks=True)
               for name in files if name.endswith(('.ko', '.ko.xz', '.ko.gz', '.ko.zst'))}
    if not present or present != set(installed):
        raise ValueError('installed modules differ from modules.dep')
    paths = {name if name.endswith('.ko') else name.rsplit('.', 1)[0]: root / name
             for name in installed}
    order.extend(list(paths)[len(order):])
    if len(paths) != len(installed) or len(order) != len(paths) or set(paths) != set(order):
        raise ValueError('inconsistent module lists')
    with tempfile.TemporaryDirectory() as tmp:
        pem, sig, body = (Path(tmp) / name for name in ('cert.pem', 'signature', 'body'))
        certs = list(certificates(bundle))
        if one_certificate:
            if len(certs) != 1:
                raise ValueError('expected one certificate for every module')
            certs *= len(order)
        for name, cert in zip(order, certs, strict=True):
            data = read_module(paths[name])
            # Linux appends a 12-byte module_signature and the 28-byte marker.
            if len(data) <= 40 or not data.endswith(MARKER):
                raise ValueError(f'{name}: missing module signature')
            if data[-40:-32] != b'\0\0\x02' + bytes(5):
                raise ValueError(f'{name}: invalid PKCS#7 trailer')
            size = struct.unpack('>I', data[-32:-28])[0]
            if not 0 < size < len(data) - 40:
                raise ValueError(f'{name}: invalid signature length')
            pem.write_bytes(b'-----BEGIN CERTIFICATE-----\n' + base64.encodebytes(cert)
                            + b'-----END CERTIFICATE-----\n')
            sig.write_bytes(data[-40-size:-40])
            body.write_bytes(data[:-40-size])
            result = subprocess.run([openssl, 'cms', '-verify', '-binary', '-inform', 'DER',
                                     '-in', sig, '-content', body, '-certfile', pem, '-nointern',
                                     '-noverify', '-out', '/dev/null'], stderr=subprocess.PIPE)
            if result.returncode:
                raise ValueError(f'{name}: signature verification failed: {result.stderr.decode()}')
    print(f'Verified {len(order)} modules against the boot image')


if __name__ == '__main__':
    # --one-certificate: the shared kernel build signs every module with one key.
    one = sys.argv[1] == '--one-certificate'
    arguments = sys.argv[1 + one:]
    verify(Path(arguments[0]), Path(arguments[1]), arguments[2], one)
