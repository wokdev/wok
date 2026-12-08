#!/usr/bin/env python3
"""Regenerate the `resource` blocks of the Homebrew formula from uv.lock.

Runtime dependencies come from `uv export`. Each sdist url and sha256 comes
from the PyPI JSON API, because Homebrew builds Python resources from sdists.
Dependencies that only apply to other platforms (environment markers) are
skipped.

Usage: update-formula-resources.py [--dry-run]
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORMULA = ROOT / "homebrew-wok" / "Formula" / "wok.rb"
PYPI = "https://pypi.org/pypi/{name}/{version}/json"


def locked_requirements() -> list[tuple[str, str]]:
    output = subprocess.run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-default-groups",
            "--no-emit-project",
            "--no-hashes",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    requirements: list[tuple[str, str]] = []
    for line in output.splitlines():
        if not line or line.startswith((" ", "#")) or ";" in line:
            continue
        name, version = line.split("==", 1)
        requirements.append((name, version))
    return sorted(requirements)


def sdist(name: str, version: str) -> tuple[str, str]:
    with urllib.request.urlopen(PYPI.format(name=name, version=version)) as response:
        data = json.load(response)
    for item in data["urls"]:
        if item["packagetype"] == "sdist":
            return item["url"], item["digests"]["sha256"]
    raise SystemExit(f"No sdist on PyPI for {name}=={version}")


def resource_block(name: str, url: str, sha256: str) -> str:
    return f'  resource "{name}" do\n    url "{url}"\n    sha256 "{sha256}"\n  end\n'


def main() -> None:
    dry_run = "--dry-run" in sys.argv[1:]
    blocks = [
        resource_block(name, *sdist(name, version))
        for name, version in locked_requirements()
    ]
    text = FORMULA.read_text()
    stripped, count = re.subn(
        r'  resource "[^"]+" do\n.*?\n  end\n\n', "", text, flags=re.DOTALL
    )
    marker = "  def install\n"
    if marker not in stripped:
        raise SystemExit("Could not find `def install` in the formula")
    updated = stripped.replace(marker, "\n".join(blocks) + "\n" + marker, 1)
    print(f"Replacing {count} resources with {len(blocks)}")
    if dry_run:
        print("DRY RUN: formula not modified")
        return
    FORMULA.write_text(updated)


if __name__ == "__main__":
    main()
