"""Checks for module ABI gates and lossless vendor ramdisk updates."""

from pathlib import Path
import json
import struct
import tempfile
import unittest

from module_images import (
    module_info,
    read_cpio,
    repack_vendor_boot,
    replace_ramdisk_modules,
    validate_module,
    validate_vendor_bundle,
    sha256_file,
    vendor_boot_parts,
    write_cpio,
)


class VendorBundleTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "kernel-release.txt").write_text("test-kernel\n")
        self.metadata = {
            "kernel_release": "test-kernel",
            "requires_vendor_update": True,
        }
        for name, key in (
            ("vendor.img", "vendor_sha256"),
            ("vendor_boot.img", "vendor_boot_sha256"),
            ("Module.symvers", "module_symvers_sha256"),
        ):
            path = self.root / name
            path.write_bytes(name.encode())
            self.metadata[key] = sha256_file(path)
        self.write_metadata()

    def write_metadata(self):
        (self.root / "vendor-module-update.json").write_text(json.dumps(self.metadata))

    def test_corrupted_companions_or_symbols_are_rejected(self):
        validate_vendor_bundle(self.root)
        for name in ("vendor.img", "vendor_boot.img", "Module.symvers"):
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_bytes()
                path.write_bytes(b"Different build")
                with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
                    validate_vendor_bundle(self.root)
                path.write_bytes(original)

    def test_mismatched_kernel_or_missing_update_requirement_is_rejected(self):
        for key, value in (
            ("kernel_release", "other-kernel"),
            ("requires_vendor_update", False),
        ):
            with self.subTest(key=key):
                original = self.metadata[key]
                self.metadata[key] = value
                self.write_metadata()
                with self.assertRaisesRegex(ValueError, "metadata does not match"):
                    validate_vendor_bundle(self.root)
                self.metadata[key] = original

    def test_packaging_validates_the_selected_vendor_boot_input(self):
        selected = self.root / "selected-vendor-boot.img"
        selected.write_bytes(b"Other ramdisk")
        with self.assertRaisesRegex(ValueError, "selected-vendor-boot.img"):
            validate_vendor_bundle(self.root, selected)
        selected.write_bytes((self.root / "vendor_boot.img").read_bytes())
        validate_vendor_bundle(self.root, selected)


def entry(name, data=b"", mode=0o100644, inode=1):
    return (
        name,
        [inode, mode, 12, 34, 1, 100, len(data), 0, 0, 0, 0, len(name) + 1, 0],
        data,
    )


def module_elf(crc=0x12345678, release="test-release", machine=183):
    names = b"\0.shstrtab\0__versions\0.modinfo\0"
    versions = struct.pack("<Q", crc) + b"module_layout\0".ljust(56, b"\0")
    values = [names, versions, f"vermagic={release} SMP modversions aarch64\0".encode()]
    output = bytearray(64)
    output[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", output, 18, machine)
    headers = [b"\0" * 64]
    for name, value, kind in zip(
        (b".shstrtab", b"__versions", b".modinfo"), values, (3, 1, 1)
    ):
        offset = len(output)
        output.extend(value)
        headers.append(
            struct.pack(
                "<IIQQQQIIQQ",
                names.index(name),
                kind,
                0,
                0,
                offset,
                len(value),
                0,
                0,
                1,
                0,
            )
        )
    struct.pack_into("<Q", output, 40, len(output))
    struct.pack_into("<HHH", output, 58, 64, len(headers), 1)
    output.extend(b"".join(headers))
    return bytes(output)


class ModuleImagesTest(unittest.TestCase):
    def test_module_crc_and_release_must_both_match(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "driver.ko"
            path.write_bytes(module_elf())
            versions, info = module_info(path)
            self.assertEqual(versions, {"module_layout": 0x12345678})
            self.assertIn("aarch64", info["vermagic"])
            validate_module(path, versions, "test-release")
            with self.assertRaisesRegex(ValueError, "ABI mismatch"):
                validate_module(path, {"module_layout": 0}, "test-release")
            with self.assertRaisesRegex(ValueError, "release mismatch"):
                validate_module(path, versions, "other-release")
            path.write_bytes(module_elf(machine=62))
            with self.assertRaisesRegex(ValueError, "AArch64"):
                module_info(path)
            path.write_bytes(module_elf()[:-20])
            with self.assertRaisesRegex(ValueError, "exceeds"):
                module_info(path)

    def test_ramdisk_update_preserves_init_symlinks_metadata_and_early_load_list(self):
        original = [
            entry("init", b"/system/bin/init", 0o120777),
            entry("init.recovery.rc", b"Recovery commands\n", 0o100640, 5),
            entry("lib/modules/old.ko", b"old module"),
            entry("lib/modules/modules.load", b"old\n"),
            entry("TRAILER!!!"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            files = {}
            for name, data in (
                ("old.ko", b"new module"),
                ("extra.ko", b"extra"),
                ("modules.load", b"extra\n"),
            ):
                path = Path(temporary) / name
                path.write_bytes(data)
                files[name] = path
            updated = replace_ramdisk_modules(read_cpio(write_cpio(original)), files)
            decoded = read_cpio(write_cpio(updated))
        before = {name: (fields, data) for name, fields, data in original}
        after = {name: (fields, data) for name, fields, data in decoded}
        for name in ("init", "init.recovery.rc", "lib/modules/modules.load"):
            self.assertEqual(after[name], before[name])
        self.assertEqual(after["lib/modules/old.ko"][1], b"new module")
        self.assertEqual(after["lib/modules/extra.ko"][0][1], 0o100644)

    def test_cpio_rejects_truncation_traversal_and_unexpected_concatenation(self):
        data = write_cpio([entry("init", b"init"), entry("TRAILER!!!")])
        for invalid in (
            data[:115],
            data + b"Unexpected archive",
            write_cpio([entry("../escape"), entry("TRAILER!!!")]),
        ):
            with self.subTest(size=len(invalid)), self.assertRaises(ValueError):
                read_cpio(invalid)

    def test_vendor_boot_repack_preserves_cmdline_dtb_and_all_other_header_fields(self):
        header = bytearray(4096)
        header[:8] = b"VNDRBOOT"
        struct.pack_into("<II", header, 8, 3, 4096)
        struct.pack_into("<I", header, 24, 3)
        header[28:40] = b"console=test"
        struct.pack_into("<II", header, 2096, 2112, 4)
        template = bytes(header) + b"old" + b"\0" * 4093 + b"DTB!"
        output = repack_vendor_boot(template, b"new ramdisk" * 500)
        actual_header, ramdisk, dtb = vendor_boot_parts(output)
        expected_header = bytearray(header)
        struct.pack_into("<I", expected_header, 24, len(ramdisk))
        self.assertEqual(actual_header, expected_header)
        self.assertEqual(ramdisk, b"new ramdisk" * 500)
        self.assertEqual(dtb, b"DTB!")
        with self.assertRaisesRegex(ValueError, "exceeds"):
            vendor_boot_parts(output[:4097])


if __name__ == "__main__":
    unittest.main()
