#!/usr/bin/env bash
# Preview or apply snapshot and export retention. Defaults to dry-run.
set -euo pipefail
umask 077

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=_common.sh
source "${script_dir}/_common.sh"

apply=0
dry_run=0
cloud=0
keep_last=10
keep_monthly=6
keep_exports=2
keep_cloud=2

usage() {
  printf '%s\n' \
    'Usage: cleanup.sh [--dry-run | --apply] [--cloud] [--keep-last N] [--keep-monthly N]' \
    '       cleanup.sh [--keep-exports N] [--keep-cloud N]' \
    'Default: dry-run. Use --apply to forget snapshots, prune, and remove old exports.' \
    'Local restic snapshots: keep last N (default 10) and monthly N (default 6).' \
    'Local exports: keep newest N (default 2).' \
    'With --cloud: remote restic archives also trimmed to newest N (default 2).' \
    'Always verify a newer archive before allowing an older one to be deleted.'
}

while (( $# )); do
  case "$1" in
    --dry-run) dry_run=1; shift ;;
    --apply) apply=1; shift ;;
    --cloud) cloud=1; shift ;;
    --keep-last|--keep-monthly|--keep-exports|--keep-cloud)
      (( $# >= 2 )) && [[ "$2" =~ ^(0|[1-9][0-9]{0,8})$ ]] || die "Expected a non-negative integer for $1"
      [[ "$1" != --keep-last || "$2" -ge 1 ]] || die '--keep-last must be at least 1'
      [[ "$1" != --keep-exports || "$2" -ge 1 ]] || die '--keep-exports must be at least 1'
      [[ "$1" != --keep-cloud || "$2" -ge 2 ]] || die '--keep-cloud must be at least 2'
      case "$1" in
        --keep-last) keep_last=$2 ;;
        --keep-monthly) keep_monthly=$2 ;;
        --keep-exports) keep_exports=$2 ;;
        --keep-cloud) keep_cloud=$2 ;;
      esac
      shift 2
      ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; die "Unknown argument: $1" ;;
  esac
done

(( ! (apply && dry_run) )) || die 'Choose either --apply or --dry-run'
require_commands flock realpath stat restic python3
backup_repository=$(realpath -m -- "$backup_repository")
backup_state_dir=$(realpath -m -- "$backup_state_dir")
check_paths
if (( cloud )); then check_paths "$backup_cloud_dir"; configure_cloud "$backup_cloud_dir"; fi
ensure_repository "$backup_repository"
configure_restic_auth

cleanup() { release_lock; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
acquire_lock

args=("$backup_repository" "$backup_state_dir/exports" "$keep_last" "$keep_monthly" "$keep_exports" "$keep_cloud")
if (( cloud )); then
  require_commands rclone
  args+=(--remote "$backup_cloud_dir")
fi
if (( apply )); then args+=(--apply); fi
python3 -B "$script_dir/retention.py" "${args[@]}"

if (( apply )) && command -v python3 >/dev/null 2>&1 && [[ -x "${script_dir}/record.py" ]]; then
  if (( cloud )); then
    "${script_dir}/record.py" --source "$backup_source_root" --repo "$backup_repository" --cloud >/dev/null || \
      printf 'Warning: cleanup succeeded but backup-record.md could not be refreshed\n' >&2
  else
    "${script_dir}/record.py" --source "$backup_source_root" --repo "$backup_repository" >/dev/null || \
      printf 'Warning: cleanup succeeded but backup-record.md could not be refreshed\n' >&2
  fi
fi

if (( apply )); then
  printf 'Retention cleanup complete.\n'
else
  printf 'Dry run complete; rerun with --apply to perform these changes.\n'
fi
