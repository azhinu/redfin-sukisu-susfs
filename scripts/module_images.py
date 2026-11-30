"""Binary helpers for matching redfin kernel modules and vendor ramdisks."""

from pathlib import Path, PurePosixPath
import json
import re
import struct


def sha256_file(path):
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_vendor_bundle(directory, vendor_boot=None):
    """Require companion images built for this kernel and symbol table."""
    directory = Path(directory)
    metadata = json.loads((directory / "vendor-module-update.json").read_text())
    release = (directory / "kernel-release.txt").read_text().strip()
    if (
        not isinstance(metadata, dict)
        or metadata.get("requires_vendor_update") is not True
        or metadata.get("kernel_release") != release
        or not release
    ):
        raise ValueError("Vendor module update metadata does not match the kernel.")
    for path, key in (
        (directory / "vendor.img", "vendor_sha256"),
        (
            Path(vendor_boot) if vendor_boot else directory / "vendor_boot.img",
            "vendor_boot_sha256",
        ),
        (directory / "Module.symvers", "module_symvers_sha256"),
    ):
        if metadata.get(key) != sha256_file(path):
            raise ValueError(f"Vendor module image fingerprint mismatch: {path.name}.")
    return metadata


def elf_sections(data):
    if len(data) < 64 or data[:6] != b"\x7fELF\x02\x01":
        raise ValueError("Expected a little-endian ELF64 module.")
    if struct.unpack_from("<H", data, 18)[0] != 183:
        raise ValueError("Expected an AArch64 kernel module.")
    offset = struct.unpack_from("<Q", data, 40)[0]
    size, count, strings_index = struct.unpack_from("<HHH", data, 58)
    if size != 64 or not count or strings_index >= count:
        raise ValueError("Invalid ELF section table.")
    if offset + count * size > len(data):
        raise ValueError("ELF section table exceeds module size.")
    headers = [
        struct.unpack_from("<IIQQQQIIQQ", data, offset + i * size) for i in range(count)
    ]

    def payload(header):
        start, length = header[4:6]
        if header[1] == 8:  # SHT_NOBITS has no file payload.
            return b""
        if start + length > len(data):
            raise ValueError("ELF section exceeds module size.")
        return data[start : start + length]

    strings = payload(headers[strings_index])
    for header in headers:
        if header[0] >= len(strings):
            raise ValueError("Invalid ELF section name.")
        name = strings[header[0] :].split(b"\0", 1)[0].decode()
        yield name, payload(header)


def module_info(path):
    versions, info = {}, {}
    for name, data in elf_sections(Path(path).read_bytes()):
        if name == "__versions":
            if len(data) % 64:
                raise ValueError("Invalid module version section size.")
            for offset in range(0, len(data), 64):
                symbol = data[offset + 8 : offset + 64].split(b"\0", 1)[0].decode()
                versions[symbol] = struct.unpack_from("<Q", data, offset)[0]
        elif name == ".modinfo":
            for value in data.split(b"\0"):
                key, separator, content = value.partition(b"=")
                if separator:
                    info[key.decode()] = content.decode()
    return versions, info


def symbol_versions(path):
    result = {}
    for line in Path(path).read_text().splitlines():
        fields = line.split()
        if len(fields) >= 2:
            result[fields[1]] = int(fields[0], 16)
    if not result:
        raise ValueError("Kernel symbol version table is empty.")
    return result


def validate_module(path, symbols, release):
    versions, info = module_info(path)
    if not info.get("vermagic", "").startswith(release + " "):
        raise ValueError(f"Module release mismatch: {path.name}.")
    if not versions or "module_layout" not in versions:
        raise ValueError(f"Module version information is missing: {path.name}.")
    mismatches = [name for name, crc in versions.items() if symbols.get(name) != crc]
    if mismatches:
        raise ValueError(
            f"Module ABI mismatch: {path.name}: {', '.join(mismatches[:8])}."
        )


