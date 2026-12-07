#!/usr/bin/env python3
"""Parse packages.txt entries and fetch PKGBUILDs hosted outside the AUR."""
from __future__ import annotations

import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

USER_AGENT = "foenui-repo-builder/4"
NAME_RE = re.compile(r"[A-Za-z0-9@._+-]+")
ENTRY_RE = re.compile(r"^([A-Za-z0-9@._+-]+)\s*\((https?://[^)]+)\)$")
GITHUB_REF_RE = re.compile(r"^/([^/]+)/([^/]+)/(?:tree|blob)/([^/]+)/(.+)$")
ALLOWED_HOSTS = {"github.com", "raw.githubusercontent.com"}


@dataclass(frozen=True)
class PackageEntry:
    name: str
    url: str | None
    raw: str


def normalize_pkgbuild_url(url: str) -> str:
    """Turn a GitHub tree/blob or raw URL into a raw PKGBUILD URL."""
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise RuntimeError(f"URL PKGBUILD tidak didukung: {url}")

    path = parts.path.rstrip("/")
    netloc = parts.netloc
    if parts.hostname == "raw.githubusercontent.com":
        if len([s for s in path.split("/") if s]) < 4 or not path.endswith("/PKGBUILD"):
            raise RuntimeError(f"URL raw bukan file PKGBUILD: {url}")
    else:
        match = GITHUB_REF_RE.fullmatch(path)
        if not match:
            raise RuntimeError(f"URL GitHub bukan path tree/blob: {url}")
        owner, repo, ref, subpath = match.groups()
        subpath = subpath.rstrip("/")
        if subpath.endswith("/PKGBUILD"):
            subpath = subpath[: -len("/PKGBUILD")].rstrip("/")
        path = f"/{owner}/{repo}/{ref}/{subpath}/PKGBUILD"
        netloc = "raw.githubusercontent.com"

    return urllib.parse.urlunsplit(("https", netloc, path, "", ""))


def read_entries(path: Path) -> list[PackageEntry]:
    """Read packages.txt; 'name (url)' entries override plain AUR names."""
    entries: list[PackageEntry] = []
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.split("#", 1)[0].strip()
        if not value:
            continue
        match = ENTRY_RE.fullmatch(value)
        if match:
            name, url = match.groups()
            entry = PackageEntry(name, normalize_pkgbuild_url(url), value)
        elif NAME_RE.fullmatch(value):
            entry = PackageEntry(value, None, value)
        else:
            raise RuntimeError(f"Entri packages.txt tidak valid: {value}")
        if entry.name in seen:
            continue
        seen.add(entry.name)
        entries.append(entry)
    return entries


def fetch_pkgbuild(url: str, dest: Path) -> Path:
    """Download a PKGBUILD into dest and return its path."""
    dest.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = response.read()
    if not payload.strip():
        raise RuntimeError(f"PKGBUILD kosong: {url}")
    target = dest / "PKGBUILD"
    target.write_bytes(payload)
    return target
