#!/usr/bin/env python3
"""Offline license/SBOM sanity check: declared deps, license file, and per-file imports stay stdlib-only."""

import ast
import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # same API, installed by the dev extra on Python 3.10
    import tomli as tomllib

ROOT = Path(__file__).resolve().parent.parent
STDLIB = set(sys.stdlib_module_names)
# Optional extras: allowed ONLY in these files, which must import them lazily.
SERVER_EXTRA = {"fastapi", "pydantic", "uvicorn"}
OPTIONAL = {
    "src/agent_memory/integrations/hf_embeddings.py": {"torch", "sentence_transformers"},
    "src/agent_memory/indexing/vectors.py": {"numpy"},
}


def main() -> int:
    problems = []
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    if meta.get("dependencies"):
        problems.append(f"runtime dependencies declared: {meta['dependencies']} (core must stay dependency-free)")
    if "MIT" not in (ROOT / "LICENSE").read_text():
        problems.append("LICENSE is not MIT")
    if meta["license"]["text"] != "MIT":
        problems.append("pyproject license is not MIT")
    third_party = {}
    for py in (ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(py.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            for n in names:
                if n in OPTIONAL.get(str(py.relative_to(ROOT)), set()) and node.col_offset > 0:
                    continue
                # the server package is an optional extra that the core never imports
                if py.relative_to(ROOT).parts[:3] == ("src", "agent_memory", "server") and n in SERVER_EXTRA:
                    continue
                if n not in STDLIB and n != "agent_memory":
                    third_party.setdefault(n, set()).add(str(py.relative_to(ROOT)))
    for n, files in sorted(third_party.items()):
        problems.append(f"non-stdlib import {n!r} in {sorted(files)}")
    sbom = {"package": meta["name"], "version": meta["version"], "license": "MIT",
            "runtime_dependencies": meta.get("dependencies", []), "non_stdlib_imports": sorted(third_party)}
    print("SBOM:", sbom)
    for p in problems:
        print("PROBLEM:", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
