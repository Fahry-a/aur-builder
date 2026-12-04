#!/usr/bin/env python3
"""Select AUR package bases whose .SRCINFO versions differ from the live repo DB."""
from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_URL = os.environ.get("AUR_REPO_URL", "https://aur.foenui.net/x86_64").rstrip("/")
DB_NAME = "foenui-repo.db.tar.gz"
AUR_RPC = "https://aur.archlinux.org/rpc/v5/info"


def read_package_list() -> list[str]:
    names = []
    for raw in (ROOT / "packages.txt").read_text(encoding="utf-8").splitlines():
        name = raw.split("#", 1)[0].strip()
        if name:
            if not all(c.isalnum() or c in "@._+-" for c in name):
                raise RuntimeError(f"Invalid package name: {name}")
            names.append(name)
    return list(dict.fromkeys(names))


def get_aur_bases(names: list[str]) -> dict[str, str]:
    bases: dict[str, str] = {}
    chunk_size = 100
    for start in range(0, len(names), chunk_size):
        chunk = names[start:start + chunk_size]
        query = urllib.parse.urlencode([("arg[]", name) for name in chunk])
        request = urllib.request.Request(
            f"{AUR_RPC}?{query}", headers={"User-Agent": "foenui-repo-builder/3"}
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
        for item in payload.get("results", []):
            pkg_name = item.get("Name")
            if pkg_name:
                bases[pkg_name] = item.get("PackageBase") or pkg_name
    for name in names:
        if name not in bases:
            raise RuntimeError(f"AUR package not found: {name}")
    return bases


def fetch_srcinfo(base: str, work: Path) -> str:
    target = work / base
    subprocess.run(
        ["git", "clone", "--depth", "1", f"https://aur.archlinux.org/{base}.git", str(target)],
        check=True,
    )
    path = target / ".SRCINFO"
    if not path.is_file():
        raise RuntimeError(f".SRCINFO missing for AUR package base {base}")
    return path.read_text(encoding="utf-8")


def parse_srcinfo(content: str) -> tuple[str, list[str]]:
    values: dict[str, str] = {}
    names: list[str] = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key == "pkgname":
            names.append(value)
        elif key in {"epoch", "pkgver", "pkgrel"} and key not in values:
            values[key] = value
    missing = {"pkgver", "pkgrel"} - values.keys()
    if missing or not names:
        raise RuntimeError(f"Invalid .SRCINFO: missing {sorted(missing)} or pkgname")
    epoch = values.get("epoch", "0")
    version = f"{values['pkgver']}-{values['pkgrel']}"
    if epoch not in {"", "0"}:
        version = f"{epoch}:{version}"
    return version, list(dict.fromkeys(names))


def parse_desc(content: str) -> dict[str, str]:
    lines = content.splitlines()
    result: dict[str, str] = {}
    i = 0
    while i < len(lines):
        key = lines[i]
        if key.startswith("%") and key.endswith("%") and i + 1 < len(lines):
            result[key.strip("%")] = lines[i + 1].strip()
            i += 2
        else:
            i += 1
    return result


def fetch_repo_versions() -> dict[str, str]:
    url = f"{REPO_URL}/{DB_NAME}"
    request = urllib.request.Request(url, headers={"User-Agent": "foenui-repo-builder/3"})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            archive = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            print("Repository DB not found yet; all configured packages need a build.")
            return {}
        raise
    versions: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as db:
        for member in db.getmembers():
            if not member.isfile() or not member.name.endswith("/desc"):
                continue
            stream = db.extractfile(member)
            if stream is None:
                continue
            metadata = parse_desc(stream.read().decode("utf-8", errors="replace"))
            if metadata.get("NAME") and metadata.get("VERSION"):
                versions[metadata["NAME"]] = metadata["VERSION"]
    return versions


def main() -> None:
    packages = read_package_list()
    if not packages:
        raise RuntimeError("packages.txt is empty")
    live_versions = fetch_repo_versions()
    aur_bases = get_aur_bases(packages)
    work = ROOT / ".aur-check"
    work.mkdir(exist_ok=True)
    selected: list[str] = []
    seen_bases: set[str] = set()
    try:
        for name in packages:
            base = aur_bases[name]
            if base in seen_bases:
                print(f"SKIP {name}: package base {base} already checked")
                continue
            seen_bases.add(base)
            srcinfo = fetch_srcinfo(base, work)
            version, output_names = parse_srcinfo(srcinfo)
            mismatches = [
                output for output in output_names
                if live_versions.get(output) != version
            ]
            if mismatches:
                print(
                    f"BUILD {base}: expected {version}; missing/outdated: "
                    + ", ".join(mismatches)
                )
                if base not in selected:
                    selected.append(base)
            else:
                print(f"SKIP {base}: all package outputs already at {version}")
    finally:
        subprocess.run(["rm", "-rf", str(work)], check=False)

    matrix = {"include": [{"package": name} for name in selected]}
    output = Path(os.environ["GITHUB_OUTPUT"])
    with output.open("a", encoding="utf-8") as handle:
        handle.write(f"matrix={json.dumps(matrix, separators=(',', ':'))}\n")
        handle.write(f"has_updates={'true' if selected else 'false'}\n")


if __name__ == "__main__":
    main()
