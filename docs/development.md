# Development

Pixel 5 (`redfin`) is the only device target. Stock and Evolution use separate
Linux 4.19 trees. Production integration uses built-in SukiSU, manual hooks,
and disabled KPROBES/KPM.

## Sources and pipeline

- Submodule links and `configs/dependencies.json` define dependency revisions
  and Android tree mappings; update them together.
- `configs/evolution-*.env` define Evolution kernel/ROM inputs.
  `prepare-stock-reference.sh` defines stock factory inputs.
- `sync-stock.py` stages pinned object stores into disposable clones and
  excludes local submodule edits. Complete kernel checkouts require a
  case-sensitive filesystem.
- `apply-sukisu-susfs.py` owns patch plans, source checks and integration locks.
  Each patch requires a forward apply check, or a reverse check if already
  applied. Modify staged sources through reproducible patches.
- `build-redfin-sukisu.sh` stages, patches, compiles and packages.
  `package-images.sh`, `repack-boot-v3.py` and `extract-ota-images.py` handle
  packaging and binary images; `configs/anykernel.sh` configures AnyKernel.

## Storage

| Container path | Purpose |
| --- | --- |
| `/workspace`, `/evolution-kernel` | Read-only repository and external source. |
| `/workspace/artifacts` | Writable host outputs. |
| `/stock` | Disposable clones and reference inputs in `stock-work`. |
| `/stock-out` | Objects and intermediates in `stock-build-output`. |
| `/tmp` | Temporary files and container Git configuration. |

`configure-docker-git.py` trusts exact pinned checkout/object-store paths in
container-only Git config (`HOME=/tmp`), including source `.git` paths used by
shared clones. Broad `safe.directory` wildcards are unnecessary.

`artifacts/` and local ROM inputs are excluded from Git. Outputs and volumes
may hold unique diagnostics or rollback data; inspect their consumers before
removal.

## Commands

From the repository root, with Python 3.10+ and Docker Compose:

```sh
python3 scripts/sync-stock.py --validate-only
./scripts/build-susfs.sh
./scripts/build-evolution.sh
python3 -m unittest discover -s scripts -p 'test_*.py'
python3 scripts/check-style.py
```

The launchers select stock and Evolution SUSFS respectively. Evolution requires
its configured OTA under `rom/evolution/` and a matching kernel checkout at
`rom/evolution/kernel/` or `EVOLUTION_KERNEL_SOURCE`. `EVOLUTION_STAGE` selects
`plain`, `sukisu-minimal`, `sukisu`, or `susfs`; plain/minimal isolate failures.
`JOBS` controls parallelism; `SKIP_MRPROPER=0` selects a clean build.
`PACKAGE_ARTIFACT_DIR` is a container path under `/workspace/artifacts/`.

Host validation, patch processing and device gates use Python; shell handles
build/CI orchestration and AnyKernel/AOSP contracts. CLI names use kebab-case;
imported modules and unit tests use snake_case. `device_test.py` has no device
side effects on import. The Go app UID probe runs on the phone.

## Style

Use `.editorconfig`, `.clang-format` and `.gitattributes`. C additions follow
Linux kernel style with clang-format 18.1.8. Shell uses shfmt 3.10.0
(`-i 2 -ci -sr`) and ShellCheck; Python uses Black 26.5.1; Go uses gofmt.
Build scripts/configs use Bash; AnyKernel uses sourced POSIX sh. Log and error
messages start with a capital letter; machine protocol fields retain their
required spelling.

The checker requires ShellCheck, shfmt, Black, Go, Python, Perl, Git and Bash.
Format C patch additions on disposable trees, regenerate later patch context,
update postimage checks,
and verify all affected plans with `git apply --check`. Preserve upstream
submodules and unchanged diff context. Full checkpatch diagnostics require
review before changing APIs.

## Device validation

