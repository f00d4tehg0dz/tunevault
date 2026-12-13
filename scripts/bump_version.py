"""Bump the version in tunevault/__init__.py.

    python scripts/bump_version.py patch|minor|major|X.Y.Z

Prints the new version. The release workflow uses this, but it works locally too.
"""

import re
import sys
from pathlib import Path

INIT = Path(__file__).resolve().parent.parent / "tunevault" / "__init__.py"
PATTERN = re.compile(r'__version__ = "(\d+)\.(\d+)\.(\d+)"')


def bump(current: tuple[int, int, int], how: str) -> str:
    major, minor, patch = current
    if how == "major":
        return f"{major + 1}.0.0"
    if how == "minor":
        return f"{major}.{minor + 1}.0"
    if how == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if re.fullmatch(r"\d+\.\d+\.\d+", how):
        return how
    raise SystemExit(f"expected patch, minor, major or X.Y.Z, got {how!r}")


def main() -> None:
    how = sys.argv[1] if len(sys.argv) > 1 else "patch"
    text = INIT.read_text(encoding="utf-8")
    m = PATTERN.search(text)
    if not m:
        raise SystemExit(f"no __version__ found in {INIT}")
    new = bump(tuple(int(x) for x in m.groups()), how)
    INIT.write_text(PATTERN.sub(f'__version__ = "{new}"', text, count=1), encoding="utf-8")
    print(new)


if __name__ == "__main__":
    main()
