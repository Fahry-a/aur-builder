#!/usr/bin/env python3
"""Merge fresh build artifacts with the currently published pacman repository."""
from __future__ import annotations

import io
import shutil
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_DIR = ROOT / "repo" / "x86_64"
INCOMING = ROOT / "incoming"
REPO_URL = "https://aur.foenui.net/x86_64"
DB_NAME = "foenui-repo.db.tar.gz"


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


def existing_filenames() -> list[str]:
    try:
        archive = fetch(f"{REPO_URL}/{DB_NAME}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            print("No previous repository DB; initializing a new repository.")
            return []
        raise
    names: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as db:
        for member in db.getmembers():
            if not member.isfile() or not member.name.endswith("/desc"):
                continue
            stream = db.extractfile(member)
            if stream is None:
                continue
            filename = parse_desc(stream.read().decode("utf-8", errors="replace")).get("FILENAME")
            if filename:
                if Path(filename).name != filename:
                    raise RuntimeError(f"Unsafe package filename in DB: {filename}")
                names.append(filename)
    return list(dict.fromkeys(names))


def main() -> None:
    REPO_DIR.mkdir(parents=True, exist_ok=True)
    incoming_packages = sorted(INCOMING.glob("*.pkg.tar.*"))
    incoming_packages = [p for p in incoming_packages if not p.name.endswith((".sig", ".sig.gpg"))]
    if not incoming_packages:
        raise RuntimeError("No package archives found in downloaded build artifacts")

    # Reuse every package archive referenced by the currently published DB.
    old_filenames = existing_filenames()
    for filename in old_filenames:
        target = REPO_DIR / filename
        if target.is_file():
            continue
        url = f"{REPO_URL}/{urllib.parse.quote(filename)}"
        print(f"Downloading existing package: {filename}")
        target.write_bytes(fetch(url))

    for package in incoming_packages:
        shutil.copy2(package, REPO_DIR / package.name)

    for pattern in ("foenui-repo.db", "foenui-repo.db.tar.gz",
                    "foenui-repo.files", "foenui-repo.files.tar.gz"):
        (REPO_DIR / pattern).unlink(missing_ok=True)

    incoming_names = {p.name for p in incoming_packages}
    old_archives = [
        REPO_DIR / name for name in old_filenames
        if (REPO_DIR / name).is_file() and name not in incoming_names
    ]
    new_archives = [REPO_DIR / p.name for p in incoming_packages]
    archives = old_archives + new_archives
    if not archives:
        raise RuntimeError("Repository contains no package archives")

    import subprocess
    db_archive = REPO_DIR / DB_NAME
    subprocess.run(
        ["repo-add", "--quiet", str(db_archive), *map(str, archives)],
        check=True,
    )

    # repo-add creates the conventional .db path as a symlink to .db.tar.gz.
    # The VPS repository is served from an rclone FUSE mount, where symlinks
    # are unreliable. Remove that symlink before copying so copy2 does not
    # resolve both paths to the same file and raise SameFileError.
    db_file = REPO_DIR / "foenui-repo.db"
    db_file.unlink(missing_ok=True)
    shutil.copy2(db_archive, db_file)
    print(f"Repository DB generated with {len(archives)} package archives.")


if __name__ == "__main__":
    main()
