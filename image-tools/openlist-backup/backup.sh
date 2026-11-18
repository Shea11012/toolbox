#!/usr/bin/env bash
# Manually archive a quiescent source directory and copy it to an rclone remote.
set -euo pipefail
umask 077

source_dir="${HOME}/Documents/backup"
archive_dir="${HOME}/Documents/backup-archives"
remote='alist:baidu/backup'
retry_archive=''
work_dir=''

usage() {
  printf '%s\n' \
    'Usage: backup.sh [--source DIR] [--archive-dir DIR] [--remote REMOTE:PATH]' \
    '       backup.sh --retry ARCHIVE.tar.gz [--remote REMOTE:PATH]' \
    'Pause all source writers before archiving. No snapshot is taken.' \
    'Uploads use copyto --immutable; no remote files are deleted.'
}

die() { printf 'Error: %s\n' "$*" >&2; exit 1; }
cleanup() {
  if [[ -n "$work_dir" && -d "$work_dir" ]]; then
    rm -rf -- "$work_dir"
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

while (( $# )); do
  case "$1" in
    --source|--archive-dir|--remote|--retry)
      (( $# >= 2 )) || die "Missing value for $1"
      [[ -n "$2" ]] || die "Empty value for $1"
      case "$1" in
        --source) source_dir=$2 ;;
        --archive-dir) archive_dir=$2 ;;
        --remote) remote=$2 ;;
        --retry) retry_archive=$2 ;;
      esac
      shift 2
      ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; die "Unknown argument: $1" ;;
  esac
done

for cmd in tar sha256sum rclone flock realpath mktemp mv; do
  command -v "$cmd" >/dev/null || die "Required command not found: $cmd"
done
[[ "$remote" == *:* && "$remote" != :* ]] || die 'Expected an rclone remote:path target'
remote=${remote%/}

if [[ -n "$retry_archive" ]]; then
  archive=$(realpath -e -- "$retry_archive") || die 'Retry archive does not exist'
  [[ -f "$archive" && "$archive" == *.tar.gz ]] || die 'Expected a regular .tar.gz archive'
  archive_dir=${archive%/*}
else
  source_dir=$(realpath -e -- "$source_dir") || die 'Source does not exist'
  [[ -d "$source_dir" ]] || die 'Source must be a directory'
  [[ "$source_dir" != / ]] || die 'Cannot place archives outside a filesystem-root source'
  archive_dir=$(realpath -m -- "$archive_dir")
  case "$archive_dir/" in
    "$source_dir/"*) die 'Archive directory must be outside the source directory' ;;
  esac
  mkdir -p -- "$archive_dir"
fi

exec 9>"$archive_dir/.openlist-backup.lock"
flock -n 9 || die 'Another backup or retry is already running in this archive directory'

if [[ -z "$retry_archive" ]]; then
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  work_dir=$(mktemp -d -- "$archive_dir/.openlist-backup.$stamp.XXXXXXXX")
  archive="$archive_dir/openlist-backup-$stamp-${work_dir##*.}.tar.gz"
  printf 'Archiving %s\n' "$source_dir"
  if ! tar --create --gzip --file="$work_dir/archive.tar.gz" --directory="$source_dir" .; then
    die 'Archive failed (including source changes detected by tar); nothing was uploaded'
  fi
  mv -T -n -- "$work_dir/archive.tar.gz" "$archive"
  [[ ! -e "$work_dir/archive.tar.gz" ]] || die 'Archive name collision; nothing was overwritten'
  base=${archive##*/}
  if ! (cd -- "$archive_dir" && sha256sum -- "$base") >"$work_dir/checksum"; then
    die "Checksum failed; archive retained at $archive"
  fi
  mv -T -n -- "$work_dir/checksum" "$archive.sha256"
  [[ ! -e "$work_dir/checksum" ]] || die 'Checksum name collision; nothing was overwritten'
else
  base=${archive##*/}
  [[ -f "$archive.sha256" ]] || die 'Retry requires the adjacent .sha256 file'
fi

(cd -- "$archive_dir" && sha256sum --check --strict -- "$base.sha256")
printf 'Archive retained locally: %s\n' "$archive"
for file in "$archive" "$archive.sha256"; do
  if ! rclone copyto --immutable --contimeout 15s --timeout 60s --retries 1 --low-level-retries 1 -- "$file" "$remote/${file##*/}"; then
    printf 'Upload failed. Keep both local files and retry with:\n  %q --retry %q --remote %q\n' \
      "$0" "$archive" "$remote" >&2
    exit 1
  fi
done
printf 'Copy requests completed: %s/%s\n' "$remote" "$base"
printf 'Download the archive and checksum to verify remote completion and recovery.\n'
