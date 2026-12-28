"""Print the dependencies pyproject.toml declares, one per line.

The API image installs these in a layer of their own, before it copies the
source, so a change to the code or the README reuses that layer instead of
reinstalling every library. Built the other way round, every deploy spent
about twenty minutes of the production host's CPU reinstalling them.

Usage: python deps_from_pyproject.py pyproject.toml "[extras]"
"""

from __future__ import annotations

import sys
import tomllib


def dependencies(path: str, extras: str = "") -> list[str]:
    with open(path, "rb") as f:
        project = tomllib.load(f)["project"]
    deps = list(project.get("dependencies", []))
    groups = project.get("optional-dependencies", {})
    for name in extras.strip().strip("[]").split(","):
        name = name.strip()
        if name:
            deps += groups[name]  # an unknown extra fails the build, as pip would
    return deps


if __name__ == "__main__":
    print("\n".join(dependencies(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")))
