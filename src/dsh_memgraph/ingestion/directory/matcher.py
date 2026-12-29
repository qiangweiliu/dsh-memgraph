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


_CODE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".jsx",
        ".cpp",
        ".cc",
        ".cxx",
        ".c",
        ".h",
        ".hpp",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".cs",
        ".rb",
        ".php",
        ".swift",
        ".ps1",
        ".sh",
        ".bat",
        ".cmd",
    }
)

_DOC_AND_ARTIFACT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md",
        ".txt",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".reg",
        ".sql",
        ".dshpreset",
    }
)

_SKIP_SAMPLE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".log",
        ".tmp",
        ".bak",
        ".swp",
        ".pyc",
        ".pyo",
        ".o",
        ".obj",
        ".pdb",
        ".ilk",
        ".zstd",
        ".zst",
        ".sqlite3",
        ".sqlite3-wal",
        ".sqlite3-shm",
        ".lock",
    }
)


def detect_project_markers(
    directory: Path,
    project_markers: list[str],
    *,
    allow_lightweight_heuristic: bool = True,
) -> list[str]:
    found: list[str] = []
    try:
        entries = list(directory.iterdir())
    except OSError:
        return found
    names = {p.name for p in entries}
    for marker in project_markers:
        if any(ch in marker for ch in ("*", "?")):
            matches = sorted(n for n in names if fnmatch.fnmatch(n, marker))
            if matches:
                found.append(matches[0])
        elif marker in names:
            found.append(marker)

    if not found and allow_lightweight_heuristic:
        file_names = [p.name for p in entries if p.is_file()]
        has_readme = any(n.lower() in {"readme.md", "readme.txt", "readme.rst"} for n in file_names)
        has_code = any(Path(n).suffix.lower() in _CODE_EXTENSIONS for n in file_names)
        if has_readme and has_code:
            found.append("readme+code")
    return found


def collect_notable_files(
    directory: Path,
    ignore_patterns: list[str],
    *,
    limit: int = 16,
) -> list[str]:
    """Collect a compact, prioritized list of notable direct filenames inside a directory."""
    try:
        entries = [p for p in directory.iterdir() if p.is_file()]
    except OSError:
        return []

    scored: list[tuple[int, str]] = []
    for p in entries:
        name = p.name
        if name.startswith(".") or should_ignore_name(name, ignore_patterns):
            continue
        ext = p.suffix.lower()
        if ext in _SKIP_SAMPLE_EXTENSIONS:
            continue
        low = name.lower()
        if low in {"readme.md", "readme.txt", "package.json", "pyproject.toml", "cargo.toml", "go.mod", "cmakelists.txt", "makefile"}:
            prio = 0
        elif ext in _CODE_EXTENSIONS:
            prio = 1
        elif ext in _DOC_AND_ARTIFACT_EXTENSIONS:
            prio = 2
        elif ext in {".exe", ".dll"}:
            prio = 3
        else:
            prio = 4
        scored.append((prio, name))

    scored.sort(key=lambda x: (x[0], x[1].lower()))
    return [name for _, name in scored[:limit]]
