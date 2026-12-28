"""L1B: Ignore rules (including .gitignore), project root markers, and OS inode helper."""

from __future__ import annotations

import fnmatch
import hashlib
import os
from pathlib import Path


def normalize_path(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve())


def make_dir_id(path: str) -> str:
    norm = normalize_path(path).lower()
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]
    return f"dir:{digest}"


def get_dir_inode(path: Path) -> str | None:
    try:
        st = os.stat(path)
        if st.st_ino:
            return f"{st.st_dev}:{st.st_ino}"
    except OSError:
        return None
    return None


def load_local_ignore_patterns(directory: Path) -> list[str]:
    """Parse directory-local .gitignore / .dshignore patterns for directory filtering."""
    patterns: list[str] = []
    for filename in (".gitignore", ".dshignore"):
        ignore_file = directory / filename
        if not ignore_file.is_file():
            continue
        try:
            for raw_line in ignore_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or line.startswith("!"):
                    continue
                patterns.append(line.rstrip("/"))
        except OSError:
            continue
    return patterns


def should_ignore_name(name: str, ignore_patterns: list[str]) -> bool:
    for pattern in ignore_patterns:
        clean = pattern.rstrip("/")
        if "/" in clean:
            continue
        if fnmatch.fnmatch(name, clean):
            return True
    return False


def should_ignore_path(path: Path, root: Path, ignore_patterns: list[str]) -> bool:
    try:
        rel = path.resolve().relative_to(root.resolve())
        rel_str = rel.as_posix()
        rel_parts = rel.parts
    except ValueError:
        rel_str = path.as_posix()
        rel_parts = path.parts

    for part in rel_parts:
        if should_ignore_name(part, ignore_patterns):
            return True
    for pattern in ignore_patterns:
        clean = pattern.rstrip("/")
        if "/" in clean and fnmatch.fnmatch(rel_str, clean):
            return True
    return False


def detect_project_markers(directory: Path, project_markers: list[str]) -> list[str]:
    found: list[str] = []
    try:
        names = {p.name for p in directory.iterdir()}
    except OSError:
        return found
    for marker in project_markers:
        if marker in names:
            found.append(marker)
    return found
