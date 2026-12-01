# Compatibility

## Supported integration

The production target uses built-in SukiSU Nova `v3.0.0`, UAPI 6, manual hooks,
and the SUSFS `kernel-4.19` branch. KPROBES supplies early-boot input sampling;
syscall hooks remain manual and KPM is disabled. Stock and Evolution have
separate Linux 4.19 source trees and module ABIs.

The Nova release has no native SUSFS integration. Local adapters provide
Kconfig, initialization, task state, SELinux and userspace transports without
bypassing upstream Manager authentication or root profiles. The active patch
order is defined in `scripts/apply-sukisu-susfs.py`.

## Version metadata

Keep the upstream SukiSU Kbuild version calculation intact. Its Git count
requires the complete ancestry of the pinned release tag, not a shallow
snapshot. Build against that tag and disable queries for the moving upstream
branch or latest release; do not supply numeric or full-version overrides.
The lock records the version actually emitted by Kbuild.

Manager APK version codes and Driver version codes need not match. Use the
unmodified official Manager APK and the original SUSFS version definition;
never align their displayed versions to bypass compatibility checks. Runtime
version-spoof settings must remain unset when validating the original versions.
For tag `v3.0.0`, the complete tag ancestry produces Driver code `30000`;
the official Manager APK uses `35000`. Verify that
`/data/adb/ksud extension version-spoof get` reports matching effective and
default values, with no `/data/adb/ksu/.version_spoof_config` present.

## Kernel and compiler

- Clang 21 diagnoses legacy `READ_ONCE` and `typecheck` const temporaries.
  Disable only `default-const-init-unsafe` through `cc-disable-warning`; retain
  other warnings and error checks.
- Keep `CONFIG_DEBUG_INFO_DWARF4=y`: the pinned GNU assembler cannot consume
  the newer compiler's default DWARF5 debug directives.
- Stock FTS definitions of `getDev`, `getClient` and `timestamp` need `(void)`
  parameter lists, matching their header declarations. Keep
  `-Wstrict-prototypes` enabled; Evolution already contains this correction.
- Stock lacks `linux/pgtable.h`. Nova's sucompat does not use its API, so the
  stock adapter omits this unused include. It uses `strncpy_from_unsafe_user`,
  the stock name for the same implementation as Evolution's
  `strncpy_from_user_nofault`, preserving nofault and NUL-counting behavior.
- Stock's `probe_user_read`, `probe_user_write` and `probe_kernel_write`
  supply Nova's nofault copies, returning `0` or `-EFAULT` with page faults
  disabled during the copy.
- Evolution's VINTF configuration must preserve the selected `KERNEL_DIR`.
- Return `QDF_STATUS_E_FAILURE` from WLAN functions declared as `QDF_STATUS`;
  the unrelated `A_ERROR` enum is not a valid substitute.
- Initialize `address_space.invalidate_lock` in `__address_space_init_once`.
  Evolution's newer F2FS preallocation path acquires it, including for mappings
  not initialized through inode setup.

## Vendor module ABI

Pixel 5 is non-GKI. A matching version string does not prove module
compatibility: validate ELF `__versions` against `Module.symvers` as well as
vermagic. Preserve MODVERSIONS and structure layouts; never bypass CRC checks.

Evolution's updated `address_space`, USB and networking interfaces change
module ABI. Both early modules in `vendor_boot` and later modules in `vendor`
must match. The vendor module service starts before SukiSU `post-fs-data`, so
a root module overlay cannot repair incompatible modules in time.

`package-evolution-modules.py` preserves load lists, non-module ramdisk content,
DTB, command line and filesystem SELinux xattrs. It regenerates dependency
metadata, checks module bytes and ext4 consistency, then rebuilds and verifies
AVB metadata. The pinned ROM uses unsigned images with verification already
disabled; packaging does not change the device's AVB settings.

Use explicit epoch syntax (`@1230768000`) with debugfs. Bare digits can be
parsed as a calendar date rather than Unix seconds.

## SukiSU runtime

### Bootstrap and classic su

Manual mode replaces the disabled syscall dispatcher's init.rc interception
and su handlers. VFS read/fstat hooks are restricted to PID 1. The exec hook
observes init's second stage before it parses the injected userspace actions.
Preserve the upstream post-fs-data, services and boot-completed ordering.
Kernel initialization alone does not run userspace module scripts.

Classic su discovery checks the exact `/system/bin/su` path and the existing
allowlist. Exec verifies daemon availability and applies the caller's root
profile. Install the scoped UAPI 6 descriptor only after successful exec into
ksud; close-on-exec would otherwise remove it. Do not replace it with an
unrestricted driver descriptor.

