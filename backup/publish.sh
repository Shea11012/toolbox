#!/usr/bin/env bash
# Package a quiescent restic repository and upload an immutable archive copy.
set -euo pipefail
umask 077

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=_common.sh
source "${script_dir}/_common.sh"

archive_file=''
verify_name=''
dry_run=0
remote=$backup_cloud_dir
work_dir=''

usage() {
  printf '%s\n' \
    'Usage: publish.sh [--dry-run] [--archive FILE | --verify NAME.tar] [--repo DIR] [--remote REMOTE:PATH]' \
    'Without --archive, creates a tar and adjacent .sha256 in the state exports directory.' \
    'Uploads with rclone copyto --immutable; never deletes remote files.' \
    'Default remote is alist:/baidu/backup/restic/<device>.'
}

while (( $# )); do
  case "$1" in
    --dry-run) dry_run=1; shift ;;
    --verify|--archive|--repo|--remote)
      (( $# >= 2 )) && [[ -n "$2" ]] || die "Missing value for $1"
      case "$1" in
        --verify) verify_name=$2 ;;
        --archive) archive_file=$2 ;;
        --repo) backup_repository=$2 ;;
        --remote) remote=$2 ;;
      esac
      shift 2
      ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; die "Unknown argument: $1" ;;
  esac
done

require_commands flock realpath mktemp mv tar sha256sum
[[ "$remote" == *:* && "$remote" != :* ]] || die 'Expected an rclone remote:path target'
remote=${remote%/}
check_paths "$remote"
if (( ! dry_run )); then configure_cloud "$remote"; fi
configure_restic_auth
worker=(python3 -B "$script_dir/retention.py")

cleanup() {
  release_lock
  if [[ -n "$work_dir" && -d "$work_dir" ]]; then
    rm -rf -- "$work_dir"
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

acquire_lock
if [[ -n "$verify_name" ]]; then
  [[ -z "$archive_file" && $dry_run == 0 ]] || die 'Use --verify alone'
  if ! "${worker[@]}" verify "$remote" "$verify_name"; then
    BACKUP_CLOUD_DIR="$remote" "$script_dir/record.py" --repo "$backup_repository" || true
    exit 1
  fi
  printf 'Remote readback and verified restore complete.\n'
  BACKUP_CLOUD_DIR="$remote" "$script_dir/record.py" --repo "$backup_repository"
  exit 0
fi
if [[ -n "$archive_file" ]]; then
  archive_file=$(realpath -e -- "$archive_file") || die 'Archive does not exist'
  [[ -f "$archive_file" && "$archive_file" == *.tar ]] || die 'Expected a regular .tar archive'
  evidence=$("${worker[@]}" inspect "$archive_file")
else
  require_commands restic
  backup_source_root=$(realpath -e -- "$backup_source_root") || die 'Backup source does not exist'
  backup_repository=$(realpath -m -- "$backup_repository")
  backup_state_dir=$(realpath -m -- "$backup_state_dir")
  ensure_outside_source "$backup_source_root" "$backup_repository"
  ensure_outside_source "$backup_source_root" "$backup_state_dir"
  backup_repository=$(realpath -e -- "$backup_repository") || die 'Repository does not exist'
  ensure_repository "$backup_repository"
  export_dir="${backup_state_dir}/exports"
  mkdir -p -- "$export_dir"

  evidence=$("${worker[@]}" owner "$backup_repository")
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  work_dir=$(mktemp -d -- "${export_dir}/.export.${stamp}.XXXXXXXX")
  if ! tar --create --file="${work_dir}/archive.tar" --exclude='./locks' --directory="$backup_repository" .; then
    die 'Could not package repository; nothing was uploaded'
  fi
  if tar --list --file="${work_dir}/archive.tar" | grep -Eq '^\./locks(/|$)'; then
    die 'Archive unexpectedly contains repository lock files; nothing was uploaded'
  fi
  base="${backup_device}-${stamp}-${work_dir##*.}.tar"
  archive_file="${export_dir}/${base}"
  mv -T -n -- "${work_dir}/archive.tar" "$archive_file"
  [[ ! -e "${work_dir}/archive.tar" && -f "$archive_file" ]] || die 'Archive name collision; nothing was overwritten'
  (cd -- "$export_dir" && sha256sum -- "$base") >"${work_dir}/archive.sha256"
  mv -T -n -- "${work_dir}/archive.sha256" "${archive_file}.sha256"
  [[ ! -e "${work_dir}/archive.sha256" ]] || die 'Checksum name collision; nothing was overwritten'
  printf 'Archive retained locally: %s\n' "$archive_file"
  printf 'Checksum: %s\n' "${archive_file}.sha256"
fi

if (( dry_run )); then
  printf 'Dry run: would upload %s\n' "${archive_file##*/} and ${archive_file##*/}.sha256"
  printf 'Dry run: destination %s\n' "$remote"
  exit 0
fi

require_commands rclone
printf 'Uploading archive pair.\n'
for file in "$archive_file" "${archive_file}.sha256"; do
  if ! rclone copyto --immutable --contimeout 15s --timeout 120s --retries 1 --low-level-retries 1 -- "$file" "${remote}/${file##*/}"; then
    printf 'Upload failed; local archive retained. Retry with:\n  %q --archive %q --remote %q\n' "$0" "$archive_file" "$remote" >&2
    exit 1
  fi
done
read -r snapshot_id snapshot_host <<<"$evidence"
"${worker[@]}" uploaded "$remote" "${archive_file##*/}" "$snapshot_id" "$snapshot_host"
printf 'Copy requests completed: %s/%s\n' "$remote" "$(basename -- "$archive_file")"
printf 'Download the archive and checksum to verify that the cloud copy is readable before relying on it.\n'
if command -v python3 >/dev/null 2>&1 && [[ -x "${script_dir}/record.py" ]] && [[ -d "$backup_source_root" ]]; then
  if ! BACKUP_CLOUD_DIR="$remote" "${script_dir}/record.py" --source "$backup_source_root" --repo "$backup_repository" >/dev/null; then
    printf 'Warning: upload succeeded but backup-record.md could not be refreshed\n' >&2
  fi
fi
