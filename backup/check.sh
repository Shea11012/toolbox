#!/usr/bin/env bash
# Check restic repository integrity without changing snapshot retention.
set -euo pipefail
umask 077

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=_common.sh
source "${script_dir}/_common.sh"

read_data=0
subset=''

usage() {
  printf '%s\n' \
    'Usage: check.sh [--repo DIR] [--read-data | --subset VALUE]' \
    'Default checks metadata and pack consistency. --read-data reads all pack data.' \
    '--subset accepts a restic value such as 10% or 1/7. No cleanup or repair is performed.'
}

while (( $# )); do
  case "$1" in
    --repo|--subset)
      (( $# >= 2 )) && [[ -n "$2" ]] || die "Missing value for $1"
      case "$1" in
        --repo) backup_repository=$2 ;;
        --subset) subset=$2 ;;
      esac
      shift 2
      ;;
    --read-data) read_data=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; die "Unknown argument: $1" ;;
  esac
done

[[ -z "$subset" || "$read_data" -eq 0 ]] || die 'Use either --read-data or --subset, not both'
require_commands restic flock realpath stat
backup_repository=$(realpath -m -- "$backup_repository")
backup_state_dir=$(realpath -m -- "$backup_state_dir")
ensure_repository "$backup_repository"
configure_restic_auth

cleanup() {
  release_lock
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
acquire_lock

args=(restic --repo "$backup_repository" check)
if (( read_data )); then
  args+=(--read-data)
elif [[ -n "$subset" ]]; then
  args+=(--read-data-subset "$subset")
fi
"${args[@]}"
printf 'Repository check passed: %s\n' "$backup_repository"
