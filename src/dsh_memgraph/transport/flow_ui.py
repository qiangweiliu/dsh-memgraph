"""L5B: Strict Top-to-Bottom 4-Step Vertical Execution Flowchart + Progressive Stepper UI (GET /ui)."""

from __future__ import annotations


from dsh_memgraph.transport.graph_3d_ui import GRAPH_3D_CSS, GRAPH_3D_HTML, GRAPH_3D_JS


def render_flow_ui_html(default_view: str = "flow") -> str:
    """Clean, strict top-to-bottom vertical execution flow visualizer + 3D Knowledge Graph sub-page."""
    initial_view = "graph3d" if str(default_view or "").strip().lower() == "graph3d" else "flow"
    html = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>dsh-memgraph 实时执行流程</title>
<style>
  :root {
    --bg-base: #131316;
    --bg-surface: #18181c;
    --bg-card: #1d1d22;
    --bg-track: #222228;
    --bg-input: #151518;
    --hairline: rgba(255, 255, 255, 0.08);
    --hairline-strong: rgba(255, 255, 255, 0.14);

    --text-primary: rgba(255, 255, 255, 0.92);
    --text-secondary: rgba(255, 255, 255, 0.58);
    --text-muted: rgba(255, 255, 255, 0.36);

    --accent: #5b9bff;
    --accent-rgb: 91, 155, 255;
    --accent-soft: rgba(var(--accent-rgb), 0.14);
    --accent-border: rgba(var(--accent-rgb), 0.52);
    --accent-glow: rgba(var(--accent-rgb), 0.26);

    --hue-idle: #9ca3af;
    --hue-green: #42d9a8;
    --hue-amber: #d99b43;
    --hue-red: #f45b69;
  }

  body[data-theme="idle"]   { --accent: #a1a1aa; --accent-rgb: 161, 161, 170; }
  body[data-theme="blue"]   { --accent: #5b9bff; --accent-rgb: 91, 155, 255; }
  body[data-theme="green"]  { --accent: #42d9a8; --accent-rgb: 66, 217, 168; }
  body[data-theme="violet"] { --accent: #b67dff; --accent-rgb: 182, 125, 255; }

  * { box-sizing: border-box; scrollbar-width: thin; scrollbar-color: rgba(255,255,255,0.18) transparent; }
  *::-webkit-scrollbar { width: 7px; height: 7px; }
  *::-webkit-scrollbar-track { background: transparent; }
  *::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.16); border-radius: 999px; }
  *::-webkit-scrollbar-thumb:hover { background: rgba(255,255,255,0.28); }
  html, body {
    margin: 0; padding: 0; height: 100%; width: 100%;
    background: var(--bg-base); color: var(--text-primary);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: 13px; overflow: hidden;
    -webkit-font-smoothing: antialiased;
  }

  .app { display: flex; flex-direction: column; height: 100%; width: 100%; overflow: hidden; }

  header {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    padding: 10px 18px; background: var(--bg-surface); border-bottom: 1px solid var(--hairline);
    flex-shrink: 0;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .logo-badge {
    width: 26px; height: 26px; border-radius: 8px;
    background: var(--accent-soft); border: 1px solid var(--accent-border);
    color: var(--accent); display: inline-flex; align-items: center; justify-content: center;
    box-shadow: 0 0 14px var(--accent-glow); transition: all 0.35s ease;
  }
  .brand-title { font-weight: 600; font-size: 14px; }
  .mode-chip {
    font-size: 11px; font-weight: 600; padding: 2px 9px; border-radius: 999px;
    background: var(--accent-soft); border: 1px solid var(--accent-border);
    color: var(--accent); transition: all 0.35s ease;
  }

  .header-right { display: flex; align-items: center; gap: 10px; }
  .session-select {
    padding: 5px 10px; border-radius: 9px; border: 1px solid var(--hairline-strong);
    background: var(--bg-track); color: var(--text-primary); font-size: 12px; outline: none;
    cursor: pointer; max-width: 170px;
  }
  .session-select:focus { border-color: var(--accent-border); }
  .session-tag {
    font-size: 10px; padding: 1px 6px; border-radius: 5px;
    background: rgba(255,255,255,0.06); color: var(--text-secondary);
    border: 1px solid var(--hairline); font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .btn {
    padding: 6px 12px; border-radius: 9px; border: 1px solid var(--hairline-strong);
    background: var(--bg-track); color: var(--text-primary); cursor: pointer;
    font-size: 12px; font-weight: 500; transition: all 0.2s ease;
  }
  .btn:hover { border-color: var(--accent-border); background: #292931; }
  .btn.accent {
    background: var(--accent-soft); border-color: var(--accent-border);
    color: var(--accent); font-weight: 600; box-shadow: 0 0 14px var(--accent-glow);
  }
  .btn.accent:hover { background: rgba(var(--accent-rgb), 0.22); }
  .btn.danger {
    background: rgba(244, 91, 105, 0.14); border-color: rgba(244, 91, 105, 0.52);
    color: #fda4af; font-weight: 600;
  }
  .btn.danger:hover { background: rgba(244, 91, 105, 0.25); border-color: rgba(244, 91, 105, 0.8); }

  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--hue-idle); display: inline-block; flex-shrink: 0; }
  .dot.live { background: var(--hue-green); box-shadow: 0 0 8px rgba(66,217,168,0.75); }
  .dot.running { background: var(--accent); box-shadow: 0 0 10px var(--accent); animation: pulse 1.1s infinite; }
  .dot.error { background: var(--hue-red); }

  .progress-track { height: 2.5px; width: 100%; background: rgba(255,255,255,0.05); flex-shrink: 0; }
  .progress-fill { height: 100%; width: 0%; background: var(--accent); box-shadow: 0 0 10px var(--accent-glow); transition: width 0.25s ease, background 0.35s ease; }

  .main { display: grid; grid-template-columns: 1fr 330px; flex: 1 1 0%; min-height: 0; overflow: hidden; }
  @media (max-width: 900px) {
    .main { grid-template-columns: 1fr; grid-template-rows: minmax(0, 1fr) minmax(0, 42vh); }
    .primary-col { border-right: none; border-bottom: 1px solid var(--hairline); }
    .side { min-height: 0; overflow: hidden; }
  }

  /* Left Primary Column */
  .primary-col {
    display: flex; flex-direction: column; min-height: 0; overflow-y: auto;
    padding: 18px 22px 28px;
    background-color: var(--bg-base);
    background-image: radial-gradient(ellipse 64% 40% at 50% 10%, rgba(var(--accent-rgb), 0.12), transparent 72%);
    border-right: 1px solid var(--hairline);
    transition: background-image 0.45s ease;
  }

  .hero-banner {
    width: 100%; max-width: 680px; margin: 0 auto 18px;
    display: flex; align-items: center; justify-content: space-between; gap: 14px;
    padding: 13px 16px; border-radius: 13px;
    background: var(--bg-surface); border: 1px solid var(--hairline-strong);
  }
  .hero-left { display: flex; align-items: center; gap: 11px; min-width: 0; }
  .hero-title { font-size: 14px; font-weight: 600; color: var(--text-primary); }
  .hero-sub { font-size: 12px; color: var(--text-secondary); margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 470px; }
  .hero-metrics { display: flex; align-items: center; gap: 12px; flex-shrink: 0; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; color: var(--text-secondary); }
  .hero-metrics strong { color: var(--accent); font-weight: 600; }

  /* Strict Top-to-Bottom Vertical Flowchart */
  .vflow-container {
    position: relative;
    width: 100%; max-width: 680px; margin: 0 auto 18px;
    display: flex; flex-direction: column; align-items: stretch;
  }

  .vstep-card {
    position: relative;
    background: var(--bg-card);
    border: 1px solid var(--hairline-strong);
    border-radius: 13px;
    padding: 13px 16px;
    cursor: pointer;
    transition: all 0.22s ease;
    box-shadow: 0 8px 22px rgba(0, 0, 0, 0.32);
  }
  .vstep-card:hover { border-color: rgba(255,255,255,0.28); }
  .vstep-card.selected {
    border-color: var(--accent) !important;
    box-shadow: 0 0 0 1.5px var(--accent-border), 0 0 22px var(--accent-glow);
  }
  .vstep-card.state-idle { opacity: 0.68; }
  .vstep-card.state-running {
    border-color: var(--accent);
    background: linear-gradient(180deg, rgba(var(--accent-rgb), 0.16) 0%, #1c1c22 100%);
    box-shadow: 0 0 0 1.5px var(--accent-border), 0 0 24px var(--accent-glow);
  }
  .vstep-card.state-done {
    border-color: rgba(var(--accent-rgb), 0.48);
    background: linear-gradient(180deg, rgba(var(--accent-rgb), 0.08) 0%, #1c1c22 100%);
  }
  .vstep-card.state-escalated {
    border-color: rgba(217, 155, 67, 0.78);
    background: linear-gradient(180deg, rgba(217, 155, 67, 0.16) 0%, #1e1c1a 100%);
    box-shadow: 0 0 0 1.5px rgba(217,155,67,0.35), 0 0 20px rgba(217,155,67,0.22);
  }
  .vstep-card.state-error {
    border-color: rgba(244, 91, 105, 0.8);
    background: linear-gradient(180deg, rgba(244, 91, 105, 0.16) 0%, #1e181b 100%);
  }
  .vstep-card.state-cancelled {
    border-style: dashed;
    border-color: rgba(245, 158, 11, 0.72);
    background: linear-gradient(180deg, rgba(245, 158, 11, 0.12) 0%, #1d1b18 100%);
  }

  .vstep-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
  .vstep-left { display: inline-flex; align-items: center; gap: 9px; min-width: 0; }
  .step-num {
    width: 22px; height: 22px; border-radius: 50%; flex-shrink: 0;
    display: inline-flex; align-items: center; justify-content: center;
    font-size: 11px; font-weight: 700;
    background: rgba(255,255,255,0.07); color: var(--text-secondary);
    border: 1px solid var(--hairline-strong);
  }
  .vstep-card.state-running .step-num, .vstep-card.state-done .step-num {
    background: var(--accent-soft); color: var(--accent); border-color: var(--accent-border);
  }
  .vstep-card.state-escalated .step-num {
    background: rgba(217,155,67,0.2); color: #f3c16f; border-color: rgba(217,155,67,0.55);
  }
  .vstep-title { font-size: 13.5px; font-weight: 600; color: var(--text-primary); }
  .vstep-layer {
    font-size: 10px; font-weight: 600; padding: 1.5px 6px; border-radius: 5px;
    background: rgba(255,255,255,0.06); color: var(--text-muted);
  }

  .vstep-right {
    display: inline-flex; align-items: center; gap: 9px; flex-shrink: 0;
    font-size: 11.5px; font-weight: 600;
  }
  .vstep-time {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px; color: var(--text-muted); font-weight: 500;
  }

  .vstep-summary {
    margin-top: 6px; padding-left: 31px;
    font-size: 12px; color: var(--text-secondary); line-height: 1.4;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }

  /* Inline sub-step pills inside each vertical row (clean replacement for messy branching arrows) */
  .subpills {
    display: flex; flex-wrap: wrap; gap: 6px;
    margin-top: 9px; padding-left: 31px;
  }
  .subpill {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 9px; border-radius: 7px;
    background: rgba(255,255,255,0.04); border: 1px solid var(--hairline);
    font-size: 11px; color: var(--text-secondary);
    transition: all 0.2s;
  }
  .subpill.st-running { background: var(--accent-soft); border-color: var(--accent-border); color: var(--accent); }
  .subpill.st-done { background: rgba(var(--accent-rgb), 0.1); border-color: rgba(var(--accent-rgb), 0.35); color: var(--text-primary); }
  .subpill.st-escalated { background: rgba(217,155,67,0.18); border-color: rgba(217,155,67,0.55); color: #f3c16f; }
  .subpill.st-skipped { opacity: 0.45; border-style: dashed; }
  .subpill.st-cancelled { background: rgba(245,158,11,0.16); border-color: rgba(245,158,11,0.55); border-style: dashed; color: #fcd34d; }
  .subpill.st-error { background: rgba(244,91,105,0.15); border-color: rgba(244,91,105,0.5); color: #fda4af; }
  .subpill-ms { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10px; opacity: 0.72; }

  /* Strict Downward SVG Connector between vertical rows */
  .vconnector {
    display: flex; align-items: center; justify-content: center;
    height: 30px; position: relative;
  }
  .vconnector svg { width: 220px; height: 30px; overflow: visible; }
  .vconn-line { stroke: rgba(255,255,255,0.15); stroke-width: 2; stroke-linecap: round; fill: none; }
  .vconn-line.done { stroke: rgba(var(--accent-rgb), 0.72); }
  .vconn-line.active { stroke: var(--accent); stroke-width: 2.4; stroke-dasharray: 5 4; animation: dash 0.6s linear infinite; }
  .vconn-line.escalated { stroke: var(--hue-amber); stroke-width: 2.4; stroke-dasharray: 5 4; animation: dash 0.65s linear infinite; }

  .spinner {
    width: 10px; height: 10px; border-radius: 50%;
    border: 1.8px solid rgba(255,255,255,0.2); border-top-color: var(--accent);
    animation: spin 0.7s linear infinite; display: inline-block;
  }

  /* Expandable Step Detail Drawer (Level 2 Progressive Disclosure) */
  .detail-shell {
    width: 100%; max-width: 680px; margin: 0 auto;
    border-radius: 13px; background: var(--bg-surface); border: 1px solid var(--hairline);
    overflow: hidden;
  }
  .detail-head {
    display: flex; align-items: center; justify-content: space-between;
    padding: 10px 15px; border-bottom: 1px solid var(--hairline);
    font-size: 12px; color: var(--text-secondary); font-weight: 500;
  }
  .detail-body { padding: 10px 14px; display: flex; flex-direction: column; gap: 8px; }
  .detail-row {
    padding: 9px 11px; border-radius: 9px; background: var(--bg-track);
    border: 1px solid var(--hairline);
  }
  .detail-row-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 12px; font-weight: 600; }
  .detail-row-desc { font-size: 11.5px; color: var(--text-secondary); margin-top: 3px; }
  pre.payload {
    margin: 7px 0 0; padding: 8px 10px; border-radius: 7px; background: var(--bg-input);
    border: 1px solid var(--hairline); font-size: 11px; color: rgba(255,255,255,0.78);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    max-height: 150px; overflow: auto; white-space: pre-wrap; word-break: break-all;
  }

  /* Right Control & History Sidebar */
  .side { display: flex; flex-direction: column; min-height: 0; overflow: hidden; background: var(--bg-surface); }
  .side-scroll { flex: 1 1 0%; min-height: 0; overflow-y: auto; }
  .card { padding: 14px 16px; border-bottom: 1px solid var(--hairline); }
  .section-label {
    display: flex; align-items: center; justify-content: space-between;
    margin: 0 0 11px 0; font-size: 12px; font-weight: 500; color: var(--text-secondary);
  }
  .field { display: flex; flex-direction: column; gap: 5px; margin-bottom: 11px; }
  .field label { font-size: 11px; color: var(--text-muted); }
  input[type="text"] {
    width: 100%; padding: 7px 10px; border-radius: 9px; border: 1px solid var(--hairline-strong);
    background: var(--bg-input); color: var(--text-primary); font-size: 12px; outline: none;
    transition: border-color 0.2s, box-shadow 0.2s;
  }
  input[type="text"]:focus { border-color: var(--accent-border); box-shadow: 0 0 0 2px var(--accent-soft); }

  .seg-group {
    display: flex; width: 100%; gap: 3px; padding: 3px; border-radius: 10px;
    background: var(--bg-track); border: 1px solid var(--hairline);
  }
  .seg-btn {
    flex: 1; padding: 6px 6px; border-radius: 7px; border: 1px solid transparent;
    background: transparent; color: var(--text-secondary); cursor: pointer;
    font-size: 11.5px; font-weight: 500; transition: all 0.2s ease; text-align: center;
  }
  .seg-btn:hover { color: var(--text-primary); }
  .seg-btn.active {
    background: var(--accent-soft); border-color: var(--accent-border);
    color: var(--accent); font-weight: 600; box-shadow: 0 0 12px var(--accent-glow);
  }
  .seg-btn.amber.active {
    background: rgba(217, 155, 67, 0.18); border-color: rgba(217, 155, 67, 0.58);
    color: #f3c16f; box-shadow: 0 0 12px rgba(217, 155, 67, 0.24);
  }

  .toggle-row {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 8px 0; border-bottom: 1px solid var(--hairline);
  }
  .toggle-row:last-of-type { border-bottom: none; }
  .toggle-title { font-size: 12.5px; font-weight: 500; color: var(--text-primary); display: block; }
  .toggle-sub { font-size: 11px; color: var(--text-muted); display: block; margin-top: 2px; }

  .switch { position: relative; width: 38px; height: 21px; flex-shrink: 0; cursor: pointer; }
  .switch input { opacity: 0; width: 0; height: 0; position: absolute; }
  .switch-track {
    position: absolute; inset: 0; border-radius: 999px;
    background: #32323a; border: 1px solid rgba(255,255,255,0.08); transition: all 0.24s ease;
  }
  .switch-thumb {
    position: absolute; top: 3px; left: 3px; width: 15px; height: 15px;
    border-radius: 50%; background: #141418; transition: transform 0.24s cubic-bezier(.4,0,.2,1);
  }
  .switch input:checked + .switch-track {
    background: var(--accent); border-color: var(--accent); box-shadow: 0 0 12px var(--accent-glow);
  }
  .switch input:checked + .switch-track .switch-thumb { transform: translateX(17px); }

  .action-row { display: flex; gap: 7px; margin-top: 10px; }
  .action-row .btn { flex: 1; text-align: center; padding: 7px 8px; }

  .history-list { display: flex; flex-direction: column; gap: 6px; }
  .hist-item {
    padding: 8px 10px; border-radius: 9px; background: var(--bg-track);
    border: 1px solid transparent; cursor: pointer; transition: all 0.16s;
  }
  .hist-item:hover { border-color: var(--hairline-strong); }
  .hist-item.active { border-color: var(--accent-border); background: var(--accent-soft); }
  .hist-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 12px; color: var(--text-primary); }
  .hist-title { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-weight: 500; }
  .hist-sub { font-size: 11px; color: var(--text-muted); margin-top: 3px; display: flex; justify-content: space-between; }

  .side-footer {
    display: flex; align-items: center; justify-content: space-between;
    padding: 10px 16px; border-top: 1px solid var(--hairline);
    background: var(--bg-surface); font-size: 11.5px; color: var(--text-secondary);
  }
  .side-footer-left { display: inline-flex; align-items: center; gap: 7px; }

  @keyframes dash { to { stroke-dashoffset: -18; } }
  @keyframes pulse { 0%,100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.45; transform: scale(1.25); } }
  @keyframes spin { to { transform: rotate(360deg); } }
  /*__GRAPH_3D_CSS__*/
</style>
</head>
<body data-theme="idle">
<div class="app">
  <header>
    <div class="brand">
      <span class="logo-badge">
        <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.1">
          <circle cx="5" cy="12" r="2.3"/><circle cx="12" cy="5" r="2.3"/><circle cx="19" cy="12" r="2.3"/><circle cx="12" cy="19" r="2.3"/>
          <line x1="7" y1="10" x2="10" y2="7"/><line x1="14" y1="7" x2="17" y2="10"/><line x1="7" y1="14" x2="10" y2="17"/><line x1="14" y1="17" x2="17" y2="14"/>
        </svg>
      </span>
      <span class="brand-title">dsh-memgraph</span>
      <span id="modeChip" class="mode-chip">待命中</span>
      <nav class="view-tabs" role="tablist" aria-label="视图切换">
        <button id="tabFlow" class="view-tab active" type="button" role="tab">执行流程</button>
        <button id="tabGraph3d" class="view-tab" type="button" role="tab">
          <span>3D 关系图谱</span>
          <span id="graphTabBadge" class="view-tab-badge">0</span>
        </button>
      </nav>
    </div>
    <div class="header-right">
      <select id="sessionSelect" class="session-select" title="按会话过滤实时执行流">
        <option value="">全部会话</option>
      </select>
      <span style="display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--text-secondary);">
        <span id="sseDot" class="dot"></span>
        <span id="sseText">实时连接中</span>
      </span>
      <button id="dockBtn" class="btn">停靠右侧栏</button>
    </div>
  </header>

  <div class="progress-track"><div id="progressFill" class="progress-fill"></div></div>

  <div id="flowMainPane" class="main">
    <main class="primary-col">
      <section class="hero-banner">
        <div class="hero-left">
          <span id="heroDot" class="dot"></span>
          <div style="min-width:0;">
            <div id="heroTitle" class="hero-title">等待 dsh 记忆任务触发</div>
            <div id="heroSub" class="hero-sub">所有任务均按从上到下 4 个阶段实时推进，点击任意阶段可展开详细参数。</div>
          </div>
        </div>
        <div class="hero-metrics">
          <span>耗时 <strong id="heroLatency">—</strong></span>
          <span>进度 <strong id="heroSteps">0/4</strong></span>
          <button id="cancelRunBtn" class="btn danger" style="display:none;padding:4px 10px;font-size:11.5px;">中断</button>
        </div>
      </section>

      <!-- Strict Top-to-Bottom 4-Row Vertical Pipeline (Rendered dynamically per active run) -->
      <section id="flowSvg" class="vflow-container" aria-label="从上到下四步执行流程图"></section>

      <!-- On-demand Progressive Detail Drawer for Selected Vertical Step -->
      <section id="detailShell" class="detail-shell" style="display:none;">
        <div class="detail-head">
          <span id="detailTitle">阶段详情</span>
          <button id="closeDetailBtn" class="btn" style="padding:2px 8px;font-size:11px;">收起</button>
        </div>
        <div id="detailBody" class="detail-body"></div>
      </section>
    </main>

    <aside class="side">
      <div class="side-scroll">
        <div class="card">
          <div class="section-label">
            <span>调试与操作</span>
            <span id="debugBusy" style="color:var(--accent);font-size:11px;"></span>
          </div>

          <div class="field">
            <label>测试提问</label>
            <input id="qInput" type="text" value="当前项目的缓存和鉴权方案是什么？" placeholder="输入问题观察从上到下实时执行…" />
          </div>
          <div class="field">
            <label>模拟当前目录 cwd（可选）</label>
            <input id="cwdInput" type="text" placeholder="留空查全局，填项目路径测试局部/升级" />
          </div>

          <div class="field">
            <label>裁决策略</label>
            <div class="seg-group" id="strategyGroup">
              <button class="seg-btn amber active" data-val="">自动</button>
              <button class="seg-btn" data-val="local">LOCAL</button>
              <button class="seg-btn" data-val="global">GLOBAL</button>
              <button class="seg-btn" data-val="hybrid_escalate">HYBRID</button>
            </div>
          </div>

          <div class="field">
            <label>可视化步进速度</label>
            <div class="seg-group" id="delayGroup">
              <button class="seg-btn" data-val="0">极速</button>
              <button class="seg-btn active" data-val="180">标准</button>
              <button class="seg-btn" data-val="420">慢速</button>
            </div>
          </div>

          <div class="toggle-row">
            <div>
              <span class="toggle-title">自动跟随最新任务</span>
              <span class="toggle-sub">收到实时事件时自动聚焦当前执行</span>
            </div>
            <label class="switch">
              <input id="autoFollow" type="checkbox" checked />
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>

          <div class="toggle-row">
            <div>
              <span class="toggle-title">展开原始详细记忆</span>
              <span class="toggle-sub">查询后按溯源指针回查 dsh 原文切片</span>
            </div>
            <label class="switch">
              <input id="hydrateCheck" type="checkbox" />
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>

          <div class="action-row">
            <button id="runQueryBtn" class="btn accent">发起查询</button>
            <button id="runSyncBtn" class="btn">同步记忆</button>
            <button id="runConsBtn" class="btn">图谱治理</button>
          </div>
        </div>

        <div class="card">
          <div class="section-label">
            <span>分层 Token 消耗统计</span>
            <button id="resetTokenBtn" class="btn" style="padding:2px 8px;font-size:11px;min-height:22px;">清零</button>
          </div>
          <div style="display:grid;grid-template-columns:repeat(2,1fr);gap:6px;margin-bottom:10px;">
            <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:7px 9px;">
              <div style="font-size:10px;color:var(--text-muted);">辅助模型总 Token</div>
              <div id="tokTotalVal" style="font-size:15px;font-weight:700;color:var(--accent);margin-top:2px;">0</div>
            </div>
            <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:7px 9px;">
              <div style="font-size:10px;color:var(--text-muted);">缓存命中 (Cache Read)</div>
              <div id="tokCacheVal" style="font-size:15px;font-weight:700;color:#42d9a8;margin-top:2px;">0</div>
            </div>
            <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:7px 9px;">
              <div style="font-size:10px;color:var(--text-muted);">输入 (Input)</div>
              <div id="tokInVal" style="font-size:13px;font-weight:600;margin-top:2px;">0</div>
            </div>
            <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:7px 9px;">
              <div style="font-size:10px;color:var(--text-muted);">输出 (Output)</div>
              <div id="tokOutVal" style="font-size:13px;font-weight:600;margin-top:2px;">0</div>
            </div>
          </div>
          <div id="tokLayerList" style="display:flex;flex-direction:column;gap:6px;font-size:11px;"></div>
        </div>

        <div class="card">
          <div class="section-label">
            <span>记忆审核与人工纠错</span>
            <button id="refreshMemBtn" class="btn" style="padding:2px 8px;font-size:11px;min-height:22px;">刷新</button>
          </div>
          <div class="field" style="margin-bottom:8px;">
            <select id="memKindFilter" style="width:100%;background:rgba(255,255,255,0.04);color:var(--text);border:1px solid rgba(255,255,255,0.12);border-radius:7px;padding:5px 8px;font-size:12px;">
              <option value="">全部记忆类型</option>
              <option value="preference">长期偏好 (preference)</option>
              <option value="constraint">避坑约束 (constraint)</option>
              <option value="decision">技术决策 (decision)</option>
              <option value="task">工作记录 (task)</option>
            </select>
          </div>
          <div id="memReviewList" style="display:flex;flex-direction:column;gap:6px;max-height:240px;overflow-y:auto;font-size:11px;"></div>
          <div id="memReviewMsg" style="font-size:11px;margin-top:6px;color:var(--text-muted);"></div>
        </div>

        <div class="card">
          <div class="section-label">
            <span>存储目录设置</span>
            <span id="settingsState" style="color:var(--text-muted);font-size:11px;"></span>
          </div>
          <div class="field">
            <label>数据输出目录（默认位于插件目录内，卸载时随插件一起清理）</label>
            <input id="dataDirInput" type="text" placeholder="留空使用插件默认目录" />
          </div>
          <div style="font-size:11px;color:var(--text-muted);margin:-4px 0 10px;word-break:break-all;">
            默认目录：<span id="defaultDataDirText">—</span>
          </div>
          <div class="toggle-row">
            <div>
              <span class="toggle-title">迁移现有数据</span>
              <span class="toggle-sub">切换目录时自动复制已有数据库与每日摘要</span>
            </div>
            <label class="switch">
              <input id="migrateDataCheck" type="checkbox" checked />
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>
          <div class="action-row">
            <button id="saveDataDirBtn" class="btn accent">保存并切换目录</button>
            <button id="resetDataDirBtn" class="btn">恢复默认目录</button>
          </div>
          <div id="settingsMsg" style="font-size:11px;margin-top:8px;color:var(--text-muted);word-break:break-all;"></div>
        </div>

        <div class="card" style="border-bottom:none;">
          <div class="section-label">
            <span>最近执行记录</span>
            <span id="histCount" style="color:var(--text-muted);font-size:11px;">0</span>
          </div>
          <div id="historyList" class="history-list"></div>
        </div>
      </div>

      <div class="side-footer">
        <span class="side-footer-left">
          <span id="footerDot" class="dot"></span>
          <span id="footerText">详情 · 就绪</span>
        </span>
        <span id="footerTag" style="color:var(--accent);font-weight:600;font-size:11px;">STANDBY</span>
      </div>
    </aside>
  </div>
  <!--__GRAPH_3D_HTML__-->
</div>

<script>
/* Every pipeline maps to a STRICT Top-to-Bottom 4-step sequence (Step 1 ↓ Step 2 ↓ Step 3 ↓ Step 4) */
const PIPELINE_STEPS = {
  query: [
    { key: "step1", num: 1, layer: "入口 · 目录层", title: "接收提问与上下文锚定", stageIds: ["q_request", "q_grounding"], defaultDesc: "接收 dsh 查询，定位当前项目目录与时间范围" },
    { key: "step2", num: 2, layer: "裁决层",       title: "策略裁决（局部 / 全局）", stageIds: ["q_arbiter"], defaultDesc: "自动判定走局部子图、全局图谱或混合升级" },
    { key: "step3", num: 3, layer: "关系层",       title: "关系图谱多路召回",       stageIds: ["q_arm_ppr", "q_arm_fts", "q_arm_vec"], defaultDesc: "并行执行 PPR 图谱、FTS5 全文与语义向量召回" },
    { key: "step4", num: 4, layer: "融合 · 总结层", title: "融合排序、升级与溯源输出", stageIds: ["q_fusion", "q_escalate", "q_hydrate", "q_output"], defaultDesc: "RRF 融合重排，不足自动升级全局，按需回查 dsh 原文" }
  ],
  sync: [
    { key: "step1", num: 1, layer: "目录层", title: "实时目录扫描与项目识别", stageIds: ["s_trigger", "s_dir_scan"], defaultDesc: "扫描工作区目录树并识别项目边界" },
    { key: "step2", num: 2, layer: "总结层", title: "按天提炼重要事件与溯源", stageIds: ["s_sum_sync"], defaultDesc: "按水位线增量读取 dsh 原始记忆并生成每日摘要" },
    { key: "step3", num: 3, layer: "关系层", title: "增量构图与双时态更新",   stageIds: ["s_event_bus", "s_graph_delta"], defaultDesc: "通过 EventBus 增量更新节点/边并标记冲突事实失效" },
    { key: "step4", num: 4, layer: "索引层", title: "检索索引刷新与落盘",     stageIds: ["s_search_index", "s_done"], defaultDesc: "更新 SQLite FTS5 / 向量索引并完成同步" }
  ],
  consolidate: [
    { key: "step1", num: 1, layer: "调度入口", title: "启动后台图谱治理",   stageIds: ["c_trigger"], defaultDesc: "进入离线图谱清理与升华通道" },
    { key: "step2", num: 2, layer: "关系治理", title: "实体别名消歧合并",   stageIds: ["c_entity"], defaultDesc: "归并同义实体节点并保留全部别名" },
    { key: "step3", num: 3, layer: "关系治理", title: "主题社区聚类与摘要", stageIds: ["c_community"], defaultDesc: "运行标签传播聚类并生成高层社区摘要" },
    { key: "step4", num: 4, layer: "关系治理", title: "边权重衰减与冷归档", stageIds: ["c_decay", "c_done"], defaultDesc: "按时间半衰期调整边权重并归档历史冷边" }
  ]
};

const PIPE_LABEL = { query: "记忆查询", sync: "增量同步", consolidate: "图谱治理" };
const STATE_LABEL = { idle: "待命", running: "执行中", done: "已完成", escalated: "已升级 GLOBAL", skipped: "已跳过", cancelled: "已中断", error: "失败" };

let runsById = {};
let runOrder = [];
let selectedRunId = null;
let selectedStepKey = null;
let chosenStrategy = "";
let chosenDelayMs = 180;
let activeEventSource = null;

const params = new URLSearchParams(window.location.search);
let activeSessionId = (params.get("session_id") || "").trim();
let knownSessions = new Set(activeSessionId ? [activeSessionId] : []);
const embeddedMode = params.get("embedded") || "standalone";
const DEFAULT_VIEW = "__DEFAULT_VIEW__";
const sessionSelect = document.getElementById("sessionSelect");
const dockBtn = document.getElementById("dockBtn");
if (embeddedMode === "dock") dockBtn.textContent = "切回弹窗";
else if (embeddedMode === "standalone") dockBtn.style.display = "none";
dockBtn.addEventListener("click", () => {
  window.parent.postMessage({ type: "dsh-memgraph:toggle-dock", current: embeddedMode }, "*");
});
window.addEventListener("message", (ev) => {
  if (ev && ev.data && ev.data.type === "dsh-memgraph:dock-state") {
    dockBtn.textContent = ev.data.docked ? "切回弹窗" : "停靠右侧栏";
  }
});

function syncSessionOptions() {
  const opts = ['<option value="">全部会话</option>'];
  Array.from(knownSessions).forEach(sid => {
    const sel = sid === activeSessionId ? " selected" : "";
    opts.push(`<option value="${escapeHtml(sid)}"${sel}>会话: ${escapeHtml(sid)}</option>`);
  });
  sessionSelect.innerHTML = opts.join("");
  sessionSelect.value = activeSessionId;
}

sessionSelect.addEventListener("change", () => {
  activeSessionId = sessionSelect.value.trim();
  runsById = {};
  runOrder = [];
  selectedRunId = null;
  selectedStepKey = null;
  renderAll();
  connectSSE();
});

document.querySelectorAll("#strategyGroup .seg-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    chosenStrategy = btn.dataset.val;
    document.querySelectorAll("#strategyGroup .seg-btn").forEach(b => b.classList.toggle("active", b === btn));
  });
});
document.querySelectorAll("#delayGroup .seg-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    chosenDelayMs = Number(btn.dataset.val || 0);
    document.querySelectorAll("#delayGroup .seg-btn").forEach(b => b.classList.toggle("active", b === btn));
  });
});
document.getElementById("closeDetailBtn").addEventListener("click", () => {
  selectedStepKey = null;
  renderAll();
});

function currentRun() {
  if (selectedRunId && runsById[selectedRunId]) return runsById[selectedRunId];
  return runOrder.length ? runsById[runOrder[0]] : null;
}

function escapeHtml(s) {
  return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function formatMs(val) {
  if (val == null) return "—";
  if (val < 1) return `${val.toFixed(2)}ms`;
  if (val < 100) return `${val.toFixed(1)}ms`;
  return `${Math.round(val)}ms`;
}

function pickTheme(run) {
  if (!run) return { theme: "idle", chip: "待命中", tag: "STANDBY" };
  if (run.pipeline === "sync") return { theme: "green", chip: "增量同步", tag: "SYNC" };
  if (run.pipeline === "consolidate") return { theme: "violet", chip: "图谱治理", tag: "CONSOLIDATE" };
  const strat = run.stages?.q_arbiter?.metrics?.strategy || "";
  if (strat === "local") return { theme: "green", chip: "记忆查询 · 局部子图", tag: "LOCAL" };
  if (strat === "global") return { theme: "violet", chip: "记忆查询 · 全局图谱", tag: "GLOBAL" };
  return { theme: "blue", chip: "记忆查询 · 智能裁决", tag: strat ? strat.toUpperCase() : "QUERY" };
}

function summarizeStep(run, stepDef) {
  const priority = { error: 6, cancelled: 5, running: 4, escalated: 3, done: 2, skipped: 1, idle: 0 };
  let state = "idle";
  let ms = 0;
  let hasMs = false;
  let summary = stepDef.defaultDesc;
  const subStages = [];

  if (run && run.stages) {
    stepDef.stageIds.forEach(sid => {
      const st = run.stages[sid];
      if (!st) return;
      subStages.push(st);
      if (priority[st.state] > priority[state]) state = st.state;
      if (st.duration_ms != null && st.state !== "idle" && st.state !== "skipped") {
        ms += st.duration_ms;
        hasMs = true;
      }
      if (st.summary && st.state !== "idle" && st.state !== "skipped") {
        summary = st.summary;
      }
    });
  }
  if (state === "skipped") state = "idle";
  return { state, ms, hasMs, summary, subStages };
}

function renderFlowAndHero() {
  const run = currentRun();
  const mood = pickTheme(run);
  document.body.setAttribute("data-theme", mood.theme);
  document.getElementById("modeChip").textContent = mood.chip;
  document.getElementById("footerTag").textContent = mood.tag;

  const accentHex = getComputedStyle(document.body).getPropertyValue("--accent").trim() || "#5b9bff";
  const pipeKey = run ? run.pipeline : "query";
  const steps = PIPELINE_STEPS[pipeKey] || PIPELINE_STEPS.query;

  const evaluated = steps.map(def => ({ def, info: summarizeStep(run, def) }));

  // Build strict Top-to-Bottom cards + straight downward SVG arrows
  const flowEl = document.getElementById("flowSvg");
  let html = "";

  evaluated.forEach(({ def, info }, idx) => {
    const isSel = selectedStepKey === def.key;
    let statusBadge = `<span style="color:var(--text-muted)">待命</span>`;
    if (info.state === "running") statusBadge = `<span class="spinner"></span><span style="color:var(--accent)">执行中</span>`;
    else if (info.state === "done") statusBadge = `<span style="color:var(--accent)">✓ 已完成</span>`;
    else if (info.state === "escalated") statusBadge = `<span style="color:#f3c16f">⚡ 已升级 GLOBAL</span>`;
    else if (info.state === "cancelled") statusBadge = `<span style="color:#fcd34d">⊘ 已中断</span>`;
    else if (info.state === "error") statusBadge = `<span style="color:#f45b69">✕ 失败</span>`;

    const pillsHtml = info.subStages.length > 1
      ? `<div class="subpills">${info.subStages.map(st => {
          const icon = st.state === "done" ? "✓" : (st.state === "running" ? "●" : (st.state === "escalated" ? "⚡" : (st.state === "cancelled" ? "⊘" : (st.state === "error" ? "✕" : "—"))));
          const msTxt = st.duration_ms != null && st.state !== "idle" && st.state !== "skipped" ? `<span class="subpill-ms">${formatMs(st.duration_ms)}</span>` : "";
          return `<span class="subpill st-${st.state}"><span>${icon} ${escapeHtml(st.label)}</span>${msTxt}</span>`;
        }).join("")}</div>`
      : "";

    html += `
      <div class="vstep-card state-${info.state} ${isSel ? "selected" : ""}" data-step="${def.key}">
        <div class="vstep-top">
          <div class="vstep-left">
            <span class="step-num">${def.num}</span>
            <span class="vstep-title">${escapeHtml(def.title)}</span>
            <span class="vstep-layer">${escapeHtml(def.layer)}</span>
          </div>
          <div class="vstep-right">
            <span class="vstep-time">${info.hasMs ? formatMs(info.ms) : "—"}</span>
            ${statusBadge}
          </div>
        </div>
        <div class="vstep-summary" title="${escapeHtml(info.summary)}">${escapeHtml(info.summary)}</div>
        ${pillsHtml}
      </div>`;

    if (idx < evaluated.length - 1) {
      const nextInfo = evaluated[idx + 1].info;
      let connCls = "vconn-line";
      let arrowFill = "rgba(255,255,255,0.22)";
      if (nextInfo.state === "running" || info.state === "running") {
        connCls += " active"; arrowFill = accentHex;
      } else if (nextInfo.state === "escalated" || info.state === "escalated") {
        connCls += " escalated"; arrowFill = "#d99b43";
      } else if (info.state === "done" && (nextInfo.state === "done" || nextInfo.state === "error")) {
        connCls += " done"; arrowFill = accentHex;
      }
      html += `
        <div class="vconnector">
          <svg viewBox="0 0 220 30">
            <line class="${connCls}" x1="110" y1="0" x2="110" y2="23" />
            <polygon points="105,21 115,21 110,29" fill="${arrowFill}" />
          </svg>
        </div>`;
    }
  });

  flowEl.innerHTML = html;
  flowEl.querySelectorAll(".vstep-card").forEach(el => {
    el.addEventListener("click", () => {
      const k = el.dataset.step;
      selectedStepKey = selectedStepKey === k ? null : k;
      renderAll();
    });
  });

  // Hero banner & progress bar
  const heroDot = document.getElementById("heroDot");
  const heroTitle = document.getElementById("heroTitle");
  const heroSub = document.getElementById("heroSub");
  const heroLatency = document.getElementById("heroLatency");
  const heroSteps = document.getElementById("heroSteps");
  const cancelRunBtn = document.getElementById("cancelRunBtn");
  const progressFill = document.getElementById("progressFill");
  const footerText = document.getElementById("footerText");

  if (!run) {
    heroDot.className = "dot";
    heroTitle.textContent = "等待 dsh 记忆任务触发";
    heroSub.textContent = "所有任务均按从上到下 4 个阶段实时推进，点击任意阶段可展开详细参数。";
    heroLatency.textContent = "—";
    heroSteps.textContent = "0/4";
    cancelRunBtn.style.display = "none";
    progressFill.style.width = "0%";
    footerText.textContent = "详情 · 等待任务";
  } else {
    const doneSteps = evaluated.filter(e => ["done", "escalated"].includes(e.info.state)).length;
    const pct = Math.round((doneSteps / evaluated.length) * 100);
    const realMs = Object.values(run.stages || {}).reduce((a, s) => a + (s.duration_ms || 0), 0);
    const runningStep = evaluated.find(e => e.info.state === "running");

    progressFill.style.width = `${pct}%`;
    heroLatency.textContent = formatMs(realMs);
    heroSteps.textContent = `${doneSteps}/${evaluated.length}`;
    cancelRunBtn.style.display = run.status === "running" ? "inline-flex" : "none";

    if (run.status === "running") {
      heroDot.className = "dot running";
      heroTitle.textContent = `正在执行「${PIPE_LABEL[run.pipeline]}」· 第 ${runningStep ? runningStep.def.num : doneSteps + 1} 步：${runningStep ? runningStep.def.title : ""}`;
      heroSub.textContent = runningStep ? runningStep.info.summary : run.title;
      footerText.textContent = `详情 · 执行中 (${pct}%)`;
    } else if (run.status === "cancelled") {
      heroDot.className = "dot";
      heroTitle.textContent = `「${PIPE_LABEL[run.pipeline]}」已安全中断`;
      heroSub.textContent = run.result_summary?.recovery_note || run.result_summary?.reason || run.title;
      footerText.textContent = "详情 · 已中断（安全收敛）";
    } else if (run.status === "error") {
      heroDot.className = "dot error";
      heroTitle.textContent = `「${PIPE_LABEL[run.pipeline]}」执行异常`;
      heroSub.textContent = run.result_summary?.error || run.title;
      footerText.textContent = "详情 · 执行失败";
    } else {
      heroDot.className = "dot live";
      const rs = run.result_summary || {};
      if (run.pipeline === "query") {
        heroTitle.textContent = `记忆查询完成 · 召回 ${rs.hits ?? 0} 条${rs.escalated ? "（已自动升级全局）" : ""}`;
      } else if (run.pipeline === "sync") {
        heroTitle.textContent = `增量同步完成 · 当前图谱 ${rs.nodes ?? 0} 个节点`;
      } else {
        heroTitle.textContent = `后台治理完成 · 更新 ${rs.communities_updated ?? 0} 个社区摘要`;
      }
      heroSub.textContent = run.title;
      footerText.textContent = `详情 · 共 ${runOrder.length} 条记录`;
    }
  }

  // Render on-demand detail drawer if a vertical step card is clicked
  const detailShell = document.getElementById("detailShell");
  const detailBody = document.getElementById("detailBody");
  const selObj = evaluated.find(e => e.def.key === selectedStepKey);
  if (!selObj || !run) {
    detailShell.style.display = "none";
  } else {
    detailShell.style.display = "block";
    document.getElementById("detailTitle").textContent = `第 ${selObj.def.num} 步详情 · ${selObj.def.title}`;
    detailBody.innerHTML = selObj.info.subStages.map(st => {
      const payload = JSON.stringify({ stage_id: st.stage_id, layer: st.layer, state: st.state, duration_ms: st.duration_ms, metrics: st.metrics || {} }, null, 2);
      return `
        <div class="detail-row">
          <div class="detail-row-top">
            <span>${escapeHtml(st.label)}</span>
            <span style="color:var(--accent);font-size:11px;">${STATE_LABEL[st.state]} · ${formatMs(st.duration_ms)}</span>
          </div>
          <div class="detail-row-desc">${escapeHtml(st.summary || "—")}</div>
          <pre class="payload">${escapeHtml(payload)}</pre>
        </div>`;
    }).join("");
  }
}

function renderHistory() {
  const run = currentRun();
  const histEl = document.getElementById("historyList");
  document.getElementById("histCount").textContent = String(runOrder.length);
  if (!runOrder.length) {
    histEl.innerHTML = `<div style="font-size:12px;color:var(--text-muted);">尚无历史记录</div>`;
    return;
  }
  histEl.innerHTML = runOrder.slice(0, 20).map(id => {
    const r = runsById[id];
    if (!r) return "";
    const active = run && run.run_id === id;
    const realMs = Object.values(r.stages || {}).reduce((a, s) => a + (s.duration_ms || 0), 0);
    const sidTag = r.session_id ? `<span class="session-tag">${escapeHtml(r.session_id)}</span>` : "";
    return `
      <div class="hist-item ${active ? "active" : ""}" data-rid="${id}">
        <div class="hist-top">
          <span class="hist-title">${escapeHtml(r.title)}</span>
          <span style="font-size:10px;color:var(--accent);flex-shrink:0;">${PIPE_LABEL[r.pipeline] || r.pipeline}</span>
        </div>
        <div class="hist-sub">
          <span style="display:inline-flex;align-items:center;gap:5px;">${r.status === "running" ? "执行中…" : (r.status === "cancelled" ? "已中断" : (r.status === "error" ? "失败" : "已完成"))}${sidTag}</span>
          <span>${formatMs(realMs)}</span>
        </div>
      </div>`;
  }).join("");

  histEl.querySelectorAll(".hist-item").forEach(el => {
    el.addEventListener("click", () => {
      selectedRunId = el.dataset.rid;
      selectedStepKey = null;
      renderAll();
    });
  });
}

function renderAll() {
  renderFlowAndHero();
  renderHistory();
}

function upsertRun(run) {
  if (!run || !run.run_id) return;
  if (run.session_id && !knownSessions.has(run.session_id)) {
    knownSessions.add(run.session_id);
    syncSessionOptions();
  }
  runsById[run.run_id] = run;
  runOrder = [run.run_id, ...runOrder.filter(id => id !== run.run_id)].slice(0, 40);
  if (document.getElementById("autoFollow").checked) {
    selectedRunId = run.run_id;
  }
}

const API_BASE = window.location.pathname.startsWith("/memgraph") ? "/memgraph" : "";

function connectSSE() {
  if (activeEventSource) {
    activeEventSource.close();
    activeEventSource = null;
  }
  const dot = document.getElementById("sseDot");
  const fDot = document.getElementById("footerDot");
  const txt = document.getElementById("sseText");
  const es = activeSessionId
    ? new EventSource(`${API_BASE}/events?session_id=${encodeURIComponent(activeSessionId)}`)
    : new EventSource(`${API_BASE}/events`);
  activeEventSource = es;
  es.onopen = () => { dot.className = "dot live"; fDot.className = "dot live"; txt.textContent = activeSessionId ? `已连 (${activeSessionId})` : "实时已连接"; };
  es.onerror = () => { dot.className = "dot error"; fDot.className = "dot error"; txt.textContent = "重连中…"; };
  es.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.event === "snapshot" && Array.isArray(msg.runs)) {
        if (msg.status && Array.isArray(msg.status.sessions)) {
          msg.status.sessions.forEach(sid => knownSessions.add(sid));
          syncSessionOptions();
        }
        msg.runs.slice().reverse().forEach(upsertRun);
        renderAll();
      } else if (msg.event === "run_started" || msg.event === "run_finished") {
        upsertRun(msg.run);
        renderAll();
        if (msg.event === "run_finished" && msg.run && (msg.run.pipeline === "sync" || msg.run.pipeline === "consolidate")) {
          loadGraphBadgeStats();
          if (typeof loadGraph3dData === "function" && g3dState.loadedOnce) {
            loadGraph3dData(false);
          }
        }
      } else if (msg.event === "stage_updated" && msg.run_id && runsById[msg.run_id]) {
        const run = runsById[msg.run_id];
        run.current_stage_id = msg.current_stage_id;
        run.stages[msg.stage.stage_id] = msg.stage;
        if (msg.timeline_entry) run.timeline.push(msg.timeline_entry);
        if (document.getElementById("autoFollow").checked) {
          selectedRunId = run.run_id;
        }
        renderAll();
      } else if (msg.event === "token_usage_updated" && msg.usage) {
        renderTokenUsage(msg.usage);
      }
    } catch (_) {}
  };
}

