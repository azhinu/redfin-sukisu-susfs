# Device testing

## Preconditions

Use ADB, fastboot, Go and an unlocked Pixel 5 with the matching ROM. Set
`ADB_SERIAL` from `adb devices -l` and pass it to every device command. Termux
must be installed and allowed root in the matching SukiSU Manager.

Preserve logcat, crash records, module versions, kernel release and root
profiles before reproducing a failure. The Manager smoke test clears logcat.
Check ADB permissions on the host before treating a USB or listener failure as
a device fault.

Back up exact `boot`, `vendor_boot` and logical `vendor` partition contents,
the Manager APK, ksud, libraries, allowlist, feature settings and profiles.
Require the expected partition sizes and SHA-256 checksums. With `adb exec-out`,
redirect remote `dd` diagnostics to `/dev/null` so stderr cannot contaminate
a binary backup. Keep original ROM recovery images available as well.

Boot properties can be spoofed. Check unlock state in bootloader fastboot,
verity through the device-mapper table, and AVB flags from the actual partition.
The procedure does not require formatting userdata or changing AVB settings.

## Temporary boot

For a kernel-only image whose installed modules are ABI-compatible:

```sh
EXPECTED_INSTALLED_KERNEL="$INSTALLED_KERNEL_RELEASE" \
  python3 scripts/test-connected-redfin.py --skip-build \
  --serial "$ADB_SERIAL" --artifacts "$TEST_ARTIFACT_DIR"
```

The gate returns to the installed kernel. Evolution builds with updated vendor
modules require the paired-image procedure below instead.

### Paired Evolution images

Use a matching Nova Manager and daemon. Preserve their predecessors for
rollback. Determine the current slot with fastboot; do not assume `a` or `b`.
The commands below use `SLOT`, `ORIGINAL_ROM_BOOT`, `ORIGINAL_VENDOR_BOOT` and
`TEST_ARTIFACT_DIR` set to the verified inputs.

Use the unmodified ROM kernel and original vendor_boot to enter fastbootd.
This avoids depending on root userspace while recovery is running:

```sh
adb -s "$ADB_SERIAL" reboot bootloader
fastboot -s "$ADB_SERIAL" getvar product
fastboot -s "$ADB_SERIAL" getvar current-slot
fastboot -s "$ADB_SERIAL" getvar unlocked
fastboot -s "$ADB_SERIAL" flash "boot_$SLOT" "$ORIGINAL_ROM_BOOT"
fastboot -s "$ADB_SERIAL" flash "vendor_boot_$SLOT" "$ORIGINAL_VENDOR_BOOT"
fastboot -s "$ADB_SERIAL" reboot fastboot
fastboot -s "$ADB_SERIAL" getvar is-userspace
fastboot -s "$ADB_SERIAL" getvar snapshot-update-status
```

Proceed only for product `redfin`, the intended unlocked slot, userspace
fastboot, no active OTA snapshot, and matching partition sizes. Flash logical
vendor there, then return to bootloader:

```sh
fastboot -s "$ADB_SERIAL" flash "vendor_$SLOT" "$TEST_ARTIFACT_DIR/vendor.img"
fastboot -s "$ADB_SERIAL" reboot bootloader
fastboot -s "$ADB_SERIAL" flash "vendor_boot_$SLOT" "$TEST_ARTIFACT_DIR/vendor_boot.img"
mkdir -p artifacts/device-boot
python3 scripts/test-boot.py --serial "$ADB_SERIAL" \
  --image "$TEST_ARTIFACT_DIR/boot.img" \
  --expected-kernel "$(cat "$TEST_ARTIFACT_DIR/kernel-release.txt")" \
  --report artifacts/device-boot/boot-test.json
adb -s "$ADB_SERIAL" shell cat /proc/sys/kernel/random/boot_id \
  > artifacts/device-boot/boot-id.txt
adb -s "$ADB_SERIAL" logcat -d -b all \
  > artifacts/device-boot/logcat-before-manager.log
```

Do not boot the recovery bootstrap into normal Android with another kernel's
modules. Resume the feature gate on the verified temporary boot:

```sh
TEST_BOOT_REPORT="$PWD/artifacts/device-boot/boot-test.json" \
EXPECTED_INSTALLED_KERNEL="$INSTALLED_KERNEL_RELEASE" \
  python3 scripts/test-connected-redfin.py --resume --retain-temporary \
  --serial "$ADB_SERIAL" --artifacts "$TEST_ARTIFACT_DIR" \
  --report artifacts/device-features --pty-iterations 10
```

Resume requires the same image, kernel release and boot ID. The gate checks
installed vendor/vendor_boot hashes and retains the temporary kernel for
explicit paired rollback. A normal reboot into the old kernel with new vendor
modules is unsafe.

