#!/usr/bin/env bash
set -Eeuo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_root=$(cd "$script_dir/.." && pwd)
config_file=${EVOLUTION_KERNEL_CONFIG:-$repo_root/configs/evolution-kernel.env}
source_path=${1:-${EVOLUTION_KERNEL_SOURCE:-$repo_root/rom/evolution/kernel}}

[[ -f "$config_file" ]] || {
  printf 'Evolution kernel configuration is missing: %s.\n' "$config_file" >&2
  exit 1
}
# shellcheck disable=SC1090
source "$config_file"

[[ -d "$source_path/.git" || -f "$source_path/.git" ]] || {
  printf 'Evolution kernel source checkout is missing: %s.\n' "$source_path" >&2
  printf 'Set EVOLUTION_KERNEL_SOURCE to a local checkout of %s.\n' "$EVOLUTION_KERNEL_URL" >&2
  exit 1
}
git -C "$source_path" cat-file -e "$EVOLUTION_KERNEL_REVISION^{commit}" || {
  printf 'Pinned Evolution kernel commit is unavailable: %s.\n' \
    "$EVOLUTION_KERNEL_REVISION" >&2
  exit 1
}
printf 'Verified pinned Evolution kernel object %s at %s.\n' \
  "$EVOLUTION_KERNEL_REF" "$EVOLUTION_KERNEL_REVISION"
