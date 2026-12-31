# dsh-memgraph (v0.3.0)

基于 **六边形架构（Ports & Adapters）+ CQRS 三通道分离 + MAGMA 正交多视图双时态知识图谱** 的 DeepSeek Harness（`dsh`）全局记忆插件。纯 Python 3.10+ 标准库 + SQLite（WAL + 原生 FTS5 + Int8 量化 BLOB 向量 + Late Interaction MaxSim），**零强制外部依赖，支持 100% 离线安装与运行**。

---

## v0.3.0 六层架构与最新设计范式总览

- **L0 `domain/`（领域契约与端口层，零外部依赖）**
  - **认知记忆三分法（Cognitive Memory Taxonomy）**：显式区分 `episodic`（情景经历）/ `semantic`（语义事实与偏好）/ `procedural`（可复用避坑经验）与 MemCube 作用域（`user` / `project` / `global`）。
  - **MAGMA 四正交图视图（`GraphView`）**：`spatial`（目录与代码依赖）、`temporal`（时间轴）、`causal`（`CAUSED_BY` / `RESOLVED_BY` 因果演进）、`semantic`（实体/事实/社区/Foresight）。
  - 双时态边契约（`TemporalGraphEdge`）、协作取消令牌（`CancellationToken`）、W3C OTel `traceparent` 字段与全部抽象 `Ports`。
- **L1 `ingestion/`（写通道双源，L1A 与 L1B 物理互不可见）**
  - **L1A 总结子层（`ingestion/summarization/`）**：只读扫描 `dsh` 原始会话（原生支持 Python 3.14 `zstd` 与 Node v24 离线桥接）、Deny-First 写门控防自污染、**SimpleMem 语义无损压缩**（相对时间绝对化 + 同情景指代消歧）、**EverMemOS Foresight** 未闭环待办提取、强制溯源指针（`ProvenancePointer`）与每日 Markdown 原子导出。
  - **L1B 目录子层（`ingestion/directory/`）**：受控监听 `watch_roots`、`.gitignore` 过滤、滑动窗口去抖合并（`Coalescer`）、非标准项目识别（`readme+code` / `*.sln` 等）、`os.scandir()` **Stat-Merkle 外部修改漂移指纹**（含 `.git/HEAD` & `.git/index`）、≤1KB **文件头微摘要（`file_briefs`）**、**Aider Repo Map 轻量依赖图 PageRank**（`file_ranks`）及 **Anthropic Scoped Rules**（`AGENTS.md` / `CLAUDE.md` / `.dshrules`）。
- **L2 `graph/`（多视图关系与双时态图谱层）**
  - **L2A 在线增量构图（`delta_builder.py` / `temporal.py`）**：消费 `EventBus` Delta 增量写入正交视图边、物化 `FORESIGHT` 节点、执行 **Zep/Graphiti 双时态冲突失效** 与 **Hindsight 信念支持计数强化**（`support_count`）。
  - **L2B 作用域视图（`scope.py`）**：物理隔离项目内 **Local Subgraph** 与跨项目跨时间的 **Global Graph**。
  - **L2C 后台治理与 Sleep-Time Compute（`consolidation/`）**：实体别名消歧、标签传播社区聚类、来源感知边权重衰减与跨天 `agent_output` 去重，以及 **Letta Sleep-Time Compute（`sleep_time.py`）**——自动从历史踩坑轨迹提炼 `PROCEDURAL` 避坑卡片、执行 **A-MEM 跨天回顾演化（`RESOLVED_BY`）** 并校准多证据信念权重（守护进程空闲时自动低优先级运行）。
- **L3 `adapters/`（混合存储与外部适配层，SQLite Schema v3）**
  - 单文件 SQLite（WAL + `BEGIN IMMEDIATE` + `schema_migrations v3` + FTS5 BM25 + **Int8 标量量化 BLOB 向量** + **ColBERT 风格 Late Interaction MaxSim 词元精排** + **Event-Sourced 追加式投影日志 `memory_event_log`**）。
  - 只读 Git 提交里程碑桥接、Watchdog/Polling 目录监听、OpenAI-compatible LLM & 本地 256 维双语特征哈希 Embedding。
- **L4 `retrieval/`（严格只读通道：裁决 + 检索 + 上下文工程）**
  - 上下文锚定（含 UUID/十六进制 ID 误触日期防护）→ **MAGMA 视图策略路由 + SimpleMem 意图 Token 预算** → 三路召回（视图加权 PPR + FTS5 BM25 + Int8 Vector）→ **RRF + Late Interaction MaxSim + SYNAPSE 侧抑制/MMR 去冗余** → **CRAG 三态自纠错门控**（`correct` / `ambiguous` 扩视图补查 / `incorrect` 静默抑制注入）→ 按需原文溯源水合（Provenance Hydration）与 `stale_paths` 陈旧路径护栏。
- **L5 `app/` & `transport/`（编排、多协议与可观测层）**
  - DI 容器装配（唯一允许跨层装配的 `app/container.py`）、**Filesystem-Native `MEMORY_INDEX.md`**（≤200 行人机可读总览）、**OpenTelemetry GenAI 语义规范（W3C `traceparent` 透传）**、Python SDK、CLI、**Stdio MCP Server（Tools + `resources/list` / `resources/read` / `resources/subscribe` + `notifications/cancelled`）**、本地 HTTP Daemon、SSE 实时执行流 UI 与 **3D 赛博全息网格知识图谱 UI**。

