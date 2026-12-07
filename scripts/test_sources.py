#!/usr/bin/env python3
"""Self-checks for packages.txt entry parsing and version metadata."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_updates import parse_pkgbuild
from package_sources import normalize_pkgbuild_url, read_entries

RAW = "https://raw.githubusercontent.com/Fahry-a/pacman-odm/refs/heads/master/packaging/pacodm/PKGBUILD"
TREE = "https://github.com/Fahry-a/pacman-odm/tree/master/packaging/pacodm"


class EntryTests(unittest.TestCase):
    def test_tree_and_raw_normalize_to_same_url(self):
        expected = "https://raw.githubusercontent.com/Fahry-a/pacman-odm/master/packaging/pacodm/PKGBUILD"
        self.assertEqual(normalize_pkgbuild_url(TREE), expected)
        self.assertEqual(normalize_pkgbuild_url(RAW),
                         "https://raw.githubusercontent.com/Fahry-a/pacman-odm/refs/heads/master/packaging/pacodm/PKGBUILD")

    def test_blob_url_normalizes_to_pkgbuild(self):
        url = "https://github.com/Fahry-a/ODM/blob/main/packaging/PKGBUILD"
        self.assertEqual(normalize_pkgbuild_url(url),
                         "https://raw.githubusercontent.com/Fahry-a/ODM/main/packaging/PKGBUILD")

    def test_rejects_unsupported_url(self):
        with self.assertRaises(RuntimeError):
            normalize_pkgbuild_url("file:///etc/passwd")
        with self.assertRaises(RuntimeError):
            normalize_pkgbuild_url("https://example.com/PKGBUILD")

    def test_read_entries_keeps_order_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "packages.txt"
            path.write_text("\n".join([
                "# comment", "waywallen", f"pacodm ({TREE})", "waywallen", "",
            ]), encoding="utf-8")
            entries = read_entries(path)
        self.assertEqual([entry.name for entry in entries], ["waywallen", "pacodm"])
        self.assertIsNone(entries[0].url)
        self.assertIsNotNone(entries[1].url)
        self.assertEqual(entries[1].raw, f"pacodm ({TREE})")

    def test_epoch_is_part_of_version(self):
        with tempfile.TemporaryDirectory() as temp:
            pkgbuild = Path(temp) / "PKGBUILD"
            pkgbuild.write_text(
                "pkgname=pacodm\npkgver=1.0.0\npkgrel=1\nepoch=2\n", encoding="utf-8"
            )
            version, names = parse_pkgbuild(pkgbuild)
        self.assertEqual(version, "2:1.0.0-1")
        self.assertEqual(names, ["pacodm"])


if __name__ == "__main__":
    unittest.main()
