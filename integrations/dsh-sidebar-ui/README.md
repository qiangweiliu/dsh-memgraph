# `@dsh-memgraph/dsh-sidebar-ui` (v0.3.0)

DeepSeek Harness（`dsh`）原生插件包：内置完整纯 Python 标准库图谱引擎（`py_src/dsh_memgraph`），提供 **全局记忆自动注入、11 个原生记忆与目录工具、37 个同源代理路由、实时执行流 UI 与 3D 赛博全息知识图谱侧栏面板**，支持 **100% 离线零依赖安装运行**。

## 核心能力

1. **零手动依赖自包含运行时**：
   - 自动发现并复用 DSH 内置 Python（或系统 Python 3.10+）拉起本地共享守护进程 `127.0.0.1:18765`；
   - 自动桥接 DSH 内置 Node v24 原生 `zlib.zstdDecompressSync` 解压 `.jsonl.zstd` 会话日志（无需安装 `zstandard`）；
   - 默认开启 120 秒空闲 **Sleep-Time Compute**（自动后台提炼避坑经验与演化历史事件）。
2. **3-Tier 自适应 Fast-Path 注入 + CRAG 噪音抑制**：
   - 在 `llm/stream` 拦截层对所有模式（含聊天模式/标准模式）生效，同轮冻结注入块以保护主模型 Prompt Cache；
   - 遵循 **CRAG 三态门控**（`incorrect` 静默抑制注入）、**单一无冲突冷启动工作区策略**（内联展示项目摘要与 `file_briefs` 文件头微摘要），并分区展示 `Scoped Rules`（目录级 `AGENTS.md`/`CLAUDE.md` 约定）、`Procedural Playbooks`（历史避坑经验）与 `Foresight`（未闭环待办）。
3. **11 个原生 DSH Agent 工具**：
   - 记忆检索与治理：`memory_query`、`memory_detail`、`memory_days`、`memory_sync`、`memory_consolidate`、`memory_graph_stats`、`memory_recall_audit`、`memory_bundle_sync`
   - 工作区目录定位与新鲜度校验：`memory_projects`、`memory_locate_dir`、`memory_dir_tree`
4. **左侧边栏按钮 + 实时执行流 & 3D 全息知识图谱 UI**：
   - 在 `sidebar.panellist.actions` 注册带实时 SSE 状态徽章的 **「记忆图谱」** 按钮；
   - 点击默认弹出悬浮模态框（Modal），支持一键切换停靠到 DSH 右侧栏；
   - 顶部一键切换 **实时执行流程图（Query / Sync / Consolidate 含 Sleep-Time 阶段）** 与 **3D 赛博全息网格知识图谱**（100% 离线、零外链 CDN）。

## 100% 离线安装

从 Release 下载 `dsh-sidebar-ui-0.3.0.tgz` 后，执行一条命令并重启 DeepSeek Harness Desktop 即可：

```powershell
dsh.cmd plugin --profile desktop add ./dsh-sidebar-ui-0.3.0.tgz
```

## 本地源码联调（开发者）

```powershell
dsh.cmd plugin --profile desktop add "link:C:\path\to\dsh-memgraph\integrations\dsh-sidebar-ui"
```

可通过环境变量自定义：
- `DSH_MEMGRAPH_DAEMON_URL`：默认 `http://127.0.0.1:18765`
- `DSH_MEMGRAPH_PYTHON`：显式指定 Python 可执行文件路径
- `DSH_MEMGRAPH_IDLE_SLEEP_SECONDS`：空闲 Sleep-Time 巩固间隔秒数（默认 `120`，设为 `0` 关闭）
