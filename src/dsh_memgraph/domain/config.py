"""L0: Pure configuration value objects (zero dependency on app/, adapters/, or business layers)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from dsh_memgraph.domain.exceptions import IsolationError


DEFAULT_IGNORE_PATTERNS: tuple[str, ...] = (
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    ".venv",
    "venv",
    ".tox",
    "dist",
    "build",
    ".idea",
    ".vscode",
    "target",
    ".next",
    ".nuxt",
    ".DS_Store",
    ".dsh-tmp",
)

DEFAULT_PROJECT_MARKERS: tuple[str, ...] = (
    ".git",
    "pyproject.toml",
    "setup.py",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "Makefile",
    "CMakeLists.txt",
    "meson.build",
    "*.sln",
    "*.csproj",
    "*.vcxproj",
    ".dsh-project",
)


@dataclass
class LLMConfig:
    enabled: bool = False
    api_base: str = "https://api.openai.com/v1"
    api_key: str | None = None
    model: str = "gpt-4o-mini"
    timeout_seconds: float = 60.0
    temperature: float = 0.2

    def resolved_enabled(self) -> bool:
        env_flag = os.environ.get("DSH_MEMGRAPH_LLM_ENABLED", "").strip().lower()
        if env_flag in {"1", "true", "yes", "on"}:
            return True
        if env_flag in {"0", "false", "no", "off"}:
            return False
        return self.enabled

    def resolved_api_base(self) -> str:
        return (os.environ.get("DSH_MEMGRAPH_API_BASE") or self.api_base).strip()

    def resolved_model(self) -> str:
        return (os.environ.get("DSH_MEMGRAPH_LLM_MODEL") or self.model).strip()

    def resolved_api_key(self) -> str | None:
        return self.api_key or os.environ.get("DSH_MEMGRAPH_API_KEY") or os.environ.get("OPENAI_API_KEY")

    def is_ready(self) -> bool:
        return self.resolved_enabled() and bool(self.resolved_api_key())


@dataclass
class EmbeddingConfig:
    enabled: bool = False
    local_fallback: bool = False
    api_base: str = "https://api.openai.com/v1"
    api_key: str | None = None
    model: str = "text-embedding-3-small"
    timeout_seconds: float = 30.0

    def resolved_api_key(self) -> str | None:
        return self.api_key or os.environ.get("DSH_MEMGRAPH_API_KEY") or os.environ.get("OPENAI_API_KEY")

    def resolved_local_fallback(self) -> bool:
        env_flag = os.environ.get("DSH_MEMGRAPH_LOCAL_EMBEDDING", "").strip().lower()
        if env_flag in {"1", "true", "yes", "on"}:
            return True
        if env_flag in {"0", "false", "no", "off"}:
            return False
        return self.local_fallback

    def is_ready(self) -> bool:
        return self.enabled and bool(self.resolved_api_key())


@dataclass
class SummarizationConfig:
    export_daily_markdown: bool = True
    max_events_per_day: int = 30
    min_record_chars: int = 8


@dataclass
class DirectoryConfig:
    watch_roots: list[str] = field(default_factory=list)
    ignore_patterns: list[str] = field(default_factory=lambda: list(DEFAULT_IGNORE_PATTERNS))
    project_markers: list[str] = field(default_factory=lambda: list(DEFAULT_PROJECT_MARKERS))
    respect_gitignore: bool = True
    max_depth: int = 8
    debounce_ms: int = 250
    poll_interval_seconds: float = 1.0
    prefer_watchdog: bool = True
    ingest_git_commits: bool = False

    def resolved_ingest_git_commits(self) -> bool:
        env_flag = os.environ.get("DSH_MEMGRAPH_GIT_ACTIVITY", "").strip().lower()
        if env_flag in {"1", "true", "yes", "on"}:
            return True
        if env_flag in {"0", "false", "no", "off"}:
            return False
        return self.ingest_git_commits


@dataclass
class ConsolidationConfig:
    decay_half_life_days: float = 45.0
    archive_weight_threshold: float = 0.15
    min_community_size: int = 2
    auto_consolidate_on_sync: bool = False


@dataclass
class ArbitrationConfig:
    local_max_hops: int = 2
    global_ppr_iterations: int = 12
    global_ppr_alpha: float = 0.18
    rrf_k: int = 60
    arm_weight_graph: float = 1.15
    arm_weight_fts: float = 1.0
    arm_weight_vector: float = 1.1
    escalation_min_results: int = 2
    escalation_min_score: float = 0.014
    rule_confidence_threshold: float = 0.72
    half_life_days: float = 30.0
    use_llm_for_ambiguous: bool = False


@dataclass
class DaemonConfig:
    host: str = "127.0.0.1"
    port: int = 18765
    sync_interval_seconds: float = 20.0
    consolidate_interval_seconds: float = 600.0


@dataclass
class MemGraphConfig:
    """Top-level configuration enforcing raw dsh memory vs plugin-derived data isolation."""

    raw_memory_dir: str = "./dsh_memory"
    plugin_data_dir: str = "./.dsh_memgraph"
    db_filename: str = "memgraph_v2.sqlite3"
    llm: LLMConfig = field(default_factory=LLMConfig)
    embedding: EmbeddingConfig = field(default_factory=EmbeddingConfig)
    summarization: SummarizationConfig = field(default_factory=SummarizationConfig)
    directory: DirectoryConfig = field(default_factory=DirectoryConfig)
    consolidation: ConsolidationConfig = field(default_factory=ConsolidationConfig)
    arbitration: ArbitrationConfig = field(default_factory=ArbitrationConfig)
    daemon: DaemonConfig = field(default_factory=DaemonConfig)

    @property
    def raw_memory_path(self) -> Path:
        return Path(self.raw_memory_dir).expanduser().resolve()

    @property
    def plugin_data_path(self) -> Path:
        return Path(self.plugin_data_dir).expanduser().resolve()

    @property
    def db_path(self) -> Path:
        return self.plugin_data_path / self.db_filename

    @property
    def daily_export_path(self) -> Path:
        return self.plugin_data_path / "daily_summaries"

    def validate_isolation(self) -> None:
        raw = self.raw_memory_path
        derived = self.plugin_data_path
        if derived == raw or raw in derived.parents or derived in raw.parents:
            raise IsolationError(
                f"Isolation violation: plugin_data_dir ({derived}) and raw_memory_dir ({raw}) "
                "must not overlap or nest inside each other."
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MemGraphConfig":
        return cls(
            raw_memory_dir=data.get("raw_memory_dir", "./dsh_memory"),
            plugin_data_dir=data.get("plugin_data_dir", "./.dsh_memgraph"),
            db_filename=data.get("db_filename", "memgraph_v2.sqlite3"),
            llm=LLMConfig(**data.get("llm", {})),
            embedding=EmbeddingConfig(**data.get("embedding", {})),
            summarization=SummarizationConfig(**data.get("summarization", {})),
            directory=DirectoryConfig(**data.get("directory", {})),
            consolidation=ConsolidationConfig(**data.get("consolidation", {})),
            arbitration=ArbitrationConfig(**data.get("arbitration", {})),
            daemon=DaemonConfig(**data.get("daemon", {})),
        )

    @classmethod
    def load(cls, path: str | Path) -> "MemGraphConfig":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8-sig")))
