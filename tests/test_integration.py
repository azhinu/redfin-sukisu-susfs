"""Regression gates for patch application and host device-test orchestration."""

import contextlib
import importlib.util
import io
import json
import os
import shlex
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from device_test import (
    Device,
    check_manager_log,
    check_su_feature,
    check_userspace_boot_log,
    sha256_file,
    zygote64_pid,
)


def load_script(name):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"),
        (Path(__file__).resolve().parents[1] / "scripts").joinpath(name + ".py"),
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


apply = load_script("apply-sukisu-susfs")
connected = load_script("test-connected-redfin")
MANAGER_LOG = (
    "PhantomProcessRecord abc com.sukisu.nova:root:0/0}\n"
    "com.sukisu.nova:root:0: System.exit called, status: 0\n"
    "Susfs { command: Status }\nSusfs { command: Version }\n"
    "ksud::cli: command: PostFsData\nksud::cli: command: Services\n"
    "ksud::cli: command: BootCompleted\n"
)
INSTALLED = "4.19.325-cip126-st10-g40601b47a2c5"


class RootBootstrapLogTest(unittest.TestCase):
    def test_nova_manager_requires_its_own_successful_rootserver(self):
        log = "11-29 15:40:01.033 13288 13288 I com.sukisu.nova:root:0: System.exit called, status: 0\n"
        check_manager_log(log, "manager_root_uid=0 pid=13288\n", "com.sukisu.nova")
        with self.assertRaisesRegex(RuntimeError, "start and exit"):
            check_manager_log(
                log.replace("com.sukisu.nova", "com.sukisu.ultra"),
                "manager_root_uid=0 pid=13288\n",
                "com.sukisu.nova",
            )

    def test_zygote_selection_excludes_children_before_app_rename(self):
        device = mock.Mock()
        device.shell.return_value = (
            "PID PPID ARGS\n4483 1 zygote64\n9453 4483 zygote64\n"
        )
        self.assertEqual(zygote64_pid(device), "4483")

    def test_zygote_selection_rejects_missing_or_ambiguous_main_process(self):
        device = mock.Mock()
        for processes in ("9453 4483 zygote64", "4483 1 zygote64\n4484 1 zygote64"):
            device.shell.return_value = processes
            with self.assertRaisesRegex(RuntimeError, "main zygote64"):
                zygote64_pid(device)

    def test_manager_ps_uid_must_match_the_successful_process(self):
        log = "11-29 15:40:01.033 13288 13288 I com.sukisu.nova:root:0: System.exit called, status: 0\n"
        check_manager_log(log, "manager_root_uid=0 pid=13288\n")
        for observation in (
            "",
            "manager_root_uid=1 pid=13288",
            "manager_root_uid=0 pid=9",
        ):
            with self.subTest(observation=observation):
                with self.assertRaisesRegex(RuntimeError, "UID 0"):
                    check_manager_log(log, observation)

    def test_init_success_is_evidence_but_launch_or_failure_is_not(self):
        commands = ("post-fs-data", "services", "boot-completed")
        log = "\n".join(
            f"init: Service 'exec 9 (/data/adb/ksud {command})' (pid 1103) exited with status 0"
            for command in commands
        )
        check_userspace_boot_log(log)
        with self.assertRaisesRegex(RuntimeError, "failed"):
            check_userspace_boot_log(log.replace("status 0", "status 1", 1))
        with self.assertRaisesRegex(RuntimeError, "not observed"):
            check_userspace_boot_log(
                "init: starting service '/data/adb/ksud post-fs-data'"
            )

    def test_kernel_bootstrap_and_soft_reboot_do_not_prove_init_stages(self):
        log = "KernelSU: on_post_fs_data!\nksud::cli: command: SoftReboot\n"
        with self.assertRaisesRegex(RuntimeError, "PostFsData"):
            check_userspace_boot_log(log)

    def test_all_userspace_stages_are_required(self):
        for stage in ("PostFsData", "Services", "BootCompleted"):
            with self.subTest(stage=stage):
                with self.assertRaisesRegex(RuntimeError, stage):
                    check_userspace_boot_log(
                        MANAGER_LOG.replace(f"ksud::cli: command: {stage}", "")
                    )
        check_userspace_boot_log(MANAGER_LOG)

    def test_unsupported_and_disabled_su_fail_even_with_adb_root(self):
        for status in ("NOT_SUPPORTED", "DISABLED"):
            with self.subTest(status=status):
                with self.assertRaises(RuntimeError):
                    check_su_feature(
                        f"[{status}] su_compat (ID=0)\n"
                        "[ENABLED (1)] adb_root (ID=3)\n"
                    )
        check_su_feature("[ENABLED (1)] su_compat (ID=0)\n")


class PatchApplicationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="redfin-migration-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.file = self.root / "example"
        self.file.write_text("old\n")
        self.patch = self.root / "change.patch"
        self.patch.write_text(
            "diff --git a/example b/example\n--- a/example\n+++ b/example\n@@ -1 +1 @@\n-old\n+new\n"
        )

    def test_checked_application_and_repeat_preserve_source(self):
        with contextlib.redirect_stdout(io.StringIO()):
            apply.apply_once(self.root, self.patch, "Test patch")
            apply.apply_once(self.root, self.patch, "Test patch")
        self.assertEqual(self.file.read_text(), "new\n")

    def test_conflicting_patch_leaves_source_untouched(self):
        self.file.write_text("local change\n")
        with self.assertRaisesRegex(RuntimeError, "does not apply cleanly"):
            apply.apply_once(self.root, self.patch, "Test patch")
        self.assertEqual(self.file.read_text(), "local change\n")

    def test_install_refuses_modified_destination(self):
        destination = self.root / "installed"
        destination.write_text("modified\n")
        with self.assertRaisesRegex(RuntimeError, "Refusing to overwrite"):
            apply.install_checked(self.file, destination)
        self.assertEqual(destination.read_text(), "modified\n")

    def test_missing_environment_fails_before_git(self):
        with mock.patch.object(apply, "git") as git:
            with self.assertRaisesRegex(ValueError, "KERNEL_DIR is required"):
                apply.Integration({})
            git.assert_not_called()

    def test_patch_override_and_occupied_driver_path(self):
        integration = apply.Integration(
            {
                "KERNEL_DIR": str(self.root),
                "SUKISU_SOURCE_DIR": str(self.root),
                "SUSFS_SOURCE_DIR": str(self.root),
                "REPO_ROOT": str(self.root),
                "KERNEL_API_PATCH_FILE": str(self.patch),
            }
        )
        self.assertEqual(
            integration.patches["kernel_integration_patch"], self.patch.resolve()
        )
        (self.root / "drivers/kernelsu").mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, "non-symlink"):
            integration.link_driver()