async function triggerPost(url, payload) {
  const busy = document.getElementById("debugBusy");
  busy.textContent = "执行中…";
  try {
    const body = activeSessionId ? { ...payload, session_id: activeSessionId } : payload;
    await fetch(`${API_BASE}${url}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } finally {
    busy.textContent = "";
  }
}

document.getElementById("runQueryBtn").addEventListener("click", () => {
  const query = document.getElementById("qInput").value.trim() || "系统记忆概览";
  const cwd = document.getElementById("cwdInput").value.trim() || null;
  const force_strategy = chosenStrategy || null;
  const hydrate = document.getElementById("hydrateCheck").checked;
  triggerPost("/query", { query, cwd, force_strategy, hydrate, step_delay_ms: chosenDelayMs });
});
document.getElementById("runSyncBtn").addEventListener("click", () => {
  triggerPost("/sync", { force: false, step_delay_ms: chosenDelayMs });
});
document.getElementById("runConsBtn").addEventListener("click", () => {
  triggerPost("/consolidate", { step_delay_ms: chosenDelayMs });
});
document.getElementById("cancelRunBtn").addEventListener("click", () => {
  const run = currentRun();
  if (!run || run.status !== "running") return;
  fetch(`${API_BASE}/cancel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ run_id: run.run_id, reason: "UI 手动中断" }),
  });
});