---

## 强代码隔离保障

- 除 `app/container.py` 作为唯一装配根外，**L1A（总结）、L1B（目录）、L2（图谱）、L3（适配）、L4（检索）全部只允许依赖 L0 `domain/` 契约与端口**，修改任意一层内部实现不会波及隔壁层。
- 内置自动化 AST 架构边界守卫测试 [tests/test_architecture_boundaries.py](tests/test_architecture_boundaries.py)，全仓 54 项自动化测试每次运行强制校验导入白名单。

---

## 100% 离线安装（GitHub Release）

从 [GitHub Releases](https://github.com/qiangweiliu/dsh-memgraph/releases) 下载对应产物，**无需访问 PyPI 或 npm，无需额外安装 Python 第三方库**（自动复用 DeepSeek Harness 内置的 Python 3.12 + SQLite FTS5 + Node v24 原生 zstd 桥接）：

### 方式 A：单文件极简安装（推荐）

将 `dsh-sidebar-ui-0.3.0.tgz` 拷贝到目标电脑（已内置完整 `py_src/dsh_memgraph` 后端源码），执行一条命令后重启 DSH Desktop 即可：

```powershell
dsh.cmd plugin --profile desktop add ./dsh-sidebar-ui-0.3.0.tgz
```

### 方式 B：全量离线包一键安装

- **Windows PowerShell**：下载并解压 `dsh-memgraph-v0.3.0-offline.zip` 到固定目录（如 `D:\dsh-memgraph`）：
  ```powershell
  Set-ExecutionPolicy -Scope Process Bypass
  .\scripts\install-offline.ps1
  # 重启 DeepSeek Harness Desktop 即可生效
  ```
- **Linux / macOS**：
  ```bash
  tar -xzf dsh-memgraph-v0.3.0-offline.tar.gz
  cd dsh-memgraph-v0.3.0
  chmod +x ./scripts/install-offline.sh
  ./scripts/install-offline.sh
  ```

---

## 快速开始（开发者源码模式）

```bash
cd dsh-memgraph
pip install -e .
# 可选：原生 OS 文件监听与测试工具
pip install -e ".[watch,dev]"

# 运行全量单元测试（含 AST 架构边界守卫与 v3 端到端测试）
python -m unittest discover -s tests -q

# 运行端到端演示
python examples/quickstart_demo.py
```

### CLI 与 MCP 常用命令

```bash
dsh-memgraph init --raw-dir ./dsh_memory --data-dir ./.dsh_memgraph --watch-root D:/workspace
dsh-memgraph sync
dsh-memgraph consolidate
dsh-memgraph query "当前项目的 Valkey 迁移方案？" --cwd D:/workspace/alpha-api/src/auth
dsh-memgraph query "alpha-api 之前用的是什么缓存？" --include-invalidated --hydrate
dsh-memgraph detail evt:2026-12-28:xxxxxxxxxx
dsh-memgraph export-graph
dsh-memgraph serve --host 127.0.0.1 --port 18765
# 多会话推荐：MCP 代理模式（支持 Tools + Resources 订阅 + notifications/cancelled + _meta.traceparent）
dsh-memgraph mcp --daemon-url http://127.0.0.1:18765 --session-id sess-1
```

### MCP Resources（标准资源订阅 URI）

| URI | MIME 类型 | 说明 |
| :--- | :--- | :--- |
| `memgraph://memory-index` | `text/markdown` | ≤200 行 `MEMORY_INDEX.md`（项目、Repo Map 枢纽、避坑经验、偏好、待办、近期日期） |
| `memgraph://workspace/tree` | `text/plain` | 带外部漂移新鲜度校验的紧凑目录树（Tree-as-a-Map） |
| `memgraph://preferences` | `application/json` | 免时间衰减的用户长期偏好与负向约束 |
| `memgraph://procedural/playbooks` | `application/json` | Sleep-Time 提炼的「现象 → 验证解法」避坑经验卡片 |
| `memgraph://foresight/pending` | `application/json` | EverMemOS 未闭环待办与前瞻提醒 |
| `memgraph://today` | `application/json` | 今日实质事件摘要 |

---

## 实时执行流与 3D 全息知识图谱 UI

启动本地 Daemon（`dsh-memgraph serve`）后，直接访问 **`http://127.0.0.1:18765/ui`** 或 **`http://127.0.0.1:18765/graph3d`**，或在 DSH Desktop 左侧边栏点击 **「记忆图谱」**：

- **实时执行流程图**：通过 SSE（`GET /events`）按会话隔离实时高亮 **Query 裁决流 / Sync 构图流 / Consolidate 治理流（含 Sleep-Time 节点）** 执行进度、耗时、CRAG/MAGMA 指标与 Token 分层统计，支持悬浮 Modal 与右侧停靠栏一键切换。
- **3D 赛博全息网格知识图谱（100% 离线）**：`≥2× DPR` 超采样 Canvas + 原生 ClearType 投影卡片，支持旋转/缩放/搜索/按类型与作用域筛选/双时态历史边回显。

详细架构规范、强代码隔离铁律与每层功能界限请查阅 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)，DSH 桥接插件说明见 [integrations/dsh-sidebar-ui/README.md](integrations/dsh-sidebar-ui/README.md)。
