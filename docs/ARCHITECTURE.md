# `dsh-memgraph` v3 分层架构、设计范式、代码隔离与功能界限规范

> 本文档是 `dsh-memgraph`（v0.3.0）的权威架构设计说明，完整定义了**六边形架构（Ports & Adapters）+ CQRS（读/写/治理三通道分离）**的六层结构、每一层融合的 2025–2026 前沿设计思想与“必须做 / 严禁做”功能界限、**强代码隔离机制（防止改一处函数波及隔壁层）**、多会话并发与打断恢复策略，以及与 DeepSeek Harness（`dsh`）的对接协议。

---

## 1. 总体架构全景（六层 + 三通道 + 正交多视图）

```mermaid
flowchart TB
    subgraph L5["L5 编排、多协议与可观测层 (app/ & transport/ & integrations/)"]
        TRANS["transport/: CLI / Stdio MCP (Tools+Resources+Cancel) / Local HTTP Daemon + Idle Sleep Worker / Flow & 3D Holo UI"]
        PLUGIN["app/plugin.py (SDK 门面 + MEMORY_INDEX.md 投影) & app/telemetry.py (OTel traceparent + SSE Hub)"]
        CONTAINER["app/container.py (唯一装配根 Composition Root) + EventBus"]
    end

    subgraph L4["L4 裁决、多路检索与上下文工程层 (retrieval/ — 严格只读通道)"]
        GROUND["ContextGrounder (cwd/项目锚定 + 日期窗口 + UUID 误触防护)"]
        ARBITER["TwoStageArbiter (Local/Global + MAGMA 活跃视图路由 + SimpleMem Token 预算)"]
        ARMS["多路召回: GraphPPRArm (视图加权+SYNAPSE侧抑制) + LexicalFTSArm + SemanticVectorArm"]
        FUSION["RRFFusionEngine (RRF + Late Interaction MaxSim + MMR去冗余 + CRAG自纠错门控 + 按需溯源水合)"]
    end

    subgraph L2["L2 正交多视图图谱与演化层 (graph/)"]
        L2A["L2A OnlineDeltaGraphBuilder + TemporalConflictResolver (MAGMA四视图 + 双时态失效 + Hindsight信念计数 + Foresight节点)"]
        L2B["L2B GraphScopeView (实现 GraphScopePort: Local Subgraph / Global Graph)"]
        L2C["L2C ConsolidationPipeline (实体消歧 / 社区聚类 / 来源感知衰减 / Sleep-Time 技能提炼与 A-MEM 跨天演化)"]
    end

    subgraph L1["L1 感知与摄取层 (ingestion/ — 写通道双源，子层互不可见)"]
        L1A["L1A summarization/ (Deny-First门控 / SimpleMem去指代+绝对时间 / EverMemOS Foresight / 认知分层 / 强制溯源)"]
        L1B["L1B directory/ (.gitignore / Coalescer / Stat-Merkle外部漂移指纹 / 文件头微摘要 / Aider Repo Map PageRank / Scoped Rules)"]
    end

    subgraph L0["L0 领域契约与端口层 (domain/ — 零外部依赖核心)"]
        MODELS["models.py (认知三分法 MemoryLayer / MAGMA GraphView / 强类型节点与双时态边 / OTel字段) + config/events/cancellation"]
        PORTS["ports.py (RawMemory / SummaryStore / DirectoryStore / GraphStore / GraphScope / SearchIndex / LLM / Embedding / FSWatcher / Observer)"]
    end

    subgraph L3["L3 混合存储与外部适配层 (adapters/ — SQLite Schema v3)"]
        SQL["storage/: SQLite WAL + FTS5 BM25 + Int8 BLOB 向量 + Late Interaction MaxSim + Event-Sourced Log"]
        RAW["raw_memory/: LocalFileMemoryAdapter (dsh只读 + zstd桥接) + GitWorkspaceActivityAdapter"]
        WATCH["watcher/: Watchdog / Polling 适配器"]
        LLM["llm/: OpenAI-compat LLM & 本地 256维双语特征哈希 Embedding"]
    end

    TRANS --> PLUGIN --> CONTAINER
    CONTAINER --> L1A & L1B & L2C & L4
    L1A -->|"EventBus: SummarizationDelta"| L2A
    L1B -->|"EventBus: DirectoryDelta"| L2A
    L2A --> L2B
    L2C --> L2B
    GROUND --> ARBITER --> ARMS --> FUSION

    L1A & L1B & L2A & L2B & L2C & L4 -.->|"严格只依赖 L0 domain/"| L0
    L3 -.->|"实现 L0 Ports"| L0
```

