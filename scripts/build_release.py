"""Zero-dependency offline release bundler for dsh-memgraph v2.

Builds completely self-contained offline release assets using only Python stdlib:
1. `dsh_memgraph-<ver>-py3-none-any.whl`       (PEP 427 pure-Python wheel, zero external deps)
2. `dsh-sidebar-ui-<ver>.tgz`                  (npm/pnpm pack compatible tarball for DSH plugin)
3. `dsh-memgraph-v<ver>-offline.zip`           (Windows & cross-platform all-in-one offline kit)
4. `dsh-memgraph-v<ver>-offline.tar.gz`        (Linux/macOS all-in-one offline kit)
5. `SHA256SUMS.txt`                            (SHA-256 checksums for all artifacts)
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import os
import re
import tarfile
import zipfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent

EXCLUDED_DIRS = {
    ".git",
    ".github",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    "data",
    "runtime",
    "dist",
    "build",
    ".dsh_memgraph",
}
EXCLUDED_FILES = {"token_usage.json", "dsh-memgraph.config.json"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm"}


def _read_pyproject_version() -> str:
    txt = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', txt)
    if not m:
        raise RuntimeError("Could not parse version from pyproject.toml")
    return m.group(1).strip()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _should_skip(rel_parts: tuple[str, ...], name: str) -> bool:
    for p in rel_parts:
        if p in EXCLUDED_DIRS or p.endswith(".egg-info"):
            return True
    if name in EXCLUDED_FILES:
        return True
    if any(name.endswith(suf) for suf in EXCLUDED_SUFFIXES):
        return True
    return False


def build_pure_python_wheel(version: str, out_dir: Path) -> Path:
    """Assemble a valid PEP 427 pure-Python wheel (`dsh_memgraph-<ver>-py3-none-any.whl`)."""
    dist_name = "dsh_memgraph"
    wheel_path = out_dir / f"{dist_name}-{version}-py3-none-any.whl"
    dist_info = f"{dist_name}-{version}.dist-info"
    src_pkg = REPO_ROOT / "src" / "dsh_memgraph"
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    record_rows: list[tuple[str, str, int]] = []

    def _add_bytes(zf: zipfile.ZipFile, arcname: str, data: bytes) -> None:
        zi = zipfile.ZipInfo(arcname)
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.external_attr = 0o644 << 16
        zf.writestr(zi, data)
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
        record_rows.append((arcname, f"sha256={digest}", len(data)))

    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(src_pkg.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(REPO_ROOT / "src")
            if _should_skip(rel.parts, path.name):
                continue
            _add_bytes(zf, rel.as_posix(), path.read_bytes())

        metadata = (
            "Metadata-Version: 2.1\n"
            "Name: dsh-memgraph\n"
            f"Version: {version}\n"
            "Summary: v2 Hexagonal + CQRS bi-temporal knowledge-graph global memory plugin for dsh.\n"
            "License: MIT\n"
            "Requires-Python: >=3.10\n"
            "Description-Content-Type: text/markdown\n\n"
            f"{readme}\n"
        ).encode("utf-8")
        wheel_meta = (
            "Wheel-Version: 1.0\n"
            "Generator: dsh-memgraph-release-builder\n"
            "Root-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ).encode("utf-8")
        entry_points = "[console_scripts]\ndsh-memgraph = dsh_memgraph.transport.cli:main\n".encode("utf-8")

        _add_bytes(zf, f"{dist_info}/METADATA", metadata)
        _add_bytes(zf, f"{dist_info}/WHEEL", wheel_meta)
        _add_bytes(zf, f"{dist_info}/entry_points.txt", entry_points)

        record_lines = [f"{name},{h},{size}" for name, h, size in record_rows]
        record_lines.append(f"{dist_info}/RECORD,,")
        zf.writestr(f"{dist_info}/RECORD", ("\n".join(record_lines) + "\n").encode("utf-8"))

    return wheel_path


def build_dsh_sidebar_tgz(version: str, out_dir: Path) -> Path:
    """Package `@dsh-memgraph/dsh-sidebar-ui` as a 100% self-contained .tgz embedding `py_src/dsh_memgraph`."""
    pkg_root = REPO_ROOT / "integrations" / "dsh-sidebar-ui"
    src_pkg = REPO_ROOT / "src" / "dsh_memgraph"
    tgz_path = out_dir / f"dsh-sidebar-ui-{version}.tgz"
    include_items = ["package.json", "cordis.patch.yml", "README.md", "lib", "client"]

    with tarfile.open(tgz_path, "w:gz") as tf:
        for rel_name in include_items:
            target = pkg_root / rel_name
            if not target.exists():
                continue
            if target.is_file():
                tf.add(target, arcname=f"package/{rel_name}")
            else:
                for sub in sorted(target.rglob("*")):
                    if sub.is_file() and not _should_skip(sub.relative_to(pkg_root).parts, sub.name):
                        tf.add(sub, arcname=f"package/{sub.relative_to(pkg_root).as_posix()}")
        # Embed full pure-Python dsh_memgraph backend directly inside the plugin package (zero external deps!)
        for sub in sorted(src_pkg.rglob("*")):
            if sub.is_file() and not _should_skip(sub.relative_to(REPO_ROOT / "src").parts, sub.name):
                rel_py = sub.relative_to(REPO_ROOT / "src").as_posix()
                tf.add(sub, arcname=f"package/py_src/{rel_py}")
    return tgz_path


def _offline_install_guide(version: str) -> str:
    return f"""# dsh-memgraph v{version} 离线安装指南

