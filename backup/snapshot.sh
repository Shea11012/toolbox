#!/usr/bin/env bash
# Create a local encrypted restic snapshot of selected backup directories.
set -euo pipefail
umask 077

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=_common.sh
source "${script_dir}/_common.sh"

init=0
tags=()

usage() {
  printf '%s\n' \
    'Usage: snapshot.sh [--init] [--source DIR] [--repo DIR] [--tag TAG ...]' \
    'Snapshots apps/, extensions/ and secrets/; resources/ is not included.' \
    'Repository and state must be outside the source directory.'
}

while (( $# )); do
  case "$1" in
    --init) init=1; shift ;;
    --source|--repo|--tag)
      (( $# >= 2 )) && [[ -n "$2" ]] || die "Missing value for $1"
      case "$1" in
        --source) backup_source_root=$2 ;;
        --repo) backup_repository=$2 ;;
        --tag) tags+=("$2") ;;
      esac
      shift 2
      ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; die "Unknown argument: $1" ;;
  esac
done

require_commands restic flock realpath stat

backup_source_root=$(realpath -e -- "$backup_source_root") || die 'Backup source does not exist'
[[ -d "$backup_source_root" ]] || die 'Backup source must be a directory'
backup_repository=$(realpath -m -- "$backup_repository")
backup_state_dir=$(realpath -m -- "$backup_state_dir")
ensure_outside_source "$backup_source_root" "$backup_repository"
ensure_outside_source "$backup_source_root" "$backup_state_dir"

check_paths
for component in apps extensions secrets; do
  [[ -d "${backup_source_root}/${component}" ]] || die "Missing backup directory: ${backup_source_root}/${component}"
done
configure_restic_auth

cleanup() {
  release_lock
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
acquire_lock

if (( init )); then
  [[ ! -e "${backup_repository}/config" ]] || die "Repository already exists: $backup_repository"
  mkdir -p -- "$(dirname -- "$backup_repository")"
  restic --repo "$backup_repository" init
else
  ensure_repository "$backup_repository"
  python3 -B "$script_dir/retention.py" before-snapshot "$backup_repository"
fi

printf 'Snapshotting apps, extensions and secrets from %s\n' "$backup_source_root"
snapshot_id=$(python3 -B "$script_dir/_pending.py" "$backup_source_root" "$backup_repository" "${tags[@]}")
printf 'Local snapshot complete in %s\n' "$backup_repository"
if command -v python3 >/dev/null 2>&1 && [[ -x "${script_dir}/record.py" ]]; then
  if ! "${script_dir}/record.py" --snapshot-complete "$snapshot_id" --source "$backup_source_root" --repo "$backup_repository" >/dev/null; then
    printf 'Warning: snapshot succeeded but backup-record.md could not be updated\n' >&2
  fi
fi
