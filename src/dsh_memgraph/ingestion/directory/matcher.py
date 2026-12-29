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


_MANIFEST_AND_DOC_FILENAMES: frozenset[str] = frozenset(
    {
        "readme.md",
        "readme.txt",
        "readme.rst",
        "package.json",
        "pyproject.toml",
        "setup.py",
        "cargo.toml",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "makefile",
        "cmakelists.txt",
        "meson.build",
        ".dsh-project",
    }
)

_ROLE_BY_DIR_NAME: dict[str, str] = {
    "src": "source",
    "lib": "source",
    "pkg": "source",
    "internal": "source",
    "core": "source",
    "domain": "domain",
    "app": "application",
    "services": "services",
    "service": "services",
    "adapters": "adapters",
    "adapter": "adapters",
    "transport": "transport",
    "api": "api",
    "routes": "api",
    "controllers": "api",
    "client": "ui",
    "ui": "ui",
    "web": "ui",
    "frontend": "ui",
    "components": "ui",
    "pages": "ui",
    "views": "ui",
    "test": "tests",
    "tests": "tests",
    "spec": "tests",
    "__tests__": "tests",
    "docs": "docs",
    "doc": "docs",
    "scripts": "scripts",
    "bin": "scripts",
    "tools": "scripts",
    "config": "config",
    "configs": "config",
    "settings": "config",
    "examples": "examples",
    "samples": "examples",
    "integrations": "integrations",
    "plugins": "integrations",
    "storage": "storage",
    "db": "storage",
    "migrations": "storage",
    "retrieval": "retrieval",
    "graph": "graph",
    "ingestion": "ingestion",
    "watcher": "watcher",
    "assets": "assets",
    "static": "assets",
    "public": "assets",
}


def infer_directory_role(
    name: str,
    *,
    is_project: bool = False,
    depth: int = 0,
    sample_files: list[str] | None = None,
) -> str:
    """Zero-dependency rule-based semantic role label for quick agent navigation."""
    if is_project:
        return "project-root"
    low = (name or "").strip().lower()
    if low in _ROLE_BY_DIR_NAME:
        return _ROLE_BY_DIR_NAME[low]
    if depth == 0:
        return "workspace-root"
    files = sample_files or []
    if files:
        exts = {Path(f).suffix.lower() for f in files}
        if exts.issubset({".md", ".txt", ".rst"}):
            return "docs"
        if any(Path(f).name.lower().startswith("test_") or Path(f).name.lower().endswith("_test.py") for f in files):
            return "tests"
        if exts & {".ps1", ".sh", ".bat", ".cmd"}:
            return "scripts"
    return "directory"


def compute_directory_fingerprint(
    directory: Path,
    ignore_patterns: list[str],
    *,
    child_dir_names: list[str] | None = None,
) -> tuple[int, str]:
    """Compute a fast, cross-platform Stat-Merkle fingerprint using os.scandir().

    Unlike checking only a folder's st_mtime (unreliable on Windows NTFS for in-place
    file edits and non-recursive across subtrees), this hashes:
    1. Directory's own st_mtime_ns;
    2. Sorted non-ignored direct child directory names;
    3. Sorted non-ignored direct file entries with (name, mtime_ns, size) for manifests/READMEs
       and (name, size) for regular files (plus full mtime_ns for small directory sets);
    4. .git/HEAD and .git/index (mtime_ns, size) when present to catch out-of-band Git ops.
    """
    try:
        dir_mtime_ns = int(directory.stat().st_mtime_ns)
    except OSError:
        dir_mtime_ns = 0

    h = hashlib.sha1()
    h.update(f"d:{dir_mtime_ns}\n".encode("utf-8"))

    sub_dirs: list[str] = []
    file_sigs: list[str] = []
    has_git = False

    try:
        with os.scandir(directory) as it:
            for entry in it:
                name = entry.name
                if name == ".git":
                    has_git = True
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir:
                    if not should_ignore_name(name, ignore_patterns):
                        sub_dirs.append(name)
                    continue
                if name.startswith(".") or should_ignore_name(name, ignore_patterns):
                    continue
                ext = Path(name).suffix.lower()
                if ext in _SKIP_SAMPLE_EXTENSIONS:
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                    # Capture exact mtime_ns + size for every direct non-ignored file
                    # (os.scandir on Windows gets this for free from FindFirstFile/FindNextFile!)
                    file_sigs.append(f"{name}|{st.st_mtime_ns}|{st.st_size}")
                except OSError:
                    file_sigs.append(f"{name}|0|0")
    except OSError:
        pass

    effective_subdirs = sorted(child_dir_names) if child_dir_names is not None else sorted(sub_dirs)
    for dname in effective_subdirs:
        h.update(f"sub:{dname}\n".encode("utf-8"))
    for fsig in sorted(file_sigs):
        h.update(f"f:{fsig}\n".encode("utf-8"))

    if has_git:
        git_dir = directory / ".git"
        for gfile in ("HEAD", "index"):
            gp = git_dir / gfile
            try:
                gst = gp.stat()
                h.update(f"git:{gfile}|{gst.st_mtime_ns}|{gst.st_size}\n".encode("utf-8"))
            except OSError:
                continue

    return dir_mtime_ns, h.hexdigest()[:16]