---

## 2. 强代码隔离设计（防止修改函数波及隔壁层）

为了保证“**任意一层内部重构、改函数名、换算法时，隔壁层一行代码都不用改**”，本项目落地了 5 条硬性工程隔离机制：

### 2.1 严格的导入白名单（依赖倒置铁律）

| 当前层 | 目录 | 允许导入的内部包 | 说明 |
| :--- | :--- | :--- | :--- |
| **L0 领域与端口** | `domain/` | **无（仅纯 Python 标准库）** | 严禁导入 `sqlite3` / `urllib` / `http` / `socket` / `subprocess` / `watchdog` 及任何内部层 |
| **L1A 总结子层** | `ingestion/summarization/` | 仅 `domain/` | 严禁导入 `ingestion/directory/`、`graph/`、`retrieval/`、`adapters/`、`app/` |
| **L1B 目录子层** | `ingestion/directory/` | 仅 `domain/` | 严禁导入 `ingestion/summarization/`、`graph/`、`retrieval/`、`adapters/`、`app/` |
| **L2 关系与图谱层** | `graph/` | 仅 `domain/` | 严禁导入 `ingestion/`、`retrieval/`、`adapters/`、`app/` |
| **L3 外部适配层** | `adapters/` | 仅 `domain/` | 严禁反向导入 `ingestion/`、`graph/`、`retrieval/`、`app/` |
| **L4 裁决与检索层** | `retrieval/` | 仅 `domain/` | 通过 L0 `GraphScopePort` 读取图谱视图，严禁导入 `graph/`、`ingestion/`、`adapters/`、`app/` |
| **L5A 装配根** | `app/container.py` | 唯一允许跨层装配的 Composition Root | `app/plugin.py`、`app/telemetry.py`、`app/event_bus.py` 仅依赖 `domain/` |
| **L5B 协议传输层** | `transport/` | 仅 `domain/` 与 `app/` | CLI / MCP / HTTP Daemon / UI 不得直接触碰底层实现 |

### 2.2 五大防波及隔离手段
1. **跨层调用全部接口化（Ports）**：L4 仅依赖 `GraphScopePort` / `GraphStorePort` / `SearchIndexPort`，L3 Watcher 通过回调接收过滤规则，无跨层具体类依赖。
2. **最小配置隔离（Per-Layer Config）**：每一层只接收专属子配置（如 `SummarizationConfig`、`DirectoryConfig`、`ArbitrationConfig`、`ConsolidationConfig`）。
3. **写通道 Delta 事件总线解耦**：L1A 发布 `SummarizationDelta`，L1B 发布 `DirectoryDelta`，由 `EventBus` 在单写锁下投递 L2A。
4. **强类型契约访问器**：`GraphNode` 与 `TemporalGraphEdge` 暴露 `summary_text`、`importance_score`、`related_paths_list`、`provenance_list`、`searchable_text`、`claim_predicate`、`graph_view`，杜绝跨层裸字典隐式耦合。
5. **自动化 AST 架构边界守卫**：固化在 `tests/test_architecture_boundaries.py`，每次跑测试通过 AST 扫描全部源码，发现任意越界导入立即失败。

---

## 3. 各层设计范式与功能界限（v0.3.0）

### 3.1 逐层引入的 2025–2026 核心思想映射

