#!/usr/bin/env python3
"""Merge fresh build artifacts with the currently published pacman repository."""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_DIR = ROOT / "repo" / "x86_64"
INCOMING = ROOT / "incoming"
REPO_URL = os.environ.get("AUR_REPO_URL", "https://aur.foenui.net/x86_64").rstrip("/")
DB_NAME = "foenui-repo.db.tar.gz"
FILES_NAME = "foenui-repo.files.tar.gz"


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "foenui-repo-builder/3"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def parse_desc(content: str) -> dict[str, str]:
    lines = content.splitlines()
    result: dict[str, str] = {}
    index = 0
    while index < len(lines):
        key = lines[index]
        if key.startswith("%") and key.endswith("%") and index + 1 < len(lines):
            result[key.strip("%")] = lines[index + 1].strip()
            index += 2
        else:
            index += 1
    return result


def existing_packages() -> list[tuple[str, str]]:
    """Return (pkgname, filename) pairs from the currently published DB."""
    try:
        archive = fetch(f"{REPO_URL}/{DB_NAME}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            print("No previous repository DB; initializing a new repository.")
            return []
        raise
    entries: list[tuple[str, str]] = []
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as db:
        for member in db.getmembers():
            if not member.isfile() or not member.name.endswith("/desc"):
                continue
            stream = db.extractfile(member)
            if stream is None:
                continue
            metadata = parse_desc(stream.read().decode("utf-8", errors="replace"))
            pkgname = metadata.get("NAME")
            filename = metadata.get("FILENAME")
            if filename:
                if Path(filename).name != filename:
                    raise RuntimeError(f"Unsafe package filename in DB: {filename}")
                if pkgname:
                    entries.append((pkgname, filename))
    return list(dict.fromkeys(entries))


def package_name(archive: Path) -> str:
    """Read the package NAME from a local .pkg.tar.* archive."""
    result = subprocess.run(
        ["pacman", "-Qp", str(archive)],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    fields = result.stdout.strip().split()
    if not fields:
        raise RuntimeError(f"Unable to read package name from {archive.name}")
    return fields[0]


def main() -> None:
    REPO_DIR.mkdir(parents=True, exist_ok=True)
    incoming_packages = sorted(INCOMING.glob("*.pkg.tar.*"))
    incoming_packages = [p for p in incoming_packages if not p.name.endswith((".sig", ".sig.gpg"))]
    if not incoming_packages:
        raise RuntimeError("No package archives found in downloaded build artifacts")

    incoming_pkgnames = {package_name(pkg) for pkg in incoming_packages}
    incoming_filenames = {pkg.name for pkg in incoming_packages}

    # Reuse existing package archives except those superseded by incoming packages.
    kept_filenames: list[str] = []
    for pkgname, filename in existing_packages():
        if pkgname in incoming_pkgnames or filename in incoming_filenames:
            print(f"Replacing existing package {pkgname} ({filename}) with incoming build.")
            continue
        target = REPO_DIR / filename
        if not target.is_file():
            url = f"{REPO_URL}/{urllib.parse.quote(filename)}"
            print(f"Downloading existing package: {filename}")
            target.write_bytes(fetch(url))
        kept_filenames.append(filename)

    for package in incoming_packages:
        shutil.copy2(package, REPO_DIR / package.name)

    for pattern in ("foenui-repo.db", "foenui-repo.db.tar.gz",
                    "foenui-repo.files", "foenui-repo.files.tar.gz"):
        (REPO_DIR / pattern).unlink(missing_ok=True)

    old_archives = [REPO_DIR / name for name in kept_filenames if (REPO_DIR / name).is_file()]
    new_archives = [REPO_DIR / p.name for p in incoming_packages]
    archives = old_archives + new_archives
    if not archives:
        raise RuntimeError("Repository contains no package archives")

    db_archive = REPO_DIR / DB_NAME
    subprocess.run(
        ["repo-add", "--quiet", str(db_archive), *map(str, archives)],
        check=True,
    )

    # repo-add creates the conventional .db and .files paths as symlinks to .tar.gz.
    # The VPS repository is served from an rclone FUSE mount, where symlinks
    # are unreliable. Remove those symlinks before copying so copy2 does not
    # resolve both paths to the same file and raise SameFileError.
    db_file = REPO_DIR / "foenui-repo.db"
    db_file.unlink(missing_ok=True)
    shutil.copy2(db_archive, db_file)

    files_archive = REPO_DIR / FILES_NAME
    files_file = REPO_DIR / "foenui-repo.files"
    files_file.unlink(missing_ok=True)
    shutil.copy2(files_archive, files_file)
    print(f"Repository DB generated with {len(archives)} package archives.")


if __name__ == "__main__":
    main()
