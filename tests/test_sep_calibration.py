"""Offline safety and format tests for the bundled calibration extractor."""

import importlib.util
import contextlib
import io
import json
import subprocess
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch


import types
SCRIPT = Path(__file__).resolve().parents[1] / "sep/extract-mesa-calibration"
extractor = types.ModuleType("extract_mesa_calibration")
exec(compile(SCRIPT.read_text(), str(SCRIPT), "exec"), extractor.__dict__)


def tlv(tag, content):
    length = len(content)
    if length < 128:
        encoded_length = bytes([length])
    else:
        width = (length.bit_length() + 7) // 8
        encoded_length = bytes([0x80 | width]) + length.to_bytes(width, "big")
    identifier = bytes([tag]) if isinstance(tag, int) else tag
    return identifier + encoded_length + content


def ia5(value):
    return tlv(0x16, value)


def synthetic_record(with_manifest=True):
    """Build a structural fixture, not a cryptographically signed IMG4."""
    im4p = tlv(0x30, ia5(b"IM4P") + ia5(b"FSCl") + ia5(b"test")
                + tlv(0x04, b"CALB" + b"x" * 64))
    manifest = ia5(b"IM4M") + ia5(b"FSCl") if with_manifest else b""
    img4 = tlv(0x30, ia5(b"IMG4") + im4p + manifest)
    fdrd = tlv(0x30, ia5(b"fdrd") + tlv(0x04, img4))
    secb = tlv(0x30, ia5(b"secb"))
    return tlv(0x30, ia5(b"comb") + fdrd + secb)


def synthetic_fsc2_image(kind=b"FSC2", with_manifest=True, payload=None,
                         manifest=None, im4p_tail=b"", image_tail=b""):
    """A standalone IMG4 as the MacBook Neo stores it, structurally."""
    if payload is None:
        payload = b"CALB" + b"x" * 64
    im4p = tlv(0x30, ia5(b"IM4P") + ia5(kind) + ia5(b"test")
                + tlv(0x04, payload) + im4p_tail)
    if manifest is None:
        manifest = tlv(0xA0, tlv(0x30, ia5(b"IM4M"))) if with_manifest else b""
    return tlv(0x30, ia5(b"IMG4") + im4p + manifest + image_tail)


def wrap_comb(image):
    fdrd = tlv(0x30, ia5(b"fdrd") + tlv(0x04, image))
    return tlv(0x30, ia5(b"comb") + fdrd + tlv(0x30, ia5(b"secb")))


def private_tag(number):
    parts = [number & 0x7f]
    number >>= 7
    while number:
        parts.append(0x80 | (number & 0x7f))
        number >>= 7
    return b"\xff" + bytes(reversed(parts))