async function loadStorageSettings() {
  const msgEl = document.getElementById("settingsMsg");
  const stateEl = document.getElementById("settingsState");
  try {
    const res = await fetch(`${API_BASE}/settings`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "加载设置失败");
    document.getElementById("dataDirInput").value = data.plugin_data_dir || "";
    document.getElementById("defaultDataDirText").textContent = data.default_data_dir || "—";
    stateEl.textContent = data.is_default_dir ? "插件默认" : "自定义目录";
    stateEl.style.color = data.is_default_dir ? "var(--ok, #42d9a8)" : "var(--accent)";
    msgEl.textContent = `当前数据库：${data.db_path || "—"}`;
    msgEl.style.color = "var(--text-muted)";
  } catch (err) {
    msgEl.textContent = `读取存储设置失败：${err.message}`;
    msgEl.style.color = "var(--err, #f45b69)";
  }
}

async function applyDataDir(targetDir) {
  const msgEl = document.getElementById("settingsMsg");
  const migrate = document.getElementById("migrateDataCheck").checked;
  msgEl.textContent = "正在切换目录…";
  msgEl.style.color = "var(--accent)";
  try {
    const res = await fetch(`${API_BASE}/settings/data-dir`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plugin_data_dir: targetDir, migrate_existing: migrate }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "切换目录失败");
    document.getElementById("dataDirInput").value = data.plugin_data_dir || "";
    document.getElementById("defaultDataDirText").textContent = data.default_data_dir || "—";
    const stateEl = document.getElementById("settingsState");
    stateEl.textContent = data.is_default_dir ? "插件默认" : "自定义目录";
    stateEl.style.color = data.is_default_dir ? "var(--ok, #42d9a8)" : "var(--accent)";
    msgEl.textContent = `已切换至：${data.plugin_data_dir}${data.migrated ? "（已迁移原有数据）" : ""}`;
    msgEl.style.color = "var(--ok, #42d9a8)";
  } catch (err) {
    msgEl.textContent = `切换失败：${err.message}`;
    msgEl.style.color = "var(--err, #f45b69)";
  }
}

