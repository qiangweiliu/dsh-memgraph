"""L3: Strictly read-only WorkspaceActivityPort backed by local `git log` inspection."""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from dsh_memgraph.domain.models import MemoryEvent, ProvenancePointer
from dsh_memgraph.domain.ports import WorkspaceActivityPort


class GitWorkspaceActivityAdapter(WorkspaceActivityPort):
    """Reads recent non-merge Git commits per detected workspace project without mutating repositories."""

    def __init__(self, timeout_seconds: float = 5.0) -> None:
        self.timeout_seconds = timeout_seconds

    def collect_recent_events(
        self,
        project_roots: list[str],
        *,
        days_back: int = 30,
        max_commits_per_project: int = 20,
    ) -> list[MemoryEvent]:
        events: list[MemoryEvent] = []
        seen_roots: set[str] = set()

        for raw_root in project_roots:
            root = Path(raw_root).expanduser().resolve()
            root_key = str(root).lower()
            if root_key in seen_roots or not root.exists() or not (root / ".git").exists():
                continue
            seen_roots.add(root_key)
            commits = self._read_git_log(root, days_back=days_back, max_commits=max_commits_per_project)
            if not commits:
                continue
            events.extend(self._group_commits_by_day(root, commits))
        return events

    def _read_git_log(
        self,
        project_root: Path,
        *,
        days_back: int,
        max_commits: int,
    ) -> list[dict[str, str]]:
        cmd = [
            "git",
            "-C",
            str(project_root),
            "log",
            f"--since={max(1, int(days_back))} days ago",
            f"-n{max(1, int(max_commits))}",
            "--no-merges",
            "--pretty=format:%H%x1f%aI%x1f%s%x1e",
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        if proc.returncode != 0 or not proc.stdout.strip():
            return []

        commits: list[dict[str, str]] = []
        for entry in proc.stdout.split("\x1e"):
            cleaned = entry.strip()
            if not cleaned:
                continue
            parts = cleaned.split("\x1f")
            if len(parts) < 3:
                continue
            sha, iso_ts, subject = parts[0].strip(), parts[1].strip(), parts[2].strip()
            if len(sha) >= 7 and len(iso_ts) >= 10 and subject:
                commits.append({"sha": sha[:12], "timestamp": iso_ts[:19], "day": iso_ts[:10], "subject": subject})
        return commits

    @staticmethod
    def _group_commits_by_day(project_root: Path, commits: list[dict[str, str]]) -> list[MemoryEvent]:
        by_day: dict[str, list[dict[str, str]]] = defaultdict(list)
        for c in commits:
            by_day[c["day"]].append(c)

        project_name = project_root.name or str(project_root)
        root_str = str(project_root)
        out: list[MemoryEvent] = []

        for day, day_commits in sorted(by_day.items()):
            ordered = sorted(day_commits, key=lambda x: x["timestamp"])
            subjects = [c["subject"] for c in ordered]
            shas = [c["sha"] for c in ordered]
            if len(ordered) == 1:
                title = f"[{project_name}] Git 提交：{subjects[0][:56]}"
            else:
                title = f"[{project_name}] {len(ordered)} 次 Git 提交：{subjects[-1][:48]}"
            summary = f"项目 {project_name} 在 {day} 完成 {len(ordered)} 次代码提交：" + "；".join(subjects[:5])
            process_steps = [f"[{c['timestamp'][11:16]} {c['sha'][:7]}] {c['subject']}" for c in ordered[:6]]
            decisions = [
                c["subject"][:120]
                for c in ordered
                if re.match(r"^(?:feat|refactor|arch|perf|build|v\d)", c["subject"], re.IGNORECASE)
            ][:4]
            pitfalls = [
                c["subject"][:120]
                for c in ordered
                if re.match(r"^(?:fix|hotfix|bugfix|revert)", c["subject"], re.IGNORECASE)
            ][:4]
            seed = f"git:{root_str.lower()}:{day}"
            event_id = f"evt:{day}:git{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:8]}"

            out.append(
                MemoryEvent(
                    event_id=event_id,
                    day=day,
                    title=title[:72],
                    summary=summary[:380],
                    occurred_at=ordered[0]["timestamp"],
                    importance=0.84,
                    event_kind="decision" if decisions else "task",
                    source_origin="workspace_activity",
                    source_turns=len(ordered),
                    confidence=0.95,
                    decisions=decisions,
                    pitfalls=pitfalls,
                    process_steps=process_steps,
                    fact_claims=[],
                    entities=[project_name],
                    related_paths=[root_str],
                    provenance=[
                        ProvenancePointer(
                            source_path=f"git://{root_str}",
                            record_ids=shas[:10],
                            session_id=f"git:{project_name}",
                            time_start=ordered[0]["timestamp"],
                            time_end=ordered[-1]["timestamp"],
                            excerpt="\n".join(process_steps)[:400],
                        )
                    ],
                )
            )
        return out
