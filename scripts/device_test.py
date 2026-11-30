"""Host helpers for redfin device tests; importing this module never touches ADB."""

import hashlib
import re
import subprocess
import time
from pathlib import Path


class Device:
    def __init__(self, serial):
        self.serial = serial

    def call(self, *args, check=True, timeout=30):
        result = subprocess.run(
            ["adb", "-s", self.serial, *map(str, args)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if check and result.returncode:
            raise RuntimeError(
                f"ADB command failed: {' '.join(map(str, args))}: {result.stderr.strip()}"
            )
        return result

    def shell(self, command, check=True):
        return self.call("shell", command, check=check).stdout.strip()

    def wait(self, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.call("get-state", check=False)
            if state.returncode == 0 and state.stdout.strip() == "device":
                return
            time.sleep(2)
        raise RuntimeError(f"ADB did not reconnect within {timeout} seconds.")


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def check_manager_log(log, root_observation="", package="com.sukisu.nova"):
    process = package + ":root:0"
    escaped = re.escape(process)
    if process + ": System.exit called, status: 0" not in log:
        raise RuntimeError("Manager root server did not start and exit successfully.")
    observed_pids = re.findall(r"manager_root_uid=0 pid=(\d+)\b", root_observation)
    observed_success = any(
        re.search(
            r"\s"
            + pid
            + r"\s+\d+\s+I\s+"
            + escaped
            + r": System.exit called, status: 0",
            log,
        )
        for pid in observed_pids
    )
    if not observed_success and not re.search(
        r"PhantomProcessRecord .*" + escaped + r"/0\}", log
    ):
        raise RuntimeError("Android did not report the Manager root server as UID 0.")
    if re.search(
        r"ksud::cli: Error: /data/adb/|KsuCli.*Permission denied|Writable dex file", log
    ):
        raise RuntimeError("Manager root path failed.")


def check_userspace_boot_log(log):
    for stage, command in (
        ("PostFsData", "post-fs-data"),
        ("Services", "services"),
        ("BootCompleted", "boot-completed"),
    ):
        statuses = re.findall(
            r"Service 'exec \d+ \(/data/adb/ksud "
            + command
            + r"\)' \(pid \d+\) exited with status (\d+)\b",
            log,
        )
        if statuses:
            if any(status != "0" for status in statuses):
                raise RuntimeError(f"Userspace boot stage failed: {stage}.")
        elif not re.search(r"ksud::cli: command: " + stage + r"\b", log):
            raise RuntimeError(f"Userspace boot stage was not observed: {stage}.")


def check_su_feature(log):
    if not re.search(r"\[ENABLED \(1\)\] su_compat \(ID=0\)", log):
        raise RuntimeError("Classic su compatibility is unsupported or disabled.")


def zygote64_pid(device):
    processes = device.shell("ps -A -o PID,PPID,ARGS")
    pids = []
    for line in processes.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1] == "1" and fields[2] == "zygote64":
            pids.append(fields[0])
    if len(pids) != 1 or not pids[0].isdigit():
        raise RuntimeError("Cannot identify the main zygote64 process owned by init.")
    return pids[0]


def test_manager(device, package="com.sukisu.nova"):
    if package not in ("com.sukisu.ultra", "com.sukisu.nova"):
        raise ValueError("Unsupported Manager package.")
    device.call("shell", "am", "force-stop", package)
    device.call("logcat", "-c")
    monitor = """
(
  i=0
  while [ "$i" -lt 200 ]; do
    ps -A -o PID,UID,ARGS | awk '
      $2 == 0 && $3 == "com.sukisu.ultra:root:0" {
        print "manager_root_uid=0 pid=" $1; found=1
      }
      END { exit !found }
    ' && exit 0
    i=$((i + 1))
    sleep 0.05
  done
  exit 1
) &
monitor_pid=$!
monkey -p com.sukisu.ultra 1 >/dev/null 2>&1
wait "$monitor_pid"
"""
    monitor = monitor.replace("com.sukisu.ultra", package)
    observation = device.call("shell", monitor, check=False).stdout
    time.sleep(8)
    log = device.call("logcat", "-d", "-b", "all").stdout
    pattern = re.compile(
        r"KernelSU: allow root|RootServerMain|"
        + re.escape(package)
        + r":root:0: System.exit called, status: 0|"
        r"ksud::cli: (command: (Install|Susfs)|Error:)|KsuCli.*Permission denied|Writable dex file"
    )
    lines = [line for line in log.splitlines() if pattern.search(line)]
    print("\n".join(lines[-30:]), flush=True)
    print(observation, end="", flush=True)
    check_manager_log(log, observation, package)
    print("Manager root server UID 0 and successful exit confirmed.", flush=True)
    if "Susfs { command: Status }" in log and "Susfs { command: Version }" in log:
        print(
            "SUSFS status/version queries observed; responses require a direct probe.",
            flush=True,
        )
    else:
        print(
            "SUSFS queries were not observed; direct status/version probes are required.",
            flush=True,
        )
    return log