ADB and fastboot are installed at `/usr/local/bin/adb` and
`/usr/local/bin/fastboot` and are available through PATH. Discover the connected
serial with `adb devices -l` / `fastboot devices`; pass it explicitly to every
operation. Sandbox USB/listener errors require host permission, not a kernel
change. Device presence and root state must be checked each time.

The personal `$redfin-device` skill contains device access, temporary boot,
reboot and recovery procedures. Reusing the existing Python gates separates
boot completion, Manager rootserver, ADB Root and observable SUSFS effects;
screen access and bootloader unlock remain distinct operations.

The Evolution gate requires ADB, fastboot, Go, an unlocked bootloader, the
matching ROM and installed Termux with root allowed in Manager. Supply the
serial, artifact directory and installed release:

```sh
EXPECTED_INSTALLED_KERNEL="$INSTALLED_KERNEL_RELEASE" \
  python3 scripts/test-connected-redfin.py --skip-build \
  --serial "$ADB_SERIAL" --artifacts "$TEST_ARTIFACT_DIR"
```

The gate checks artifact integrity, temporary boot, userspace boot stages
before Manager launch, Manager rootserver UID 0, ADB Root, enabled classic su,
an isolated UID's denied su request, stat/access discovery and su execution
under Termux's UID, repeated PTY wrapper close, and
UNAME/OPEN_REDIRECT/SUS_PATH/KSTAT operations. If NeoZygisk is enabled, it
requires live monitor/daemon processes and its library in zygote maps. Select
the exact `zygote64` process whose parent is init (PID 1); `pidof zygote64` can
also return a transient fork child before Android renames it to the app name.
SUS_PATH/KSTAT use app UID probes with root controls. The UID probes do not
replace actual Termux/Neo Backup checks because their SELinux and seccomp
contexts differ. The gate returns to the installed kernel without flashing
partitions. Host tests cover orchestration, not kernel behavior.

ADB Root may require a manual off/on toggle in Manager after temporary boot.
If shell remains UID 2000 after enabling it, run `adb -s "$ADB_SERIAL" root`
to restart adbd, then verify UID 0 and `u:r:ksu:s0` with `shell id`.
`--resume` requires `TEST_BOOT_REPORT` for the same image, kernel release and
current boot ID. Building through the gate requires an output path inside
repository `artifacts/`; `--skip-build` allows external artifacts. Checksum
entries cannot escape that directory.

The Manager smoke test clears logcat; preserve diagnostics first. Cleanup flags
precede mutations because an ADB timeout can follow kernel acceptance. Cleanup
restores UNAME, removes probe files and reboots to discard stateful rules.
Integration constraints are in [compatibility.md](compatibility.md).

Successful init exec-service exit records for all three ksud stages establish
userspace bootstrap even when the daemon's own CLI messages are absent. Service
start records alone are insufficient; reject nonzero exits. Preserve this
evidence before the Manager smoke test clears logcat, and reuse it only after
matching the image fingerprint, release and current boot ID.

Android logcat output can contain invalid UTF-8; decode diagnostics with
replacement characters rather than aborting device cleanup. Preserve raw bytes
when investigating such a decoding failure. Manager rootserver verification can
observe its exact process name and UID through `ps`, then match that PID to a
successful exit record; PhantomProcessRecord messages are not always emitted.

### Application root diagnostics

Manager rootserver and ADB Root exercise separate paths from an application's
`su` invocation. A passing device gate does not establish Termux, Neo Backup or
Zygisk compatibility. Production manual-hook builds use dedicated VFS adapters
for classic su and userspace bootstrap; the syscall bridge stays disabled.
See the driver constraints in [compatibility.md](compatibility.md). Confirm
the running image rather than assuming that new adapters are installed.

Use `ksud feature list` to distinguish an unsupported `su_compat` handler from
a supported handler that is merely disabled. Check the application's own
`su -c id` result even when its Manager entry is marked ROOT.

