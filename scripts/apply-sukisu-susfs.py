#!/usr/bin/env python3
"""Apply the pinned SukiSU/SUSFS patch stack to disposable build sources.

The environment and lock format match the build pipeline. No shell code is
executed here; every git patch is checked before application.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SUKISU_REF = "c60f21b9e00e35e898f8d21e0612465b76b9beec"
SUKISU_TAG = "v3.0.0"
SUSFS_REF = "001e69919c6271f690fd00b17e4c721c9e599152"
SOURCE_HASHES = {
    "fs/susfs.c": "cd117f5a7900048fdf2abf87d70ef65c01c634b2ff6ccf8fe079fbd6766d7251",
    "include/linux/susfs.h": "fb0b83e9f4188d8887e8a63554bf8c551cdf7544924da93e973f7d2ea19451b8",
    "include/linux/susfs_def.h": "b40f4018de7aa9c5b93b2973b9e4ed2eaaeb0bacbe02e4df8376eac13d309bf3",
}

# Local name -> environment override and default filename.
PATCHES = {
    "susfs_feature_heap_patch": (
        "SUSFS_FEATURE_HEAP_PATCH_FILE",
        "susfs-1.5.5-feature-buffer-heap.patch",
    ),
    "evolution_wlan_status_patch": (
        "EVOLUTION_WLAN_STATUS_PATCH_FILE",
        "evolution-wlan-qdf-error-status.patch",
    ),
    "evolution_invalidate_lock_patch": (
        "EVOLUTION_INVALIDATE_LOCK_PATCH_FILE",
        "evolution-f2fs-invalidate-lock-init.patch",
    ),
    "kernel_clang21_patch": (
        "KERNEL_CLANG21_PATCH_FILE",
        "kernel-4.19-clang-21-compat.patch",
    ),
    "stock_fts_prototypes_patch": (
        "STOCK_FTS_PROTOTYPES_PATCH_FILE",
        "stock-fts-strict-prototypes.patch",
    ),
    "evolution_build_config_patch": (
        "EVOLUTION_BUILD_CONFIG_PATCH_FILE",
        "evolution-redbull-preserve-kernel-dir.patch",
    ),
    "nova_compat_patch": (
        "SUKISU_NOVA_COMPAT_PATCH_FILE",
        "sukisu-nova-v3.0.0-redbull-4.19-compat.patch",
    ),
    "nova_stock_compat_patch": (
        "SUKISU_NOVA_STOCK_COMPAT_PATCH_FILE",
        "sukisu-nova-v3.0.0-stock-compat.patch",
    ),
    "nova_su_session_patch": (
        "SUKISU_NOVA_SU_SESSION_PATCH_FILE",
        "sukisu-nova-v3.0.0-redbull-4.19-su-session.patch",
    ),
    "sukisu_v420_manual_functional_callsites_patch": (
        "SUKISU_V420_MANUAL_FUNCTIONAL_CALLSITES_PATCH_FILE",
        "sukisu-v4.2.0-redbull-4.19-manual-functional-callsites.patch",
    ),
    "kernel_integration_patch": (
        "KERNEL_API_PATCH_FILE",
        "redbull-kernelsu-integration.patch",
    ),
    "kernel_namespace_helpers_patch": (
        "KERNEL_NAMESPACE_HELPERS_PATCH_FILE",
        "redbull-kernel-4.19-namespace-helpers.patch",
    ),
    "kernel_setns_helper_patch": (
        "KERNEL_SETNS_HELPER_PATCH_FILE",
        "redbull-kernel-4.19-setns-helper.patch",
    ),
    "sukisu_v420_manual_adb_root_callsite_patch": (
        "SUKISU_V420_MANUAL_ADB_ROOT_CALLSITE_PATCH_FILE",
        "sukisu-v4.2.0-redbull-4.19-manual-adb-root-callsite.patch",
    ),
    "sukisu_v420_manual_exec_callsite_patch": (
        "SUKISU_V420_MANUAL_EXEC_CALLSITE_PATCH_FILE",
        "sukisu-v4.2.0-redbull-4.19-manual-exec-callsite.patch",
    ),
    "sukisu_v420_manual_setresuid_patch": (
        "SUKISU_V420_MANUAL_SETRESUID_PATCH_FILE",
        "sukisu-v4.2.0-redbull-4.19-manual-setresuid.patch",
    ),
    "sukisu_v420_manual_reboot_callsite_patch": (
        "SUKISU_V420_MANUAL_REBOOT_CALLSITE_PATCH_FILE",
        "sukisu-v4.2.0-redbull-4.19-manual-reboot-callsite.patch",
    ),
    "sukisu_v420_susfs_reboot_callsite_patch": (
        "SUKISU_V420_SUSFS_REBOOT_CALLSITE_PATCH_FILE",
        "sukisu-v4.2.0-redbull-4.19-susfs-reboot-callsite.patch",
    ),
    "sukisu_v420_susfs_prctl_callsite_patch": (
        "SUKISU_V420_SUSFS_PRCTL_CALLSITE_PATCH_FILE",
        "sukisu-v4.2.0-redbull-4.19-susfs-prctl-callsite.patch",
    ),
    "susfs_path_validation_patch": (
        "SUSFS_PATH_VALIDATION_PATCH_FILE",
        "susfs-1.5.5-pathname-validation.patch",
    ),
    "susfs_concurrency_patch": (
        "SUSFS_CONCURRENCY_PATCH_FILE",
        "susfs-1.5.5-concurrency.patch",
    ),
    "susfs_callsite_safety_patch": (
        "SUSFS_CALLSITE_SAFETY_PATCH_FILE",
        "susfs-1.5.5-callsite-safety.patch",
    ),
    "susfs_correctness_patch": (
        "SUSFS_CORRECTNESS_PATCH_FILE",
        "susfs-1.5.5-correctness.patch",
    ),
    "susfs_kstat_forward_patch": (
        "SUSFS_KSTAT_FORWARD_PATCH_FILE",
        "susfs-1.5.5-kstat-forward-declaration.patch",
    ),
    "susfs_reboot_abi_patch": (
        "SUSFS_REBOOT_ABI_PATCH_FILE",
        "susfs-v1.5.5-reboot-abi.patch",
    ),
    "susfs_reboot_abi_hook_patch": (
        "SUSFS_REBOOT_ABI_HOOK_PATCH_FILE",
        "susfs-v1.5.5-reboot-abi-hook.patch",
    ),
    "susfs_evolution_combined_patch": (
        "SUSFS_EVOLUTION_COMBINED_PATCH_FILE",
        "susfs-1.5.5-evolution-4.19.325-combined.patch",
    ),
    "susfs_stock_callsite_style_patch": (
        "SUSFS_STOCK_CALLSITE_STYLE_PATCH_FILE",
        "susfs-1.5.5-stock-callsite-style.patch",
    ),
}


BASE_PLAN = (
    (
        "kernel",
        "kernel_integration_patch",
        "Redfin SukiSU v4.2.0 Kconfig integration patch",
        "all",
    ),
    (
        "kernel",
        "kernel_namespace_helpers_patch",
        "Redbull kernel 4.19 namespace helper compatibility patch",
        "all",
    ),
    (
        "kernel",
        "kernel_setns_helper_patch",
        "Redbull kernel 4.19 setns helper compatibility patch",
        "all",
    ),
    (
        "kernel",
        "sukisu_v420_manual_setresuid_patch",
        "SukiSU v4.2.0 manual setresuid callsite patch",
        "all",
    ),
    (
        "kernel",
        "sukisu_v420_manual_exec_callsite_patch",
        "SukiSU v4.2.0 redbull 4.19 manual exec callsite compatibility patch",
        "all",
    ),
    (
        "kernel",
        "sukisu_v420_manual_adb_root_callsite_patch",
        "SukiSU v4.2.0 redbull 4.19 manual ADB Root exec callsite",
        "all",
    ),
    (
        "kernel",
        "sukisu_v420_manual_reboot_callsite_patch",
        "SukiSU v4.2.0 redbull 4.19 manual reboot callsite",
        "all",
    ),
    (
        "kernel",
        "sukisu_v420_manual_functional_callsites_patch",
        "SukiSU manual init actions and classic su VFS callsites",
        "all",
    ),
)

# The minimal isolation stage uses compile compatibility patches only.
# Filtering the base plan keeps their shared application order explicit.

SUSFS_PLAN = (
    (
        "kernel",
        "susfs_stock_callsite_style_patch",
        "SUSFS 1.5.5 stock callsite formatting",
        "stock",
    ),
    (
        "kernel",
        "susfs_path_validation_patch",
        "SUSFS 1.5.5 user pathname validation",
        "all",
    ),
    (
        "kernel",
        "susfs_concurrency_patch",
        "SUSFS 1.5.5 concurrency and lifetime fixes",
        "all",
    ),
    (
        "kernel",
        "susfs_callsite_safety_patch",
        "SUSFS 1.5.5 callsite safety fixes",
        "all",
    ),
    (
        "kernel",
        "susfs_correctness_patch",
        "SUSFS 1.5.5 inode lifecycle and spoofing correctness fixes",
        "all",
    ),
    (
        "kernel",
        "susfs_kstat_forward_patch",
        "SUSFS KSTAT struct forward declaration",
        "all",
    ),
    (
        "kernel",
        "susfs_reboot_abi_patch",
        "SUSFS 1.5.5 SukiSU v4.2 reboot ABI bridge source",
        "all",
    ),
    (
        "kernel",
        "susfs_reboot_abi_hook_patch",
        "SUSFS 1.5.5 reboot ABI bridge hook",
        "all",
    ),
    (
        "kernel",
        "sukisu_v420_susfs_reboot_callsite_patch",
        "SukiSU v4.2.0 SUSFS reboot syscall callsite",
        "all",
    ),
    (
        "kernel",
        "sukisu_v420_susfs_prctl_callsite_patch",
        "SukiSU v4.2.0 SUSFS legacy helper prctl callsite",
        "all",
    ),
)


def sha256_file(path):
    with Path(path).open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        return digest.hexdigest()


def git(tree, *args, check=True, quiet=False):
    result = subprocess.run(
        ["git", "-C", str(tree), *map(str, args)],
        capture_output=True,
        text=True,
    )
    if check and result.returncode:
        raise RuntimeError(
            f"Git {' '.join(map(str, args))} failed in {tree}: "
            f"{result.stderr.strip()}"
        )
    if not quiet and result.stdout:
        print(result.stdout, end="", flush=True)
    return result


def apply_once(tree, patch, description):
    if (
        git(
            tree, "apply", "--reverse", "--check", patch, check=False, quiet=True
        ).returncode
        == 0
    ):
        print(f"{description} is already applied.", flush=True)
    elif git(tree, "apply", "--check", patch, check=False, quiet=True).returncode == 0:
        git(tree, "apply", patch)
        print(f"Applied {description}.", flush=True)
    else:
        raise RuntimeError(f"{description} does not apply cleanly.")


def install_checked(source, destination):
    if destination.exists() and source.read_bytes() != destination.read_bytes():
        raise RuntimeError(f"Refusing to overwrite modified SUSFS file: {destination}.")
    shutil.copyfile(source, destination)


class Integration:
    def __init__(self, env):
        self.env = env
        for key in ("KERNEL_DIR", "SUKISU_SOURCE_DIR", "SUSFS_SOURCE_DIR"):
            if not env.get(key):
                raise ValueError(f"{key} is required.")
        self.kernel = Path(env["KERNEL_DIR"]).resolve()
        self.source = Path(env["SUKISU_SOURCE_DIR"]).resolve()
        self.susfs = Path(env["SUSFS_SOURCE_DIR"]).resolve()
        self.repo = Path(env.get("REPO_ROOT") or "/workspace").resolve()
        self.artifacts = Path(env.get("ARTIFACT_DIR") or self.repo / "artifacts")
        self.target = env.get("BUILD_TARGET") or "stock"
        if self.target not in ("stock", "evolution"):
            raise ValueError(f"Unsupported build target: {self.target}.")
        self.enabled = env.get("ENABLE_SUSFS") or "0"
        if self.enabled not in ("0", "1"):
            raise ValueError("ENABLE_SUSFS must be 0 or 1.")
        self.ksu = self.kernel / "KernelSU"
        self.upstream = self.susfs / "kernel_patches/50_add_susfs_in_kernel-4.19.patch"
        self.patches = {
            name: Path(env.get(key) or self.repo / "patches" / filename).resolve()
            for name, (key, filename) in PATCHES.items()
        }

    def patch_hash(self, name):
        return sha256_file(self.patches[name])

    def validate_hash(self, path, expected, description):
        actual = sha256_file(path)
        if actual != expected:
            raise RuntimeError(
                f"{description} SHA256 mismatch: expected {expected}, got {actual} ({path})."
            )

    def validate_sources(self):
        for relative, expected in SOURCE_HASHES.items():
            self.validate_hash(
                self.susfs / "kernel_patches" / relative, expected, "Pinned SUSFS file"
            )

    def validate(self):
        required = [
            self.kernel / "Makefile",
            self.source / "kernel/setup.sh",
            self.upstream,
        ]
        required.extend(self.patches.values())
        for path in required:
            if not path.is_file():
                raise RuntimeError(f"Required integration input is missing: {path}.")
        self.sukisu_ref = git(
            self.source, "rev-parse", "HEAD", quiet=True
        ).stdout.strip()
        self.susfs_ref = git(self.susfs, "rev-parse", "HEAD", quiet=True).stdout.strip()
        for description, actual, expected in (
            (
                "SukiSU",
                self.sukisu_ref,
                self.env.get("SUKISU_EXPECTED_REF") or SUKISU_REF,
            ),
            ("SUSFS", self.susfs_ref, self.env.get("SUSFS_EXPECTED_REF") or SUSFS_REF),
        ):
            if actual != expected:
                raise RuntimeError(
                    f"{description} revision mismatch: expected {expected}, got {actual}."
                )
        self.validate_sources()

    def ensure_sukisu(self):
        if self.ksu.exists():
            result = git(self.ksu, "rev-parse", "HEAD", check=False, quiet=True)
            if result.returncode or result.stdout.strip() != self.sukisu_ref:
                raise RuntimeError(
                    f"KernelSU directory has an unexpected revision: {self.ksu}."
                )
        else:
            shutil.copytree(
                self.source, self.ksu, symlinks=True, copy_function=shutil.copy2
            )

    def apply_plan(self, plan):
        for tree, name, description, target in plan:
            if target != "all" and target != self.target:
                continue
            if tree == "sukisu":
                self.ensure_sukisu()
            apply_once(
                self.kernel if tree == "kernel" else self.ksu,
                self.patches[name],
                description,
            )

    def link_driver(self):
        link = self.kernel / "drivers/kernelsu"
        if link.exists() and not link.is_symlink():
            raise RuntimeError(
                f"KernelSU driver path is occupied by a non-symlink: {link}."
            )
        if link.is_symlink():
            link.unlink()
        link.symlink_to("../KernelSU/kernel")

    def write_lock(self, fields):
        self.artifacts.mkdir(parents=True, exist_ok=True)
        (self.artifacts / "sukisu-susfs.lock").write_text(
            "".join(f"{key}={value}\n" for key, value in fields.items()),
            encoding="utf-8",
        )

    def require_kconfig(self, tree, present):
        found = "config KSU_SUSFS" in (tree / "kernel/Kconfig").read_text().splitlines()
        if found != present:
            raise RuntimeError(f"Unexpected SUSFS Kconfig integration in {tree}.")

    def install_susfs(self, evolution=False):
        if evolution:
            for relative in SOURCE_HASHES:
                install_checked(
                    self.susfs / "kernel_patches" / relative, self.kernel / relative
                )
            # The combined patch is intentionally applied only to pristine
            # staged SUSFS sources, matching the original pipeline.
            patch = self.patches["susfs_evolution_combined_patch"]
            git(self.kernel, "apply", "--check", patch)
            git(self.kernel, "apply", patch)
            print("Applied checked Evolution SUSFS combined patch.", flush=True)
        elif (
            git(
                self.kernel,
                "apply",
                "--reverse",
                "--check",
                self.upstream,
                check=False,
                quiet=True,
            ).returncode
            == 0
        ):
            for relative in SOURCE_HASHES:
                path = self.kernel / relative
                if not path.is_file() or not path.stat().st_size:
                    raise RuntimeError(
                        "SUSFS patch is applied but its source files are missing."
                    )
            print("SUSFS kernel patch is already applied.", flush=True)
        elif (
            git(
                self.kernel, "apply", "--check", self.upstream, check=False, quiet=True
            ).returncode
            == 0
        ):
            for relative in SOURCE_HASHES:
                install_checked(
                    self.susfs / "kernel_patches" / relative, self.kernel / relative
                )
            git(self.kernel, "apply", self.upstream)
            print("Applied SUSFS kernel patch.", flush=True)
        else:
            raise RuntimeError(
                "SUSFS kernel patch does not apply cleanly to this kernel tree."
            )

    def run_nova(self):
        tagged = git(
            self.source, "rev-parse", f"refs/tags/{SUKISU_TAG}^{{commit}}", quiet=True
        ).stdout.strip()
        if tagged != self.sukisu_ref:
            raise RuntimeError("SukiSU source does not match the pinned release tag.")
        self.require_kconfig(self.source, False)
        self.apply_plan(
            (
                (
                    "kernel",
                    "kernel_clang21_patch",
                    "Clang 21 READ_ONCE compatibility",
                    "all",
                ),
                (
                    "kernel",
                    "stock_fts_prototypes_patch",
                    "Stock FTS strict function prototypes",
                    "stock",
                ),
            )
        )
        if self.target == "evolution":
            self.apply_plan(
                (
                    (
                        "kernel",
                        "evolution_build_config_patch",
                        "Evolution kernel configuration path",
                        "evolution",
                    ),
                    (
                        "kernel",
                        "evolution_invalidate_lock_patch",
                        "Evolution F2FS invalidate lock initialization",
                        "evolution",
                    ),
                    (
                        "kernel",
                        "evolution_wlan_status_patch",
                        "Evolution WLAN QDF error status",
                        "evolution",
                    ),
                )
            )
        kernel_base = BASE_PLAN
        self.apply_plan(kernel_base)
        self.apply_plan(
            (
                (
                    "sukisu",
                    "nova_compat_patch",
                    "SukiSU Nova v3.0.0 manual 4.19 adapter",
                    "all",
                ),
                (
                    "sukisu",
                    "nova_stock_compat_patch",
                    "SukiSU stock header and nofault API compatibility",
                    "stock",
                ),
                (
                    "kernel",
                    "nova_su_session_patch",
                    "SukiSU Nova scoped su session after exec",
                    "all",
                ),
            )
        )
        self.link_driver()
        self.require_kconfig(self.ksu, True)
        used = [entry[1] for entry in kernel_base] + [
            "kernel_clang21_patch",
            "nova_compat_patch",
            "nova_su_session_patch",
        ]
        if self.enabled == "1":
            self.install_susfs(evolution=self.target == "evolution")
            kernel_susfs = SUSFS_PLAN
            self.apply_plan(kernel_susfs)
            self.apply_plan(
                (
                    (
                        "kernel",
                        "susfs_feature_heap_patch",
                        "SUSFS feature response heap buffer",
                        "all",
                    ),
                )
            )
            used.append("susfs_feature_heap_patch")
            used.extend(
                entry[1] for entry in kernel_susfs if entry[3] in ("all", self.target)
            )
            if self.target == "evolution":
                used.append("susfs_evolution_combined_patch")
        fields = {
            "SUKISU_REPO": "https://github.com/SukiSU-Nova/SukiSU-Nova.git",
            "SUKISU_TAG": SUKISU_TAG,
            "SUKISU_REF": self.sukisu_ref,
            "SUKISU_VERSION_SOURCE": "upstream-kbuild",
            "SUKISU_UAPI_VERSION": "6",
            "SUSFS_REF": self.susfs_ref,
            "ENABLE_SUSFS": self.enabled,
            "INTEGRATION_MODE": "sukisu-nova-v3.0.0-manual",
            "MANAGER_PACKAGE": "com.sukisu.nova",
            "KPM": "disabled",
            "PREINIT": "disabled (manual init.rc bootstrap)",
        }
        if self.target == "evolution":
            used.append("evolution_build_config_patch")
            used.append("evolution_invalidate_lock_patch")
            used.append("evolution_wlan_status_patch")
        else:
            used.extend(("stock_fts_prototypes_patch", "nova_stock_compat_patch"))
        fields["KERNEL_PATCHED_DIFF_SHA256"] = hashlib.sha256(
            git(self.kernel, "diff", "--binary", "HEAD", quiet=True).stdout.encode()
        ).hexdigest()
        if self.enabled == "1":
            fields["SUSFS_POSTIMAGES_SHA256"] = json.dumps(
                {
                    name: hashlib.sha256((self.kernel / name).read_bytes()).hexdigest()
                    for name in (
                        "fs/susfs.c",
                        "fs/susfs_compat.inc",
                        "include/linux/susfs.h",
                        "include/linux/susfs_def.h",
                    )
                },
                sort_keys=True,
            )
        for name in used:
            fields[name.upper() + "_SHA256"] = self.patch_hash(name)
        self.write_lock(fields)
        print("SukiSU Nova release-tag integration is ready.", flush=True)

    def run(self):
        self.validate()
        if self.sukisu_ref != SUKISU_REF:
            raise ValueError("Only the pinned SukiSU Nova release tag is supported.")
        self.run_nova()


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        Integration(os.environ).run()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