本压缩包为 **100% 离线自包含安装包**（无需访问 PyPI 或 npm 仓库），已内置：
- `src/dsh_memgraph/`：纯 Python 标准库核心源码（零强制第三方依赖）
- `dsh_memgraph-{version}-py3-none-any.whl`：纯 Python Wheel 安装包（可离线 `pip install --no-index --no-deps`）
- `integrations/dsh-sidebar-ui/`：DeepSeek Harness (dsh) 原生插件（11 个工具 + 30 个代理路由 + 实时执行流与 3D 关系图谱侧栏 UI）
- `scripts/install-offline.ps1`（Windows 一键安装）与 `scripts/install-offline.sh`（Linux/macOS 一键安装）

## 环境要求
- 仅需已安装 **DeepSeek Harness Desktop**（插件自动复用 DSH 内置的 Python 3.12 + SQLite FTS5 + Node v24 原生 zstd 解压桥接，**无需额外安装 Python、pip、zstandard 或 watchdog**！）

## 两种 100% 离线安装方式（任选其一）

### 方式 A：单文件直接安装（最简单）
直接把 Release 里的 `dsh-sidebar-ui-{version}.tgz` 拷到离线电脑，执行一条命令后重启 DSH Desktop 即可（内置全部 Python 后端源码，零外部依赖）：
```powershell
dsh.cmd plugin --profile desktop add ./dsh-sidebar-ui-{version}.tgz
```

### 方式 B：全量离线压缩包一键安装（Windows PowerShell）
1. 将本压缩包解压到固定目录（例如 `D:\\dsh-memgraph`，卸载前请勿删除该目录）。
2. 在解压目录下右键打开 PowerShell，执行：
```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\\scripts\\install-offline.ps1
```
3. 完成后 **重启 DeepSeek Harness Desktop**，左下角即可看到「记忆图谱」按钮，对话将自动生效。

### Linux / macOS
```bash
chmod +x ./scripts/install-offline.sh
./scripts/install-offline.sh
```

## 常用参数
- 指定额外监听的工作区目录：
  ```powershell
  .\\scripts\\install-offline.ps1 -WatchRoots @("D:\\work\\repo1", "D:\\work\\repo2")
  ```
- 指定 Python 或 `dsh.cmd` 路径：
  ```powershell
  .\\scripts\\install-offline.ps1 -PythonPath "D:\\Python314\\python.exe" -DshBin "C:\\path\\to\\dsh.cmd"
  ```
- 卸载插件：
  ```powershell
  .\\scripts\\uninstall-offline.ps1
  ```