class CalibrationExtractorTests(unittest.TestCase):
    def test_scans_only_complete_manifest_marked_record(self):
        record = synthetic_record()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "isc.img"
            source.write_bytes(b"prefix" + record + b"suffix")
            self.assertEqual(extractor.scan_input(source), [(6, record)])

    def test_rejects_record_without_manifest_markers(self):
        self.assertEqual(extractor.find_calibrations(synthetic_record(False)), [])

    def test_scans_a_standalone_fsc2_image(self):
        image = synthetic_fsc2_image()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "isc.img"
            source.write_bytes(b"prefix" + image + b"suffix")
            self.assertEqual(extractor.scan_input(source), [(6, image)])

    def test_rejects_fsc2_image_without_manifest_or_of_another_type(self):
        self.assertEqual(extractor.find_calibrations(synthetic_fsc2_image(with_manifest=False)), [])
        self.assertEqual(extractor.find_calibrations(synthetic_fsc2_image(kind=b"FSCx")), [])

    def test_the_fscl_image_inside_a_comb_record_is_found_once(self):
        record = synthetic_record()
        self.assertEqual(extractor.find_calibrations(record), [(0, len(record))])

    def test_rejects_untyped_manifest_marker(self):
        image = synthetic_fsc2_image(manifest=tlv(0xA0, b"junkIM4Mjunk"))
        self.assertEqual(extractor.find_calibrations(image), [])

    def test_rejects_manifest_with_wrong_marker_tag_or_prefix(self):
        for contents in (tlv(0x04, b"IM4M"), ia5(b"notIM4M")):
            with self.subTest(contents=contents):
                image = synthetic_fsc2_image(manifest=tlv(0xA0, tlv(0x30, contents)))
                self.assertEqual(extractor.find_calibrations(image), [])

    def test_rejects_manifest_wrapper_with_two_sequences(self):
        manifest = tlv(0xA0, tlv(0x30, ia5(b"IM4M")) * 2)
        self.assertEqual(extractor.find_calibrations(
            synthetic_fsc2_image(manifest=manifest)), [])

    def test_rejects_truncated_manifest_child(self):
        manifest = tlv(0xA0, tlv(0x30, ia5(b"IM4M") + b"\x04\x05x"))
        self.assertEqual(extractor.find_calibrations(
            synthetic_fsc2_image(manifest=manifest)), [])

    def test_accepts_bounded_manifest_fields_without_signature_verification(self):
        contents = (ia5(b"IM4M") + tlv(0x02, b"\x00") + tlv(0x31, b"")
                    + tlv(0x04, b"synthetic") + tlv(0x30, b""))
        image = synthetic_fsc2_image(manifest=tlv(0xA0, tlv(0x30, contents)))
        self.assertEqual(extractor.find_calibrations(image), [(0, len(image))])

    def test_rejects_malformed_nested_manifest_der(self):
        contents = ia5(b"IM4M") + tlv(0x30, b"\x04\x05x")
        image = synthetic_fsc2_image(manifest=tlv(0xA0, tlv(0x30, contents)))
        self.assertEqual(extractor.find_calibrations(image), [])
        self.assert_cli_rejects_without_write(image)

    def test_rejects_malformed_nested_optional_im4p_der(self):
        image = synthetic_fsc2_image(im4p_tail=tlv(0x30, b"\x04\x05x"))
        self.assertEqual(extractor.find_calibrations(image), [])
        self.assert_cli_rejects_without_write(image)

    def assert_cli_rejects_without_write(self, image):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.der"
            output = Path(directory) / "calibration.bin"
            source.write_bytes(image)
            with patch("sys.argv", [str(SCRIPT), str(source), "-o", str(output)]), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(extractor.main(), 1)
            self.assertFalse(output.exists())

    def test_accepts_bounded_private_high_tag_manifest_properties(self):
        manp = tlv(private_tag(int.from_bytes(b"MANP", "big")),
                   tlv(0x30, ia5(b"MANP") + tlv(0x31, b"")))
        manb = tlv(private_tag(int.from_bytes(b"MANB", "big")),
                   tlv(0x30, ia5(b"MANB") + tlv(0x31, manp)))
        contents = ia5(b"IM4M") + tlv(0x02, b"\x00") + tlv(0x31, manb)
        image = synthetic_fsc2_image(manifest=tlv(0xA0, tlv(0x30, contents)))
        self.assertEqual(extractor.find_calibrations(image), [(0, len(image))])

    def test_rejects_malformed_high_tag_identifiers(self):
        for field in (b"\xff\x80\x01\x00", b"\xff\x01\x00", b"\xff\x81",
                      b"\xff" + b"\x81" * 6):
            with self.subTest(field=field):
                contents = ia5(b"IM4M") + tlv(0x31, field)
                image = synthetic_fsc2_image(manifest=tlv(0xA0, tlv(0x30, contents)))
                self.assertEqual(extractor.find_calibrations(image), [])

    def test_rejects_constructed_depth_beyond_limit(self):
        field = tlv(0x02, b"\x00")
        for _ in range(40):
            field = tlv(0x30, field)
        image = synthetic_fsc2_image(im4p_tail=field)
        self.assertEqual(extractor.find_calibrations(image), [])
        self.assert_cli_rejects_without_write(image)

    def test_constructed_node_budget_is_bounded(self):
        contents = ia5(b"IM4M") + tlv(0x31, tlv(0x02, b"\x00") * 8)
        image = synthetic_fsc2_image(manifest=tlv(0xA0, tlv(0x30, contents)))
        with patch.object(extractor, "DER_MAX_NODES", 4):
            self.assertEqual(extractor.find_calibrations(image), [])
        self.assertEqual(extractor.find_calibrations(image), [(0, len(image))])

    def test_primitive_payload_and_signature_bytes_remain_opaque(self):
        malformed = b"\x30\x03\x04\x05x"
        contents = ia5(b"IM4M") + tlv(0x04, malformed)
        image = synthetic_fsc2_image(payload=b"CALB" + malformed,
                                     manifest=tlv(0xA0, tlv(0x30, contents)))
        self.assertEqual(extractor.find_calibrations(image), [(0, len(image))])

    def test_rejects_truncated_im4p_tail(self):
        image = synthetic_fsc2_image(im4p_tail=b"\x04\x05x")
        self.assertEqual(extractor.find_calibrations(image), [])

    def test_accepts_bounded_optional_im4p_fields(self):
        image = synthetic_fsc2_image(im4p_tail=tlv(0x30, tlv(0x02, b"\x01")))
        self.assertEqual(extractor.find_calibrations(image), [(0, len(image))])

    def test_rejects_data_after_fsc2_manifest(self):
        for tail in (ia5(b"extra"), b"\x04\x05x"):
            with self.subTest(tail=tail):
                self.assertEqual(extractor.find_calibrations(
                    synthetic_fsc2_image(image_tail=tail)), [])

    def test_requires_calb_within_fsc2_header(self):
        for payload in (b"x" * 300, b"x" * 253 + b"CALB"):
            self.assertEqual(extractor.find_calibrations(
                synthetic_fsc2_image(payload=payload)), [])
        image = synthetic_fsc2_image(payload=b"x" * 252 + b"CALB")
        self.assertEqual(extractor.find_calibrations(image), [(0, len(image))])

    def test_rejects_negative_and_malformed_der_bounds(self):
        with self.assertRaises(extractor.DERError):
            extractor.TLV(b"\x30\x00", -1)
        malformed = (b"", b"\x30", b"\x30\x80", b"\x30\x81", b"\x30\x81\x01x",
                     b"\x30\x82\x00\x80", b"\x30\x85" + b"x" * 5,
                     b"\x30\x84\xff\xff\xff\xff" + ia5(b"IMG4"))
        for data in malformed:
            with self.subTest(data=data):
                self.assertEqual(extractor.find_calibrations(data), [])

    def test_rejects_every_truncated_fsc2_prefix(self):
        image = synthetic_fsc2_image()
        for end in range(len(image)):
            with self.subTest(end=end):
                self.assertEqual(extractor.find_calibrations(image[:end]), [])

    def test_does_not_carve_fsc2_from_an_unsupported_comb(self):
        record = wrap_comb(synthetic_fsc2_image())
        self.assertEqual(extractor.find_calibrations(record), [])

    def test_does_not_carve_fsc2_from_a_truncated_comb(self):
        image = synthetic_fsc2_image()
        record = wrap_comb(image)
        self.assertEqual(extractor.find_calibrations(record[:-1]), [])

    def test_nested_fsc2_in_legacy_comb_is_not_a_second_candidate(self):
        nested = synthetic_fsc2_image()
        im4p = tlv(0x30, ia5(b"IM4P") + ia5(b"FSCl") + ia5(b"test")
                    + tlv(0x04, b"CALB" + nested + b"x" * 320))
        record = wrap_comb(tlv(0x30, ia5(b"IMG4") + im4p + ia5(b"IM4M") + ia5(b"FSCl")))
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.der"
            source.write_bytes(b"x" * 110 + record)
            with patch.object(extractor, "SCAN_CHUNK_SIZE", 64), patch.object(extractor, "SCAN_OVERLAP", 1024):
                self.assertEqual(extractor.scan_input(source), [(110, record)])

    def test_preserves_nested_legacy_comb_candidates(self):
        nested = synthetic_record()
        im4p = tlv(0x30, ia5(b"IM4P") + ia5(b"FSCl") + ia5(b"test")
                    + tlv(0x04, b"CALB" + nested + b"x" * 320))
        record = wrap_comb(tlv(0x30, ia5(b"IMG4") + im4p + ia5(b"IM4M") + ia5(b"FSCl")))
        offset = record.index(nested)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.der"
            source.write_bytes(record)
            with patch.object(extractor, "SCAN_CHUNK_SIZE", 64), patch.object(extractor, "SCAN_OVERLAP", 1024):
                self.assertEqual(extractor.scan_input(source), [(0, record), (offset, nested)])

    def test_standalone_fsc2_across_chunk_and_der_header_boundaries(self):
        image = synthetic_fsc2_image()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.der"
            with patch.object(extractor, "SCAN_CHUNK_SIZE", 64), patch.object(extractor, "SCAN_OVERLAP", 256):
                for offset in range(54, 70):
                    with self.subTest(offset=offset):
                        source.write_bytes(b"x" * offset + image + b"x" * 300)
                        self.assertEqual(extractor.scan_input(source), [(offset, image)])

    def test_rejected_parent_img4_cannot_expose_a_nested_fsc2(self):
        inner = synthetic_fsc2_image(payload=b"CALBinner")
        malformed = tlv(0xA0, tlv(0x30, ia5(b"IM4M") + tlv(0x30, b"\x04\x05x")))
        outer = synthetic_fsc2_image(payload=b"CALB" + inner, manifest=malformed)
        self.assertEqual(extractor.find_calibrations(outer), [])
        self.assert_cli_rejects_without_write(outer)

    def test_incomplete_parent_img4_across_chunks_cannot_expose_nested_fsc2(self):
        inner = synthetic_fsc2_image(payload=b"CALBinner")
        outer = synthetic_fsc2_image(payload=b"CALB" + inner + b"x" * 320)[:-1]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.der"
            source.write_bytes(outer)
            with patch.object(extractor, "SCAN_CHUNK_SIZE", 64), patch.object(extractor, "SCAN_OVERLAP", 1024):
                self.assertEqual(extractor.scan_input(source), [])
        self.assert_cli_rejects_without_write(outer)

    def test_nested_standalone_image_is_not_carved_twice(self):
        nested = synthetic_fsc2_image()
        outer = synthetic_fsc2_image(payload=b"CALB" + nested + b"x" * 320)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.der"
            source.write_bytes(outer)
            with patch.object(extractor, "SCAN_CHUNK_SIZE", 64), patch.object(extractor, "SCAN_OVERLAP", 1024):
                self.assertEqual(extractor.scan_input(source), [(0, outer)])

    def test_main_deduplicates_identical_copies_and_rejects_different_ones(self):
        image = synthetic_fsc2_image()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.der"
            output = Path(directory) / "calibration.bin"
            for second, expected in ((image, 0), (synthetic_fsc2_image(payload=b"CALBy"), 1)):
                source.write_bytes(image + b"padding" + second)
                with patch("sys.argv", [str(SCRIPT), str(source), "-o", str(output)]), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(extractor.main(), expected)
                self.assertEqual(output.read_bytes(), image)
                self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)

    def test_rejects_input_output_aliases_and_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "isc.img"
            source.write_bytes(synthetic_record())
            with self.assertRaises(RuntimeError):
                extractor.validate_output(source, [source])
            symlink = Path(directory) / "output.bin"
            symlink.symlink_to(source)
            with self.assertRaises(RuntimeError):
                extractor.validate_output(symlink, [source])

    def test_private_output_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "mesa_calibration.bin"
            extractor.write_private(output, b"sample")
            self.assertEqual(output.read_bytes(), b"sample")
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)