class FakeDevice(Device):
    """Small device model: root control sees real metadata, app UID sees rules."""

    def __init__(self):
        super().__init__("test-serial")
        self.kernel = "test-kernel"
        self.boot_id = "temporary-boot"
        self.hidden = False
        self.spoofed = False
        self.redirected = False
        self.commands = []
        self.fault = False
        self.uname_timeout = False
        self.neo_enabled = False
        self.su_discovery = True

    def call(self, *args, check=True, timeout=30):
        self.commands.append(args)
        code = 0
        output = ""
        if args[0] == "get-state":
            output = "device\n"
        elif args[0] == "logcat":
            output = MANAGER_LOG
        elif args[0] == "reboot":
            self.kernel = INSTALLED
            self.boot_id = "installed-boot"
        elif args[0] == "shell":
            command = " ".join(map(str, args[1:]))
            if command == "uname -r":
                output = self.kernel
            elif command == "getprop ro.boot.bootreason":
                output = "reboot,bootloader"
            elif command == "getprop sys.boot_completed":
                output = "1"
            elif command == "cat /proc/sys/kernel/random/boot_id":
                output = self.boot_id
            elif command == "id -u":
                output = "0"
            elif command.endswith(" feature list"):
                output = "[ENABLED (1)] su_compat (ID=0)\n"
            elif command == "pm list packages -U com.termux":
                output = "package:com.termux uid:10363\n"
            elif command.endswith("/disable && echo enabled") and self.neo_enabled:
                output = "enabled"
            elif command == "dmesg":
                output = "Kernel panic" if self.fault else "Kernel running"
            elif command.startswith("-tt "):
                output = "uid=0(root)\n/dev/pts/0\n"
            elif " susfs status" in command:
                output = "true\n"
            elif " susfs version" in command:
                output = "1.5.5\n"
            elif " susfs set-uname " in command:
                release = shlex.split(command)[3]
                self.kernel = "test-kernel" if release == "default" else release
                if self.uname_timeout and release != "default":
                    raise subprocess.TimeoutExpired("adb", 30)
            elif " susfs add-open-redirect " in command:
                self.redirected = True
            elif command.startswith("cat ") and command.endswith("/target"):
                output = "redirected" if self.redirected else "original"
            elif " susfs add-sus-path " in command:
                self.hidden = True
            elif " susfs add-sus-kstat-statically " in command:
                self.spoofed = True
            elif shlex.split(command)[0].endswith("/test-app-uid-su"):
                if shlex.split(command)[1] == "99999":
                    code = 1
                    output = "uid=99999\nSu failed: permission denied\n"
                else:
                    discover = str(self.su_discovery).lower()
                    output = (
                        f"uid=10363\nsu_stat_ok={discover}\nsu_access_ok={discover}\n"
                        "uid=0(root)\n"
                    )
            elif shlex.split(command)[0].endswith("/test-app-uid-stat"):
                _, uid, path = shlex.split(command)
                output = f"uid={uid}\n"
                if path.endswith("hide-target") and self.hidden and uid != "0":
                    code = 1
                    output += "stat_errno=2\n"
                else:
                    size = 7 if path.endswith("hide-target") else 4
                    inode = 1
                    if path.endswith("kstat-target") and self.spoofed and uid != "0":
                        size, inode = 424242, 7654321
                    output += f"stat_size={size}\nstat_ino={inode}\n"
        result = subprocess.CompletedProcess(args, code, output, "")
        if check and code:
            raise RuntimeError("Fake ADB failure.")
        return result

    def wait(self, timeout):
        pass


class DeviceGateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="redfin-device-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        (self.artifacts / "fastboot").mkdir()
        for path in (self.artifacts / "boot.img", self.artifacts / "fastboot/boot.img"):
            path.write_bytes(b"test boot")
        (self.artifacts / "kernel-release.txt").write_text("test-kernel\n")
        (self.artifacts / "kernel.config").write_text(
            "CONFIG_KSU=y\nCONFIG_KSU_SUSFS=y\nCONFIG_KSU_MANUAL_HOOK=y\n"
            "CONFIG_KPROBES=y\n# CONFIG_KPROBE_EVENTS is not set\n"
            "# CONFIG_FTRACE_SYSCALLS is not set\n"
        )
        with zipfile.ZipFile(
            self.artifacts / "AnyKernel-redfin-sukisu.zip", "w"
        ) as archive:
            archive.writestr("Image.lz4", b"kernel")
        fields = {
            "INTEGRATION_MODE": "sukisu-nova-v3.0.0-manual",
            "SUKISU_TAG": apply.SUKISU_TAG,
            "SUKISU_REF": apply.SUKISU_REF,
            "MANAGER_PACKAGE": "com.sukisu.nova",
            "SUKISU_UAPI_VERSION": "6",
        }
        for name in (
            "kernel_clang21_patch",
            "susfs_feature_heap_patch",
            "evolution_invalidate_lock_patch",
            "evolution_wlan_status_patch",
            "evolution_build_config_patch",
            "nova_compat_patch",
            "nova_su_session_patch",
            "sukisu_v420_manual_functional_callsites_patch",
        ):
            fields[name.upper() + "_SHA256"] = sha256_file(
                connected.ROOT / "patches" / apply.PATCHES[name][1]
            )
        (self.artifacts / "sukisu-susfs.lock").write_text(
            "".join(f"{key}={value}\n" for key, value in fields.items())
        )
        self.checksums()
        self.report = self.root / "report"
        self.report.mkdir()
        self.previous = self.root / "previous"
        self.previous.mkdir()
        (self.previous / "boot-id.txt").write_text("temporary-boot\n")
        self.boot_report = self.previous / "boot-test.json"
        self.boot_report.write_text(
            json.dumps(
                {
                    "passed": True,
                    "sha256": sha256_file(self.artifacts / "boot.img"),
                    "expected_kernel": "test-kernel",
                }
            )
        )
        args = SimpleNamespace(
            serial="test-serial",
            artifacts=self.artifacts,
            report=self.report,
            skip_build=True,
            resume=True,
            pty_iterations=3,
        )
        self.test = connected.ConnectedTest(
            args, {"TEST_BOOT_REPORT": str(self.boot_report)}
        )
        self.device = FakeDevice()
        self.test.device = self.device

    def checksums(self):
        (self.artifacts / "SHA256SUMS").write_text(
            "".join(
                f"{sha256_file(path)}  {path.relative_to(self.artifacts)}\n"
                for path in sorted(self.artifacts.rglob("*"))
                if path.is_file() and path.name != "SHA256SUMS"
            )
        )

    def test_gate_rejects_missing_input_probe_support_and_syscall_tracing(self):
        config = self.artifacts / "kernel.config"
        original = config.read_text()
        for before, after in (
            ("CONFIG_KPROBES=y", "# CONFIG_KPROBES is not set"),
            ("CONFIG_KSU_MANUAL_HOOK=y", "# CONFIG_KSU_MANUAL_HOOK is not set"),
            ("# CONFIG_KPROBE_EVENTS is not set", "CONFIG_KPROBE_EVENTS=y"),
            ("# CONFIG_FTRACE_SYSCALLS is not set", "CONFIG_FTRACE_SYSCALLS=y"),
        ):
            with self.subTest(config=before):
                config.write_text(original.replace(before, after))
                self.checksums()
                with self.assertRaisesRegex(RuntimeError, "is missing"):
                    connected.validate_artifacts(self.artifacts)

    def test_complete_device_gate_and_return_to_installed_kernel(self):
        with mock.patch.object(self.test, "run_logged"), mock.patch(
            "device_test.time.sleep"
        ), contextlib.redirect_stdout(io.StringIO()):
            self.test.run()
            self.test.cleanup(False)
        self.assertEqual(self.device.kernel, INSTALLED)
        self.assertFalse(self.test.rules_changed)
        self.assertEqual(
            sum(command[:2] == ("shell", "-tt") for command in self.device.commands), 3
        )
        self.assertIn(
            "Device test completed", (self.report / "summary.txt").read_text()
        )
        self.assertTrue(
            self.device.hidden and self.device.spoofed and self.device.redirected
        )

    def test_su_exec_success_does_not_mask_broken_discovery(self):
        self.device.su_discovery = False
        with mock.patch.object(self.test, "run_logged"), mock.patch(
            "device_test.time.sleep"
        ), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(
                RuntimeError, "discover and execute classic su"
            ):
                self.test.run()
        self.assertFalse(self.device.hidden or self.device.spoofed)

    def test_build_passes_container_artifact_path_to_shell_launcher(self):
        self.test.args.resume = False
        self.test.args.skip_build = False
        with mock.patch.object(self.test, "run_logged") as run, mock.patch.object(
            connected, "ROOT", self.root
        ), mock.patch("device_test.time.sleep"), contextlib.redirect_stdout(
            io.StringIO()
        ):
            self.test.run()
        build = next(call for call in run.call_args_list if call.args[1] == "build.log")
        self.assertEqual(Path(build.args[0][0]).name, "build-evolution.sh")
        self.assertTrue((connected.ROOT / "scripts/build-evolution.sh").is_file())
        self.assertEqual(
            build.kwargs["env"]["PACKAGE_ARTIFACT_DIR"], "/workspace/artifacts"
        )
        self.assertTrue(
            any(call.args[1] == "boot-test.log" for call in run.call_args_list)
        )

    def test_build_rejects_unmounted_artifact_directory(self):
        with self.assertRaisesRegex(RuntimeError, "inside the repository"):
            connected.container_artifact_dir(self.root / "outside", self.root)
        self.assertEqual(
            connected.container_artifact_dir(self.root / "artifacts/custom", self.root),
            "/workspace/artifacts/custom",
        )

    def test_resume_rejects_another_boot_before_manager_or_rules(self):
        (self.previous / "logcat-before-manager.log").write_text(MANAGER_LOG)
        self.device.boot_id = "unverified-boot"
        with mock.patch.object(self.test, "run_logged"), contextlib.redirect_stdout(
            io.StringIO()
        ):
            with self.assertRaisesRegex(RuntimeError, "boot ID differs"):
                self.test.run()
        self.assertFalse(
            any(" susfs " in str(command) for command in self.device.commands)
        )

    def test_resume_preserves_verified_boot_evidence_after_manager_clears_log(self):
        (self.previous / "logcat-before-manager.log").write_text(MANAGER_LOG)
        original = self.test.adb_logged

        def cleared_boot_log(name, *args, **kwargs):
            if name == "logcat-before-manager.log":
                (self.report / name).write_text("Logcat was cleared.\n")
                return subprocess.CompletedProcess(args, 0, "Logcat was cleared.\n", "")
            return original(name, *args, **kwargs)

        with mock.patch.object(self.test, "run_logged"), mock.patch.object(
            self.test, "adb_logged", side_effect=cleared_boot_log
        ), mock.patch("device_test.time.sleep"), contextlib.redirect_stdout(
            io.StringIO()
        ):
            self.test.run()
        self.assertEqual(
            (self.report / "userspace-boot-evidence.log").read_text(), MANAGER_LOG
        )

    def test_kernel_fault_prevents_stateful_probes(self):
        self.device.fault = True
        with mock.patch.object(self.test, "run_logged"), mock.patch(
            "device_test.time.sleep"
        ), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "Kernel fault markers"):
                self.test.run()
        self.assertFalse(
            self.device.hidden or self.device.spoofed or self.device.redirected
        )

    def test_neo_requires_a_working_kernel_umount_control(self):
        self.device.neo_enabled = True
        with mock.patch.object(self.test, "run_logged"), mock.patch(
            "device_test.time.sleep"
        ), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "kernel_umount"):
                self.test.run()
        self.assertFalse(self.test.rules_changed)

    def test_cleanup_restores_uname_after_command_timeout(self):
        self.test.kernel = "test-kernel"
        self.device.uname_timeout = True
        with self.assertRaises(subprocess.TimeoutExpired):
            self.test.test_susfs("/data/local/tmp/test")
        self.assertTrue(self.test.uname_changed)
        with mock.patch.object(self.test, "run_logged"):
            self.test.cleanup(True)
        self.assertEqual(self.device.kernel, "test-kernel")

    def test_cleanup_reboots_after_stateful_rules_failure(self):
        self.test.rules_changed = True
        self.test.probe_dir = "/data/local/tmp/test"
        with mock.patch.object(self.test, "run_logged"):
            self.test.cleanup(True)
        self.assertIn(("reboot",), self.device.commands)
        self.assertIn(("shell", "rm -rf /data/local/tmp/test"), self.device.commands)

    def test_checksums_reject_changed_boot(self):
        (self.artifacts / "boot.img").write_bytes(b"changed boot")
        with self.assertRaisesRegex(RuntimeError, "SHA256 check failed"):
            connected.validate_artifacts(self.artifacts)

    def test_paired_images_have_their_own_fingerprints_without_a_kernel_only_zip(self):
        metadata = {"requires_vendor_update": True, "kernel_release": "test-kernel"}
        for name, key in (
            ("vendor.img", "vendor_sha256"),
            ("vendor_boot.img", "vendor_boot_sha256"),
            ("Module.symvers", "module_symvers_sha256"),
        ):
            path = self.artifacts / name
            path.write_bytes(name.encode())
            metadata[key] = sha256_file(path)
        (self.artifacts / "vendor-module-update.json").write_text(json.dumps(metadata))
        (self.artifacts / "AnyKernel-redfin-sukisu.zip").unlink()
        self.checksums()
        connected.validate_artifacts(self.artifacts)
        (self.artifacts / "vendor.img").write_bytes(b"Other vendor")
        self.checksums()
        with self.assertRaisesRegex(RuntimeError, "Vendor module image fingerprint"):
            connected.validate_artifacts(self.artifacts)

    def test_paired_images_cannot_request_an_unprepared_temporary_boot(self):
        (self.artifacts / "vendor-module-update.json").write_text("{}")
        with self.assertRaisesRegex(RuntimeError, "paired vendor images"):
            self.test.run()
        self.assertNotIn(("reboot",), self.device.commands)

    def test_retained_temporary_mode_never_reboots_into_an_unmatched_installed_pair(
        self,
    ):
        self.test.args.retain_temporary = True
        self.test.rules_changed = True
        self.test.rollback("temporary-boot", "/data/local/tmp/test")
        with mock.patch.object(self.test, "run_logged"):
            self.test.cleanup(True)
        self.assertNotIn(("reboot",), self.device.commands)

    def test_nova_gate_rejects_wrong_tag_uapi_and_stale_patch(self):
        fields = {
            "INTEGRATION_MODE": "sukisu-nova-v3.0.0-manual",
            "SUKISU_TAG": "v3.0.0",
            "SUKISU_REF": "c60f21b9e00e35e898f8d21e0612465b76b9beec",
            "MANAGER_PACKAGE": "com.sukisu.nova",
            "SUKISU_UAPI_VERSION": "6",
        }
        for name in (
            "kernel_clang21_patch",
            "susfs_feature_heap_patch",
            "evolution_invalidate_lock_patch",
            "evolution_wlan_status_patch",
            "evolution_build_config_patch",
            "nova_compat_patch",
            "nova_su_session_patch",
            "sukisu_v420_manual_functional_callsites_patch",
        ):
            fields[name.upper() + "_SHA256"] = sha256_file(
                connected.ROOT / "patches" / apply.PATCHES[name][1]
            )
        lock = self.artifacts / "sukisu-susfs.lock"

        def write_lock(values):
            lock.write_text(
                "".join(f"{key}={value}\n" for key, value in values.items())
            )
            self.checksums()

        write_lock(fields)
        self.assertEqual(connected.validate_artifacts(self.artifacts)[0], "test-kernel")
        for key, wrong in (
            ("SUKISU_TAG", "main"),
            ("SUKISU_REF", "0" * 40),
            ("SUKISU_UAPI_VERSION", "2"),
            ("MANAGER_PACKAGE", "com.sukisu.ultra"),
            ("NOVA_COMPAT_PATCH_SHA256", "0" * 64),
            ("NOVA_SU_SESSION_PATCH_SHA256", "0" * 64),
        ):
            with self.subTest(key=key):
                write_lock(dict(fields, **{key: wrong}))
                with self.assertRaisesRegex(RuntimeError, "Nova"):
                    connected.validate_artifacts(self.artifacts)

    def test_checksums_reject_path_escape(self):
        (self.artifacts / "SHA256SUMS").write_text("0" * 64 + "  ../outside\n")
        with self.assertRaisesRegex(RuntimeError, "escapes artifact directory"):
            connected.validate_artifacts(self.artifacts)

    def test_resume_rejects_failed_or_different_image(self):
        for overrides in (
            {"passed": False},
            {"sha256": "wrong"},
            {"expected_kernel": "wrong"},
        ):
            report = {
                "passed": True,
                "sha256": "sha",
                "expected_kernel": "kernel",
                **overrides,
            }
            self.boot_report.write_text(json.dumps(report))
            with self.assertRaisesRegex(RuntimeError, "does not match"):
                connected.validate_resume(
                    self.boot_report, "sha", "kernel", "temporary-boot"
                )

    def test_manager_requires_uid_zero_success_and_no_path_errors(self):
        check_manager_log(MANAGER_LOG)
        for log in (
            MANAGER_LOG.replace("root:0/0}", "root:0/2000}"),
            MANAGER_LOG.replace("status: 0", "status: 1"),
            MANAGER_LOG + "ksud::cli: Error: /data/adb/denied",
        ):
            with self.assertRaises(RuntimeError):
                check_manager_log(log)


if __name__ == "__main__":
    unittest.main()
