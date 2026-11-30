#!/usr/bin/env python3
"""Record the version emitted by upstream Kbuild without overriding it."""

import argparse
from pathlib import Path
import re


def compiled_version(log):
    versions = set(
        re.findall(r"^-- SukiSU-Nova version: (\d+) \[([^\]\r\n]+)\]$", log, re.M)
    )
    if len(versions) != 1:
        raise ValueError(
            "Build log must contain one consistent upstream SukiSU version."
        )
    version, full = versions.pop()
    return {"SUKISU_DRIVER_VERSION": version, "SUKISU_DRIVER_VERSION_FULL": full}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-log", type=Path, required=True)
    parser.add_argument("--lock", type=Path, required=True)
    args = parser.parse_args()
    fields = dict(line.split("=", 1) for line in args.lock.read_text().splitlines())
    fields.update(compiled_version(args.build_log.read_text(errors="replace")))
    args.lock.write_text("".join(f"{key}={value}\n" for key, value in fields.items()))


if __name__ == "__main__":
    main()