def read_cpio(data):
    entries, offset = [], 0
    while offset + 110 <= len(data):
        header = data[offset : offset + 110]
        if header[:6] != b"070701":
            raise ValueError("Expected an uncompressed newc archive.")
        fields = [int(header[6 + i * 8 : 14 + i * 8], 16) for i in range(13)]
        offset += 110
        name_size, file_size = fields[11], fields[6]
        if not name_size or offset + name_size > len(data):
            raise ValueError("Invalid cpio filename size.")
        raw_name = data[offset : offset + name_size]
        if raw_name[-1] != 0:
            raise ValueError("Cpio filename is not terminated.")
        name = raw_name[:-1].decode()
        if PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts:
            raise ValueError("Cpio entry escapes the ramdisk.")
        offset = (offset + name_size + 3) & ~3
        if offset + file_size > len(data):
            raise ValueError("Cpio file exceeds archive size.")
        entries.append((name, fields, data[offset : offset + file_size]))
        offset = (offset + file_size + 3) & ~3
        if name == "TRAILER!!!":
            if any(data[offset:]):
                raise ValueError("Unexpected data follows the cpio trailer.")
            return entries
    raise ValueError("Cpio trailer is missing.")


def write_cpio(entries):
    result = bytearray()
    seen = set()
    for name, fields, data in entries:
        if name in seen:
            raise ValueError(f"Duplicate cpio entry: {name}.")
        seen.add(name)
        fields = list(fields)
        encoded = name.encode() + b"\0"
        fields[6], fields[11], fields[12] = len(data), len(encoded), 0
        result.extend(b"070701" + "".join(f"{value:08x}" for value in fields).encode())
        result.extend(encoded)
        result.extend(b"\0" * (-len(result) % 4))
        result.extend(data)
        result.extend(b"\0" * (-len(result) % 4))
    if not entries or entries[-1][0] != "TRAILER!!!":
        raise ValueError("Cpio trailer must be last.")
    return bytes(result) + b"\0" * (-len(result) % 512)


def replace_ramdisk_modules(entries, files):
    """Keep the original early-load list and every unrelated cpio entry."""
    prefix = "lib/modules/"
    replaced, seen = [], set()
    inode = max(fields[0] for _, fields, _ in entries) + 1
    for name, fields, data in entries:
        if name == "TRAILER!!!":
            continue
        if name.startswith(prefix):
            filename = name[len(prefix) :]
            if filename == "modules.load":
                seen.add(filename)
            elif filename in files:
                data = files[filename].read_bytes()
                seen.add(filename)
            elif filename.endswith(".ko"):
                continue
        replaced.append((name, fields, data))
    for name, path in sorted(files.items()):
        if name in seen or name == "modules.load":
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.+-]+", name):
            raise ValueError("Unsafe module filename.")
        fields = [inode, 0o100644, 0, 0, 1, 1230768000, 0, 0, 0, 0, 0, 0, 0]
        replaced.append((prefix + name, fields, path.read_bytes()))
        inode += 1
    trailer = entries[-1]
    replaced.append(trailer)
    return replaced


def vendor_boot_parts(data):
    if len(data) < 2112 or data[:8] != b"VNDRBOOT":
        raise ValueError("Invalid vendor boot header.")
    version, page = struct.unpack_from("<II", data, 8)
    if version != 3 or page != 4096:
        raise ValueError(
            "Only redfin vendor boot v3 with 4096-byte pages is supported."
        )
    ramdisk_size = struct.unpack_from("<I", data, 24)[0]
    header_size, dtb_size = struct.unpack_from("<II", data, 2096)
    if header_size != 2112:
        raise ValueError("Unexpected vendor boot header size.")
    dtb_offset = page + ((ramdisk_size + page - 1) // page) * page
    if dtb_offset + dtb_size > len(data):
        raise ValueError("Vendor boot payload exceeds image size.")
    return (
        data[:page],
        data[page : page + ramdisk_size],
        data[dtb_offset : dtb_offset + dtb_size],
    )


def repack_vendor_boot(template, ramdisk):
    header, _, dtb = vendor_boot_parts(template)
    header = bytearray(header)
    struct.pack_into("<I", header, 24, len(ramdisk))
    output = bytes(header) + ramdisk + b"\0" * (-len(ramdisk) % 4096)
    return output + dtb + b"\0" * (-len(dtb) % 4096)
