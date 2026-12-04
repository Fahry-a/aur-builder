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

# Trust the FOENUI repository signing key before enabling signature enforcement.
FOENUI_KEY_FINGERPRINT="8B7152C67897A0EFD9B44903957098BB73A564EB"
pacman-key --init
pacman-key --populate archlinux
pacman-key --keyserver hkps://keyserver.ubuntu.com --recv-keys "$FOENUI_KEY_FINGERPRINT"
pacman-key --lsign-key "$FOENUI_KEY_FINGERPRINT"

# Register the published FOENUI binary repository before dependency resolution.
if ! grep -q '^\[foenui-repo\]

log "Update Arch Linux container and synchronize foenui-repo"
pacman -Syu --noconfirm
log "Install build tools dan Rust toolchain (provider cargo eksplisit)"
pacman -S --needed --noconfirm git sudo base-devel pacman-contrib python rust

id builder >/dev/null 2>&1 || useradd --create-home --shell /bin/bash builder
printf 'builder ALL=(ALL:ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/99-builder
chmod 0440 /etc/sudoers.d/99-builder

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
 /etc/pacman.conf; then
  cat >> /etc/pacman.conf <<EOF

[foenui-repo]
SigLevel = Required DatabaseRequired
Server = ${REPO_URL}
EOF
fi

log "Update Arch Linux container and synchronize foenui-repo"
pacman -Syu --noconfirm
log "Install build tools dan Rust toolchain (provider cargo eksplisit)"
pacman -S --needed --noconfirm git sudo base-devel pacman-contrib python rust

id builder >/dev/null 2>&1 || useradd --create-home --shell /bin/bash builder
printf 'builder ALL=(ALL:ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/99-builder
chmod 0440 /etc/sudoers.d/99-builder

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