Before reproducing an application failure, preserve all available logcat
buffers, crash records and module logs without clearing them or rebooting.
Record the running kernel, Manager/daemon versions, module versions and each
affected application's UID and root profile. Compare Manager rootserver, ADB
Root and `su -c id` from the affected application's own process context; a shell
or root UID substitute does not reproduce its permissions, seccomp filters or
mount namespace. Capture command errors and exit status as well as UID output.

Treat a Zygisk crash and an application root failure as separate observations
until logs or a controlled experiment connect them. Preserve a native crash's
signal, backtrace and library/module versions. Module isolation and reboot
tests follow evidence collection; disabling multiple modules together cannot
identify which one caused the failure. Do not use the existing Manager smoke
test to collect initial diagnostics because it clears logcat.

A `secure_element` vendor HAL abort with HIDL `DEAD_OBJECT` during a soft
reboot belongs to a different executable from NeoZygisk. Preserve its backtrace
and verify init restarted the HAL and the NFC service is running before
attributing it to root or Zygisk. A successful framework restart alone does
not establish that every vendor service restarted without an error.

Compare a full reboot with SukiSU's `ksud soft-reboot` when modules fail to
start. The kernel's `on_post_fs_data!` message only proves kernel-side
initialization; it does not establish that userspace `ksud post-fs-data`,
`services` or `boot-completed` ran. Look for fresh boot logs, live module
processes and actual injected libraries. A surviving NeoZygisk `module.prop`
and Unix socket pathname can be stale across boots. Record the boot ID to
distinguish a framework restart from a kernel reboot.

The manual-hook adapter skips `ksu_ksud_init()`, which normally installs the
syscall read/fstat hooks used to append SukiSU actions to init.rc. Dedicated
VFS callsites must replace those hooks; observing app_process exec alone does
not establish userspace init integration. SukiSU's soft reboot explicitly runs
the userspace stages and can expose missing full-boot integration; successful
recovery through it does not repair that integration.
Record current and persisted feature values before toggling ADB Root after a
full reboot, and restore the original values after diagnostics.
`ksud feature set` changes the live value; `ksud feature save` persists supported
unmanaged features. NeoZygisk manages `kernel_umount` itself. Verify the live
disabled value after injection instead of assuming that a saved feature file
controls it.

## Docker bootstrap

The pinned Ubuntu image needs CA certificates before using the HTTPS snapshot
service. Install the bootstrap certificate package from the live archive,
then enable the snapshot explicitly for both normal and security sources.
Resolve the matching OpenSSL runtime/development versions from that snapshot;
the bootstrap may need downgrading. Pinning a superseded OpenSSL version in
the initial live-archive install prevents rebuilding the image once that
version disappears. Snapshot configuration follows the
[Ubuntu snapshot service](https://snapshot.ubuntu.com/).

The style checker ignores macOS AppleDouble `._` patch sidecars; they contain
filesystem metadata, not UTF-8 unified diffs.

Docker layer caching and incremental kernel compilation are separate. The
`stock-build-output` volume retains object files; `SKIP_MRPROPER=1` skips their
explicit cleanup. ThinLTO also uses `.thinlto-cache` in the kernel output
directory, retained by the same volume. No ccache is configured. Before resuming
an interrupted build on existing staged sources, verify the pinned revision, build config,
patch fingerprints and reverse-apply checks. Preserve the volumes and rebuild
changed targets before packaging; do not treat an old Image as current merely
because the artifact directory exists.

A VM log containing `deadline reached - power off` followed by orderly
container shutdown indicates a requested poweroff. A GUI's `unknown crash`
label does not establish a kernel-build failure or host sleep. Investigate
the VM's deadline separately and retain incremental build state.

## Documentation maintenance

Separating stable agent rules in `AGENTS.md`, development procedures here and
adapter rationale in `compatibility.md` removes repeated context. Configuration
and scripts remain authoritative for pins, paths and commands. Check local
links and command syntax after consolidation; replace obsolete references
instead of retaining compatibility stubs.