| 层级 | 引入的设计范式 | 核心落地机制 |
| :--- | :--- | :--- |
| **L0 领域层** | **认知记忆三分法（EverMemOS / Hindsight）+ MemCube 资源模型 + MAGMA 多视图** | `MemoryLayer(episodic/semantic/procedural)`、`GraphView(spatial/temporal/causal/semantic)`、`NodeType.PROCEDURAL/FORESIGHT`、`EdgeType.CAUSED_BY/RESOLVED_BY/IMPORTS/FOLLOWS_UP`、`support_count` |
| **L1A 总结层** | **SimpleMem 语义无损压缩 + EverMemOS Foresight + Deny-First 写门控** | `normalize_semantic_text()`（相对日期绝对化 + 同情景指代补全）、`extract_foresight_items()`（待办/承诺抽取）、`classify_memory_layer()`、来源物理隔离（`user_fact`/`workspace_activity`/`tool_log`/`agent_output`） |
| **L1B 目录层** | **Aider Repo Map + Anthropic Progressive Disclosure + Stat-Merkle 漂移检测** | `compute_directory_file_ranks()`（≤2KB 轻量依赖图 PageRank）、`extract_scoped_rules()`（`AGENTS.md`/`CLAUDE.md` 目录级规则）、`extract_file_brief()`（≤1KB 文件头微摘要）、`compute_directory_fingerprint()`（含 `.git/HEAD` & `.git/index`） |
| **L2 图谱层** | **Zep/Graphiti 双时态 + MAGMA 正交多图 + A-MEM 记忆演化 + Letta Sleep-Time Compute** | 边持久化 `graph_view`；`FACT_CLAIM` 冲突非破坏性失效 + 重复验证强化 `support_count`；`sleep_time.py` 空闲提炼 `PROCEDURAL` 避坑卡片并建立跨天 `RESOLVED_BY` 因果演进边 |
| **L3 存储层** | **Local-First Event-Sourced Projection + 量化 BLOB 向量 + Late Interaction** | `SCHEMA_VERSION = 3`；`search_vectors` 采用 Int8 标量量化 `embedding_blob`（兼容旧 JSON 回退）；`rerank_late_interaction()` 纯 stdlib ColBERT-style MaxSim；`memory_event_log` 追加式投影审计日志 |
| **L4 检索层** | **MAGMA 策略路由 + SYNAPSE 扩散激活与侧抑制 + CRAG 三态自纠错门控** | `select_active_views()` + `estimate_token_budget()`；PPR 边权按活跃视图加权 `1.45×/0.55×` + 侧抑制去同质回声；RRF 融合 MaxSim + MMR；`evaluate_crag()` 对模糊命中自动扩视图补查、对无关噪音标记 `incorrect` 静默抑制注入 |
| **L5 接入层** | **MCP Resources & Subscriptions + OpenTelemetry GenAI + Filesystem-Native 投影** | MCP `resources/list` / `resources/read` / `resources/subscribe`；W3C `_meta.traceparent` / HTTP `traceparent` 全链路透传；≤200 行 `MEMORY_INDEX.md` 自动物化；3D 赛博全息图谱 + SSE 执行流 UI |

### 3.2 各层“必须做 / 严禁做”功能界限

| 层级 | 模块路径 | 必须做（DO） | 严禁做（DON'T） | 可独立热插拔项 |
| :--- | :--- | :--- | :--- | :--- |
| **L0 领域与端口** | `domain/` | 纯领域模型、认知分类、正交视图、Delta 事件、取消令牌、Ports | 任何 IO、SQL、网络、第三方 SDK、业务编排 | —（稳定核心） |
| **L1A 总结子层** | `ingestion/summarization/` | 只读扫 `dsh` 日志、Deny-First 门控、SimpleMem 压缩、Foresight 提取、强制溯源、发 `SummarizationDelta` | 修改 `dsh` 原始记录、扫描工作区目录、直写图谱表、参与查询路由 | `DayExtractorPort`、`RawMemoryPort` |
| **L1B 目录子层** | `ingestion/directory/` | 监听 `watch_roots`、Stat-Merkle 漂移指纹、≤1KB 文件头微摘要、≤2KB 轻量导入 PageRank、`AGENTS.md` 规则提取 | 做全量 AST/源码语义解析、读 `dsh` 日志、直写图谱表 | `FSWatcherPort`、项目标记与微摘要规则 |
| **L2 关系与图谱层** | `graph/` | 增量写入多视图节点与双时态边、Hindsight 信念强化、Local/Global 视图、Sleep-Time 技能提炼与 A-MEM 演化 | 读原始文件/扫盘、做查询路由、编写底层 SQL | 构图策略、消歧/社区/Sleep-Time 算法 |
| **L3 混合适配层** | `adapters/` | SQLite WAL/FTS5/Int8 BLOB/MaxSim/EventLog、只读文件与 Git 里程碑、Watchdog/Polling、LLM/Embedding 适配 | 包含业务路由策略、写门控规则或提示词模板 | 图库（Kuzu/Neo4j）、向量引擎、LLM 提供商 |
| **L4 裁决与检索层** | `retrieval/` | 上下文锚定、MAGMA 视图路由、视图加权 PPR + FTS5 + Vector、RRF + MaxSim + 侧抑制 + CRAG 门控、按需水合 | 产生任何写副作用、解析原始会话格式、耦合传输协议 | `TwoStageArbiter`、Recall Arms、RRF/CRAG 评估器 |
| **L5 编排与接入层** | `app/` & `transport/` | DI 装配、单写锁、MCP Tools/Resources、HTTP Daemon + 空闲 Sleep 调度、OTel `traceparent`、UI 渲染、`MEMORY_INDEX.md` | 编写底层检索/构图/压缩算法 | 传输协议（MCP / CLI / HTTP / DSH Bridge） |

