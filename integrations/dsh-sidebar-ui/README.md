# `@dsh-memgraph/dsh-sidebar-ui`

DeepSeek Harness（`dsh`）客户端侧边栏按钮与实时执行流程 UI 桥接插件。

## 功能

1. 在 DSH 左侧边栏（`sidebar.panellist.actions`）注册 **「记忆图谱流程」** 图标按钮，并订阅 `dsh-memgraph serve` 的 `/events` SSE 实时流驱动徽章状态（执行中蓝光脉冲 / 完成绿点 / 异常红点）。
2. 点击按钮默认弹出居中悬浮模态框（Modal）展示实时执行流程图，支持 **一键切换停靠到 DSH 右侧边栏**（调用 `ctx.sidebarRight.openTab('browser', ...)` 或回退至内置 `memgraph-flow` Tab）。
3. 弹窗/停靠栏内直接展示三条完整链路（`Query 裁决流`、`Sync 构图流`、`Consolidate 治理流`），实时标亮当前执行阶段与耗时，并内置调试操作台与历史回放。

## 快速使用

### 1. 启动本地 Python Daemon（提供实时 UI + SSE）

```bash
dsh-memgraph --config dsh-memgraph.config.json serve --host 127.0.0.1 --port 18765
```

此时可直接浏览器访问 `http://127.0.0.1:18765/ui` 预览交互式实时执行流程图。

### 2. 构建并挂载到 DSH Profile

```bash
cd integrations/dsh-sidebar-ui
npm install
npm run build
```

然后参考 [cordis.patch.example.yml](cordis.patch.example.yml) 将 `@dsh-memgraph/dsh-sidebar-ui` 加入 `$DSH_HOME/profiles/<profile>/cordis.patch.yml`。