document.getElementById("saveDataDirBtn").addEventListener("click", () => {
  applyDataDir(document.getElementById("dataDirInput").value.trim());
});
document.getElementById("resetDataDirBtn").addEventListener("click", () => {
  applyDataDir("");
});

function fmtNum(n) {
  return Number(n || 0).toLocaleString("en-US");
}

function renderTokenUsage(data) {
  const totals = (data && data.totals) || {};
  document.getElementById("tokTotalVal").textContent = fmtNum(totals.total_tokens);
  document.getElementById("tokCacheVal").textContent = fmtNum(totals.cache_read_tokens);
  document.getElementById("tokInVal").textContent = fmtNum(totals.input_tokens);
  document.getElementById("tokOutVal").textContent = fmtNum(totals.output_tokens);

  const listEl = document.getElementById("tokLayerList");
  const layers = Object.values((data && data.by_layer) || {});
  if (!layers.length) {
    listEl.innerHTML = `<div style="color:var(--text-muted);">尚无模型调用记录（触发同步或对话检索后自动更新）</div>`;
    return;
  }
  listEl.innerHTML = layers.map(row => {
    const modelTag = row.last_model ? ` · ${escapeHtml(row.last_model)}` : "";
    return `
      <div style="background:rgba(255,255,255,0.025);border:1px solid rgba(255,255,255,0.06);border-radius:7px;padding:6px 8px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <span style="font-weight:600;color:var(--text);">${escapeHtml(row.label || row.layer)}</span>
          <span style="color:var(--accent);font-weight:600;">${fmtNum(row.total_tokens)} tok</span>
        </div>
        <div style="display:flex;justify-content:space-between;color:var(--text-muted);margin-top:3px;font-size:10px;">
          <span>${fmtNum(row.calls)} 次${modelTag}</span>
          <span>入 ${fmtNum(row.input_tokens)} / 出 ${fmtNum(row.output_tokens)}${row.cache_read_tokens ? ` / 缓存 ${fmtNum(row.cache_read_tokens)}` : ""}</span>
        </div>
      </div>`;
  }).join("");
}

