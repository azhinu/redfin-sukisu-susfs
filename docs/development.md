# Development

## Layout

| Path | Contents |
| --- | --- |
| `configs/` | Dependency pins, ROM inputs and kernel build configurations |
| `deps/` | Upstream Git submodules |
| `patches/` | Active kernel and SukiSU compatibility patches |
| `scripts/` | Build, packaging and device command-line tools |
| `tests/` | Host tests and on-device probes |
| `docs/` | Build procedures and integration constraints |
| `artifacts/`, `rom/` | Local outputs and ROM inputs; excluded from Git |

## Build options

The launchers validate local sources, build the Docker image, stage the pinned
Git trees, apply patches, compile, and package images. They do not flash a device.

```sh
./scripts/build-evolution.sh
./scripts/build-susfs.sh
```

| Variable | Default | Purpose |
| --- | --- | --- |
| `JOBS` | `3` | Parallel compiler jobs |
| `SKIP_MRPROPER` | `0` | Set to `1` to retain existing build objects |
| `LTO` | `thin` | Kernel link-time optimization |
| `EVOLUTION_STAGE` | `susfs` | `plain`, `sukisu`, or `susfs` |
| `EVOLUTION_KERNEL_SOURCE` | `rom/evolution/kernel` | Local Evolution object store |
| `PACKAGE_ARTIFACT_DIR` | Target-specific path | Container output path under `/workspace/artifacts/` |

For example:

```sh
JOBS=6 SKIP_MRPROPER=1 ./scripts/build-evolution.sh
python3 scripts/sync-stock.py --validate-only
```

Stock and Evolution use separate kernel trees. The `plain` Evolution stage
isolates kernel changes from the root stack. Configuration mismatches fail
before compilation.

## Dependencies and patches

Update submodule gitlinks and `configs/dependencies.json` together. The manifest
records immutable revisions and upstream refs; SukiSU requires a matching
release tag and full tag ancestry. The launchers and build workflows run
`sync-stock.py --fetch-history` before offline staging. Evolution kernel and
OTA inputs are pinned in `configs/*.env`.

Staging reads Git objects rather than local worktree edits. This preserves
reproducibility when a checkout is dirty or has macOS filename collisions.
Missing pinned objects fail without fetching from the network. For a clean
checkout on a case-insensitive host, sparse-checkout exclusions
can omit case-colliding paths; staging still reads the full pinned Git tree.
Complete source trees are materialized on the container's case-sensitive filesystem.

Partial repositories use local object alternates and explicit shallow
boundaries, except for SukiSU, whose upstream version calculation requires
full tag history. Shallow boundaries avoid fetching unrelated compiler versions
and let build metadata read the pinned commit date without traversing missing parents.
Container Git trust is restricted to the mounted source repositories.

The pinned build tools provide `mkdtboimg`. Stock Kbuild calls `mkdtboimg.py`;
Evolution calls `mkdtboimg`. The launcher maps both names to the pinned tool
in the staged AOSP tool directory, preserving each kernel's DTBO commands.

`apply-sukisu-susfs.py` checks every patch before applying it. An already-applied
patch must pass the reverse check. Keep changes in reproducible patch files;
do not edit upstream dependency checkouts to repair a build. The generated
`sukisu-susfs.lock` records the integration and patch fingerprints.

For changes to patch orchestration, compare the resulting kernel and driver
files for stock/Evolution with SUSFS both enabled and disabled. Removing an
unused adapter must not change an active plan's output.

## Docker storage and caches

| Container path | Backing storage |
| --- | --- |
| `/workspace`, `/evolution-kernel` | Read-only host sources |
| `/workspace/artifacts` | Writable host outputs |
| `/stock` | `redfin-kernel_stock-work`: disposable sources and reference inputs |
| `/stock-out` | `redfin-kernel_stock-build-output`: objects and intermediates |
| `/tmp` | Ephemeral files and container Git configuration |

Docker layers cache installed build tools. The output volume separately retains
kernel objects and `.thinlto-cache`; no ccache is configured. Use
`SKIP_MRPROPER=1` only after checking the source pin, configuration and patch
state. Preserve volumes and recovery artifacts when investigating an interrupted
build.

If OrbStack stops with Docker reporting `unexpected EOF`, inspect its VM logs
under `~/.orbstack/log/` before restarting the build. A virtio block
`StorageFull` error indicates exhausted backing storage even if a later `df`
shows free space. Check both host and VM capacity; validate cached inputs and
generated modules before resuming.

Do not edit scripts that a running build is reading. A read-only bind mount
still reflects host edits. Use an immutable source snapshot when developing
during a long build. `build-inputs.sha256` records scripts, configs and patches
used by the build.

Ubuntu packages come from a pinned snapshot. Bootstrap CA certificates before
switching to HTTPS snapshot sources, and resolve matching OpenSSL packages
from that snapshot.

## Checks

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
make check
```

`make test` runs host tests. `make lint` checks Python, shell, Go, workflow shell
blocks, patch syntax and C patch style. Required tools: Black, ShellCheck,
shfmt, Go, Perl, Git and Bash. `.editorconfig` and `.clang-format` define source
formatting; unified-diff context must retain its leading spaces.

Host tests do not establish device behavior. Kernel or configuration changes
also require patch validation, a Docker build, temporary boot, application root
and affected-feature checks, and restoration of the installed image set. See
[device testing](device-testing.md).

CI runs checks and actionlint on pull requests. Evolution builds require
`EVOLUTION_ROM_URL` as a repository variable on push or as a manual workflow
input. Without a download URL, the push build is skipped. Build workflows
validate inputs and checksums;
release steps run only when the required device-approved image hashes are set.
An untested build must not inherit a previous build's approval.
