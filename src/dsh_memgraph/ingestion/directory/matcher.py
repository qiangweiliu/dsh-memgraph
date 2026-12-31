"""L1B: Ignore rules (including .gitignore), project root markers, and OS inode helper."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import zipfile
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


_C_COMMENT_EXTS: frozenset[str] = frozenset(
    {
        ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
        ".cpp", ".cc", ".cxx", ".c", ".h", ".hpp",
        ".go", ".rs", ".java", ".kt", ".cs", ".swift", ".php",
    }
)
_HASH_COMMENT_EXTS: frozenset[str] = frozenset({".py", ".sh", ".ps1", ".rb"})
_TARGET_ARTIFACT_RE = re.compile(
    r"""['"]([^'"\r\n]{3,80}\.(?:jsonl|zstd|zst|asar|sqlite3|db|json|md|csv|yml|yaml|toml|reg|dshpreset|exe|dll|log))['"]""",
    re.IGNORECASE,
)
_ENV_HINT_RE = re.compile(r"\b((?:DSH|OPENAI|ANTHROPIC|MEMGRAPH)_[A-Z0-9_]{2,32})\b")
_USAGE_HINT_RE = re.compile(r"usage:\s*([^\r\n'\"]{4,90})", re.IGNORECASE)


def _clean_brief(text: str, max_len: int = 96) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip(" -:;|\t\r\n")
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _extract_factual_script_fallback(head_text: str) -> str:
    """Strictly factual 1-line fallback for headerless helper scripts (no guessing, no AST)."""
    m_usage = _USAGE_HINT_RE.search(head_text)
    if m_usage:
        return _clean_brief(f"CLI 脚本 ({m_usage.group(1)})")
    targets: list[str] = []
    for raw in _TARGET_ARTIFACT_RE.findall(head_text):
        # Use basename if a full path was quoted so briefs stay compact and readable
        base = raw.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if base and base not in targets:
            targets.append(base)
        if len(targets) >= 2:
            break
    envs: list[str] = []
    for env_name in _ENV_HINT_RE.findall(head_text):
        if env_name not in envs:
            envs.append(env_name)
        if len(envs) >= 2:
            break
    hints = targets + [e for e in envs if e not in targets]
    if hints:
        return _clean_brief(f"工具脚本（涉及: {', '.join(hints[:2])}）")
    return ""


def extract_file_brief(file_path: Path, *, max_bytes: int = 1024) -> str:
    """Zero-LLM bounded read-only extraction of a 1-line purpose hint from a file header.

    Reads at most `max_bytes` from text/code/markdown/registry headers (or manifest.json
    inside small `.dshpreset` zip bundles) so L1B can describe notable workspace files
    without scanning full source code.
    """
    try:
        if not file_path.is_file():
            return ""
        ext = file_path.suffix.lower()
        name_low = file_path.name.lower()
    except OSError:
        return ""

    if ext == ".dshpreset":
        try:
            if file_path.stat().st_size <= 2_000_000 and zipfile.is_zipfile(file_path):
                with zipfile.ZipFile(file_path, "r") as zf:
                    for cand in ("manifest.json", "preset/manifest.json"):
                        if cand in zf.namelist():
                            raw = zf.read(cand)[:4096].decode("utf-8-sig", errors="replace")
                            meta = json.loads(raw)
                            label = str(meta.get("name") or meta.get("title") or meta.get("id") or "").strip()
                            desc = str(meta.get("description") or "").strip()
                            if label and desc:
                                return _clean_brief(f"DSH 预设包: {label} — {desc}")
                            if label or desc:
                                return _clean_brief(f"DSH 预设包: {label or desc}")
        except Exception:
            pass
        return "DSH 预设配置包"

    if ext == ".reg":
        try:
            with file_path.open("rb") as fh:
                raw_bytes = fh.read(max_bytes)
            if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
                text = raw_bytes.decode("utf-16", errors="replace")
            else:
                text = raw_bytes.decode("utf-8-sig", errors="replace")
            key_match = re.search(r"\[(HKEY_[^\]]+)\]", text)
            disp_match = re.search(r'"DisplayName"\s*=\s*"([^"]+)"', text)
            key_tail = ""
            if key_match:
                parts = [p for p in key_match.group(1).split("\\") if p]
                key_tail = "\\".join(parts[-2:]) if len(parts) >= 2 else key_match.group(1)
            if disp_match and key_tail:
                return _clean_brief(f"Windows 注册表备份: {disp_match.group(1)} ({key_tail})")
            if disp_match:
                return _clean_brief(f"Windows 注册表备份: {disp_match.group(1)}")
            if key_tail:
                return _clean_brief(f"Windows 注册表备份 ({key_tail})")
            return "Windows 注册表导出/备份"
        except OSError:
            return ""

    if ext in {".md", ".txt", ".rst"}:
        try:
            with file_path.open("rb") as fh:
                raw_bytes = fh.read(max_bytes)
            if b"\x00" in raw_bytes[:256]:
                return ""
            text = raw_bytes.decode("utf-8-sig", errors="replace")
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            heading = ""
            sub = ""
            for ln in lines:
                if ln.startswith(("![", "[![", "```", "---", "===")):
                    continue
                if ln.startswith("#"):
                    if not heading:
                        heading = ln.lstrip("#").strip()
                    continue
                if ln.startswith("- cwd:"):
                    continue
                if not sub:
                    sub = ln.lstrip("-* ").strip()
                    if heading:
                        break
            if heading and sub and len(heading) < 58:
                return _clean_brief(f"{heading} ({sub})")
            return _clean_brief(heading or sub)
        except OSError:
            return ""

    if ext in {".json", ".toml"}:
        try:
            with file_path.open("rb") as fh:
                raw_bytes = fh.read(min(4096, max(max_bytes, 2048)))
            if b"\x00" in raw_bytes[:256]:
                return ""
            text = raw_bytes.decode("utf-8-sig", errors="replace")
            if ext == ".json":
                try:
                    obj = json.loads(text)
                    if isinstance(obj, dict):
                        desc = str(obj.get("description") or "").strip()
                        title = str(obj.get("name") or obj.get("title") or "").strip()
                        if desc:
                            return _clean_brief(desc)
                        if title and title.lower() != name_low:
                            return _clean_brief(title)
                except Exception:
                    pass
            else:
                m = re.search(r'(?m)^\s*description\s*=\s*"([^"]+)"', text)
                if m:
                    return _clean_brief(m.group(1))
        except OSError:
            return ""
        return ""

    if ext in _C_COMMENT_EXTS or ext in _HASH_COMMENT_EXTS:
        try:
            with file_path.open("rb") as fh:
                raw_bytes = fh.read(max_bytes)
            if b"\x00" in raw_bytes[:256]:
                return ""
            text = raw_bytes.decode("utf-8-sig", errors="replace")
        except OSError:
            return ""

        lines = text.splitlines()
        idx = 0
        while idx < len(lines):
            s = lines[idx].strip()
            if not s or s.startswith("#!") or s.startswith("# -*-") or s.startswith("# coding"):
                idx += 1
                continue
            break

        if ext in _C_COMMENT_EXTS and idx < len(lines):
            first = lines[idx].strip()
            if first.startswith("//"):
                buf: list[str] = []
                while idx < len(lines) and len(buf) < 3:
                    cur = lines[idx].strip()
                    if not cur.startswith("//"):
                        break
                    body = cur.lstrip("/").strip()
                    idx += 1
                    # Skip decorative divider lines like // ====== or // ------
                    if not body or re.fullmatch(r"[=\-*_~#/.:+]{3,}", body):
                        continue
                    if not body.startswith(("eslint", "@ts-", "prettier")):
                        buf.append(body)
                if buf:
                    return _clean_brief(" ".join(buf))
            elif first.startswith("/*"):
                block_text = "\n".join(lines[idx : idx + 8])
                end_pos = block_text.find("*/")
                inner = block_text[2:end_pos] if end_pos != -1 else block_text[2:]
                cleaned_lines = [
                    ln.strip().lstrip("*").strip()
                    for ln in inner.splitlines()
                    if ln.strip().lstrip("*").strip()
                ]
                if cleaned_lines:
                    return _clean_brief(" ".join(cleaned_lines[:2]))
            return _extract_factual_script_fallback(text)

        if ext in _HASH_COMMENT_EXTS and idx < len(lines):
            if ext == ".py":
                while idx < len(lines) and lines[idx].strip().startswith("from __future__"):
                    idx += 1
                while idx < len(lines) and not lines[idx].strip():
                    idx += 1
            if idx < len(lines):
                first = lines[idx].strip()
                if ext == ".py" and first.startswith(('"""', "'''")):
                    quote = first[:3]
                    rest = first[3:]
                    if quote in rest:
                        doc = rest.split(quote, 1)[0]
                    else:
                        doc_lines = [rest]
                        for j in range(idx + 1, min(len(lines), idx + 6)):
                            if quote in lines[j]:
                                doc_lines.append(lines[j].split(quote, 1)[0])
                                break
                            doc_lines.append(lines[j])
                        doc = " ".join(x.strip() for x in doc_lines if x.strip())
                    if doc.strip():
                        return _clean_brief(doc)
                if first.startswith("#"):
                    buf = []
                    while idx < len(lines) and len(buf) < 3:
                        cur = lines[idx].strip()
                        if not cur.startswith("#"):
                            break
                        body = cur.lstrip("#").strip()
                        if body:
                            buf.append(body)
                        idx += 1
                    if buf:
                        return _clean_brief(" ".join(buf))
            return _extract_factual_script_fallback(text)

    return ""


