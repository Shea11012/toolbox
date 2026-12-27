# shellcheck shell=bash

identity=$(python3 -B "$script_dir/_device.py") || exit 1
read -r backup_device backup_host <<<"$identity"
backup_source_root="${BACKUP_SOURCE_ROOT:-${HOME}/Documents/backup}"
backup_repository="${BACKUP_REPOSITORY:-${XDG_DATA_HOME:-${HOME}/.local/share}/restic/$backup_device}"
backup_state_dir="${BACKUP_STATE_DIR:-${XDG_STATE_HOME:-${HOME}/.local/state}/restic-backup}"
if [[ $backup_device != myarch ]]; then backup_state_dir+="/$backup_device"; fi
backup_cloud_dir="${BACKUP_CLOUD_DIR:-alist:/baidu/backup/restic/$backup_device}"
backup_lock_fd=''

check_paths() {
  python3 -B "$script_dir/_device.py" "$backup_source_root" "$backup_repository" "$backup_state_dir" "$@"
}

configure_cloud() {
  if [[ $backup_device == myarch ]]; then
    export RCLONE_CONFIG_ALIST_URL="${RCLONE_CONFIG_ALIST_URL:-http://127.0.0.1:5244/dav}"
  elif [[ $1 == alist:* && -z ${RCLONE_CONFIG_ALIST_URL:-} ]]; then
    die 'Set RCLONE_CONFIG_ALIST_URL explicitly on this device'
  fi
}

die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

require_commands() {
  local cmd
  for cmd in "$@"; do
    command -v "$cmd" >/dev/null 2>&1 || die "Required command not found: $cmd"
  done
}

ensure_outside_source() {
  local source=$1 other=$2
  case "${other}/" in
    "${source}/"*) die "Refusing to place repository or state inside the backup source: $other" ;;
  esac
}

configure_restic_auth() {
  local auth
  if [[ -z "${RESTIC_PASSWORD_FILE:-}" && ( -n "${RESTIC_PASSWORD:-}" || -n "${RESTIC_PASSWORD_COMMAND:-}" ) ]]; then
    return
  fi
  auth=$(python3 -B "$script_dir/_device.py" --auth) || die 'Cannot configure restic authentication'
  export "$auth"
}

ensure_repository() {
  [[ -f "${1}/config" ]] || die "No restic repository at $1. Run snapshot.sh --init first."
}

acquire_lock() {
  mkdir -p -- "$backup_state_dir"
  exec {backup_lock_fd}>"${backup_state_dir}/operation.lock"
  flock -n "$backup_lock_fd" || die "Another backup operation is already running (${backup_state_dir}/operation.lock)"
}

release_lock() {
  if [[ -n "$backup_lock_fd" ]]; then
    flock -u "$backup_lock_fd" 2>/dev/null || true
    exec {backup_lock_fd}>&-
    backup_lock_fd=''
  fi
}

sha256_verify() {
  local file=$1 checksum=$2
  [[ -f "$checksum" ]] || die "Missing checksum file: $checksum"
  local actual
  actual=$(cd -- "$(dirname -- "$file")" && sha256sum -- "$(basename -- "$file")") || die 'Cannot hash archive'
  printf '%s\n' "$actual" | cmp -s - "$checksum" || die 'Archive checksum or filename mismatch'
}
