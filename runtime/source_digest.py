"""SHA-256 over exactly the source files a runtime image is built from
(runtime/images/Dockerfile COPY lines), so a report can name the source
behind an image: `docker image inspect -f '{{index .Config.Labels "ph.source_sha256"}}'`.

    python3 runtime/source_digest.py            -> digest
    python3 runtime/source_digest.py --list     -> digest per file
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ["runtime/requirements-runtime.txt", "runtime/engines.lock", "runtime/images/Dockerfile",
          "runtime/images/entrypoint.sh", "backend/pyproject.toml", "backend/profilehub"]


def files() -> list[Path]:
    out = []
    for rel in INPUTS:
        p = ROOT / rel
        if p.is_dir():
            out += [f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc"
                    and f.name != ".DS_Store"]
        else:
            out.append(p)
    return sorted(out)


def digest(listing: bool = False) -> str:
    h = hashlib.sha256()
    for f in files():
        rel = f.relative_to(ROOT).as_posix()
        fh = hashlib.sha256(f.read_bytes()).hexdigest()
        if listing:
            print(fh, rel)
        h.update(f"{rel}\0{fh}\n".encode())
    return h.hexdigest()


if __name__ == "__main__":
    print(digest("--list" in sys.argv))