def lsblk_run(*disks):
    def run(argv, **_):
        if argv[0] == "lsblk":
            return subprocess.CompletedProcess(argv, 0, json.dumps({"blockdevices": list(disks)}), "")
        return subprocess.CompletedProcess(argv, 1, "", "")
    return run


def block(path, kind, label=None, uuid=None, tran=None, hotplug=False, children=()):
    return {"path": path, "pkname": None, "partlabel": label, "partuuid": uuid, "rm": False,
            "hotplug": hotplug, "tran": tran, "type": kind, "children": list(children)}


class DiscoveryTests(unittest.TestCase):
    UUID = "6e6c1d9b-35e3-4a51-8e2c-4a7f0d5a1b20"
    INTERNAL = block("/dev/nvme0n1", "disk", tran="nvme", children=[
        block("/dev/nvme0n1p1", "part", "iBootSystemContainer"),
        block("/dev/nvme0n1p4", "part", "EFI", UUID)])
    PLUGGED = block("/dev/sda", "disk", tran="usb", hotplug=True, children=[
        block("/dev/sda1", "part", "iBootSystemContainer")])

    def tree(self, directory, uuid=UUID):
        if uuid:
            (Path(directory) / "chosen").mkdir()
            (Path(directory) / "chosen" / "asahi,efi-system-partition").write_bytes(uuid.encode() + b"\0")
        return Path(directory)

    def test_only_the_container_on_the_esp_disk_is_discovered(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = self.tree(directory)
            for disks in ((self.INTERNAL, self.PLUGGED), (self.PLUGGED, self.INTERNAL)):
                self.assertEqual(extractor.discover_isc_inputs(lsblk_run(*disks), tree),
                                 [Path("/dev/nvme0n1p1")])

    def test_aurora_esp_preferred_and_degenerate_falls_back_to_asahi(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = self.tree(directory, None)
            chosen = tree / "chosen"
            chosen.mkdir()
            (chosen / "aurora,efi-system-partition").write_bytes(self.UUID.encode() + b"\0")
            self.assertEqual(extractor.discover_isc_inputs(lsblk_run(self.INTERNAL, self.PLUGGED), tree),
                             [Path("/dev/nvme0n1p1")])
            (chosen / "asahi,efi-system-partition").write_bytes(self.UUID.encode() + b"\0")
            for bad in (b"", b"\0", b"  \n\0", b"\0" + self.UUID.encode(), b"\xff\xfe\0", b"not-a-uuid\0"):
                (chosen / "aurora,efi-system-partition").write_bytes(bad)
                self.assertEqual(extractor.discover_isc_inputs(lsblk_run(self.INTERNAL, self.PLUGGED), tree),
                                 [Path("/dev/nvme0n1p1")])
            (chosen / "aurora,efi-system-partition").unlink()
            (chosen / "aurora,efi-system-partition").mkdir()
            self.assertEqual(extractor.discover_isc_inputs(lsblk_run(self.INTERNAL, self.PLUGGED), tree),
                             [Path("/dev/nvme0n1p1")])

    def test_discovery_without_a_known_esp_is_refused_cleanly(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "pass the container's block device"):
                extractor.discover_isc_inputs(lsblk_run(self.INTERNAL, self.PLUGGED), self.tree(directory, None))
            output = Path(directory) / "calibration.bin"
            err = io.StringIO()
            with patch("sys.argv", [str(SCRIPT), "-o", str(output)]), \
                    patch.object(extractor, "discover_isc_inputs", side_effect=extractor.Refused("the system ESP is not known")), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(extractor.main(), 1)
            self.assertIn("error: the system ESP is not known", err.getvalue())
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