---

## 4. 多会话并发安全与分阶段打断恢复

1. **并发模型**：共享单实例 `LocalHTTPDaemon` + SQLite WAL + 显式 `BEGIN IMMEDIATE` + 单写锁 `write_lock`（串行化写通道，只读 `query()` 无锁并发）；SSE `/events` 与 `/status` 按 `session_id` 严格隔离。
2. **分阶段协作取消（`CancellationToken` + MCP `notifications/cancelled` + HTTP `POST /cancel`）**：
   - **L4 读通道（`immediate_abort`）**：任意阶段立即中止，零写入副作用，HTTP 返回 `499`。
   - **L1 同步摄取（`watermark_preserved`）**：中止后不推进水位线，下次同步自动幂等续传。
   - **L2A 增量构图（`atomic_shield_boundary`）**：单天事务内受 `token.shield()` 保护原子提交，边界安全停止，图谱绝不撕裂。
   - **L2C 治理与 Sleep-Time（`checkpoint_paused`）**：4 个独立原子检查点（`c_entity` / `c_community` / `c_decay` / `c_sleep`），已完成阶段成果自动保留。

---

## 5. 与 DeepSeek Harness (`dsh`) 的集成接口

1. **原生 Cordis 桥接插件（`integrations/dsh-sidebar-ui/`，推荐）**：
   - 自动拉起共享本地 Python Daemon（内置完整 `py_src/dsh_memgraph`，零手动依赖，自动复用 DSH 内置 Python 3.12 与 Node v24 原生 zstd 桥接，默认开启 120s 空闲 Sleep-Time 巩固）。
   - 通过 `llm/stream` 实现 **3-Tier 自适应 Fast-Path 记忆注入**：结合 CRAG 门控（`incorrect` 静默跳过）、单一无冲突冷启动工作区盘点策略、`Scoped Rules` / `Procedural Playbooks` / `Foresight` 分区展示与同轮 Prompt Cache 冻结。
   - 注册 11 个原生 Agent 工具：`memory_query`、`memory_sync`、`memory_consolidate`、`memory_detail`、`memory_days`、`memory_projects`、`memory_locate_dir`、`memory_dir_tree`、`memory_graph_stats`、`memory_recall_audit`、`memory_bundle_sync`。
   - 在 DSH `webServer` 挂载 `/memgraph/*` 同源代理路由（含 `/ui`、`/graph3d`、`/events`、`/resources`、`/procedural`、`/foresight`、`/memory-index`、`/event-log` 等），并在左侧边栏注册「记忆图谱」按钮（悬浮 Modal + 一键右侧停靠栏）。
2. **标准 MCP 协议（`dsh-memgraph mcp`）**：
   - 完整实现 `tools/list`、`tools/call`、`resources/list`、`resources/read`、`resources/subscribe`、`resources/unsubscribe`、`notifications/cancelled` 及 W3C `params._meta.traceparent` 链路透传。
3. **只读本地数据源**：直接读取 `$DSH_HOME/sessions/` 与工作区只读 Git 历史，严禁回写 `dsh` 原生目录。