async function loadTokenUsage() {
  try {
    const res = await fetch(`${API_BASE}/token-usage`);
    if (res.ok) renderTokenUsage(await res.json());
  } catch (_) {}
}

document.getElementById("resetTokenBtn").addEventListener("click", async () => {
  try {
    const res = await fetch(`${API_BASE}/token-usage/reset`, { method: "POST" });
    if (res.ok) renderTokenUsage(await res.json());
  } catch (_) {}
});

async function loadGraphBadgeStats() {
  try {
    const res = await fetch(`${API_BASE}/stats`);
    if (!res.ok) return;
    const data = await res.json();
    const badge = document.getElementById("graphTabBadge");
    if (badge && data && data.total_nodes != null) {
      badge.textContent = String(data.total_nodes);
    }
  } catch (_) {}
}

/*__GRAPH_3D_JS__*/

async function loadMemoryReview() {
  const listEl = document.getElementById("memReviewList");
  const msgEl = document.getElementById("memReviewMsg");
  const kind = document.getElementById("memKindFilter").value;
  try {
    const qs = kind ? `?limit=40&kind=${encodeURIComponent(kind)}` : "?limit=40";
    const res = await fetch(`/memories${qs}`);
    const data = await res.json();
    const items = (data && data.memories) || [];
    if (!items.length) {
      listEl.innerHTML = `<div style="color:var(--text-muted);">暂无记忆条目</div>`;
      msgEl.textContent = "";
      return;
    }
    listEl.innerHTML = items.map(m => `
      <div class="mem-card" data-eid="${escapeHtml(m.event_id)}" style="background:rgba(255,255,255,0.025);border:1px solid rgba(255,255,255,0.07);border-radius:7px;padding:7px 8px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <span style="font-weight:600;color:var(--text);">${escapeHtml(m.title)}</span>
          <span style="font-size:10px;color:var(--accent);flex-shrink:0;">${escapeHtml(m.day)} · ${escapeHtml(m.event_kind)}</span>
        </div>
        <div style="color:var(--text-muted);margin:4px 0 6px;line-height:1.4;word-break:break-word;">${escapeHtml((m.summary || "").slice(0, 140))}</div>
        <div style="display:flex;gap:6px;">
          <button class="btn mem-edit-btn" data-eid="${escapeHtml(m.event_id)}" style="padding:2px 8px;font-size:10px;min-height:20px;">编辑</button>
          <button class="btn mem-del-btn" data-eid="${escapeHtml(m.event_id)}" style="padding:2px 8px;font-size:10px;min-height:20px;color:#f45b69;">删除</button>
        </div>
      </div>`).join("");

    listEl.querySelectorAll(".mem-edit-btn").forEach(btn => {
      btn.addEventListener("click", async () => {
        const eid = btn.dataset.eid;
        const cur = items.find(x => x.event_id === eid);
        if (!cur) return;
        const newTitle = window.prompt("修改记忆标题：", cur.title);
        if (newTitle === null) return;
        const newSummary = window.prompt("修改记忆摘要：", cur.summary);
        if (newSummary === null) return;
        const r = await fetch("/memories/update", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ event_id: eid, title: newTitle, summary: newSummary }),
        });
        const out = await r.json();
        msgEl.textContent = out.updated ? `已更新 ${eid}` : `更新失败：${out.error || "未找到"}`;
        loadMemoryReview();
      });
    });

    listEl.querySelectorAll(".mem-del-btn").forEach(btn => {
      btn.addEventListener("click", async () => {
        const eid = btn.dataset.eid;
        if (!window.confirm(`确定永久删除记忆 ${eid}？`)) return;
        const r = await fetch("/memories/delete", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ event_id: eid }),
        });
        const out = await r.json();
        msgEl.textContent = out.deleted ? `已删除 ${eid}` : `删除失败：${out.error || "未找到"}`;
        loadMemoryReview();
      });
    });
  } catch (err) {
    msgEl.textContent = `加载记忆列表失败：${err.message}`;
  }
}

document.getElementById("refreshMemBtn").addEventListener("click", loadMemoryReview);
document.getElementById("memKindFilter").addEventListener("change", loadMemoryReview);

syncSessionOptions();
renderAll();
connectSSE();
loadStorageSettings();
loadTokenUsage();
loadMemoryReview();
loadGraphBadgeStats();
setActiveView(params.get("view") || DEFAULT_VIEW);
</script>
</body>
</html>
"""
    return (
        html.replace("/*__GRAPH_3D_CSS__*/", GRAPH_3D_CSS)
        .replace("<!--__GRAPH_3D_HTML__-->", GRAPH_3D_HTML)
        .replace("/*__GRAPH_3D_JS__*/", GRAPH_3D_JS)
        .replace("__DEFAULT_VIEW__", initial_view)
    )