def collect_file_briefs(
    directory: Path,
    sample_files: list[str],
    *,
    limit: int = 10,
    skip_readme: bool = False,
) -> dict[str, str]:
    """Collect compact 1-line header briefs for notable direct files in a directory."""
    briefs: dict[str, str] = {}
    for fname in sample_files:
        if len(briefs) >= limit:
            break
        if skip_readme and fname.lower() in {"readme.md", "readme.txt", "readme.rst"}:
            continue
        brief = extract_file_brief(directory / fname)
        if brief:
            briefs[fname] = brief
    return briefs


_LOCAL_IMPORT_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"""^\s*from\s+\.?([A-Za-z0-9_.-]+)\s+import\b""", re.MULTILINE),
    re.compile(r"""^\s*import\s+([A-Za-z0-9_.-]+)""", re.MULTILINE),
    re.compile(r"""(?:from|require\s*\()\s*['"]\.?/([A-Za-z0-9_./-]+)['"]"""),
    re.compile(r"""^\s*#include\s*"([^"]+)" """, re.MULTILINE),
    re.compile(r"""^\s*#include\s*"([^"]+)"\s*$""", re.MULTILINE),
)

_SCOPED_RULE_FILES: tuple[str, ...] = (
    "AGENTS.md",
    "CLAUDE.md",
    ".dshrules",
    ".cursorrules",
)


