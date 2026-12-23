#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ARCH="${CARCH:-x86_64}"
REPO_DIR="${ROOT}/repo/${ARCH}"
BUILD_ROOT="/tmp/foenui-repo-build"
REPO_NAME="${REPO_NAME:-foenui-repo}"
REPO_URL="${AUR_REPO_URL:-https://aur.foenui.net/x86_64}"

log() { printf '[%s] %s\n' "$(date -u +'%H:%M:%S')" "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ -f "${ROOT}/packages.txt" ]] || die "packages.txt tidak ditemukan"
[[ "$(uname -m)" == "x86_64" ]] || die "Build ini dikonfigurasi untuk x86_64"
(( EUID == 0 )) || die "Jalankan sebagai root di container Arch Linux"

# Initialize pacman's keyring and trust the FOENUI repository signing key.
FOENUI_KEY_FINGERPRINT="8B7152C67897A0EFD9B44903957098BB73A564EB"

pacman-key --init
pacman-key --populate archlinux
pacman-key --keyserver hkps://keyserver.ubuntu.com --recv-keys "$FOENUI_KEY_FINGERPRINT"
pacman-key --lsign-key "$FOENUI_KEY_FINGERPRINT"

# First synchronize only the official Arch repositories. On a fresh deployment,
# the FOENUI database does not exist yet, so registering it before this step
# would make pacman fail with HTTP 404 before any package can be built.
log "Update Arch Linux container using official repositories"
pacman -Syu --noconfirm

log "Install build tools dan Rust toolchain (provider cargo eksplisit)"
pacman -S --needed --noconfirm git sudo base-devel pacman-contrib python rust gnupg

# Enable FOENUI only after its database has actually been published.
# HTTP 404 is the expected state on the first run; any other HTTP/network
# failure is treated as an error instead of silently hiding repository issues.
log "Check whether the FOENUI repository database is published"
if repo_db_status="$(python3 - "$REPO_URL/${REPO_NAME}.db" <<'PY'
import sys
import urllib.error
import urllib.request

url = sys.argv[1]
request = urllib.request.Request(
    url,
    headers={"User-Agent": "foenui-repo-builder/3"},
)
try:
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read(1)
    print("available")
except urllib.error.HTTPError as exc:
    if exc.code == 404:
        print("missing")
    else:
        raise
PY
)"; then
  if [[ "$repo_db_status" == "available" ]]; then
    if ! grep -q '^\[foenui-repo\]$' /etc/pacman.conf; then
      cat >> /etc/pacman.conf <<EOF

[foenui-repo]
SigLevel = Required DatabaseRequired
Server = ${REPO_URL}
EOF
    fi
    log "FOENUI database found; synchronize foenui-repo"
    pacman -Sy --noconfirm
  elif [[ "$repo_db_status" == "missing" ]]; then
    log "FOENUI database not found (first run); continue with official repositories"
  else
    die "Unexpected FOENUI repository probe result: $repo_db_status"
  fi
else
  die "Failed to check FOENUI repository database"
fi

id builder >/dev/null 2>&1 || useradd --create-home --shell /bin/bash builder
printf 'builder ALL=(ALL:ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/99-builder
chmod 0440 /etc/sudoers.d/99-builder

# makepkg verifies upstream Git source signatures using the builder's GPG home.
# Import this package maintainer key before the resolver invokes makepkg.
install -d -m 700 /home/builder/.gnupg
chown builder:builder /home/builder/.gnupg
runuser -u builder -- gpg --batch --keyserver hkps://keyserver.ubuntu.com --recv-keys 72CE2DDCDA12B906

# Skip generating -debug split packages in automated repository builds.
if [[ -f /etc/makepkg.conf ]] && ! grep -q '^OPTIONS+=(!debug)$' /etc/makepkg.conf; then
  printf '\nOPTIONS+=(!debug)\n' >> /etc/makepkg.conf
fi

rm -rf "$BUILD_ROOT"
mkdir -p "$BUILD_ROOT" "$REPO_DIR"
chown -R builder:builder "$BUILD_ROOT"

find "$REPO_DIR" -maxdepth 1 -type f -name '*.pkg.tar.*' -delete
rm -f "$REPO_DIR/${REPO_NAME}.db" "$REPO_DIR/${REPO_NAME}.db.tar.gz" \
      "$REPO_DIR/${REPO_NAME}.files" "$REPO_DIR/${REPO_NAME}.files.tar.gz"

log "Resolve and build all official/FOENUI/AUR dependencies recursively"
python3 "${ROOT}/scripts/resolve_aur.py"

shopt -s nullglob
archives=("$REPO_DIR"/*.pkg.tar.zst)
(("${#archives[@]}" > 0)) || die "Tidak ada .pkg.tar.zst yang dihasilkan"

log "Generating pacman repository database: ${REPO_NAME}"
repo-add --quiet "$REPO_DIR/${REPO_NAME}.db.tar.gz" "${archives[@]}"

log "Repository build completed"
printf 'Packages published:\n'
printf '  %s\n' "${archives[@]##*/}"
