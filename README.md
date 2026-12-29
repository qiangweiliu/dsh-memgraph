# dsh-memgraph (v2)

基于 **六边形架构（Ports & Adapters）+ CQRS 三通道分离 + 双时态知识图谱** 的 `dsh` 全局记忆插件。纯 Python 3.10+ 标准库 + SQLite（WAL + 原生 FTS5 + 本地向量表）即可零外部依赖开箱运行。

## v2 六层架构总览

- **L0 `domain/`**：零外部依赖的纯领域模型、双时态图契约（`TemporalGraphEdge`）、Delta 事件与抽象 `Ports`。
- **L1 `ingestion/`（写通道双源）**：
  - **L1A 总结子层**：严格隔离 `dsh` 只读原始记忆与插件衍生记忆，按水位线增量提炼每日重要事件、决策、事实声明（`FactClaim`）并强制绑定原文溯源指针（`ProvenancePointer`）。
  - **L1B 目录子层**：受控监听配置工作区，内置 `.gitignore` 过滤、滑动窗口去抖合并（Coalescer）、项目特征识别与 OS inode 抗断链重命名迁移。
- **L2 `graph/`（关系与时序图谱层）**：
  - **L2A 在线增量构图**：通过进程内 `EventBus` 消费 L1 Delta 局部增量更新，结合 **Zep/Graphiti 双时态冲突失效机制**（`valid_at` / `invalid_at`）非破坏性记录事实变更。
  - **L2B 作用域视图**：物理隔离项目内 **Local Subgraph** 与跨项目跨时间的 **Global Graph**。
  - **L2C 后台治理管线（Consolidation）**：实体别名消歧合并、标签传播社区聚类摘要与边权重时间衰减归档。
- **L3 `adapters/`**：SQLite（WAL + FTS5 BM25 + 本地余弦向量）、本地只读记忆适配器、Watchdog/Polling 监听适配器、OpenAI-compatible LLM & Embedding 适配器。
- **L4 `retrieval/`（读通道，严格只读）**：上下文锚定 → 两级裁决器（Rule + 可选 LLM）→ 多路并行召回（**HippoRAG 风格 PPR + SQLite FTS5 + 可选 Vector**）→ **RRF 融合与局部→全局升级门控** → 按需原文溯源水合（Provenance Hydration）。
- **L5 `app/` & `transport/`**：DI 容器装配（唯一允许跨层装配的 Composition Root）、EventBus、Python SDK、CLI、stdio MCP Server 与本地 HTTP Daemon。

## 强代码隔离保障

- 除 `app/container.py` 作为唯一装配根外，**L1A（总结）、L1B（目录）、L2（图谱）、L3（适配）、L4（检索）全部只允许依赖 L0 `domain/` 契约与端口**，任意一层修改内部函数不会波及隔壁层。
- 仓库内置自动化 AST 边界守卫测试 [test_architecture_boundaries.py](tests/test_architecture_boundaries.py)，每次运行测试自动校验全仓导入白名单，防止跨层耦合回退。

---

## 离线安装（GitHub Release 一键安装）

从 GitHub Releases 下载 **`dsh-memgraph-vX.Y.Z-offline.zip`**（Windows）或 **`dsh-memgraph-vX.Y.Z-offline.tar.gz`**（Linux/macOS），无需连接 PyPI 或 npm：

```powershell
# Windows PowerShell（解压到固定目录如 D:\dsh-memgraph 后进入该目录）
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install-offline.ps1
# 完成后重启 DeepSeek Harness Desktop 即可生效
```

```bash
# Linux / macOS
tar -xzf dsh-memgraph-v0.2.0-offline.tar.gz
cd dsh-memgraph-v0.2.0
chmod +x ./scripts/install-offline.sh
./scripts/install-offline.sh
```

> 离线包已内置纯 Python 标准库源码、`dsh_memgraph-*.whl`、`@dsh-memgraph/dsh-sidebar-ui` 插件与自动 `PYTHONPATH` 便携运行支持；Python 3.14+ 可零依赖原生读取 DSH `.zstd` 会话文件。

## 快速开始（开发者源码模式）

```bash
cd dsh-memgraph
pip install -e .
# 可选：原生 OS 文件监听与测试工具
pip install -e ".[watch,dev]"

# 运行端到端 v2 演示（涵盖双时态冲突失效、社区治理、PPR+FTS5 RRF 与局部→全局升级）
python examples/quickstart_demo.py
```

### CLI 常用命令

```bash
dsh-memgraph init --raw-dir ./dsh_memory --data-dir ./.dsh_memgraph --watch-root D:/workspace
dsh-memgraph sync
dsh-memgraph consolidate
dsh-memgraph query "当前项目的 Valkey 迁移方案？" --cwd D:/workspace/alpha-api/src/auth
dsh-memgraph query "alpha-api 之前用的是什么缓存？" --include-invalidated --hydrate
dsh-memgraph detail evt:2026-12-26:xxxxxxxxxx
dsh-memgraph export-graph
dsh-memgraph serve --host 127.0.0.1 --port 18765
# 多会话推荐：MCP 代理模式（转发至共享 LocalHTTPDaemon，零多进程锁竞争）
dsh-memgraph mcp --daemon-url http://127.0.0.1:18765 --session-id sess-1
```

### 多会话并发安全设计

当多个 `dsh` 会话/窗口同时使用插件时：

- **共享守护进程 + MCP 代理模式**：启动单个 `dsh-memgraph serve`，各 DSH 会话使用 `dsh-memgraph mcp --daemon-url http://127.0.0.1:18765`（或环境变量 `DSH_MEMGRAPH_DAEMON_URL`）转发请求，避免多进程重复拉起文件监听与锁争抢。
- **SQLite WAL + `BEGIN IMMEDIATE` 原子写 + 写通道串行化**：所有写操作通过 `BEGIN IMMEDIATE` 显式写事务、`busy_timeout=15000` 及单写互斥锁保护，只读 `query()` 无锁并发，每日 Markdown 导出采用临时文件 + `os.replace` 原子替换。
- **会话级遥测与 UI 隔离**：支持通过 `session_id`（JSON 参数 / 查询参数 / `X-DSH-Session-Id` / `Mcp-Session-Id`）按会话过滤 `/status`、`/traces`、`/events` SSE 推送及 `/ui` 顶部会话切换器，多窗口互不串台。

### 实时执行流程 UI 与 DSH 侧边栏按钮

启动本地 Daemon（`dsh-memgraph serve`）后，直接打开浏览器访问 **`http://127.0.0.1:18765/ui`**，或将 [integrations/dsh-sidebar-ui](integrations/dsh-sidebar-ui/README.md) 挂载到 DSH 左侧边栏：

- 点击 DSH 左侧边栏 **「记忆图谱流程」** 按钮弹出实时执行流程图（默认悬浮 Modal，一键切换停靠到 DSH 右侧栏）。
- 通过 SSE（`GET /events`）实时高亮展示 **Query 裁决流 / Sync 构图流 / Consolidate 治理流** 当前执行到的节点、耗时、局部→全局升级路径与结构化指标，并内置交互式调试操作台与历史回放。

详细架构与每层功能界限请查阅 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。