"""


def build_offline_bundles(version: str, wheel_path: Path, out_dir: Path) -> tuple[Path, Path]:
    prefix = f"dsh-memgraph-v{version}"
    zip_path = out_dir / f"{prefix}-offline.zip"
    tgz_path = out_dir / f"{prefix}-offline.tar.gz"

    include_roots = [
        "README.md",
        "pyproject.toml",
        "docs",
        "examples",
        "src",
        "integrations",
        "scripts",
    ]
    files_to_pack: list[tuple[str, bytes, int]] = []

    for item in include_roots:
        target = REPO_ROOT / item
        if not target.exists():
            continue
        if target.is_file():
            files_to_pack.append((f"{prefix}/{item}", target.read_bytes(), 0o644))
        else:
            for sub in sorted(target.rglob("*")):
                if not sub.is_file():
                    continue
                rel = sub.relative_to(REPO_ROOT)
                if _should_skip(rel.parts, sub.name):
                    continue
                mode = 0o755 if sub.suffix == ".sh" else 0o644
                files_to_pack.append((f"{prefix}/{rel.as_posix()}", sub.read_bytes(), mode))

    # Embed full dsh_memgraph Python backend inside integrations/dsh-sidebar-ui/py_src as well
    src_pkg = REPO_ROOT / "src" / "dsh_memgraph"
    for sub in sorted(src_pkg.rglob("*")):
        if sub.is_file() and not _should_skip(sub.relative_to(REPO_ROOT / "src").parts, sub.name):
            rel_py = sub.relative_to(REPO_ROOT / "src").as_posix()
            files_to_pack.append(
                (f"{prefix}/integrations/dsh-sidebar-ui/py_src/{rel_py}", sub.read_bytes(), 0o644)
            )

    # Embed pre-built pure-Python wheel & offline install guide at bundle root
    files_to_pack.append((f"{prefix}/{wheel_path.name}", wheel_path.read_bytes(), 0o644))
    files_to_pack.append((f"{prefix}/OFFLINE_INSTALL.md", _offline_install_guide(version).encode("utf-8"), 0o644))

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, data, mode in files_to_pack:
            zi = zipfile.ZipInfo(arcname)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = mode << 16
            zf.writestr(zi, data)

    with tarfile.open(tgz_path, "w:gz") as tf:
        for arcname, data, mode in files_to_pack:
            ti = tarfile.TarInfo(name=arcname)
            ti.size = len(data)
            ti.mode = mode
            tf.addfile(ti, io.BytesIO(data))

    return zip_path, tgz_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build offline release artifacts for dsh-memgraph.")
    parser.add_argument("--version", default=None, help="Version string (e.g. 0.2.0 or v0.2.0)")
    parser.add_argument("--out", default="dist", help="Output directory (default: dist)")
    args = parser.parse_args()

    raw_ver = (args.version or _read_pyproject_version()).strip()
    version = raw_ver[1:] if raw_ver.startswith(("v", "V")) else raw_ver
    out_dir = (REPO_ROOT / args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    wheel = build_pure_python_wheel(version, out_dir)
    sidebar_tgz = build_dsh_sidebar_tgz(version, out_dir)
    offline_zip, offline_tgz = build_offline_bundles(version, wheel, out_dir)

    artifacts = [offline_zip, offline_tgz, wheel, sidebar_tgz]
    checksum_lines = [f"{_sha256_file(p)}  {p.name}" for p in artifacts]
    sums_path = out_dir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")

    notes = (
        f"## dsh-memgraph v{version} — 离线安装包\n\n"
        "基于 **六边形架构（Ports & Adapters）+ CQRS 三通道分离 + 双时态知识图谱** 的 DeepSeek Harness (`dsh`) 全局记忆插件。"
        "纯 Python 3.10+ 标准库与 SQLite（WAL + 原生 FTS5 + 本地双语向量表），**零强制外部依赖，支持 100% 离线安装运行**。\n\n"
        "### 核心特性（v0.3.0 全链路 v3 范式升级 · 多视图图谱 · Sleep-Time · CRAG · MCP Resources）\n"
        "- **L0/L1A 认知记忆三分法 + SimpleMem 语义无损压缩 + EverMemOS Foresight**：显式分离 `episodic` / `semantic` / `procedural` 记忆层；入库自动锚定相对时间（如 `昨天(2026-12-28)`）并消解同情景模糊指代（如 `那个脚本[deploy.py]`）；自动抽取未闭环待办与前瞻承诺（`NodeType.FORESIGHT`）。\n"
        "- **L1B Aider Repo Map + Anthropic Scoped Rules + Filesystem-Native 投影**：≤2KB 轻量代码依赖图 PageRank 自动前置枢纽文件；按 `cwd` 子树渐进披露 `AGENTS.md`/`CLAUDE.md` 局部规则；每次同步/治理自动生成 ≤200 行 `MEMORY_INDEX.md`。\n"
        "- **L2 MAGMA 正交四视图 + Letta Sleep-Time Compute + A-MEM 演化 + Hindsight 信念强化**：边按 `spatial`/`temporal`/`causal`/`semantic` 正交视图落库；新增 `c_sleep` 检查点与 120s 空闲后台巩固，自动提炼 `PROCEDURAL` 避坑卡片、建立跨天 `RESOLVED_BY` 因果演进边并强化多证据 `FACT_CLAIM` 的 `support_count`。\n"
        "- **L3 SQLite Schema v3 + Int8 量化 BLOB 向量 + Late Interaction MaxSim + Event-Sourced Log**：用紧凑 Int8 `BLOB` 替代 JSON 向量存储；纯 stdlib 实现词元级 MaxSim 精排；新增追加式 `memory_event_log` 投影审计日志。\n"
        "- **L4 视图策略路由 + SYNAPSE 侧抑制 + CRAG 三态门控**：按问题意图选择活跃视图与 Token 预算；PPR 与 RRF 双阶段抑制同质回声；CRAG 对模糊召回自动放宽 4 视图补查，对 `incorrect` 噪声在桥接层静默抑制注入。\n"
        "- **L5 MCP Resources 订阅 + OpenTelemetry GenAI 语义规范**：支持 `resources/list` / `resources/read` / `resources/subscribe`（6 类实时 URI）与 W3C `params._meta.traceparent` 全链路透传；兼容前序 v0.2.6 全部 3D 全息图谱、文件头微摘要、外部漂移检测与单文件 100% 离线零依赖能力。\n\n"
        "### 下载与 100% 离线安装\n\n"
        "| 文件 | 适用场景 |\n"
        "| :--- | :--- |\n"
        f"| `dsh-sidebar-ui-{version}.tgz` | **最简（单文件零依赖）**：内置全部 Python 源码与 DSH 插件，一条 `dsh plugin add` 即装即用 |\n"
        f"| `dsh-memgraph-v{version}-offline.zip` | **Windows 全量离线包**：含源码、Wheel、一键安装/卸载脚本与文档 |\n"
        f"| `dsh-memgraph-v{version}-offline.tar.gz` | **Linux / macOS 全量离线包** |\n"
        f"| `dsh_memgraph-{version}-py3-none-any.whl` | 纯 Python Wheel（供独立 CLI/MCP 使用） |\n"
        "| `SHA256SUMS.txt` | 所有产物 SHA-256 校验值 |\n\n"
        "#### 方式 A：单文件离线安装（推荐，无需额外安装 Python 或任何依赖）\n"
        "```powershell\n"
        f"dsh.cmd plugin --profile desktop add ./dsh-sidebar-ui-{version}.tgz\n"
        "# 重启 DeepSeek Harness Desktop 即可生效\n"
        "```\n\n"
        "#### 方式 B：Windows 全量离线包一键安装\n"
        "```powershell\n"
        f"# 1. 解压 dsh-memgraph-v{version}-offline.zip 到固定目录（如 D:\\dsh-memgraph）\n"
        "# 2. 进入解压目录，在 PowerShell 中执行：\n"
        "Set-ExecutionPolicy -Scope Process Bypass\n"
        ".\\scripts\\install-offline.ps1\n"
        "# 3. 重启 DeepSeek Harness Desktop 即可生效\n"
        "```\n\n"
        "#### Linux / macOS 一键离线安装\n"
        "```bash\n"
        f"tar -xzf dsh-memgraph-v{version}-offline.tar.gz\n"
        f"cd dsh-memgraph-v{version}\n"
        "chmod +x ./scripts/install-offline.sh\n"
        "./scripts/install-offline.sh\n"
        "```\n"
    )
    notes_path = out_dir / "RELEASE_NOTES.md"
    notes_path.write_text(notes, encoding="utf-8")

    for p in [*artifacts, sums_path, notes_path]:
        print(f"BUILT {p.name} ({p.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