## Acceptance and rollback

The gate checks Manager rootserver UID 0, all userspace boot stages, ADB Root,
isolated-UID denial, allowlisted-UID su discovery and execution, PTY close,
NeoZygisk injection, and observable SUSFS UNAME, OPEN_REDIRECT, SUS_PATH and
KSTAT effects. UID probes do not reproduce an application's SELinux, seccomp
or mount namespace.

Also verify:

- Actual Termux `su -c id`, including revoke, denial and restore in Manager.
- Fresh Neo Backup startup with a UID 0 child shell and no root error.
- NeoZygisk monitor, daemon, injected library in the init-owned `zygote64`,
  module companions and relevant crash records.
- Normal reboots and soft reboot, including persisted feature settings.
- Features affected by changed drivers and kernel logs after each test.

ADB Root may need an off/on toggle in Manager after a temporary boot. Restart
adbd with `adb -s "$ADB_SERIAL" root`, then verify `shell id` reports UID 0
and `u:r:ksu:s0`. Keep SELinux Enforcing.

To roll back, restore the matching root userspace. Enter fastbootd with the
original ROM boot/vendor_boot pair, restore the original vendor image, return
to bootloader, and restore the original installed boot/vendor_boot pair before
starting Android. Verify all three partition hashes and the restored daemon
UAPI. Include module and Manager state in the rollback. Rebooting also discards
temporary stateful SUSFS probe rules.

After proving rollback, install the complete tested image set and matching
userspace. Verify installed image hashes, repeat normal boot checks and test
actual applications. Never approve a different CI image based only on its
version string.

## Interpreting failures

### Safe-mode diagnostics

Save rotated `/data/adb/ksu/log/` logs, boot ID, runtime config and module
markers before rebooting. On redfin, Volume Down comes from `qpnp_pon` and
Volume Up from `gpio-keys`; discover nodes with `getevent -pl` and capture
physical presses with `getevent -lt`. Android key injection does not test the
early physical trigger.

Compare a control boot with at least three separate early Volume Down presses
before post-fs-data. Require `CONFIG_KPROBES=y` and manual hooks. Correlate
`Ksud: input_event_kp: 0`, `volumedown_pressed_count:`, `kernel_safemode:` and
ksud's safe-mode branch with the new boot ID. A zero count alone cannot
distinguish missing delivery from late presses.

Require new module `disable` markers and evidence that module scripts, mounts
and processes were skipped. Record Manager's kernel-only indicator separately.
Do not create markers or set safe-mode properties during a physical test.
Check that Volume Up, releases, fewer than three early presses and post-boot
presses leave the decision unchanged. Restore module state only as agreed
with the owner; retain module data.

Safe mode skips feature-config loading, so ADB Root may be off. For diagnostics,
an already allowlisted Termux session can enable it for this boot:

```sh
su -c '/data/adb/ksud feature set adb_root 1'
su -c 'setprop ctl.restart adbd'
```

Then run `adb -s "$ADB_SERIAL" root` on the host. Do not run `ksud feature save`:
safe-mode defaults may differ from the owner's ordinary configuration.

### Root and module failures

Manager root, ADB Root and application su are separate paths. Check
`ksud feature list`: an unsupported handler differs from a disabled one.
Capture errors, exit status and UID output from the affected application.
Check the app profile before treating missing `su` as a regression:
`allow_su=false` intentionally prevents discovery. Compare the same profile
on the installed kernel; preserve subsequent owner changes.

Kernel bootstrap messages and a stale module socket do not prove successful
userspace startup. Require successful ksud post-fs-data, services and
boot-completed exits before opening Manager. Track boot IDs to distinguish
kernel reboot from framework restart.

Check monitor counts after soft reboot. NeoZygisk's upstream
[stage/rearm implementation](https://github.com/JingMatrix/NeoZygisk/pull/174)
prevents duplicate startup; its
[daemon lifecycle fix](https://github.com/JingMatrix/NeoZygisk/pull/170)
refreshes libraries and reaps companions. A monitor-protocol update can require
a full reboot. Verify CI artifacts against GitHub Actions' artifact digest.

Attribute crashes to their executable and backtrace. A `secure_element` HIDL
abort or a Codec2/Scudo abort in `media.swcodec` is a separate observation from
a NeoZygisk crash; check service recovery and reproduce before assigning cause.
The memcg negative-LRU warning has also occurred without this root stack;
preserve it rather than changing accounting without a controlled comparison.
A `kthread_mod_delayed_work` warning with `sde_encoder_resource_control` in
the backtrace identifies display work scheduling. It has appeared in the
baseline too; preserve the trace and compare boots before attributing it to
the root stack.
