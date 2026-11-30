# redfin-kernel

Linux 4.19 kernel for Google Pixel 5 (`redfin`), with built-in
[SukiSU Nova](https://github.com/SukiSU-Nova/SukiSU-Nova) and
[SUSFS](https://gitlab.com/simonpunk/susfs4ksu).

| Target | Support |
| --- | --- |
| Evolution X 16.0, build `20260207`, version `11.5.3` | Tested on Pixel 5 |
| Google stock Android 14 | Build target; not device-tested |

Dependencies are pinned in [configs/dependencies.json](configs/dependencies.json).
SukiSU uses a release tag. Kernel patches are applied to disposable build
sources; dependency checkouts remain untouched.

## Build

Requires Git, Python 3.10+, and Docker Compose. Use Linux or a case-sensitive
filesystem for complete kernel checkouts.

```sh
git clone --recurse-submodules https://github.com/azhinu/redfin-sukisu-susfs.git
cd redfin-sukisu-susfs
```

For Evolution X, place `EvolutionX-16.0-20260207-redfin-11.5.3-Official.zip`
in `rom/evolution/`, then fetch the pinned kernel:

```sh
. configs/evolution-kernel.env
git clone --no-checkout "$EVOLUTION_KERNEL_URL" rom/evolution/kernel
git -C rom/evolution/kernel fetch origin "$EVOLUTION_KERNEL_REVISION"
git -C rom/evolution/kernel checkout --detach "$EVOLUTION_KERNEL_REVISION"
./scripts/build-evolution.sh
```

Output: `artifacts/evolution-susfs-nova-v300/`.
For stock Android, run `./scripts/build-susfs.sh` instead.

## Install

Evolution builds require the matching `boot.img`, `vendor_boot.img` and
`vendor.img`. Install logical `vendor` through fastbootd; install `boot` and
`vendor_boot` through bootloader fastboot. A kernel-only AnyKernel ZIP cannot
update this module ABI.

Use the [official Nova v3.0.0 Manager](https://github.com/SukiSU-Nova/SukiSU-Nova/releases/download/v3.0.0/SukiSU_Nova_v3.0.0_35000-arm64-v8a-release.apk)
and matching daemon. Back up the installed images and root userspace,
verify a temporary boot, and prove a complete rollback before
permanent installation. Follow the [device procedure](docs/device-testing.md).

## Development

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
make test
make lint
```

Lint also requires ShellCheck, shfmt, Go, Perl and Bash.
See [development](docs/development.md) for build options and
[compatibility](docs/compatibility.md) for kernel integration constraints.
