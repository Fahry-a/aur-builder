#!/usr/bin/env python3
"""Select AUR package bases whose outputs are missing or outdated in the live repo."""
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

from package_sources import PackageEntry, fetch_pkgbuild, read_entries

ROOT = Path(__file__).resolve().parent.parent
LOCAL_PACKAGES_DIR = ROOT / "local-packages"
REPO_URL = os.environ.get("AUR_REPO_URL", "https://aur.foenui.net/x86_64").rstrip("/")
DB_NAME = "foenui-repo.db.tar.gz"
AUR_RPC = "https://aur.archlinux.org/rpc/v5/info"
USER_AGENT = "foenui-repo-builder/3"


def read_package_list() -> list[PackageEntry]:
    return read_entries(ROOT / "packages.txt")


def get_aur_bases(names: list[str]) -> dict[str, str]:
    bases: dict[str, str] = {}
    chunk_size = 100
    for start in range(0, len(names), chunk_size):
        chunk = names[start:start + chunk_size]
        query = urllib.parse.urlencode([("arg[]", name) for name in chunk])
        request = urllib.request.Request(
            f"{AUR_RPC}?{query}", headers={"User-Agent": USER_AGENT}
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


def parse_pkgbuild(pkgbuild: Path) -> tuple[str, list[str]]:
    """Fallback metadata parser when a local package has no .SRCINFO."""
    script = (
        'set -e; source ./PKGBUILD >/dev/null 2>&1; '
        'printf "epoch=%s\\npkgver=%s\\npkgrel=%s\\n" "${epoch:-0}" "${pkgver:-}" "${pkgrel:-}"; '
        'for name in "${pkgname[@]}"; do printf "pkgname=%s\\n" "$name"; done'
    )
    result = subprocess.run(
        ["bash", "-c", script],
        cwd=pkgbuild.parent,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return parse_srcinfo(result.stdout)


def discover_local_packages(skip: set[str] | None = None) -> tuple[dict[str, tuple[str, list[str]]], dict[str, str]]:
    """Return local package bases and a name/output -> base lookup."""
    local_bases: dict[str, tuple[str, list[str]]] = {}
    name_to_base: dict[str, str] = {}
    skip = skip or set()
    if not LOCAL_PACKAGES_DIR.is_dir():
        return local_bases, name_to_base

    for pkg_dir in sorted(LOCAL_PACKAGES_DIR.iterdir()):
        if not pkg_dir.is_dir() or pkg_dir.name.startswith(".") or pkg_dir.name in skip:
            continue
        srcinfo_path = pkg_dir / ".SRCINFO"
        pkgbuild_path = pkg_dir / "PKGBUILD"
        if srcinfo_path.is_file():
            version, output_names = parse_srcinfo(srcinfo_path.read_text(encoding="utf-8"))
        elif pkgbuild_path.is_file():
            version, output_names = parse_pkgbuild(pkgbuild_path)
        else:
            continue

        base = pkg_dir.name
        local_bases[base] = (version, output_names)
        name_to_base[base] = base
        for output in output_names:
            name_to_base.setdefault(output, base)

    return local_bases, name_to_base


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


def fetch_repo_packages() -> dict[str, tuple[str, str]]:
    """Return NAME -> (VERSION, FILENAME) from the published repository DB."""
    url = f"{REPO_URL}/{DB_NAME}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            archive = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            print("Repository DB not found yet; all configured packages need a build.")
            return {}
        raise

    packages: dict[str, tuple[str, str]] = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as db:
        for member in db.getmembers():
            if not member.isfile() or not member.name.endswith("/desc"):
                continue
            stream = db.extractfile(member)
            if stream is None:
                continue
            metadata = parse_desc(stream.read().decode("utf-8", errors="replace"))
            name = metadata.get("NAME")
            version = metadata.get("VERSION")
            filename = metadata.get("FILENAME")
            if name and version and filename:
                # Never allow a database entry to escape the repository directory.
                if Path(filename).name != filename:
                    raise RuntimeError(f"Unsafe package filename in repository DB: {filename}")
                packages[name] = (version, filename)
    return packages


def package_archive_exists(filename: str) -> bool:
    """Check the actual published archive, not just its repository DB entry."""
    url = f"{REPO_URL}/{urllib.parse.quote(filename, safe='')}"
    request = urllib.request.Request(
        url, method="HEAD", headers={"User-Agent": USER_AGENT}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return False
        # Some static servers do not implement HEAD. Retry with a small ranged GET.
        if exc.code not in {405, 501}:
            raise

    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Range": "bytes=0-0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status in {200, 206}
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return False
        raise


def check_package_base(
    base: str,
    version: str,
    output_names: list[str],
    live_packages: dict[str, tuple[str, str]],
    selected: list[str],
    target: str | None = None,
) -> None:
    outdated: list[str] = []
    missing_archives: list[str] = []
    for output in output_names:
        published = live_packages.get(output)
        if published is None or published[0] != version:
            outdated.append(output)
            continue
        filename = published[1]
        if not package_archive_exists(filename):
            missing_archives.append(filename)

    if outdated or missing_archives:
        reasons = []
        if outdated:
            reasons.append("missing/outdated DB entries: " + ", ".join(outdated))
        if missing_archives:
            reasons.append("missing archives: " + ", ".join(missing_archives))
        print(f"BUILD {base}: expected {version}; " + "; ".join(reasons))
        replay = target or base
        if replay not in selected:
            selected.append(replay)
    else:
        print(f"SKIP {base}: all package outputs and archives available at {version}")


def main() -> None:
    packages = read_package_list()
    remote_labels = {entry.name for entry in packages if entry.url}
    local_bases, local_name_to_base = discover_local_packages(remote_labels)
    if not packages and not local_bases:
        raise RuntimeError("packages.txt and local-packages/ are both empty")

    live_packages = fetch_repo_packages()
    remote_entries = [entry for entry in packages if entry.url]
    aur_entries = [entry for entry in packages
                   if not entry.url and entry.name not in local_name_to_base]
    aur_bases = get_aur_bases([entry.name for entry in aur_entries]) if aur_entries else {}

    work = ROOT / ".aur-check"
    work.mkdir(exist_ok=True)
    selected: list[str] = []
    seen_aur_bases: set[str] = set()
    try:
        for base, (version, output_names) in local_bases.items():
            check_package_base(base, version, output_names, live_packages, selected)

        for entry in remote_entries:
            pkgbuild = fetch_pkgbuild(entry.url, work / "remote" / entry.name)
            version, output_names = parse_pkgbuild(pkgbuild)
            check_package_base(entry.name, version, output_names, live_packages,
                               selected, target=entry.raw)

        for entry in aur_entries:
            base = aur_bases[entry.name]
            if base in seen_aur_bases:
                print(f"SKIP {entry.name}: package base {base} already checked")
                continue
            seen_aur_bases.add(base)
            srcinfo = fetch_srcinfo(base, work)
            version, output_names = parse_srcinfo(srcinfo)
            check_package_base(base, version, output_names, live_packages,
                               selected, target=entry.raw)
    finally:
        subprocess.run(["rm", "-rf", str(work)], check=False)

    labels = {entry.raw: entry.name for entry in packages}
    matrix = {"include": [{"package": target, "label": labels.get(target, target)}
                          for target in selected]}
    output = Path(os.environ["GITHUB_OUTPUT"])
    with output.open("a", encoding="utf-8") as handle:
        handle.write(f"matrix={json.dumps(matrix, separators=(',', ':'))}\n")
        handle.write(f"has_updates={'true' if selected else 'false'}\n")


if __name__ == "__main__":
    main()
