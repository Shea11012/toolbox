#!/usr/bin/env bash
# Restore selected paths from a local restic repository or a downloaded archive.
set -euo pipefail
umask 077

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=_common.sh
source "${script_dir}/_common.sh"

target=''
archive_file=''
snapshot='latest'
repo_given=0
includes=()
dry_run=0
temp_dir=''

usage() {
  printf '%s\n' \
    'Usage: restore.sh --target NEW_DIR [--repo DIR | --archive FILE]' \
    '       restore.sh --target NEW_DIR [--include PATH ...] [--snapshot ID|latest] [--dry-run]' \
    'Target must not exist or must be an empty directory. Never restores in place.' \
    'An archive restore requires its adjacent .sha256 file and extracts to a temporary repository.'
}

while (( $# )); do
  case "$1" in
    --target|--repo|--archive|--snapshot|--include)
      (( $# >= 2 )) && [[ -n "$2" ]] || die "Missing value for $1"
      case "$1" in
        --target) target=$2 ;;
        --repo) backup_repository=$2; repo_given=1 ;;
        --archive) archive_file=$2 ;;
        --snapshot) snapshot=$2 ;;
        --include) includes+=("$2") ;;
      esac
      shift 2
      ;;
    --dry-run) dry_run=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; die "Unknown argument: $1" ;;
  esac
done

require_commands restic flock realpath stat tar sha256sum mktemp
[[ -n "$target" ]] || { usage >&2; die 'Missing --target DIR'; }
[[ -z "$archive_file" || "$repo_given" -eq 0 ]] || die 'Use either --repo or --archive, not both'
target=$(realpath -m -- "$target")
[[ "$target" != / ]] || die 'Refusing to restore to /'
if [[ -e "$target" ]]; then
  [[ -d "$target" ]] || die 'Restore target exists and is not a directory'
  [[ -z "$(find "$target" -mindepth 1 -maxdepth 1 -print -quit)" ]] || die 'Restore target must be empty'
else
  mkdir -p -- "$target"
fi

configure_restic_auth
cleanup() {
  release_lock
  if [[ -n "$temp_dir" && -d "$temp_dir" ]]; then
    rm -rf -- "$temp_dir"
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

restic_args=(--no-cache)
if [[ -n "$archive_file" ]]; then
  archive_file=$(realpath -e -- "$archive_file") || die 'Archive does not exist'
  [[ -f "$archive_file" && "$archive_file" == *.tar ]] || die 'Expected a regular .tar archive'
  sha256_verify "$archive_file" "${archive_file}.sha256"
  if tar --list --file="$archive_file" | grep -Eq '(^/|(^|/)\.\.(/|$))'; then
    die 'Archive contains an absolute path or parent-directory traversal'
  fi
  temp_dir=$(mktemp -d -- "${TMPDIR:-/tmp}/restic-restore.XXXXXXXX")
  tar --extract --file="$archive_file" --directory="$temp_dir" --no-same-owner
  backup_repository=$temp_dir
  ensure_repository "$backup_repository"
else
  backup_repository=$(realpath -m -- "$backup_repository")
  ensure_repository "$backup_repository"
  acquire_lock
fi

args=(restic --repo "$backup_repository" "${restic_args[@]}" restore "$snapshot" --target "$target")
for path in "${includes[@]}"; do
  args+=(--include "$path")
done
if (( dry_run )); then
  args+=(--dry-run)
fi

printf 'Restoring snapshot %s to %s\n' "$snapshot" "$target"
"${args[@]}"
printf 'Restore complete: %s\n' "$target"
