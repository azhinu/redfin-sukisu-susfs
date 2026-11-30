# Patch stack

The active stack targets the pinned SukiSU Nova release and Linux 4.19.
`scripts/apply-sukisu-susfs.py` defines patch order and target selection;
`configs/dependencies.json` defines upstream revisions.

Patches are applied to disposable sources under `/stock`, never to `deps/`.
Each patch must pass `git apply --check`, or a reverse check if already applied.
The integration lock records patch hashes and resulting source fingerprints.

The stack contains:

- Kernel API and manual-hook adapters for SukiSU Nova.
- Stock/Evolution SUSFS callsites and shared safety fixes.
- Evolution configuration, F2FS and WLAN fixes.
- Clang compatibility for the older kernel API.

Some shared callsite filenames retain `v4.2.0` from their original adaptation.
They are still used by Nova; the filename does not select the driver version.
Unused legacy driver implementations are excluded.

Keep patch context minimal and preserve the upstream permission model. Verify
all affected target plans, then build and test on the device. Integration
constraints and unsupported features are documented in
[compatibility](../docs/compatibility.md).
