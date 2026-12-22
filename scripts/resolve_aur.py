#!/usr/bin/env python3
"""Resolve official and AUR dependencies, building AUR bases before dependants."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from package_sources import fetch_pkgbuild, read_entries

ROOT = Path(__file__).resolve().parent.parent
LOCAL_PACKAGES_DIR = ROOT / "local-packages"
BUILD_ROOT = Path("/tmp/foenui-repo-build")
REPO_DIR = ROOT / "repo" / "x86_64"
BUILDER = "builder"
AUR_RPC = "https://aur.archlinux.org/rpc/v5/search/"
AUR_INFO = "https://aur.archlinux.org/rpc/v5/info/"
CONSTRAINT_RE = re.compile(r"^([<>]=?|=)?(.+)$")
BUILT: set[str] = set()
BUILDING: list[str] = []
AUR_LATEST: dict[str, str | None] = {}


def log(message: str) -> None:
    print(f"[resolver] {message}", flush=True)


def run(args: list[str], *, check: bool = True, capture: bool = False, cwd: Path | None = None):
    return subprocess.run(
        args, check=check, text=True, cwd=cwd,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def dependency_name(dep: str) -> str:
    # Arch dependency relation: name, name>=version, name<version, etc.
    match = re.match(r"^([A-Za-z0-9@._+-]+)", dep.strip())
    if not match:
        raise RuntimeError(f"Format dependency tidak dikenali: {dep}")
    return match.group(1)


def satisfied(dep: str) -> bool:
    return run(["pacman", "-T", dep], check=False, capture=True).returncode == 0


def satisfies_version(version: str, constraint: str) -> bool:
    required = constraint.strip()[len(dependency_name(constraint)):].strip()
    if not required:
        return True
    match = CONSTRAINT_RE.fullmatch(required)
    if not match:
        raise RuntimeError(f"Format constraint tidak dikenali: {constraint}")
    operator, target = match.groups()
    comparison = int(run(["vercmp", version, target], check=True, capture=True).stdout.strip())
    if operator in {None, "="}:
        return comparison == 0
    if operator == ">=":
        return comparison >= 0
    if operator == ">":
        return comparison > 0
    if operator == "<=":
        return comparison <= 0
    return comparison < 0


def repo_version(name: str) -> str | None:
    installed = run(["pacman", "-Q", name], check=False, capture=True)
    if installed.returncode == 0:
        fields = installed.stdout.strip().split()
        if len(fields) >= 2:
            return fields[1]
    synced = run(["pacman", "-Si", name], check=False, capture=True)
    if synced.returncode == 0:
        for line in synced.stdout.splitlines():
            if line.startswith("Version"):
                return line.split(":", 1)[1].strip()
    return None


def aur_latest_base(dep: str) -> str | None:
    """Prefer an exact-name AUR package when it is newer than pacman's candidate."""
    name = dependency_name(dep)
    if dep not in AUR_LATEST:
        request = urllib.request.Request(
            AUR_INFO + urllib.parse.quote(name),
            headers={"User-Agent": "foenui-repo-builder/3"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.load(response)
        except urllib.error.URLError:
            AUR_LATEST[dep] = None
            return None
        if payload.get("type") != "multiinfo":
            raise RuntimeError(f"Respons AUR RPC tidak valid untuk {dep}")
        exact = next((item for item in payload.get("results", [])
                      if item.get("Name") == name), None)
        base = None
        if exact is not None and satisfies_version(exact["Version"], dep):
            candidate = repo_version(name)
            if candidate is None or run(
                ["vercmp", exact["Version"], candidate], check=True, capture=True
            ).stdout.strip() == "1":
                base = exact.get("PackageBase") or exact["Name"]
        AUR_LATEST[dep] = base
    return AUR_LATEST[dep]


def install_official(dep: str) -> bool:
    name = dependency_name(dep)
    log(f"Mencoba repository resmi: {dep}")
    result = run(["pacman", "-S", "--needed", "--noconfirm", name], check=False)
    return result.returncode == 0 and satisfied(dep)


def srcinfo_metadata(srcinfo: Path) -> tuple[list[str], set[str]]:
    """Return dependencies and package names produced by this PKGBUILD.

    A split AUR package can declare dependencies between sibling outputs.
    Those dependencies are satisfied by the same makepkg invocation and
    must not be sent back through the recursive AUR resolver.
    """
    if not srcinfo.is_file():
        raise RuntimeError(f".SRCINFO tidak ditemukan: {srcinfo}")
    deps: list[str] = []
    package_names: set[str] = set()
    for raw in srcinfo.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if "=" not in line or line.startswith("#"):
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key == "pkgname" and value:
            package_names.add(value)
        elif key in {"depends", "makedepends", "checkdepends",
                     "depends_x86_64", "makedepends_x86_64", "checkdepends_x86_64"}:
            if value:
                deps.append(value)
    return list(dict.fromkeys(deps)), package_names


def aur_search(dep: str) -> dict:
    name = dependency_name(dep)
    url = AUR_RPC + urllib.parse.quote(name) + "?by=name-desc"
    request = urllib.request.Request(url, headers={"User-Agent": "foenui-repo-builder/3"})
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.load(response)
    if payload.get("type") != "search":
        raise RuntimeError(f"Respons AUR RPC tidak valid untuk {dep}")
    results = payload.get("results", [])
    exact = [item for item in results if item.get("Name") == name]
    if exact:
        return exact[0]

    # Support dependencies provided by a differently named AUR package.
    for item in results:
        for provided in item.get("Provides", []):
            if dependency_name(provided) == name:
                return item
    raise RuntimeError(
        f"Dependensi '{dep}' tidak ditemukan di repo resmi maupun AUR. "
        "Jika ini virtual package, tambahkan provider yang benar secara eksplisit."
    )


def local_package_keys(pkg_dir: Path) -> set[str]:
    """Return folder name, pkgbase, pkgname, and provides keys for a local package."""
    keys: set[str] = {pkg_dir.name}
    srcinfo = pkg_dir / ".SRCINFO"
    if srcinfo.is_file():
        lines = srcinfo.read_text(encoding="utf-8").splitlines()
    else:
        script = (
            'set -e; source ./PKGBUILD >/dev/null 2>&1; '
            'printf "pkgbase=%s\\n" "${pkgbase:-}"; '
            'for name in "${pkgname[@]}"; do printf "pkgname=%s\\n" "$name"; done; '
            'for prov in "${provides[@]}"; do printf "provides=%s\\n" "$prov"; done'
        )
        lines = run(["bash", "-c", script], capture=True, cwd=pkg_dir).stdout.splitlines()

    for raw in lines:
        line = raw.strip()
        if "=" not in line or line.startswith("#"):
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if not value:
            continue
        if key in {"pkgbase", "pkgname"}:
            keys.add(value)
        elif key == "provides":
            keys.add(dependency_name(value))
    return keys


def discover_local_packages() -> dict[str, Path]:
    """Map local package names/provides to their directory under local-packages/."""
    mapping: dict[str, Path] = {}
    if not LOCAL_PACKAGES_DIR.is_dir():
        return mapping
    for pkg_dir in sorted(LOCAL_PACKAGES_DIR.iterdir()):
        if not pkg_dir.is_dir() or pkg_dir.name.startswith("."):
            continue
        if not (pkg_dir / "PKGBUILD").is_file() and not (pkg_dir / ".SRCINFO").is_file():
            continue
        for key in local_package_keys(pkg_dir):
            mapping.setdefault(key, pkg_dir)
    return mapping


def discover_remote_packages(entries) -> dict[str, Path]:
    """Stage remote PKGBUILDs so they use the same build path as local packages."""
    staging = BUILD_ROOT / ".remote-sources"
    mapping: dict[str, Path] = {}
    for entry in entries:
        if not entry.url:
            continue
        pkg_dir = staging / entry.name
        if pkg_dir.exists():
            run(["rm", "-rf", str(pkg_dir)])
        fetch_pkgbuild(entry.url, pkg_dir)
        for key in local_package_keys(pkg_dir):
            mapping.setdefault(key, pkg_dir)
    return mapping


def build_aur(dep: str, local_packages: dict[str, Path] | None = None) -> None:
    if local_packages is None:
        local_packages = discover_local_packages()
    dep_key = dependency_name(dep)
    local_dir = local_packages.get(dep) or local_packages.get(dep_key)

    if local_dir is not None:
        base = local_dir.name
    elif aur_latest_base(dep) is not None:
        base = aur_latest_base(dep)
    else:
        info = aur_search(dep)
        base = info.get("PackageBase") or info["Name"]

    if base in BUILT:
        if not satisfied(dep):
            raise RuntimeError(f"Package {base} sudah dibangun tetapi '{dep}' belum terpenuhi")
        return
    if base in BUILDING:
        chain = " -> ".join(BUILDING + [base])
        raise RuntimeError(f"Siklus dependensi terdeteksi: {chain}")

    BUILDING.append(base)
    try:
        source = BUILD_ROOT / base
        if source.exists():
            run(["rm", "-rf", str(source)])

        if local_dir is not None:
            log(f"Copy local package base: {base}")
            shutil.copytree(local_dir, source)
            run(["chown", "-R", f"{BUILDER}:{BUILDER}", str(source)])
            if not (source / ".SRCINFO").is_file():
                srcinfo_cmd = f"cd {shlex.quote(str(source))} && makepkg --printsrcinfo > .SRCINFO"
                run(["runuser", "-u", BUILDER, "--", "bash", "-lc", srcinfo_cmd])
        else:
            log(f"Clone AUR package base: {base}")
            run(["git", "clone", "--depth", "1", f"https://aur.archlinux.org/{base}.git", str(source)])

        deps, package_names = srcinfo_metadata(source / ".SRCINFO")
        for child in deps:
            child_name = dependency_name(child)
            if child_name in package_names:
                log(f"Skip sibling package dependency: {child} (provided by base {base})")
                continue
            prefer_aur = child_name not in local_packages and aur_latest_base(child) is not None
            if not prefer_aur and (satisfied(child) or install_official(child)):
                continue
            build_aur(child, local_packages)
            if not satisfied(child):
                raise RuntimeError(f"Setelah build dependency, '{child}' masih belum terpenuhi")

        log(f"Build package: {base}")
        run(["chown", "-R", f"{BUILDER}:{BUILDER}", str(source)])
        command = f"cd {shlex.quote(str(source))} && makepkg --syncdeps --cleanbuild --noconfirm"
        run(["runuser", "-u", BUILDER, "--", "bash", "-lc", command])

        list_command = (f"cd {shlex.quote(str(source))} && makepkg --packagelist "
                        "| while IFS= read -r f; do realpath \"$f\"; done")
        result = run(["runuser", "-u", BUILDER, "--", "bash", "-lc", list_command],
                     capture=True)
        artifacts = [Path(line.strip()) for line in result.stdout.splitlines() if line.strip()]
        artifacts = [Path(os.path.realpath(path)) for path in artifacts]
        artifacts = [path for path in artifacts if path.is_file()]
        if not artifacts:
            raise RuntimeError(f"Build {base} tidak menghasilkan package archive")

        for artifact in artifacts:
            target = REPO_DIR / artifact.name
            if artifact.resolve() != target.resolve():
                run(["install", "-m", "0644", str(artifact), str(target)])

        log(f"Install output AUR: {base}")
        run(["pacman", "-U", "--noconfirm", "--needed", *[str(p) for p in artifacts]])
        BUILT.add(base)
    finally:
        BUILDING.pop()


def main() -> int:
    entries = read_entries(ROOT / "packages.txt")
    if not entries:
        raise RuntimeError("packages.txt kosong")

    local_packages = discover_local_packages()
    local_packages.update(discover_remote_packages(entries))
    for entry in entries:
        name = entry.name
        log(f"Resolve target: {name}")
        if satisfied(name):
            log(f"{name} sudah terpasang; tetap memastikan package tersedia untuk repo")
        build_aur(name, local_packages)

    log(f"Selesai. AUR package base dibangun: {', '.join(sorted(BUILT))}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
