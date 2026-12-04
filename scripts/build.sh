#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
LIST="${ROOT}/packages.txt"
ARCH="${CARCH:-x86_64}"
REPO_DIR="${ROOT}/repo/${ARCH}"
BUILD_ROOT="/tmp/fahry-aur-build"
REPO_NAME="${REPO_NAME:-fahry-aur}"

log() { printf '[%s] %s\n' "$(date -u +'%H:%M:%S')" "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ -f "$LIST" ]] || die "packages.txt tidak ditemukan"
[[ "$(uname -m)" == "x86_64" ]] || die "Build ini dikonfigurasi untuk x86_64"

# This script is intended to run as root inside the disposable Arch container.
(( EUID == 0 )) || die "Jalankan sebagai root di container Arch Linux"

log "Updating Arch Linux container and installing build tools"
pacman -Syu --noconfirm
pacman -S --needed --noconfirm git sudo base-devel pacman-contrib

id builder >/dev/null 2>&1 || useradd --create-home --shell /bin/bash builder
printf 'builder ALL=(ALL:ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/99-builder
chmod 0440 /etc/sudoers.d/99-builder

rm -rf "$BUILD_ROOT"
mkdir -p "$BUILD_ROOT" "$REPO_DIR"
chown -R builder:builder "$BUILD_ROOT"

mapfile -t PACKAGES < <(
  sed -e 's/#.*//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' "$LIST" |
  awk 'NF && !seen[$0]++'
)

((${#PACKAGES[@]} > 0)) || die "packages.txt masih kosong"

# Keep package archives from this build only; never publish stale packages.
find "$REPO_DIR" -maxdepth 1 -type f -name '*.pkg.tar.*' -delete
rm -f "$REPO_DIR/${REPO_NAME}.db" "$REPO_DIR/${REPO_NAME}.db.tar.gz" \
      "$REPO_DIR/${REPO_NAME}.files" "$REPO_DIR/${REPO_NAME}.files.tar.gz"

for pkg in "${PACKAGES[@]}"; do
  [[ "$pkg" =~ ^[A-Za-z0-9@._+-]+$ ]] || die "Nama package tidak valid: $pkg"

  log "Building AUR package: $pkg"
  src="${BUILD_ROOT}/${pkg}"
  install -d -o builder -g builder "$src"

  runuser -u builder -- git clone -- https://aur.archlinux.org/"${pkg}".git "$src"

  # makepkg resolves dependencies from official repos and packages already
  # installed in this temporary container. AUR dependencies must be listed
  # earlier in packages.txt so they are built and installed first.
  runuser -u builder -- bash -lc \
    "cd '$src' && makepkg --syncdeps --cleanbuild --noconfirm"

  mapfile -t built_files < <(
    runuser -u builder -- bash -lc \
      "cd '$src' && makepkg --packagelist | while IFS= read -r f; do realpath \"\$f\"; done"
  )

  ((${#built_files[@]} > 0)) || die "makepkg tidak menghasilkan package untuk $pkg"

  for artifact in "${built_files[@]}"; do
    [[ -f "$artifact" ]] || die "Artifact tidak ditemukan: $artifact"
    install -m 0644 "$artifact" "$REPO_DIR/"
  done

  # Install all split outputs so later AUR packages can use them as deps.
  log "Installing build outputs for dependency resolution: $pkg"
  pacman -U --noconfirm --needed "${built_files[@]}"
done

shopt -s nullglob
archives=("$REPO_DIR"/*.pkg.tar.zst)
((${#archives[@]} > 0)) || die "Tidak ada .pkg.tar.zst yang dihasilkan"

log "Generating pacman repository database: ${REPO_NAME}"
repo-add --quiet "$REPO_DIR/${REPO_NAME}.db.tar.gz" "${archives[@]}"

# repo-add creates stable symlinks (.db and .files) for pacman clients.
log "Repository build completed"
printf 'Packages published:\n'
printf '  %s\n' "${archives[@]##*/}"