Register sucompat and setuid features after `ksu_feature_init()`, which clears
the feature table. This also lets NeoZygisk disable generic `kernel_umount`.
Keep SUSFS TRY_UMOUNT disabled to avoid competing unmount implementations.

At sleepable discovery callsites, `strncpy_from_user()` returns a length
excluding NUL. `strncpy_from_user_nofault()` includes NUL; confusing the two
silently breaks wrapper-based su discovery. Test real application shells,
not only direct exec or Manager rootserver.

The optional embedded preinit runner is disabled: manual init.rc hooks provide
the bootstrap. Its capability bit must remain absent.

### Safe mode and input delivery

Nova v3.0.0 requires at least three nonzero `EV_KEY`/`KEY_VOLUMEDOWN`
events before sampling stops at the threshold, first safe-mode query or
post-fs-data. Volume Up and releases do not count; holding only works if the
input driver generates repeat events.

Manual mode must call `ksu_ksud_init()` and register the `input_event` kprobe
independently of syscall hooks. Enable KPROBES; leave KPROBE_EVENTS and
FTRACE_SYSCALLS disabled. ARM64 also selects KRETPROBES, but the manual
adapter does not register syscall return probes or the syscall dispatcher.

Initialize stop work before probe registration. Protect the bounded counter
and stop flag with an IRQ-safe lock: stopping freezes sampling immediately
and queues unregistration once in process context. Registration failure also
stops sampling; teardown flushes the work to avoid double unregistration.

`ksud` additionally checks `persist.sys.safemode` and `ro.sys.safemode` at
its boot stages; Manager queries only the kernel decision. Android's later
framework safe-mode check may miss early module scripts. A true post-fs-data
decision skips common scripts and module loading, creating persistent module
`disable` markers. Rebooting does not re-enable them. See the
[device procedure](device-testing.md#safe-mode-diagnostics).

### Seccomp and SELinux

SukiSU's reboot transport uses ARM64 syscall 142. Android seccomp can reject
it before the manual handler runs. The older-kernel adapter disables the
filter for the authenticated Manager and allowlisted UIDs before driver-FD
installation. The allow-cache shim is compile compatibility, not a replacement
for this runtime handoff.

Manager discovery uses package and certificate tracking, never a numeric UID
fallback. ADB Root must propagate setup errors and release exec filenames.

SELinux policy updates allocate before publication and serialize reload.
Failure must preserve the live policy; sleeping operations cannot run under a
spinlock. OOM and malformed-policy rollback require separate coverage.

Evolution stores inode security inside a shared LSM blob. Use Nova's
`ksu_selinux_inode()` accessor for wrapper inodes. Direct `i_security` access
corrupts that blob and can cause `list_del` failures during PTY close. Only
stock headers without the shared-blob accessor use the direct pointer.

## SUSFS constraints

Writers are serialized; readers use RCU and copy values before releasing
protection. Retire replaced entries only after `synchronize_rcu()`. Path and
mount references must remain balanced, and pathname inputs must be terminated.

Rules identify files by monotonic superblock ID and inode number. Eviction
removes rules for unlinked inodes; superblock shutdown clears remaining rules.
`unlock_new_inode()` restores markers for linked inodes after cache reload.
KSTAT runs after normal stat fields are populated. Inotify fdinfo suppresses
real handles while spoofing; FANOTIFY needs an equivalent review before use.

The reboot feature response contains an 8192-byte buffer. Allocate it with
`kzalloc` in the sleepable command handler and return `ENOMEM` on failure;
keeping it on the stack creates an approximately 9-KiB LTO syscall frame.

| Feature | Constraint |
| --- | --- |
| Reboot transport | Root-gated; legacy prctl transport remains available |
| OPEN_REDIRECT | UID scheme `2` only; no per-UID field in SUSFS 1.5.5 |
| Unsupported commands | Return sentinel `126` |
| SUS map, path loop, reboot hide-mounts, AVC spoofing | Unsupported |
| TRY_UMOUNT and automatic mount helpers | Disabled |
| SELinux hide | Excluded from the driver |
| Clocksource spoofing | Compile guards do not establish runtime support |

## References

- [SukiSU source](../deps/sukisu/kernel/Kconfig)
- [SUSFS source and upstream companion patch](../deps/susfs/README.md)
- [SukiSU seccomp handoff](https://github.com/SukiSU-Ultra/SukiSU-Ultra/pull/545)
- [Legacy Pixel kernel requirements](https://source.android.com/docs/setup/build/building-pixel-kernels#legacy-pixel-kernels)
