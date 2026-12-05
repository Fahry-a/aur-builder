#!/usr/bin/env python3
"""Resolve official and AUR dependencies, building AUR bases before dependants."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_ROOT = Path("/tmp/foenui-repo-build")
REPO_DIR = ROOT / "repo" / "x86_64"
BUILDER = "builder"
AUR_RPC = "https://aur.archlinux.org/rpc/v5/search/"
BUILT: set[str] = set()
BUILDING: list[str] = []


def log(message: str) -> None:
    print(f"[resolver] {message}", flush=True)


def run(args: list[str], *, check: bool = True, capture: bool = False):
    return subprocess.run(
        args, check=check, text=True,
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


def build_aur(dep: str) -> None:
    info = aur_search(dep)
    base = info.get("PackageBase") or info["Name"]
    if base in BUILT:
        if not satisfied(dep):
            raise RuntimeError(f"AUR package {base} sudah dibangun tetapi '{dep}' belum terpenuhi")
        return
    if base in BUILDING:
        chain = " -> ".join(BUILDING + [base])
        raise RuntimeError(f"Siklus dependensi AUR terdeteksi: {chain}")

    BUILDING.append(base)
    try:
        source = BUILD_ROOT / base
        if source.exists():
            run(["rm", "-rf", str(source)])
        log(f"Clone AUR package base: {base}")
        run(["git", "clone", "--depth", "1", f"https://aur.archlinux.org/{base}.git", str(source)])
        deps, package_names = srcinfo_metadata(source / ".SRCINFO")
        for child in deps:
            child_name = dependency_name(child)
            if child_name in package_names:
                log(f"Skip sibling package dependency: {child} (provided by AUR base {base})")
                continue
            if satisfied(child):
                continue
            if install_official(child):
                continue
            build_aur(child)
            if not satisfied(child):
                raise RuntimeError(f"Setelah build dependency, '{child}' masih belum terpenuhi")

        log(f"Build AUR: {base}")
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
    package_list = ROOT / "packages.txt"
    names = []
    for line in package_list.read_text(encoding="utf-8").splitlines():
        value = line.split("#", 1)[0].strip()
        if value:
            if not re.fullmatch(r"[A-Za-z0-9@._+-]+", value):
                raise RuntimeError(f"Nama package tidak valid: {value}")
            names.append(value)
    names = list(dict.fromkeys(names))
    if not names:
        raise RuntimeError("packages.txt kosong")

    for name in names:
        log(f"Resolve target: {name}")
        if satisfied(name):
            log(f"{name} sudah terpasang; tetap memastikan package AUR tersedia untuk repo")
        build_aur(name)

    log(f"Selesai. AUR package base dibangun: {', '.join(sorted(BUILT))}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
