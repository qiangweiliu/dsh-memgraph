# `dsh-memgraph` v2 分层架构、代码隔离与功能界限规范

> 本文档是 `dsh-memgraph` v2 的权威架构设计说明，定义了**六边形架构（Ports & Adapters）+ CQRS（读/写/治理三通道分离）**的完整分层、每一层的详细设计与“必须做 / 严禁做”功能界限、**强代码隔离机制（防止改一处函数波及隔壁层）**以及与 DeepSeek Harness (`dsh`) 的对接接口。

---

## 1. 总体架构全景（六层 + 三通道）

```mermaid
flowchart TB
    subgraph L5["L5 编排与多协议接入层 (app/ & transport/)"]
        TRANS["transport/: CLI / stdio MCP / Local HTTP Daemon"]
        PLUGIN["app/plugin.py (SDK 统一门面)"]
        CONTAINER["app/container.py (唯一装配根 Composition Root) + EventBus"]
    end

    subgraph L4["L4 裁决与多路检索层 (retrieval/ — 严格只读通道)"]
        GROUND["ContextGrounder (锚定 cwd/项目/时间)"]
        ARBITER["TwoStageArbiter (规则引擎 + 可选 LLM)"]
        ARMS["多路召回: GraphPPRArm + LexicalFTSArm + SemanticVectorArm"]
        FUSION["RRFFusionEngine (RRF 融合 + 时效衰减 + 升级门控 + 按需水合)"]
    end

    subgraph L2["L2 关系与时序图谱层 (graph/)"]
        L2A["L2A OnlineDeltaGraphBuilder + TemporalConflictResolver (增量构图 + 双时态失效)"]
        L2B["L2B GraphScopeView (实现 GraphScopePort: Local Subgraph / Global Graph)"]
        L2C["L2C ConsolidationPipeline (后台治理: 实体消歧 / 社区摘要 / 边衰减归档)"]
    end

    subgraph L1["L1 感知与摄取层 (ingestion/ — 写通道双源，子层互不可见)"]
        L1A["L1A summarization/ (水位线 / 按天事件与事实声明 / 强制溯源守卫 / MD 导出)"]
        L1B["L1B directory/ (.gitignore / 去抖合并 Coalescer / 项目识别 / inode 抗断链)"]
    end

    subgraph L0["L0 领域契约与端口层 (domain/ — 零外部依赖核心)"]
        MODELS["models.py (强类型节点/双时态边/契约访问器) + config.py + events.py + exceptions.py"]
        PORTS["ports.py (RawMemory / SummaryStore / DirectoryStore / GraphStore / GraphScope / SearchIndex / LLM / Embedding / FSWatcher / DayExtractor)"]
    end

    subgraph L3["L3 混合存储与外部适配层 (adapters/)"]
        SQL["storage/: SQLite WAL + FTS5 BM25 + 本地余弦向量"]
        RAW["raw_memory/: LocalFileMemoryAdapter (dsh 只读)"]
        WATCH["watcher/: Watchdog / Polling 适配器"]
        LLM["llm/: OpenAI-compatible LLM & Embedding 适配器"]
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
| **L0 领域与端口** | `domain/` | **无（仅 Python 标准库）** | 严禁导入 `sqlite3` / `urllib` / `http` / `watchdog` 及任何其他内部层 |
| **L1A 总结子层** | `ingestion/summarization/` | 仅 `domain/` | 严禁导入 `ingestion/directory/`、`graph/`、`retrieval/`、`adapters/`、`app/` |
| **L1B 目录子层** | `ingestion/directory/` | 仅 `domain/` | 严禁导入 `ingestion/summarization/`、`graph/`、`retrieval/`、`adapters/`、`app/` |
| **L2 关系与图谱层** | `graph/` | 仅 `domain/` | 严禁导入 `ingestion/`、`retrieval/`、`adapters/`、`app/` |
| **L3 外部适配层** | `adapters/` | 仅 `domain/` | 严禁反向导入 `ingestion/`、`graph/`、`retrieval/`、`app/` |
| **L4 裁决与检索层** | `retrieval/` | 仅 `domain/` | 通过 L0 `GraphScopePort` 读取图谱视图，严禁导入 `graph/`、`ingestion/`、`adapters/`、`app/` |
| **L5A 装配根** | `app/container.py` | 唯一允许跨层装配的 Composition Root | 其他 `app/*.py`（如 `app/plugin.py`、`app/event_bus.py`）只依赖 `domain/` |
| **L5B 协议传输层** | `transport/` | 仅 `domain/` 与 `app/plugin.py` | CLI / MCP / HTTP Daemon 不得直接触碰任何底层服务 |

### 2.2 五大防波及隔离手段
1. **跨层调用全部接口化（Ports）**：
   - L4 检索层不直接依赖 L2 的 `GraphScopeView`，而是依赖 L0 的 `GraphScopePort`（返回强类型的 `AnchorResolution`、`LocalSubgraphView`、`GlobalGraphView`）。
   - L3 Watcher 适配器不直接导入 L1B 的 `matcher.py`，而是通过 `FSWatcherPort.start(..., should_ignore=predicate)` 接收过滤回调。
2. **最小配置隔离（Per-Layer Config）**：
   - 纯配置对象位于 L0 `domain/config.py`；每一层**只接收属于自己的子配置**（如 `SummarizationService` 只接收 `SummarizationConfig` + `daily_export_dir`，不依赖全局 `MemGraphConfig`）。
3. **写通道用 Delta 事件总线解耦（L1 → EventBus → L2A）**：
   - L1A 产出 `SummarizationDelta`，L1B 产出 `DirectoryDelta`，由 `EventBus` 投递给 L2A `OnlineDeltaGraphBuilder`，L1 与 L2 彼此不持有对方引用。
4. **强类型节点/边契约访问器**：
   - `GraphNode` 与 `TemporalGraphEdge` 在 L0 `domain/models.py` 暴露强类型只读契约属性（`summary_text`、`importance_score`、`related_paths_list`、`provenance_list`、`searchable_text`、`claim_predicate`），杜绝 L2 与 L4 之间靠裸字符串字典 key 隐式耦合。
5. **自动化 AST 架构边界守卫测试**：
   - 固化在 `tests/test_architecture_boundaries.py` 中：每次运行测试都会通过 Python AST 遍历 `src/dsh_memgraph/**/*.py`，只要出现任何一条违规跨层导入（含 L1A↔L1B 互相导入、L0 出现 IO 模块导入、非 `container.py` 跨层引用），测试立即失败拦截。

---

## 3. 业界设计依据与逐层功能界限

### 3.1 业界参考映射
- **Zep / Graphiti**：双时态知识图谱（`valid_at` / `invalid_at` / `created_at` / `supersedes_edge_id`）+ 非破坏性事实失效 + 社区摘要。
- **Microsoft GraphRAG & LightRAG**：Local Search（项目内邻域）vs Global Search（全局跨项目与社区摘要）双轨检索 + KV/FTS5/Vector/Graph 混合增量存储。
- **HippoRAG**：海马体索引-原文分离（图谱只存摘要与关系，原文留 `dsh` 本地通过 `ProvenancePointer` 回查）+ 单步多跳 **Personalized PageRank（PPR）**。
- **Cognee**：在线增量写入与后台演化治理管线（`Consolidation`，类 `Memify`）解耦。

### 3.2 各层详细职责与功能界限（DO / DON'T）

| 层级 | 模块路径 | 唯一主导职责 | 必须做（DO） | 严禁做（DON'T） | 可独立热插拔项 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **L0 领域与端口** | `domain/` | 全系统契约与端口抽象 | 纯领域模型、双时态边、Delta 事件、配置对象、异常与 Ports、隔离/溯源不变量 | 任何 IO、SQL、网络、第三方 SDK、业务流程编排 | —（稳定核心） |
| **L1A 总结子层** | `ingestion/summarization/` | 时间维提炼与读写分离 | 只读扫描 `dsh` 记忆、水位线去重、按天提炼事件与 `FactClaim`、强制溯源守卫、导出每日 MD、发 `SummarizationDelta` | 写回/修改 `dsh` 原文、扫描目录树、直接操作图谱表、参与查询路由 | `DayExtractorPort`、`RawMemoryPort` |
| **L1B 目录子层** | `ingestion/directory/` | 空间维实时拓扑跟踪 | 受控监听 `watch_roots`、解析 `.gitignore`、去抖合并（`Coalescer`）、识别项目根、OS inode 抗断链迁移、发 `DirectoryDelta` | 读业务代码内容语义、读 `dsh` 记忆日志、直接操作图谱表 | `FSWatcherPort`、项目标记规则 |
| **L2 关系与图谱层** | `graph/` | 双时态增量构图与演化治理 | 消费 Delta 增量 upsert、双时态冲突非破坏性失效、维护 Local/Global 作用域视图、离线实体消歧与社区摘要及边衰减归档 | 读原始文件/扫盘、做查询路由、编写底层 SQL/Cypher | 构图规则、实体消歧/社区聚类算法 |
| **L3 混合适配层** | `adapters/` | 外部引擎与存储具体实现 | SQLite（WAL + FTS5 BM25 + 本地余弦向量）、只读文件读取、Watchdog/Polling、OpenAI-compat LLM/Embedding | 包含业务路由规则、重要度算法或目录业务策略 | 图库（Kuzu/Neo4j）、向量库（LanceDB）、LLM/Embedding |
| **L4 裁决与检索层** | `retrieval/` | 策略裁决与多路只读召回 | 上下文锚定、两级裁决（规则 + 可选 LLM）、PPR + FTS5 + Vector 多路召回、RRF 融合与局部→全局升级门控、按需溯源水合 | 产生任何图谱/摘要写副作用、解析原始日志格式、耦合传输协议 | `TwoStageArbiter`、单个 Recall Arm、RRF/重排策略 |
| **L5 编排与接入层** | `app/` & `transport/` | DI 装配与多协议边界 | `container.py` 组装依赖、`EventBus` 调度、SDK / CLI / stdio MCP / Local HTTP Daemon 协议编解码 | 编写核心检索、构图、摘要或裁决逻辑 | 传输协议（MCP / CLI / HTTP / SDK / DSH Bridge） |

---

## 4. 与 DeepSeek Harness (`dsh`) 的公开接口对接

针对 DeepSeek Harness（基于 Cordis 的插件框架），本项目的 L5 接入层与 L1A 只读适配器可直接对接以下 4 类公开接口：

1. **MCP 客户端桥接（`@deepseek-ai/dsh-mcp-client`）**：直接挂载 `dsh-memgraph mcp`（stdio），自动暴露 `memory_query`、`memory_detail`、`memory_sync`、`memory_consolidate`、`memory_days`、`memory_graph_stats`。
2. **外部生命周期 Hook（`@deepseek-ai/dsh-hook-protocol` / `dsh-hooks-plugin`）**：在 `UserPromptSubmit` 调用 `dsh-memgraph serve` 的 `POST /query` 自动注入局部/全局记忆，在 `SessionEnd` 调用 `POST /sync`。
3. **原生 Cordis 桥接插件（推荐长期形态）**：通过薄 TypeScript Cordis 插件挂接 `agent/pre-step`、`ctx.systemPrompt.section()`、`ctx.tools.register()`、`session/event` 与 `cordis.patch.yml`，转发至本地 Python HTTP Daemon。
4. **`$DSH_HOME` 只读数据源**：直接将 `$DSH_HOME/sessions/` 或 `$DSH_HOME/memory/` 配置为 L1A 的只读 `raw_memory_dir`。
5. **侧边栏实时执行流程 UI 插件（`integrations/dsh-sidebar-ui/`）**：
   - 在 L0 `domain/ports.py` 新增只读观测端口 `ExecutionObserverPort`（L1/L2/L4 零 UI/HTTP 耦合，仍 100% 通过 AST 边界守卫）。
   - L5A `app/telemetry.py`（`ExecutionTraceHub`）以线程安全环形缓冲 + SSE 广播（`GET /events`）实时追踪 `Query`、`Sync`、`Consolidate` 三条链路每个节点的执行状态（`idle / running / done / escalated / skipped / error`）与耗时。
   - L5B `transport/flow_ui.py` 在 `GET /ui` 提供零外部 CDN 依赖的交互式 SVG 执行流程图与内置调试操作台。
   - DSH 客户端插件 `@dsh-memgraph/dsh-sidebar-ui` 在左侧栏 `sidebar.panellist.actions` 注册带实时状态徽章的按钮，点击默认弹出悬浮 Modal，并支持一键切换停靠到 DSH 右侧栏（`ctx.sidebarRight.openTab`）。
