#!/usr/bin/env python3
"""Package matching Evolution kernel modules into vendor and vendor_boot images."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from module_images import (
    module_info,
    read_cpio,
    repack_vendor_boot,
    replace_ramdisk_modules,
    sha256_file,
    symbol_versions,
    validate_module,
    vendor_boot_parts,
    write_cpio,
)

ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = {
    record["name"]: record
    for record in json.loads((ROOT / "configs/dependencies.json").read_text())
}
TOOLS = Path("/stock") / DEPENDENCIES["kernel-build-tools"]["path"] / "linux-x86/bin"
CLANG = (
    Path("/stock")
    / DEPENDENCIES["clang"]["path"]
    / DEPENDENCIES["clang"]["sparse_paths"][0]
    / "bin"
)
NAME = re.compile(r"[A-Za-z0-9_.+-]+")


def run(*command, data=None):
    result = subprocess.run(
        list(map(str, command)), input=data, capture_output=True, check=False
    )
    if result.returncode:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {command[0]}: "
            + result.stdout.decode(errors="replace")
            + result.stderr.decode(errors="replace")
        )
    return result.stdout


def avb_options(image):
    text = run(TOOLS / "avbtool", "info_image", "--image", image).decode()
    if not re.search(r"^Algorithm:\s+NONE$", text, re.M):
        raise ValueError("Expected the pinned unsigned Evolution AVB image.")
    salt = re.search(r"^\s+Salt:\s+([0-9a-f]+)$", text, re.M)
    if not salt:
        raise ValueError("AVB salt is missing.")
    options = ["--algorithm", "NONE", "--salt", salt[1]]
    for name, value in re.findall(r"^\s+Prop: ([\w.]+) -> '(.*)'$", text, re.M):
        options.extend(["--prop", name + ":" + value])
    return options


def checked_debugfs_path(path):
    text = str(path)
    if not re.fullmatch(r"[A-Za-z0-9_./+-]+", text):
        raise ValueError("Debugfs work paths contain unsupported characters.")
    return text


def debugfs_batch(image, commands, work, writable=False):
    script = work / ("debugfs-write.txt" if writable else "debugfs-read.txt")
    script.write_text("\n".join(commands) + "\n")
    command = ["debugfs"] + (["-w"] if writable else [])
    result = run(*command, "-f", script, image)
    (work / ("debugfs-write.log" if writable else "debugfs-read.log")).write_bytes(
        result
    )


def prepare_modules(kernel, work, release):
    symbols = symbol_versions(kernel / "Module.symvers")
    directory = work / "depmod/lib/modules" / release
    directory.mkdir(parents=True)
    for source in sorted(kernel.rglob("*.ko")):
        if not NAME.fullmatch(source.name) or (directory / source.name).exists():
            raise ValueError(f"Unsafe or duplicate module name: {source.name}.")
        validate_module(source, symbols, release)
        destination = directory / source.name
        shutil.copyfile(source, destination)
        run(CLANG / "llvm-strip", "--strip-debug", destination)
        validate_module(destination, symbols, release)
    if not list(directory.glob("*.ko")):
        raise ValueError("No compiled kernel modules were found.")
    for name in ("modules.builtin", "modules.builtin.modinfo"):
        source = kernel / name
        if source.exists():
            shutil.copyfile(source, directory / name)
        else:
            (directory / name).write_bytes(b"")
    run("depmod", "-b", work / "depmod", "-a", release)
    return {p.name: p for p in directory.iterdir() if p.is_file()}


def prepare_vendor(template, output, files, work):
    original = work / "original"
    original.mkdir()
    run(
        "debugfs",
        "-R",
        f"rdump /lib/modules {checked_debugfs_path(original)}",
        template,
    )
    candidates = list(original.rglob("wlan.ko"))
    if len(candidates) != 1:
        raise ValueError("Cannot identify the pinned vendor module directory.")
    old = candidates[0].parent
    old_files = {p.name: p for p in old.iterdir()}
    if any(
        not NAME.fullmatch(name) or not path.is_file()
        for name, path in old_files.items()
    ):
        raise ValueError("Unexpected vendor module directory layout.")
    builtins = {
        Path(line).stem.replace("-", "_")
        for line in files["modules.builtin"].read_text().splitlines()
    }
    for name in old_files:
        if (
            name.endswith(".ko")
            and name not in files
            and Path(name).stem.replace("-", "_") not in builtins
        ):
            raise ValueError(f"Vendor module is missing from the new build: {name}.")
    # The ROM's late-load list is policy, while dependency metadata is generated.
    files = dict(files)
    files["modules.load"] = old_files["modules.load"]
    contexts = work / "contexts"
    contexts.mkdir()
    commands = [
        f"ea_get -f {checked_debugfs_path(contexts / name)} /lib/modules/{name} security.selinux"
        for name in sorted(old_files)
    ]
    debugfs_batch(template, commands, work)
    for name in old_files:
        context = contexts / name
        if not context.exists() or not re.fullmatch(
            rb"u:object_r:[a-zA-Z0-9_]+:s0\x00", context.read_bytes()
        ):
            raise ValueError(f"Vendor file SELinux context is missing: {name}.")
    shutil.copyfile(template, output)
    run(TOOLS / "avbtool", "erase_footer", "--image", output)
    commands = ["set_current_time @1230768000"]
    commands.extend(f"rm /lib/modules/{name}" for name in sorted(old_files))
    for name, source in sorted(files.items()):
        if not NAME.fullmatch(name):
            raise ValueError("Unsafe module metadata name.")
        context = contexts / name
        if not context.exists():
            context = contexts / ("wlan.ko" if name.endswith(".ko") else "modules.dep")
        target = "/lib/modules/" + name
        commands.extend(
            [
                f"write {checked_debugfs_path(source)} {target}",
                f"set_inode_field {target} mode 0100644",
                f"set_inode_field {target} uid 0",
                f"set_inode_field {target} gid 0",
                f"set_inode_field {target} mtime @1230768000",
                f"set_inode_field {target} ctime @1230768000",
                f"ea_set -f {checked_debugfs_path(context)} {target} security.selinux",
            ]
        )
    debugfs_batch(output, commands, work, writable=True)
    verify = work / "verify"
    verify.mkdir()
    run("debugfs", "-R", f"rdump /lib/modules {checked_debugfs_path(verify)}", output)
    extracted = {p.name: p for p in verify.rglob("*") if p.is_file()}
    if set(extracted) != set(files):
        raise ValueError("Repacked vendor module directory has unexpected files.")
    for name, source in files.items():
        if sha256_file(extracted[name]) != sha256_file(source):
            raise ValueError(f"Repacked vendor file differs: {name}.")
    verified_contexts = work / "verified-contexts"
    verified_contexts.mkdir()
    commands = [
        f"ea_get -f {checked_debugfs_path(verified_contexts / name)} /lib/modules/{name} security.selinux"
        for name in sorted(files)
    ]
    debugfs_batch(output, commands, work)
    for name in files:
        expected = contexts / name
        if not expected.exists():
            expected = contexts / ("wlan.ko" if name.endswith(".ko") else "modules.dep")
        actual = verified_contexts / name
        if not actual.exists() or actual.read_bytes() != expected.read_bytes():
            raise ValueError(f"Vendor SELinux context changed: {name}.")
    run(TOOLS / "e2fsck", "-fn", output)
    run(
        TOOLS / "avbtool",
        "add_hashtree_footer",
        "--image",
        output,
        "--partition_name",
        "vendor",
        "--partition_size",
        template.stat().st_size,
        "--hash_algorithm",
        "sha256",
        "--fec_num_roots",
        "2",
        *avb_options(template),
    )
    run(TOOLS / "avbtool", "verify_image", "--image", output)
    return {
        name: {"sha256": sha256_file(path), "size": path.stat().st_size}
        for name, path in files.items()
    }


def prepare_vendor_boot(template, output, files, work):
    original = template.read_bytes()
    _, compressed, _ = vendor_boot_parts(original)
    entries = read_cpio(run("lz4", "-dc", data=compressed))
    files = {name: path for name, path in files.items() if name != "modules.load"}
    updated = replace_ramdisk_modules(entries, files)
    # Preserve all non-module entries, including recovery and first-stage init.
    before = {
        name: (fields, data)
        for name, fields, data in entries
        if not name.startswith("lib/modules/")
    }
    after = {
        name: (fields, data)
        for name, fields, data in updated
        if not name.startswith("lib/modules/")
    }
    if before != after:
        raise ValueError("Non-module vendor ramdisk content changed.")
    archive = write_cpio(updated)
    if read_cpio(archive) != updated:
        # File/name size fields are refreshed by the serializer.
        if {name: data for name, _, data in read_cpio(archive)} != {
            name: data for name, _, data in updated
        }:
            raise ValueError("Repacked cpio archive failed its roundtrip check.")
    compressed = run("lz4", "-l", "-12", "-c", data=archive)
    output.write_bytes(repack_vendor_boot(original, compressed))
    run(
        TOOLS / "avbtool",
        "add_hash_footer",
        "--image",
        output,
        "--partition_name",
        "vendor_boot",
        "--partition_size",
        template.stat().st_size,
        *avb_options(template),
    )
    run(TOOLS / "avbtool", "verify_image", "--image", output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel-out", type=Path, required=True)
    parser.add_argument("--vendor", type=Path, required=True)
    parser.add_argument("--vendor-boot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    for name, source in (
        ("vendor.img", args.vendor),
        ("vendor_boot.img", args.vendor_boot),
    ):
        if (args.output / name).resolve() == source.resolve():
            raise ValueError("Module outputs must not overwrite reference images.")
    config = dict(
        line.split("=", 1)
        for line in (ROOT / "configs/evolution-x-16-redfin.env")
        .read_text()
        .splitlines()
        if "=" in line and not line.startswith("#")
    )
    for path, name in ((args.vendor, "VENDOR"), (args.vendor_boot, "VENDOR_BOOT")):
        if sha256_file(path) != config[f"EVOLUTION_PAYLOAD_{name}_SHA256"]:
            raise ValueError(f"Input image does not match the pinned ROM: {path.name}.")
    release = (args.kernel_out / "include/config/kernel.release").read_text().strip()
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ["PATH"] = str(TOOLS) + os.pathsep + os.environ["PATH"]
    with tempfile.TemporaryDirectory(
        prefix="evo-modules-", dir=args.output
    ) as temporary:
        work = Path(temporary)
        files = prepare_modules(args.kernel_out, work, release)
        manifest = prepare_vendor(args.vendor, work / "vendor.img", files, work)
        prepare_vendor_boot(args.vendor_boot, work / "vendor_boot.img", files, work)
        metadata = {
            "kernel_release": release,
            "module_symvers_sha256": sha256_file(args.kernel_out / "Module.symvers"),
            "requires_vendor_update": True,
            "requires_avb_disabled": True,
            "vendor_sha256": sha256_file(work / "vendor.img"),
            "vendor_boot_sha256": sha256_file(work / "vendor_boot.img"),
            "modules": manifest,
        }
        (work / "vendor-module-update.json").write_text(
            json.dumps(metadata, indent=2, sort_keys=True) + "\n"
        )
        for name in ("vendor.img", "vendor_boot.img", "vendor-module-update.json"):
            os.replace(work / name, args.output / name)
    print(
        f"Prepared matching vendor images and {sum(name.endswith('.ko') for name in manifest)} modules.",
        flush=True,
    )


if __name__ == "__main__":
    main()