def compute_directory_file_ranks(
    directory: Path,
    sample_files: list[str],
    *,
    max_bytes: int = 2048,
    iterations: int = 12,
) -> dict[str, float]:
    """Aider Repo-Map inspired lightweight dependency-graph PageRank over direct code files.

    Reads at most `max_bytes` from each notable code file (zero AST / zero external deps) to
    detect sibling references (`import`, `require`, `#include`) and rank architectural hub files.
    """
    code_files = [f for f in sample_files if Path(f).suffix.lower() in _CODE_EXTENSIONS]
    if len(code_files) < 2:
        return {f: 1.0 for f in code_files}

    stem_to_files: dict[str, list[str]] = {}
    name_to_file: dict[str, str] = {}
    for fname in code_files:
        name_to_file[fname.lower()] = fname
        stem_to_files.setdefault(Path(fname).stem.lower(), []).append(fname)

    out_links: dict[str, set[str]] = {f: set() for f in code_files}
    in_links: dict[str, set[str]] = {f: set() for f in code_files}

    for fname in code_files:
        fpath = directory / fname
        try:
            with fpath.open("rb") as fh:
                raw = fh.read(max_bytes)
            if b"\x00" in raw[:256]:
                continue
            head = raw.decode("utf-8-sig", errors="replace")
        except OSError:
            continue

        for pat in _LOCAL_IMPORT_RES:
            for m in pat.findall(head):
                ref = str(m or "").strip().replace("\\", "/")
                if not ref:
                    continue
                tail = ref.rsplit("/", 1)[-1]
                tail_low = tail.lower()
                tail_stem = Path(tail).stem.lower()
                targets: list[str] = []
                if tail_low in name_to_file:
                    targets.append(name_to_file[tail_low])
                elif tail_stem in stem_to_files:
                    targets.extend(stem_to_files[tail_stem])
                else:
                    # Handle dotted python imports like pkg.sub.mod
                    last_part = tail_low.rsplit(".", 1)[-1]
                    if last_part in stem_to_files:
                        targets.extend(stem_to_files[last_part])
                for tgt in targets:
                    if tgt != fname:
                        out_links[fname].add(tgt)
                        in_links[tgt].add(fname)

    n = len(code_files)
    # Give slight prior boost to entrypoints (index/main/app/plugin/service) & referenced hubs
    ranks: dict[str, float] = {f: 1.0 / n for f in code_files}
    damping = 0.85
    for _ in range(iterations):
        next_ranks: dict[str, float] = {}
        dangling_mass = sum(ranks[f] for f in code_files if not out_links[f])
        for f in code_files:
            incoming = sum(ranks[src] / len(out_links[src]) for src in in_links[f] if out_links[src])
            next_ranks[f] = (1.0 - damping) / n + damping * (incoming + dangling_mass / n)
        ranks = next_ranks

    max_r = max(ranks.values(), default=1.0) or 1.0
    return {
        f: round(ranks[f] / max_r, 3)
        for f in sorted(code_files, key=lambda x: (-ranks[x], x.lower()))
    }


def extract_scoped_rules(directory: Path, *, max_bytes: int = 4096, limit: int = 5) -> list[str]:
    """Anthropic Progressive Disclosure: extract concise directory-scoped rules from AGENTS.md / CLAUDE.md."""
    rules: list[str] = []
    for fname in _SCOPED_RULE_FILES:
        p = directory / fname
        if not p.is_file():
            continue
        try:
            with p.open("rb") as fh:
                raw = fh.read(max_bytes)
            if b"\x00" in raw[:256]:
                continue
            text = raw.decode("utf-8-sig", errors="replace")
        except OSError:
            continue
        for ln in text.splitlines():
            s = ln.strip()
            if not s or s.startswith(("```", "---", "===", "![")):
                continue
            if s.startswith("#"):
                continue
            cleaned = _clean_brief(s.lstrip("-*•0123456789.) ").strip(), max_len=120)
            if len(cleaned) >= 8 and cleaned not in rules:
                rules.append(f"[{fname}] {cleaned}")
            if len(rules) >= limit:
                return rules
    return rules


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
