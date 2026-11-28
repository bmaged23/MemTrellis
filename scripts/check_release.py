#!/usr/bin/env python3
"""Release guard: the tag must match the package version everywhere.

Usage:  python scripts/check_release.py [vX.Y.Z [all existing tags...]]
Prints `version=...`, `prerelease=true|false` and `latest=true|false` (for GITHUB_OUTPUT). Without a tag, only the
versions are compared.
"""

import re
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent


def package_versions(root: Path = ROOT) -> List[str]:
    """The version in pyproject.toml and the one in the package (read as text: works on every Python)."""
    found = []
    for path, pattern in (("pyproject.toml", r'(?m)^version = "([^"]+)"'),
                          ("src/agent_memory/__init__.py", r'(?m)^__version__ = "([^"]+)"')):
        match = re.search(pattern, (root / path).read_text(encoding="utf-8"))
        if not match:
            raise SystemExit(f"no version found in {path}")
        found.append(match.group(1))
    return found


def is_prerelease(version: str) -> bool:
    """Everything below 1.0, and dev / alpha / beta / release-candidate versions."""
    return version.startswith("0.") or bool(re.search(r"(dev|a|b|rc)\d*", version))


def moves_latest(version: str, tags: List[str]) -> bool:
    """
    Whether the image tag `latest` should point at this version: only plain X.Y.Z versions that are at least as high
    as every plain vX.Y.Z tag, so dev builds and fixes to older lines never move `latest` backwards.
    """
    plain = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
    mine = plain.fullmatch(version)
    if not mine:
        return False
    others = [m for m in map(plain.fullmatch, tags) if m]
    return all(tuple(map(int, mine.groups())) >= tuple(map(int, m.groups())) for m in others)


def check(tag: Optional[str], root: Path = ROOT) -> str:
    declared, packaged = package_versions(root)
    if declared != packaged:
        raise SystemExit(f"version mismatch: pyproject.toml has {declared}, agent_memory has {packaged}")
    if tag and tag != f"v{declared}":
        raise SystemExit(f"tag {tag} does not match the package version: expected v{declared}")
    return declared


def main(argv: List[str]) -> int:
    version = check(argv[0] if argv else None)
    print(f"version={version}")
    print(f"prerelease={str(is_prerelease(version)).lower()}")
    print(f"latest={str(moves_latest(version, argv[1:])).lower()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
