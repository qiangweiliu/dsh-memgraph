"""L5B: Zero-CDN interactive SVG Real-Time Execution Flow UI served by LocalHTTPDaemon at GET /ui."""

from __future__ import annotations


def render_flow_ui_html() -> str:
    """Return a self-contained HTML/CSS/SVG/JS live execution flow visualizer + debug console."""
    return r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>dsh-memgraph 实时执行流程监控</title>
<style>
  :root {
    --bg: #0b1020;
    --panel: #121a2e;
    --panel-2: #18233d;
    --border: #253457;
    --text: #e6edf7;
    --muted: #8ea1c2;
    --idle: #475569;
    --running: #38bdf8;
    --done: #22c55e;
    --escalated: #f59e0b;
    --skipped: #64748b;
    --error: #f43f5e;
    --accent: #6366f1;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; height: 100%; width: 100%;
    background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: 13px; overflow: hidden;
  }
  .app { display: flex; flex-direction: column; height: 100vh; }
  header {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 10px 14px; background: var(--panel); border-bottom: 1px solid var(--border);
    flex-wrap: wrap;
  }
  .brand { display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 14px; }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--idle); display: inline-block; }
  .dot.live { background: var(--done); box-shadow: 0 0 8px var(--done); }
  .dot.running { background: var(--running); box-shadow: 0 0 10px var(--running); animation: pulse 1.1s infinite; }
  .dot.error { background: var(--error); }
  .status-pill {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 4px 10px; border-radius: 999px; background: var(--panel-2);
    border: 1px solid var(--border); font-size: 12px; color: var(--text);
  }
  .tabs { display: flex; gap: 6px; align-items: center; }
  .tab {
    padding: 5px 11px; border-radius: 7px; border: 1px solid var(--border);
    background: transparent; color: var(--muted); cursor: pointer; font-size: 12px; font-weight: 600;
  }
  .tab.active { background: var(--accent); border-color: var(--accent); color: #fff; }
  .toolbar-right { display: flex; align-items: center; gap: 8px; }
  .btn {
    padding: 5px 10px; border-radius: 7px; border: 1px solid var(--border);
    background: var(--panel-2); color: var(--text); cursor: pointer; font-size: 12px;
  }
  .btn:hover { border-color: var(--running); }
  .btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
  .btn.primary:hover { filter: brightness(1.1); }
  .main { display: grid; grid-template-columns: 1fr 330px; flex: 1; min-height: 0; }
  @media (max-width: 920px) {
    .main { grid-template-columns: 1fr; grid-template-rows: 52% 48%; }
  }
  .canvas-wrap {
    position: relative; overflow: auto; display: flex; flex-direction: column;
    background: radial-gradient(circle at 20% 20%, rgba(99,102,241,0.08), transparent 45%), var(--bg);
    border-right: 1px solid var(--border);
  }
  .canvas-header {
    display: flex; align-items: center; justify-content: space-between;
    padding: 8px 14px; border-bottom: 1px solid rgba(37,52,87,0.6); font-size: 12px; color: var(--muted);
  }
  .legend { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
  .legend span { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; }
  .swatch { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
  svg#flowSvg { width: 100%; height: 100%; min-height: 360px; flex: 1; }
  .edge { fill: none; stroke: #33466e; stroke-width: 2; transition: stroke 0.2s; }
  .edge.active { stroke: var(--running); stroke-width: 2.6; stroke-dasharray: 7 5; animation: dash 0.8s linear infinite; }
  .edge.done { stroke: #1e874b; stroke-width: 2.2; }
  .edge.escalated { stroke: var(--escalated); stroke-width: 2.6; stroke-dasharray: 6 4; animation: dash 0.9s linear infinite; }
  .node-group { cursor: pointer; }
  .node-rect { fill: #151f38; stroke: var(--idle); stroke-width: 1.6; rx: 10; ry: 10; transition: all 0.2s; }
  .node-group:hover .node-rect { stroke-width: 2.4; }
  .node-group.selected .node-rect { stroke-width: 2.8; filter: drop-shadow(0 0 8px rgba(99,102,241,0.6)); }
  .node-group.state-running .node-rect { stroke: var(--running); fill: #112a46; filter: drop-shadow(0 0 10px rgba(56,189,248,0.55)); }
  .node-group.state-done .node-rect { stroke: var(--done); fill: #112b26; }
  .node-group.state-escalated .node-rect { stroke: var(--escalated); fill: #2f2312; filter: drop-shadow(0 0 10px rgba(245,158,11,0.45)); }
  .node-group.state-skipped .node-rect { stroke: var(--skipped); stroke-dasharray: 5 4; opacity: 0.68; }
  .node-group.state-error .node-rect { stroke: var(--error); fill: #331422; }
  .node-layer { font-size: 10px; font-weight: 700; fill: #93c5fd; }
  .node-title { font-size: 12px; font-weight: 700; fill: var(--text); }
  .node-summary { font-size: 10px; fill: var(--muted); }
  .node-badge { font-size: 10px; font-weight: 700; }
  .side {
    display: flex; flex-direction: column; min-height: 0; background: var(--panel); overflow-y: auto;
  }
  .card { padding: 11px 13px; border-bottom: 1px solid var(--border); }
  .card h3 {
    margin: 0 0 8px 0; font-size: 12px; text-transform: uppercase; letter-spacing: 0.4px;
    color: var(--muted); display: flex; justify-content: space-between; align-items: center;
  }
  .field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 7px; }
  .field label { font-size: 11px; color: var(--muted); }
  input[type="text"], select {
    width: 100%; padding: 6px 8px; border-radius: 6px; border: 1px solid var(--border);
    background: var(--bg); color: var(--text); font-size: 12px; outline: none;
  }
  input[type="text"]:focus, select:focus { border-color: var(--running); }
  .row { display: flex; gap: 6px; align-items: center; }
  .row > * { flex: 1; }
  .checkbox-row { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); margin: 4px 0 8px; }
  pre.json-box {
    margin: 6px 0 0; padding: 8px; border-radius: 6px; background: var(--bg);
    border: 1px solid var(--border); font-size: 11px; color: #cbd5e1;
    max-height: 150px; overflow: auto; white-space: pre-wrap; word-break: break-all;
  }
  .timeline { display: flex; flex-direction: column; gap: 5px; max-height: 170px; overflow-y: auto; }
  .tl-item {
    padding: 5px 7px; border-radius: 6px; background: var(--panel-2);
    border-left: 3px solid var(--idle); font-size: 11px;
  }
  .tl-item.running { border-left-color: var(--running); }
  .tl-item.done { border-left-color: var(--done); }
  .tl-item.escalated { border-left-color: var(--escalated); }
  .tl-item.skipped { border-left-color: var(--skipped); }
  .tl-item.error { border-left-color: var(--error); }
  .history-list { display: flex; flex-direction: column; gap: 5px; max-height: 140px; overflow-y: auto; }
  .hist-item {
    padding: 6px 8px; border-radius: 6px; background: var(--panel-2);
    border: 1px solid transparent; cursor: pointer; font-size: 11px;
  }
  .hist-item.active { border-color: var(--accent); background: #1e2a4a; }
  @keyframes dash { to { stroke-dashoffset: -24; } }
  @keyframes pulse { 0%,100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.45; transform: scale(1.25); } }
</style>
</head>
<body>
<div class="app">
  <header>
    <div class="brand">
      <span id="sseDot" class="dot"></span>
      <span>dsh-memgraph 执行流程</span>
      <span id="liveBanner" class="status-pill">就绪待命</span>
    </div>
    <div class="tabs">
      <button class="tab active" data-pipe="query">Query 裁决流</button>
      <button class="tab" data-pipe="sync">Sync 构图流</button>
      <button class="tab" data-pipe="consolidate">Consolidate 治理流</button>
    </div>
    <div class="toolbar-right">
      <label class="checkbox-row" style="margin:0;cursor:pointer;">
        <input id="autoFollow" type="checkbox" checked /> 自动跟随
      </label>
      <button id="dockBtn" class="btn" title="在悬浮弹窗与 DSH 右侧停靠栏之间切换">停靠右侧栏</button>
    </div>
  </header>

  <div class="main">
    <div class="canvas-wrap">
      <div class="canvas-header">
        <div id="runTitle">尚未捕获执行记录（可使用右侧调试台或等待 dsh 调用）</div>
        <div class="legend">
          <span><i class="swatch" style="background:var(--idle)"></i>待命</span>
          <span><i class="swatch" style="background:var(--running)"></i>执行中</span>
          <span><i class="swatch" style="background:var(--done)"></i>已完成</span>
          <span><i class="swatch" style="background:var(--escalated)"></i>局部→全局升级</span>
          <span><i class="swatch" style="background:var(--skipped)"></i>已跳过</span>
          <span><i class="swatch" style="background:var(--error)"></i>错误</span>
        </div>
      </div>
      <svg id="flowSvg" viewBox="0 0 980 420" preserveAspectRatio="xMidYMid meet"></svg>
    </div>

    <aside class="side">
      <div class="card">
        <h3>调试操作台 <span id="debugBusy" style="color:var(--running)"></span></h3>
        <div class="field">
          <label>测试查询（实时点亮 Query 裁决流）</label>
          <input id="qInput" type="text" placeholder="例如：当前项目的缓存方案 / 2026-12-26 发生了什么" value="当前项目的缓存和鉴权方案是什么？" />
        </div>
        <div class="field">
          <label>模拟当前工作目录 cwd（可选）</label>
          <input id="cwdInput" type="text" placeholder="留空走全局，填写项目路径测试局部/升级" />
        </div>
        <div class="row" style="margin-bottom:6px;">
          <select id="strategySelect">
            <option value="">策略：自动裁决</option>
            <option value="local">强制 LOCAL</option>
            <option value="global">强制 GLOBAL</option>
            <option value="hybrid_escalate">强制 HYBRID</option>
          </select>
          <select id="delaySelect" title="步进动画延迟">
            <option value="180" selected>动画：180ms</option>
            <option value="0">动画：0ms 极速</option>
            <option value="420">动画：420ms 慢速</option>
          </select>
        </div>
        <label class="checkbox-row">
          <input id="hydrateCheck" type="checkbox" /> 开启按需原文溯源水合 (hydrate)
        </label>
        <div class="row">
          <button id="runQueryBtn" class="btn primary">运行 Query</button>
          <button id="runSyncBtn" class="btn">触发 Sync</button>
          <button id="runConsBtn" class="btn">触发治理</button>
        </div>
      </div>

      <div class="card">
        <h3>节点详情 <span id="selLayer" style="color:#93c5fd"></span></h3>
        <div id="nodeDetailEmpty" style="color:var(--muted);font-size:12px;">点击左侧流程图任意节点查看耗时、摘要与结构化指标。</div>
        <div id="nodeDetailBody" style="display:none;">
          <div style="font-weight:700;margin-bottom:4px;" id="ndTitle"></div>
          <div style="font-size:12px;color:var(--muted);margin-bottom:4px;" id="ndMeta"></div>
          <div style="font-size:12px;margin-bottom:4px;" id="ndSummary"></div>
          <pre id="ndMetrics" class="json-box"></pre>
        </div>
      </div>

      <div class="card">
        <h3>实时步骤时间线</h3>
        <div id="timelineList" class="timeline"></div>
      </div>

      <div class="card" style="border-bottom:none;">
        <h3>历史执行回放 <span id="histCount">0</span></h3>
        <div id="historyList" class="history-list"></div>
      </div>
    </aside>
  </div>
</div>

<script>
const LAYOUTS = {
  query: {
    viewBox: "0 0 1000 430",
    nodes: [
      { id: "q_request",   layer: "L5", label: "dsh 查询入口",   x: 24,  y: 165, w: 126, h: 70 },
      { id: "q_grounding", layer: "L4", label: "上下文锚定",     x: 174, y: 165, w: 132, h: 70 },
      { id: "q_arbiter",   layer: "L4", label: "两级裁决器",     x: 330, y: 165, w: 136, h: 70 },
      { id: "q_arm_ppr",   layer: "L4", label: "PPR 图谱召回",   x: 500, y: 40,  w: 146, h: 66 },
      { id: "q_arm_fts",   layer: "L4", label: "FTS5 BM25 召回", x: 500, y: 167, w: 146, h: 66 },
      { id: "q_arm_vec",   layer: "L4", label: "Vector 语义召回", x: 500, y: 294, w: 146, h: 66 },
      { id: "q_fusion",    layer: "L4", label: "RRF 融合重排",   x: 682, y: 98,  w: 138, h: 70 },
      { id: "q_escalate",  layer: "L4", label: "升级门控",       x: 682, y: 238, w: 138, h: 70 },
      { id: "q_hydrate",   layer: "L4", label: "按需溯源水合",   x: 848, y: 98,  w: 132, h: 70 },
      { id: "q_output",    layer: "L5", label: "返回结果",       x: 848, y: 238, w: 132, h: 70 },
    ],
    edges: [
      ["q_request", "q_grounding"],
      ["q_grounding", "q_arbiter"],
      ["q_arbiter", "q_arm_ppr"],
      ["q_arbiter", "q_arm_fts"],
      ["q_arbiter", "q_arm_vec"],
      ["q_arm_ppr", "q_fusion"],
      ["q_arm_fts", "q_fusion"],
      ["q_arm_vec", "q_fusion"],
      ["q_fusion", "q_escalate"],
      ["q_escalate", "q_arm_ppr", "escalate_loop"],
      ["q_escalate", "q_hydrate"],
      ["q_hydrate", "q_output"],
    ]
  },
  sync: {
    viewBox: "0 0 980 360",
    nodes: [
      { id: "s_trigger",      layer: "L5",  label: "同步 / 监听触发",     x: 26,  y: 140, w: 138, h: 72 },
      { id: "s_dir_scan",     layer: "L1B", label: "目录扫描 & 项目识别", x: 204, y: 60,  w: 162, h: 72 },
      { id: "s_sum_sync",     layer: "L1A", label: "水位线 & 按天总结",   x: 204, y: 215, w: 162, h: 72 },
      { id: "s_event_bus",    layer: "L5",  label: "EventBus Delta",      x: 410, y: 140, w: 142, h: 72 },
      { id: "s_graph_delta",  layer: "L2A", label: "增量构图 & 双时态",   x: 590, y: 60,  w: 164, h: 72 },
      { id: "s_search_index", layer: "L3",  label: "FTS5 / Vector 索引",  x: 590, y: 215, w: 164, h: 72 },
      { id: "s_done",         layer: "L5",  label: "同步完成",            x: 800, y: 140, w: 142, h: 72 },
    ],
    edges: [
      ["s_trigger", "s_dir_scan"],
      ["s_trigger", "s_sum_sync"],
      ["s_dir_scan", "s_event_bus"],
      ["s_sum_sync", "s_event_bus"],
      ["s_event_bus", "s_graph_delta"],
      ["s_event_bus", "s_search_index"],
      ["s_graph_delta", "s_done"],
      ["s_search_index", "s_done"],
    ]
  },
  consolidate: {
    viewBox: "0 0 960 320",
    nodes: [
      { id: "c_trigger",   layer: "L5",  label: "触发后台治理",   x: 26,  y: 120, w: 148, h: 76 },
      { id: "c_entity",    layer: "L2C", label: "实体别名消歧",   x: 214, y: 120, w: 152, h: 76 },
      { id: "c_community", layer: "L2C", label: "社区聚类摘要",   x: 406, y: 120, w: 152, h: 76 },
      { id: "c_decay",     layer: "L2C", label: "边权重衰减归档", x: 598, y: 120, w: 156, h: 76 },
      { id: "c_done",      layer: "L5",  label: "治理完成",       x: 794, y: 120, w: 138, h: 76 },
    ],
    edges: [
      ["c_trigger", "c_entity"],
      ["c_entity", "c_community"],
      ["c_community", "c_decay"],
      ["c_decay", "c_done"],
    ]
  }
};

const STATE_LABEL = {
  idle: "待命",
  running: "执行中…",
  done: "完成",
  escalated: "已升级 GLOBAL",
  skipped: "已跳过",
  error: "失败"
};

const STATE_COLOR = {
  idle: "#94a3b8",
  running: "#38bdf8",
  done: "#4ade80",
  escalated: "#fbbf24",
  skipped: "#94a3b8",
  error: "#fb7185"
};

let runsById = {};
let runOrder = [];
let activePipeline = "query";
let selectedRunId = null;
let selectedStageId = null;

const params = new URLSearchParams(window.location.search);
const embeddedMode = params.get("embedded") || "standalone";
const dockBtn = document.getElementById("dockBtn");
if (embeddedMode === "dock") {
  dockBtn.textContent = "切回弹窗";
} else if (embeddedMode === "standalone") {
  dockBtn.style.display = "none";
}
dockBtn.addEventListener("click", () => {
  window.parent.postMessage({ type: "dsh-memgraph:toggle-dock", current: embeddedMode }, "*");
});

document.querySelectorAll(".tab").forEach(btn => {
  btn.addEventListener("click", () => {
    activePipeline = btn.dataset.pipe;
    document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.pipe === activePipeline));
    const latestForPipe = runOrder.find(id => runsById[id] && runsById[id].pipeline === activePipeline) || null;
    selectedRunId = latestForPipe;
    selectedStageId = null;
    renderAll();
  });
});

function currentRun() {
  if (selectedRunId && runsById[selectedRunId]) return runsById[selectedRunId];
  const latest = runOrder.find(id => runsById[id] && runsById[id].pipeline === activePipeline);
  return latest ? runsById[latest] : null;
}

function truncate(str, n) {
  if (!str) return "";
  return str.length > n ? str.slice(0, n - 1) + "…" : str;
}

function edgePath(a, b, special) {
  if (special === "escalate_loop") {
    const x1 = a.x + a.w / 2, y1 = a.y + a.h;
    const x2 = b.x + b.w / 2, y2 = b.y;
    return `M ${x1} ${y1} C ${x1} 405, ${x2} 405, ${x2} 370 L ${x2} ${y2}`;
  }
  if (Math.abs(a.x - b.x) < 10) {
    const x1 = a.x + a.w / 2, y1 = a.y + a.h;
    const x2 = b.x + b.w / 2, y2 = b.y;
    return `M ${x1} ${y1} L ${x2} ${y2}`;
  }
  const x1 = a.x + a.w, y1 = a.y + a.h / 2;
  const x2 = b.x, y2 = b.y + b.h / 2;
  const mx = (x1 + x2) / 2;
  return `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`;
}

function renderFlowSvg() {
  const svg = document.getElementById("flowSvg");
  const layout = LAYOUTS[activePipeline];
  const run = currentRun();
  svg.setAttribute("viewBox", layout.viewBox);

  const nodeMap = {};
  layout.nodes.forEach(n => { nodeMap[n.id] = n; });

  let html = `<defs>
    <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#47608f" />
    </marker>
    <marker id="arrow-run" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8" />
    </marker>
    <marker id="arrow-done" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#22c55e" />
    </marker>
    <marker id="arrow-esc" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#f59e0b" />
    </marker>
  </defs>`;

  layout.edges.forEach(([fromId, toId, special]) => {
    const a = nodeMap[fromId], b = nodeMap[toId];
    if (!a || !b) return;
    const stA = run && run.stages[fromId] ? run.stages[fromId].state : "idle";
    const stB = run && run.stages[toId] ? run.stages[toId].state : "idle";
    if (special === "escalate_loop" && stA !== "escalated") {
      html += `<path class="edge" style="opacity:0.2;stroke-dasharray:4 4;" d="${edgePath(a, b, special)}" marker-end="url(#arrow)" />`;
      return;
    }
    let cls = "edge";
    let marker = "url(#arrow)";
    if (special === "escalate_loop" && stA === "escalated") {
      cls += " escalated"; marker = "url(#arrow-esc)";
    } else if (stB === "running" || stA === "running") {
      cls += " active"; marker = "url(#arrow-run)";
    } else if ((stA === "done" || stA === "escalated") && (stB === "done" || stB === "escalated")) {
      cls += " done"; marker = "url(#arrow-done)";
    }
    html += `<path class="${cls}" d="${edgePath(a, b, special)}" marker-end="${marker}" />`;
  });

  layout.nodes.forEach(n => {
    const st = run && run.stages[n.id] ? run.stages[n.id] : { state: "idle", summary: "", duration_ms: null };
    const state = st.state || "idle";
    const isSel = selectedStageId === n.id;
    const badgeText = st.duration_ms != null && state !== "idle" && state !== "running"
      ? `${STATE_LABEL[state]} · ${st.duration_ms}ms`
      : STATE_LABEL[state];
    const summaryLine = truncate(st.summary || "等待触发", 22);
    html += `
      <g class="node-group state-${state} ${isSel ? "selected" : ""}" data-stage="${n.id}">
        <rect class="node-rect" x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" />
        <text class="node-layer" x="${n.x + 10}" y="${n.y + 16}">${n.layer}</text>
        <text class="node-badge" x="${n.x + n.w - 10}" y="${n.y + 16}" text-anchor="end" fill="${STATE_COLOR[state]}">${badgeText}</text>
        <text class="node-title" x="${n.x + 10}" y="${n.y + 37}">${n.label}</text>
        <text class="node-summary" x="${n.x + 10}" y="${n.y + 56}">${summaryLine.replace(/&/g,"&amp;").replace(/</g,"&lt;")}</text>
      </g>`;
  });

  svg.innerHTML = html;
  svg.querySelectorAll(".node-group").forEach(g => {
    g.addEventListener("click", () => {
      selectedStageId = g.dataset.stage;
      renderAll();
    });
  });
}

function renderInspector() {
  const run = currentRun();
  const banner = document.getElementById("liveBanner");
  const titleEl = document.getElementById("runTitle");
  const dot = document.getElementById("sseDot");

  if (run) {
    const curStage = run.current_stage_id && run.stages[run.current_stage_id];
    const doneCnt = Object.values(run.stages).filter(s => ["done", "escalated", "skipped"].includes(s.state)).length;
    const totalCnt = Object.keys(run.stages).length || 1;
    const pct = Math.round((doneCnt / totalCnt) * 100);
    if (run.status === "running") {
      banner.textContent = `执行中：${curStage ? curStage.label : run.pipeline} (${pct}%)`;
      dot.className = "dot running";
    } else if (run.status === "error") {
      banner.textContent = `执行失败 (${run.pipeline})`;
      dot.className = "dot error";
    } else {
      banner.textContent = `已完成 · ${run.duration_ms ?? 0}ms (${pct}%)`;
      dot.className = "dot live";
    }
    titleEl.textContent = `[${run.pipeline.toUpperCase()}] ${run.title} (${run.run_id})`;
  } else {
    banner.textContent = "就绪待命";
    titleEl.textContent = "尚未捕获执行记录（可使用右侧调试台或等待 dsh 调用）";
  }

  const stageObj = run && selectedStageId && run.stages[selectedStageId]
    ? run.stages[selectedStageId]
    : (run && run.current_stage_id ? run.stages[run.current_stage_id] : null);

  if (!stageObj) {
    document.getElementById("nodeDetailEmpty").style.display = "block";
    document.getElementById("nodeDetailBody").style.display = "none";
    document.getElementById("selLayer").textContent = "";
  } else {
    document.getElementById("nodeDetailEmpty").style.display = "none";
    document.getElementById("nodeDetailBody").style.display = "block";
    document.getElementById("selLayer").textContent = stageObj.layer;
    document.getElementById("ndTitle").textContent = `${stageObj.label} (${stageObj.stage_id})`;
    document.getElementById("ndMeta").textContent = `状态：${STATE_LABEL[stageObj.state]} | 耗时：${stageObj.duration_ms ?? "-"} ms`;
    document.getElementById("ndSummary").textContent = stageObj.summary || "无附加摘要";
    document.getElementById("ndMetrics").textContent = JSON.stringify(stageObj.metrics || {}, null, 2);
  }

  const tlEl = document.getElementById("timelineList");
  tlEl.innerHTML = "";
  if (run && run.timeline) {
    [...run.timeline].reverse().slice(0, 25).forEach(entry => {
      const div = document.createElement("div");
      div.className = `tl-item ${entry.state}`;
      div.textContent = `[${entry.layer}] ${entry.label} → ${STATE_LABEL[entry.state]}${entry.duration_ms != null ? ` (${entry.duration_ms}ms)` : ""}${entry.summary ? ` · ${entry.summary}` : ""}`;
      tlEl.appendChild(div);
    });
  }

  const histEl = document.getElementById("historyList");
  document.getElementById("histCount").textContent = String(runOrder.length);
  histEl.innerHTML = "";
  runOrder.slice(0, 25).forEach(id => {
    const r = runsById[id];
    if (!r) return;
    const div = document.createElement("div");
    div.className = `hist-item ${run && run.run_id === id ? "active" : ""}`;
    div.textContent = `[${r.pipeline}] ${truncate(r.title, 28)} · ${r.status}${r.duration_ms != null ? ` (${r.duration_ms}ms)` : ""}`;
    div.addEventListener("click", () => {
      activePipeline = r.pipeline;
      selectedRunId = id;
      selectedStageId = r.current_stage_id;
      document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.pipe === activePipeline));
      renderAll();
    });
    histEl.appendChild(div);
  });
}

function renderAll() {
  renderFlowSvg();
  renderInspector();
}

function upsertRun(run) {
  if (!run || !run.run_id) return;
  runsById[run.run_id] = run;
  runOrder = [run.run_id, ...runOrder.filter(id => id !== run.run_id)].slice(0, 40);
  if (document.getElementById("autoFollow").checked) {
    activePipeline = run.pipeline;
    selectedRunId = run.run_id;
    selectedStageId = run.current_stage_id;
    document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.pipe === activePipeline));
  }
}

function connectSSE() {
  const dot = document.getElementById("sseDot");
  const es = new EventSource("/events");
  es.onopen = () => { dot.className = "dot live"; };
  es.onerror = () => { dot.className = "dot error"; };
  es.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.event === "snapshot" && Array.isArray(msg.runs)) {
        msg.runs.slice().reverse().forEach(upsertRun);
        renderAll();
      } else if (msg.event === "run_started" || msg.event === "run_finished") {
        upsertRun(msg.run);
        renderAll();
      } else if (msg.event === "stage_updated" && msg.run_id && runsById[msg.run_id]) {
        const run = runsById[msg.run_id];
        run.current_stage_id = msg.current_stage_id;
        run.stages[msg.stage.stage_id] = msg.stage;
        if (msg.timeline_entry) run.timeline.push(msg.timeline_entry);
        if (document.getElementById("autoFollow").checked) {
          activePipeline = run.pipeline;
          selectedRunId = run.run_id;
          selectedStageId = msg.stage.stage_id;
          document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.pipe === activePipeline));
        }
        renderAll();
      }
    } catch (_) {}
  };
}

async function triggerPost(url, payload) {
  const busy = document.getElementById("debugBusy");
  busy.textContent = "执行中…";
  try {
    await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } finally {
    busy.textContent = "";
  }
}

document.getElementById("runQueryBtn").addEventListener("click", () => {
  const query = document.getElementById("qInput").value.trim() || "系统记忆概览";
  const cwd = document.getElementById("cwdInput").value.trim() || null;
  const force_strategy = document.getElementById("strategySelect").value || null;
  const hydrate = document.getElementById("hydrateCheck").checked;
  const step_delay_ms = Number(document.getElementById("delaySelect").value || 0);
  triggerPost("/query", { query, cwd, force_strategy, hydrate, step_delay_ms });
});

document.getElementById("runSyncBtn").addEventListener("click", () => {
  const step_delay_ms = Number(document.getElementById("delaySelect").value || 0);
  triggerPost("/sync", { force: false, step_delay_ms });
});

document.getElementById("runConsBtn").addEventListener("click", () => {
  const step_delay_ms = Number(document.getElementById("delaySelect").value || 0);
  triggerPost("/consolidate", { step_delay_ms });
});

renderAll();
connectSSE();
</script>
</body>
</html>
"""
