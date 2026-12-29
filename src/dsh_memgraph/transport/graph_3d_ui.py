"""L5B: 100% Offline, Zero-CDN Interactive 3D Knowledge Graph Sub-page (Canvas2D 3D Force Engine)."""

from __future__ import annotations


GRAPH_3D_CSS = r"""
  /* Sub-page View Switcher & Dual-Pane Shell */
  .view-tabs {
    display: inline-flex; align-items: center; gap: 3px; padding: 3px;
    border-radius: 10px; background: var(--bg-track); border: 1px solid var(--hairline);
  }
  .view-tab {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 5px 12px; border-radius: 7px; border: 1px solid transparent;
    background: transparent; color: var(--text-secondary);
    cursor: pointer; font-size: 12px; font-weight: 500; transition: all 0.2s ease;
    white-space: nowrap;
  }
  .view-tab:hover { color: var(--text-primary); }
  .view-tab.active {
    background: var(--accent-soft); border-color: var(--accent-border);
    color: var(--accent); font-weight: 600; box-shadow: 0 0 12px var(--accent-glow);
  }
  .view-tab-badge {
    font-size: 10px; padding: 1px 6px; border-radius: 999px;
    background: rgba(255,255,255,0.08); color: var(--text-secondary);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .view-tab.active .view-tab-badge {
    background: rgba(var(--accent-rgb), 0.22); color: var(--accent);
  }

  .main.view-hidden, .graph3d-pane.view-hidden { display: none !important; }

  /* 3D Relationship Graph Sub-Page (Unified Charcoal Aesthetic) */
  .graph3d-pane {
    display: grid; grid-template-columns: 1fr 330px;
    flex: 1 1 0%; min-height: 0; overflow: hidden;
  }
  @media (max-width: 900px) {
    .graph3d-pane { grid-template-columns: 1fr; grid-template-rows: minmax(0, 1fr) minmax(0, 42vh); }
    .g3d-stage { border-right: none; border-bottom: 1px solid var(--hairline); }
  }

  .g3d-stage {
    position: relative; min-height: 0; min-width: 0; overflow: hidden;
    background-color: var(--bg-base);
    background-image:
      radial-gradient(ellipse 68% 58% at 50% 48%, rgba(var(--accent-rgb), 0.11), transparent 72%),
      radial-gradient(circle at 20% 80%, rgba(182, 125, 255, 0.06), transparent 52%);
    border-right: 1px solid var(--hairline);
    user-select: none;
  }
  #graph3dCanvas {
    position: absolute; inset: 0; width: 100%; height: 100%;
    display: block; cursor: grab;
  }
  #graph3dCanvas.dragging { cursor: grabbing; }
  #graph3dCanvas.hovering { cursor: pointer; }

  /* Floating Frosted-Charcoal HUD Overlays */
  .g3d-hud-top {
    position: absolute; top: 14px; left: 14px; right: 14px; z-index: 4;
    display: flex; align-items: flex-start; justify-content: space-between; gap: 10px;
    pointer-events: none;
  }
  .g3d-hud-panel {
    pointer-events: auto;
    background: rgba(24, 24, 28, 0.84);
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
    border: 1px solid var(--hairline-strong);
    border-radius: 12px;
    padding: 10px 12px;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.42);
  }
  .g3d-controls-panel {
    display: flex; flex-direction: column; gap: 8px; max-width: 540px;
  }
  .g3d-top-row {
    display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  .g3d-search-wrap { position: relative; flex: 1 1 180px; min-width: 150px; }
  .g3d-search-wrap input {
    padding: 6px 26px 6px 10px; font-size: 12px; border-radius: 8px;
    background: rgba(19, 19, 22, 0.9);
  }
  .g3d-search-clear {
    position: absolute; right: 6px; top: 50%; transform: translateY(-50%);
    background: transparent; border: none; color: var(--text-muted);
    cursor: pointer; font-size: 12px; padding: 2px 4px; display: none;
  }
  .g3d-search-clear.show { display: block; }
  .g3d-search-clear:hover { color: var(--text-primary); }

  .g3d-scope-seg {
    display: inline-flex; gap: 2px; padding: 2px; border-radius: 8px;
    background: var(--bg-input); border: 1px solid var(--hairline);
  }
  .g3d-scope-btn {
    padding: 4px 9px; border-radius: 6px; border: 1px solid transparent;
    background: transparent; color: var(--text-secondary);
    cursor: pointer; font-size: 11px; font-weight: 500; transition: all 0.18s;
  }
  .g3d-scope-btn:hover { color: var(--text-primary); }
  .g3d-scope-btn.active {
    background: var(--accent-soft); border-color: var(--accent-border);
    color: var(--accent); font-weight: 600;
  }

  .g3d-type-chips { display: flex; flex-wrap: wrap; gap: 5px; }
  .g3d-chip {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 8px; border-radius: 999px;
    background: rgba(255, 255, 255, 0.04); border: 1px solid var(--hairline);
    color: var(--text-secondary); font-size: 11px; cursor: pointer;
    transition: all 0.18s ease;
  }
  .g3d-chip:hover { border-color: var(--hairline-strong); color: var(--text-primary); }
  .g3d-chip.active {
    background: rgba(255, 255, 255, 0.09); border-color: rgba(255, 255, 255, 0.24);
    color: var(--text-primary);
  }
  .g3d-chip.dimmed { opacity: 0.36; }
  .g3d-chip-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
  .g3d-chip-cnt {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 10px; color: var(--text-muted);
  }

  .g3d-stats-pill {
    display: inline-flex; align-items: center; gap: 9px;
    padding: 7px 12px; font-size: 11.5px; color: var(--text-secondary);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    white-space: nowrap;
  }
  .g3d-stats-pill strong { color: var(--accent); font-weight: 600; }

  .g3d-hud-bottom {
    position: absolute; left: 14px; right: 14px; bottom: 14px; z-index: 4;
    display: flex; align-items: flex-end; justify-content: space-between; gap: 10px;
    pointer-events: none; flex-wrap: wrap;
  }
  .g3d-toolbar {
    display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap;
    padding: 7px 10px;
  }
  .g3d-tool-btn {
    padding: 4px 9px; border-radius: 7px; border: 1px solid var(--hairline-strong);
    background: var(--bg-track); color: var(--text-secondary); cursor: pointer;
    font-size: 11px; font-weight: 500; transition: all 0.18s;
  }
  .g3d-tool-btn:hover { color: var(--text-primary); border-color: var(--accent-border); }
  .g3d-tool-btn.active {
    background: var(--accent-soft); border-color: var(--accent-border);
    color: var(--accent); font-weight: 600;
  }
  .g3d-tool-btn.warn.active {
    background: rgba(244, 91, 105, 0.16); border-color: rgba(244, 91, 105, 0.56);
    color: #fda4af;
  }

  .g3d-hint {
    pointer-events: none;
    background: rgba(24, 24, 28, 0.68); border: 1px solid var(--hairline);
    border-radius: 9px; padding: 6px 10px; font-size: 11px; color: var(--text-muted);
  }

  .g3d-tooltip {
    position: absolute; z-index: 6; pointer-events: none; display: none;
    max-width: 280px; padding: 8px 10px; border-radius: 10px;
    background: rgba(20, 20, 24, 0.94); border: 1px solid var(--hairline-strong);
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
  }
  .g3d-tooltip-head { display: flex; align-items: center; gap: 6px; font-size: 11px; color: var(--text-secondary); }
  .g3d-tooltip-title { font-size: 12.5px; font-weight: 600; color: var(--text-primary); margin-top: 3px; word-break: break-word; }
  .g3d-tooltip-meta { font-size: 10.5px; color: var(--text-muted); margin-top: 3px; }

  .g3d-empty {
    position: absolute; inset: 0; z-index: 3; display: none;
    flex-direction: column; align-items: center; justify-content: center; gap: 10px;
    color: var(--text-secondary); text-align: center; padding: 24px;
  }
  .g3d-empty.show { display: flex; }

  /* Right Inspector Panel inside 3D Sub-Page */
  .g3d-side {
    display: flex; flex-direction: column; min-height: 0; overflow: hidden;
    background: var(--bg-surface);
  }
  .g3d-side-scroll { flex: 1 1 0%; min-height: 0; overflow-y: auto; }
  .g3d-badge-row { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 8px; }
  .g3d-pill {
    display: inline-flex; align-items: center; gap: 5px;
    font-size: 10.5px; font-weight: 600; padding: 2px 8px; border-radius: 999px;
    background: rgba(255,255,255,0.06); border: 1px solid var(--hairline-strong);
    color: var(--text-secondary);
  }
  .g3d-node-title {
    font-size: 14px; font-weight: 600; color: var(--text-primary);
    line-height: 1.4; word-break: break-word; margin-bottom: 8px;
  }
  .g3d-node-summary {
    font-size: 12px; color: var(--text-secondary); line-height: 1.55;
    background: var(--bg-track); border: 1px solid var(--hairline);
    border-radius: 9px; padding: 9px 10px; word-break: break-word;
  }
  .g3d-callout {
    margin-top: 9px; padding: 8px 10px; border-radius: 9px;
    font-size: 11.5px; line-height: 1.45;
  }
  .g3d-callout.pitfall {
    background: rgba(244, 91, 105, 0.09); border: 1px solid rgba(244, 91, 105, 0.32);
    color: #fecdd3;
  }
  .g3d-callout.steps {
    background: rgba(91, 155, 255, 0.09); border: 1px solid rgba(91, 155, 255, 0.3);
    color: rgba(255, 255, 255, 0.84);
  }
  .g3d-callout-title { font-size: 10.5px; font-weight: 600; opacity: 0.85; margin-bottom: 4px; }
  .g3d-callout ul { margin: 0; padding-left: 16px; }
  .g3d-callout li { margin: 2px 0; }

  .g3d-neighbor-list, .g3d-hub-list { display: flex; flex-direction: column; gap: 6px; }
  .g3d-neighbor-item {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 7px 9px; border-radius: 8px; background: var(--bg-track);
    border: 1px solid transparent; cursor: pointer; transition: all 0.16s;
  }
  .g3d-neighbor-item:hover { border-color: var(--accent-border); background: var(--accent-soft); }
  .g3d-neighbor-left { display: flex; align-items: center; gap: 7px; min-width: 0; }
  .g3d-neighbor-name {
    font-size: 12px; color: var(--text-primary); white-space: nowrap;
    overflow: hidden; text-overflow: ellipsis;
  }
  .g3d-rel-tag {
    font-size: 10px; padding: 1px 6px; border-radius: 5px; flex-shrink: 0;
    background: rgba(255,255,255,0.06); color: var(--text-muted);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .g3d-rel-tag.invalid {
    background: rgba(244, 91, 105, 0.16); color: #fda4af;
    border: 1px solid rgba(244, 91, 105, 0.42);
  }

  .g3d-bar-row { margin-bottom: 7px; }
  .g3d-bar-top { display: flex; justify-content: space-between; font-size: 11px; color: var(--text-secondary); margin-bottom: 3px; }
  .g3d-bar-track { height: 5px; border-radius: 999px; background: rgba(255,255,255,0.06); overflow: hidden; }
  .g3d-bar-fill { height: 100%; border-radius: 999px; transition: width 0.35s ease; }

  .g3d-raw-box {
    margin-top: 8px; padding: 8px 10px; border-radius: 8px;
    background: var(--bg-input); border: 1px solid var(--hairline);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px; color: rgba(255,255,255,0.78);
    max-height: 180px; overflow: auto; white-space: pre-wrap; word-break: break-word;
  }
"""


GRAPH_3D_HTML = r"""
  <div id="graph3dPane" class="graph3d-pane view-hidden" aria-label="3D 关系图谱空间视图">
    <section id="g3dStage" class="g3d-stage">
      <canvas id="graph3dCanvas"></canvas>

      <div class="g3d-hud-top">
        <div class="g3d-hud-panel g3d-controls-panel">
          <div class="g3d-top-row">
            <div class="g3d-search-wrap">
              <input id="g3dSearch" type="text" placeholder="搜索节点、项目、日期、实体…" />
              <button id="g3dSearchClear" class="g3d-search-clear" type="button" title="清除搜索">✕</button>
            </div>
            <div class="g3d-scope-seg" id="g3dScopeGroup">
              <button class="g3d-scope-btn active" type="button" data-scope="">全部</button>
              <button class="g3d-scope-btn" type="button" data-scope="global">全局</button>
              <button class="g3d-scope-btn" type="button" data-scope="local">局部</button>
            </div>
          </div>
          <div id="g3dTypeChips" class="g3d-type-chips"></div>
        </div>

        <div class="g3d-hud-panel g3d-stats-pill" id="g3dStatsPill">
          <span>节点 <strong id="g3dNodeCount">0</strong></span>
          <span>关系 <strong id="g3dEdgeCount">0</strong></span>
        </div>
      </div>

      <div id="g3dTooltip" class="g3d-tooltip"></div>

      <div id="g3dEmpty" class="g3d-empty">
        <div style="font-size:14px;font-weight:600;color:var(--text-primary);">当前筛选条件下暂无图谱节点</div>
        <div style="font-size:12px;color:var(--text-muted);">可点击右侧「刷新图谱」或先在执行流程页触发一次「同步记忆」生成图谱。</div>
        <button id="g3dEmptySyncBtn" class="btn accent" type="button">立即同步记忆</button>
      </div>

      <div class="g3d-hud-bottom">
        <div class="g3d-hud-panel g3d-toolbar">
          <button id="g3dRotateBtn" class="g3d-tool-btn active" type="button">自动旋转</button>
          <button id="g3dLabelBtn" class="g3d-tool-btn active" type="button">节点标签</button>
          <button id="g3dInvalidBtn" class="g3d-tool-btn warn" type="button">显示失效边</button>
          <button id="g3dResetCamBtn" class="g3d-tool-btn" type="button">重置视角</button>
          <button id="g3dRelayoutBtn" class="g3d-tool-btn" type="button">重新布局</button>
          <button id="g3dRefreshBtn" class="g3d-tool-btn" type="button">刷新图谱</button>
        </div>
        <div class="g3d-hint">左键拖动旋转 · 滚轮缩放 · 右键/Shift拖动平移 · 点击节点聚焦 · 双击飞近</div>
      </div>
    </section>

    <aside class="g3d-side">
      <div class="g3d-side-scroll" id="g3dInspectorScroll">
        <div id="g3dOverviewBox">
          <div class="card">
            <div class="section-label">
              <span>3D 关系图谱总览</span>
              <span id="g3dScopeTag" style="color:var(--accent);font-size:11px;">ALL</span>
            </div>
            <div style="display:grid;grid-template-columns:repeat(2,1fr);gap:6px;margin-bottom:12px;">
              <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:8px 10px;">
                <div style="font-size:10px;color:var(--text-muted);">图谱节点</div>
                <div id="g3dOvNodes" style="font-size:16px;font-weight:700;color:var(--accent);margin-top:2px;">0</div>
              </div>
              <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:8px 10px;">
                <div style="font-size:10px;color:var(--text-muted);">关系连线</div>
                <div id="g3dOvEdges" style="font-size:16px;font-weight:700;color:#42d9a8;margin-top:2px;">0</div>
              </div>
              <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:8px 10px;">
                <div style="font-size:10px;color:var(--text-muted);">全局关系节点</div>
                <div id="g3dOvGlobal" style="font-size:13px;font-weight:600;color:#b67dff;margin-top:2px;">0</div>
              </div>
              <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:8px 10px;">
                <div style="font-size:10px;color:var(--text-muted);">局部项目节点</div>
                <div id="g3dOvLocal" style="font-size:13px;font-weight:600;color:#60a5fa;margin-top:2px;">0</div>
              </div>
            </div>
            <div id="g3dTypeBars"></div>
          </div>

          <div class="card" style="border-bottom:none;">
            <div class="section-label">
              <span>核心枢纽节点（点击飞至节点）</span>
              <span style="color:var(--text-muted);font-size:11px;">按关联度</span>
            </div>
            <div id="g3dHubList" class="g3d-hub-list"></div>
          </div>
        </div>

        <div id="g3dDetailBox" style="display:none;">
          <div class="card">
            <div class="section-label">
              <span>节点详情检视</span>
              <button id="g3dClearSelBtn" class="btn" type="button" style="padding:2px 8px;font-size:11px;">返回总览</button>
            </div>
            <div id="g3dDetailBadges" class="g3d-badge-row"></div>
            <div id="g3dDetailTitle" class="g3d-node-title"></div>
            <div id="g3dDetailSummary" class="g3d-node-summary"></div>
            <div id="g3dDetailExtras"></div>
            <div id="g3dDetailActions" class="action-row" style="margin-top:10px;"></div>
            <div id="g3dRawDetailWrap" style="display:none;"></div>
          </div>

          <div class="card" style="border-bottom:none;">
            <div class="section-label">
              <span>一跳关联关系</span>
              <span id="g3dNeighborCount" style="color:var(--text-muted);font-size:11px;">0</span>
            </div>
            <div id="g3dNeighborList" class="g3d-neighbor-list"></div>
          </div>
        </div>
      </div>

      <div class="side-footer">
        <span class="side-footer-left">
          <span class="dot live"></span>
          <span id="g3dFooterStatus">3D 引擎就绪 · 纯离线渲染</span>
        </span>
        <span style="color:var(--accent);font-weight:600;font-size:11px;">3D GRAPH</span>
      </div>
    </aside>
  </div>
"""


GRAPH_3D_JS = r"""
/* ============================================================================
 * Zero-Dependency 100% Offline 3D Force-Directed Knowledge Graph Engine
 * ============================================================================ */
const G3D_TYPE_META = {
  project:   { label: "项目",   color: "#5b9bff", rgb: "91,155,255",  radius: 10.5, order: 1 },
  event:     { label: "事件",   color: "#42d9a8", rgb: "66,217,168",  radius: 7.4,  order: 2 },
  day:       { label: "日期",   color: "#d99b43", rgb: "217,155,67",  radius: 8.2,  order: 3 },
  community: { label: "社区",   color: "#b67dff", rgb: "182,125,255", radius: 9.8,  order: 4 },
  directory: { label: "目录",   color: "#60a5fa", rgb: "96,165,250",  radius: 6.2,  order: 5 },
  entity:    { label: "实体",   color: "#ec6fa8", rgb: "236,111,168", radius: 5.8,  order: 6 },
  workspace: { label: "工作区", color: "#cbd5e1", rgb: "203,213,225", radius: 11.0, order: 7 }
};

const G3D_EDGE_LABELS = {
  PARENT_OF: "父子目录",
  BELONGS_TO: "归属项目",
  OCCURRED_ON: "发生日期",
  INVOLVES_DIR: "涉及目录",
  MENTIONS: "提及实体",
  FACT_CLAIM: "事实主张",
  RELATES_TO: "语义关联",
  IN_COMMUNITY: "所属社区"
};

const G3D_ORIGIN_LABELS = {
  user_fact: "用户真实记录",
  workspace_activity: "工作区提交",
  tool_log: "工具实测",
  agent_output: "助手输出"
};

const g3dState = {
  active: false,
  loadedOnce: false,
  loading: false,
  scope: "",
  includeInvalidated: false,
  showLabels: true,
  autoRotate: true,
  searchQuery: "",
  enabledTypes: new Set(Object.keys(G3D_TYPE_META)),

  rawNodes: [],
  rawEdges: [],
  stats: null,

  nodes: [],
  edges: [],
  nodeById: new Map(),
  adjMap: new Map(),

  selectedId: null,
  hoveredId: null,
  matchedIds: new Set(),

  // 3D physics
  alpha: 0,
  pulsePhase: 0,

  // 3D spherical camera with smooth fly-to lerp
  cam: {
    yaw: 0.55, pitch: 0.34, dist: 520, tx: 0, ty: 0, tz: 0,
    targetYaw: 0.55, targetPitch: 0.34, targetDist: 520, targetTx: 0, targetTy: 0, targetTz: 0,
    fov: 640
  },

  // Pointer interaction state
  pointer: {
    down: false, mode: "orbit", moved: false,
    startX: 0, startY: 0, lastX: 0, lastY: 0,
    x: -9999, y: -9999
  },

  stars: [],
  projected: [],
  rafId: null,
  canvasW: 800,
  canvasH: 600,
  dpr: 1
};

// Pre-generate subtle 3D background depth dust so 3D rotation is immediately felt
(function initG3dStars() {
  let seed = 1337;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
  for (let i = 0; i < 90; i++) {
    const u = rnd() * 2 - 1;
    const th = rnd() * Math.PI * 2;
    const r = 340 + rnd() * 340;
    const s = Math.sqrt(1 - u * u);
    g3dState.stars.push({
      x: r * s * Math.cos(th),
      y: r * u * 0.72,
      z: r * s * Math.sin(th),
      sz: 0.7 + rnd() * 1.1,
      a: 0.08 + rnd() * 0.16
    });
  }
})();

function g3dNodeColor(n) {
  if (n.type === "event") {
    if (n.source_origin === "workspace_activity") return { hex: "#38bdf8", rgb: "56,189,248" };
    if (n.source_origin === "agent_output") return { hex: "#94a3b8", rgb: "148,163,184" };
  }
  const meta = G3D_TYPE_META[n.type] || { color: "#9ca3af", rgb: "156,163,175" };
  return { hex: meta.color, rgb: meta.rgb };
}

function g3dHashUnit(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 10000) / 10000;
}

function g3dSeedPositions(nodes) {
  const days = Array.from(new Set(nodes.filter(n => n.type === "day").map(n => n.day || n.label))).sort();
  const dayIndex = new Map(days.map((d, i) => [d, i]));
  const total = Math.max(1, nodes.length);

  nodes.forEach((n, idx) => {
    const golden = idx * 2.399963229728653;
    const phi = Math.acos(1 - 2 * ((idx + 0.5) / total));
    const jitter = (g3dHashUnit(n.id) - 0.5) * 28;

    if (n.type === "workspace") {
      n.x = jitter * 0.4; n.y = jitter * 0.3; n.z = jitter * 0.4;
    } else if (n.type === "project" || n.type === "community") {
      const r = n.type === "project" ? 95 : 135;
      n.x = r * Math.sin(phi) * Math.cos(golden);
      n.y = r * Math.cos(phi) * 0.7;
      n.z = r * Math.sin(phi) * Math.sin(golden);
    } else if (n.type === "day") {
      const di = dayIndex.get(n.day || n.label) || 0;
      const frac = days.length > 1 ? (di / (days.length - 1)) - 0.5 : 0;
      const angle = frac * Math.PI * 1.15;
      n.x = Math.sin(angle) * 155;
      n.y = -55 + frac * 40;
      n.z = Math.cos(angle) * 155 - 40;
    } else {
      const baseR = n.type === "event" ? 165 : (n.type === "directory" ? 195 : 220);
      const r = baseR + jitter;
      n.x = r * Math.sin(phi) * Math.cos(golden);
      n.y = r * Math.cos(phi) * 0.82;
      n.z = r * Math.sin(phi) * Math.sin(golden);
    }
    n.vx = 0; n.vy = 0; n.vz = 0;
    const meta = G3D_TYPE_META[n.type] || { radius: 6 };
    const degBoost = Math.min(5.2, Math.sqrt(n.degree || 0) * 1.15);
    n.r = meta.radius + degBoost;
  });
}

function g3dStepPhysics(steps) {
  const nodes = g3dState.nodes;
  const edges = g3dState.edges;
  const N = nodes.length;
  if (N === 0) return;

  for (let s = 0; s < steps; s++) {
    const a = g3dState.alpha;
    if (a < 0.004) break;

    // 1. 3D Coulomb repulsion (O(N^2) fast loop with distance cutoff)
    const repStrength = N > 180 ? 1350 : 1950;
    for (let i = 0; i < N; i++) {
      const ni = nodes[i];
      for (let j = i + 1; j < N; j++) {
        const nj = nodes[j];
        let dx = nj.x - ni.x;
        let dy = nj.y - ni.y;
        let dz = nj.z - ni.z;
        const dist2 = dx * dx + dy * dy + dz * dz + 36;
        if (dist2 > 140000) continue;
        const inv = 1 / Math.sqrt(dist2);
        const f = (repStrength * a) / dist2;
        const fx = dx * inv * f;
        const fy = dy * inv * f;
        const fz = dz * inv * f;
        ni.vx -= fx; ni.vy -= fy; ni.vz -= fz;
        nj.vx += fx; nj.vy += fy; nj.vz += fz;
      }
    }

    // 2. Hooke spring attraction along edges
    for (let i = 0; i < edges.length; i++) {
      const e = edges[i];
      const ns = e._s;
      const nt = e._t;
      if (!ns || !nt) continue;
      const dx = nt.x - ns.x;
      const dy = nt.y - ns.y;
      const dz = nt.z - ns.z;
      const dist = Math.sqrt(dx * dx + dy * dy + dz * dz) || 0.001;
      const rest = (e.type === "PARENT_OF" || e.type === "BELONGS_TO") ? 56
        : (e.type === "OCCURRED_ON" || e.type === "IN_COMMUNITY") ? 78
        : 92;
      const k = (e.is_invalidated ? 0.012 : 0.038) * a;
      const force = (dist - rest) * k;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      const fz = (dz / dist) * force;
      ns.vx += fx; ns.vy += fy; ns.vz += fz;
      nt.vx -= fx; nt.vy -= fy; nt.vz -= fz;
    }

    // 3. Gentle centering gravity + damping integration
    const grav = 0.012 * a;
    for (let i = 0; i < N; i++) {
      const n = nodes[i];
      n.vx = (n.vx - n.x * grav) * 0.82;
      n.vy = (n.vy - n.y * grav) * 0.82;
      n.vz = (n.vz - n.z * grav) * 0.82;
      // Clamp extreme impulse
      const sp = Math.sqrt(n.vx * n.vx + n.vy * n.vy + n.vz * n.vz);
      if (sp > 22) {
        const sc = 22 / sp;
        n.vx *= sc; n.vy *= sc; n.vz *= sc;
      }
      n.x += n.vx; n.y += n.vy; n.z += n.vz;
    }

    g3dState.alpha *= 0.985;
  }
}

function g3dRebuildVisibleGraph(reseed) {
  const prevPos = new Map();
  if (!reseed) {
    g3dState.nodes.forEach(n => prevPos.set(n.id, { x: n.x, y: n.y, z: n.z }));
  }

  const nodes = [];
  const nodeById = new Map();
  g3dState.rawNodes.forEach(rn => {
    if (!g3dState.enabledTypes.has(rn.type)) return;
    const copy = { ...rn };
    nodes.push(copy);
    nodeById.set(copy.id, copy);
  });

  const edges = [];
  const adjMap = new Map();
  nodes.forEach(n => adjMap.set(n.id, []));

  g3dState.rawEdges.forEach(re => {
    const s = nodeById.get(re.source);
    const t = nodeById.get(re.target);
    if (!s || !t) return;
    const edgeObj = { ...re, _s: s, _t: t };
    edges.push(edgeObj);
    adjMap.get(s.id).push({ node: t, edge: edgeObj, dir: "out" });
    adjMap.get(t.id).push({ node: s, edge: edgeObj, dir: "in" });
  });

  g3dSeedPositions(nodes);
  if (!reseed && prevPos.size > 0) {
    nodes.forEach(n => {
      const old = prevPos.get(n.id);
      if (old) { n.x = old.x; n.y = old.y; n.z = old.z; }
    });
  }

  g3dState.nodes = nodes;
  g3dState.edges = edges;
  g3dState.nodeById = nodeById;
  g3dState.adjMap = adjMap;

  if (g3dState.selectedId && !nodeById.has(g3dState.selectedId)) {
    g3dState.selectedId = null;
  }

  g3dState.alpha = reseed || prevPos.size === 0 ? 1.0 : 0.35;
  if (nodes.length > 0) {
    g3dStepPhysics(reseed || prevPos.size === 0 ? 60 : 12);
  }

  g3dApplySearchFilter(false);
  g3dUpdateHudStats();
  g3dRenderInspector();
}

function g3dApplySearchFilter(flyToFirst) {
  const q = g3dState.searchQuery.trim().toLowerCase();
  g3dState.matchedIds.clear();
  if (!q) return;
  let firstMatch = null;
  for (const n of g3dState.nodes) {
    const hay = `${n.label} ${n.summary || ""} ${n.day || ""} ${n.path || ""} ${(n.aliases || []).join(" ")}`.toLowerCase();
    if (hay.includes(q)) {
      g3dState.matchedIds.add(n.id);
      if (!firstMatch) firstMatch = n;
    }
  }
  if (flyToFirst && firstMatch) {
    g3dSelectAndFocus(firstMatch.id, true);
  }
}

function g3dFlyToNode(node) {
  if (!node) return;
  g3dState.cam.targetTx = node.x;
  g3dState.cam.targetTy = node.y;
  g3dState.cam.targetTz = node.z;
  g3dState.cam.targetDist = Math.min(g3dState.cam.targetDist, 320);
}

function g3dSelectAndFocus(nodeId, fly) {
  g3dState.selectedId = nodeId;
  const node = g3dState.nodeById.get(nodeId);
  if (node && fly) g3dFlyToNode(node);
  g3dRenderInspector();
}

function g3dResetCamera() {
  g3dState.cam.targetYaw = 0.55;
  g3dState.cam.targetPitch = 0.34;
  g3dState.cam.targetDist = g3dState.nodes.length > 120 ? 540 : 440;
  g3dState.cam.targetTx = 0;
  g3dState.cam.targetTy = 0;
  g3dState.cam.targetTz = 0;
}

function g3dProjectPoint(x, y, z) {
  const cam = g3dState.cam;
  const dx = x - cam.tx;
  const dy = y - cam.ty;
  const dz = z - cam.tz;

  const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
  const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);

  // Rotate around Y (yaw)
  const x1 = dx * cy - dz * sy;
  const z1 = dx * sy + dz * cy;
  // Rotate around X (pitch)
  const y2 = dy * cp - z1 * sp;
  const z2 = dy * sp + z1 * cp;

  const depth = cam.dist + z2;
  if (depth < 24) return null;
  const scale = cam.fov / depth;
  return {
    sx: g3dState.canvasW * 0.5 + x1 * scale,
    sy: g3dState.canvasH * 0.5 + y2 * scale,
    depth,
    scale
  };
}

function g3dDrawFrame() {
  const canvas = document.getElementById("graph3dCanvas");
  if (!canvas || !g3dState.active) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const W = g3dState.canvasW;
  const H = g3dState.canvasH;
  const dpr = g3dState.dpr;

  // Smooth camera interpolation + gentle auto-rotation
  const cam = g3dState.cam;
  if (g3dState.autoRotate && !g3dState.pointer.down) {
    cam.targetYaw += 0.0024;
  }
  cam.yaw += (cam.targetYaw - cam.yaw) * 0.12;
  cam.pitch += (cam.targetPitch - cam.pitch) * 0.12;
  cam.dist += (cam.targetDist - cam.dist) * 0.12;
  cam.tx += (cam.targetTx - cam.tx) * 0.12;
  cam.ty += (cam.targetTy - cam.ty) * 0.12;
  cam.tz += (cam.targetTz - cam.tz) * 0.12;

  if (g3dState.alpha >= 0.004) {
    g3dStepPhysics(1);
  }
  g3dState.pulsePhase = (g3dState.pulsePhase + 0.012) % 1;

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  // 1. Subtle 3D equatorial reference ring + background dust
  ctx.save();
  for (let i = 0; i < g3dState.stars.length; i++) {
    const st = g3dState.stars[i];
    const p = g3dProjectPoint(st.x, st.y, st.z);
    if (!p) continue;
    ctx.fillStyle = `rgba(255,255,255,${(st.a * Math.min(1, p.scale * 0.9)).toFixed(3)})`;
    ctx.beginPath();
    ctx.arc(p.sx, p.sy, Math.max(0.5, st.sz * p.scale * 0.7), 0, Math.PI * 2);
    ctx.fill();
  }
  // Subtle rotating 3D horizon ring at y = 0
  ctx.strokeStyle = "rgba(255, 255, 255, 0.038)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  let ringStarted = false;
  for (let k = 0; k <= 64; k++) {
    const a = (k / 64) * Math.PI * 2;
    const p = g3dProjectPoint(Math.cos(a) * 235, 0, Math.sin(a) * 235);
    if (!p) { ringStarted = false; continue; }
    if (!ringStarted) { ctx.moveTo(p.sx, p.sy); ringStarted = true; }
    else ctx.lineTo(p.sx, p.sy);
  }
  ctx.stroke();
  ctx.restore();

  // 2. Project all nodes
  const projMap = new Map();
  const projectedList = [];
  for (let i = 0; i < g3dState.nodes.length; i++) {
    const n = g3dState.nodes[i];
    const p = g3dProjectPoint(n.x, n.y, n.z);
    if (!p) continue;
    const item = { node: n, sx: p.sx, sy: p.sy, depth: p.depth, scale: p.scale, sr: Math.max(2.4, n.r * p.scale) };
    projMap.set(n.id, item);
    projectedList.push(item);
  }

  // Focus & search sets
  const focusId = g3dState.hoveredId || g3dState.selectedId;
  const focusNeighbors = new Set();
  if (focusId) {
    focusNeighbors.add(focusId);
    const adj = g3dState.adjMap.get(focusId) || [];
    for (let i = 0; i < adj.length; i++) focusNeighbors.add(adj[i].node.id);
  }
  const hasSearch = g3dState.searchQuery.trim().length > 0;

  // 3. Draw 3D Edges (sorted subtly by average depth)
  const pulsePos = g3dState.pulsePhase;
  for (let i = 0; i < g3dState.edges.length; i++) {
    const e = g3dState.edges[i];
    const ps = projMap.get(e.source);
    const pt = projMap.get(e.target);
    if (!ps || !pt) continue;

    const isConnectedToFocus = focusId && (e.source === focusId || e.target === focusId);
    const isSearchEdge = hasSearch && (g3dState.matchedIds.has(e.source) || g3dState.matchedIds.has(e.target));

    let alpha = 0.22;
    let width = 0.85;
    if (focusId) {
      alpha = isConnectedToFocus ? 0.78 : 0.045;
      width = isConnectedToFocus ? 1.55 : 0.65;
    } else if (hasSearch) {
      alpha = isSearchEdge ? 0.56 : 0.05;
      width = isSearchEdge ? 1.2 : 0.65;
    } else {
      const avgDepth = (ps.depth + pt.depth) * 0.5;
      const fog = Math.max(0.28, Math.min(1.0, 620 / avgDepth));
      alpha = 0.24 * fog;
    }

    ctx.save();
    if (e.is_invalidated) {
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = `rgba(244, 91, 105, ${Math.min(0.9, alpha * 2.1).toFixed(3)})`;
    } else if (isConnectedToFocus) {
      const col = g3dNodeColor(pt.node);
      ctx.strokeStyle = `rgba(${col.rgb}, ${alpha.toFixed(3)})`;
    } else {
      ctx.strokeStyle = `rgba(180, 198, 224, ${alpha.toFixed(3)})`;
    }
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(ps.sx, ps.sy);
    ctx.lineTo(pt.sx, pt.sy);
    ctx.stroke();

    // Animated fiber-optic signal pulse along focused edges
    if (isConnectedToFocus && !e.is_invalidated) {
      const t = (pulsePos + (i * 0.17)) % 1;
      const px = ps.sx + (pt.sx - ps.sx) * t;
      const py = ps.sy + (pt.sy - ps.sy) * t;
      const col = g3dNodeColor(pt.node);
      ctx.fillStyle = `rgba(${col.rgb}, 0.95)`;
      ctx.beginPath();
      ctx.arc(px, py, 2.3, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  // 4. Painter's sort: draw farthest nodes first, nearest nodes last
  projectedList.sort((a, b) => b.depth - a.depth);
  g3dState.projected = projectedList;

  const labelsToDraw = [];

  for (let i = 0; i < projectedList.length; i++) {
    const item = projectedList[i];
    const n = item.node;
    const col = g3dNodeColor(n);
    const isSelected = n.id === g3dState.selectedId;
    const isHovered = n.id === g3dState.hoveredId;
    const isMatch = hasSearch && g3dState.matchedIds.has(n.id);
    const inFocus = !focusId || focusNeighbors.has(n.id);

    let alpha = Math.max(0.32, Math.min(1.0, 680 / item.depth));
    if (focusId && !inFocus) alpha = 0.14;
    else if (hasSearch && !isMatch && !isSelected) alpha = 0.15;
    if (isSelected || isHovered || isMatch) alpha = 1.0;

    const r = item.sr * (isSelected ? 1.24 : (isHovered ? 1.16 : 1.0));

    // Outer ambient bloom halo for hubs, projects, communities, hovered/selected/matched nodes
    if (alpha > 0.4 && (isSelected || isHovered || isMatch || n.type === "project" || n.type === "community" || n.degree >= 5)) {
      const glowR = r * (isSelected || isHovered ? 3.1 : 2.3);
      const g = ctx.createRadialGradient(item.sx, item.sy, r * 0.2, item.sx, item.sy, glowR);
      g.addColorStop(0, `rgba(${col.rgb}, ${(alpha * 0.42).toFixed(3)})`);
      g.addColorStop(1, `rgba(${col.rgb}, 0)`);
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(item.sx, item.sy, glowR, 0, Math.PI * 2);
      ctx.fill();
    }

    // 3D specular sphere shading
    ctx.save();
    ctx.globalAlpha = alpha;
    const grad = ctx.createRadialGradient(
      item.sx - r * 0.34, item.sy - r * 0.34, Math.max(0.5, r * 0.1),
      item.sx, item.sy, r
    );
    grad.addColorStop(0, "#ffffff");
    grad.addColorStop(0.28, col.hex);
    grad.addColorStop(1, "rgba(18, 18, 24, 0.92)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(item.sx, item.sy, r, 0, Math.PI * 2);
    ctx.fill();

    // Selection / match crisp outer ring
    if (isSelected || isHovered || isMatch) {
      ctx.strokeStyle = isSelected ? "#ffffff" : col.hex;
      ctx.lineWidth = isSelected ? 1.8 : 1.3;
      ctx.beginPath();
      ctx.arc(item.sx, item.sy, r + 3.2, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();

    // Decide LOD label visibility
    const showThisLabel = isSelected || isHovered || isMatch
      || (focusId && focusNeighbors.has(n.id) && g3dState.showLabels)
      || (g3dState.showLabels && !focusId && (
        n.type === "project" || n.type === "community" || n.type === "workspace"
        || (n.type === "day" && item.scale > 0.9)
        || (n.degree >= 4 && item.scale > 1.05)
        || (item.scale > 1.55)
      ));

    if (showThisLabel) {
      labelsToDraw.push({ item, col, alpha, isHighlight: isSelected || isHovered || isMatch });
    }
  }

  // 5. Crisp CJK/Latin Labels Layer (drawn on top with subtle dark pill readability)
  ctx.textBaseline = "middle";
  ctx.textAlign = "center";
  for (let i = 0; i < labelsToDraw.length; i++) {
    const { item, alpha, isHighlight } = labelsToDraw[i];
    const n = item.node;
    const raw = n.label || n.id;
    const text = raw.length > 20 ? raw.slice(0, 19) + "…" : raw;
    const fontSize = isHighlight ? 12 : Math.max(10, Math.min(11.5, Math.round(9.5 * item.scale)));
    ctx.font = `${isHighlight ? "600 " : "500 "}${fontSize}px -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif`;

    const ly = item.sy + item.sr + fontSize * 0.85 + 3;
    const tw = ctx.measureText(text).width;

    ctx.save();
    ctx.globalAlpha = isHighlight ? 0.96 : Math.min(0.86, alpha);
    ctx.fillStyle = "rgba(19, 19, 22, 0.76)";
    const px = 5, py = 2;
    const bx = item.sx - tw * 0.5 - px;
    const by = ly - fontSize * 0.5 - py;
    ctx.beginPath();
    ctx.roundRect(bx, by, tw + px * 2, fontSize + py * 2, 5);
    ctx.fill();

    ctx.fillStyle = isHighlight ? "rgba(255,255,255,0.96)" : "rgba(255,255,255,0.82)";
    ctx.fillText(text, item.sx, ly);
    ctx.restore();
  }
}

function g3dStartLoop() {
  if (g3dState.rafId !== null) return;
  const tick = () => {
    if (!g3dState.active) {
      g3dState.rafId = null;
      return;
    }
    g3dDrawFrame();
    g3dState.rafId = requestAnimationFrame(tick);
  };
  g3dState.rafId = requestAnimationFrame(tick);
}

function g3dStopLoop() {
  if (g3dState.rafId !== null) {
    cancelAnimationFrame(g3dState.rafId);
    g3dState.rafId = null;
  }
}

function g3dPickNodeAt(x, y) {
  // projected is sorted far -> near, so iterate in reverse to pick closest front node
  for (let i = g3dState.projected.length - 1; i >= 0; i--) {
    const item = g3dState.projected[i];
    const hitR = Math.max(10, item.sr + 4);
    const dx = x - item.sx;
    const dy = y - item.sy;
    if (dx * dx + dy * dy <= hitR * hitR) return item;
  }
  return null;
}

function g3dUpdateTooltip(hit, x, y) {
  const tip = document.getElementById("g3dTooltip");
  if (!hit) {
    tip.style.display = "none";
    return;
  }
  const n = hit.node;
  const meta = G3D_TYPE_META[n.type] || { label: n.type, color: "#9ca3af" };
  const col = g3dNodeColor(n);
  const ts = n.occurred_at ? n.occurred_at.replace("T", " ").slice(0, 16) : (n.day || "");
  tip.innerHTML = `
    <div class="g3d-tooltip-head">
      <span class="g3d-chip-dot" style="background:${col.hex};box-shadow:0 0 8px ${col.hex};"></span>
      <span>${escapeHtml(meta.label)}</span>
      <span>· ${n.scope === "local" ? "局部" : "全局"}</span>
      ${ts ? `<span>· ${escapeHtml(ts)}</span>` : ""}
    </div>
    <div class="g3d-tooltip-title">${escapeHtml(n.label)}</div>
    <div class="g3d-tooltip-meta">关联度 ${n.degree || 0}${n.source_origin ? ` · ${escapeHtml(G3D_ORIGIN_LABELS[n.source_origin] || n.source_origin)}` : ""}</div>
  `;
  const left = Math.min(g3dState.canvasW - 290, Math.max(12, x + 14));
  const top = Math.min(g3dState.canvasH - 96, Math.max(12, y - 10));
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
  tip.style.display = "block";
}

function g3dResizeCanvas() {
  const stage = document.getElementById("g3dStage");
  const canvas = document.getElementById("graph3dCanvas");
  if (!stage || !canvas) return;
  const rect = stage.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  g3dState.canvasW = rect.width;
  g3dState.canvasH = rect.height;
  g3dState.dpr = dpr;
  canvas.width = Math.round(rect.width * dpr);
  canvas.height = Math.round(rect.height * dpr);
}

function g3dRenderTypeChips() {
  const container = document.getElementById("g3dTypeChips");
  if (!container) return;
  const byType = (g3dState.stats && g3dState.stats.by_type) || {};
  const types = Object.keys(G3D_TYPE_META).sort((a, b) => G3D_TYPE_META[a].order - G3D_TYPE_META[b].order);
  container.innerHTML = types.map(t => {
    const m = G3D_TYPE_META[t];
    const cnt = byType[t] || 0;
    const on = g3dState.enabledTypes.has(t);
    return `
      <button type="button" class="g3d-chip ${on ? "active" : "dimmed"}" data-type="${t}">
        <span class="g3d-chip-dot" style="background:${m.color};box-shadow:0 0 7px rgba(${m.rgb},0.65);"></span>
        <span>${m.label}</span>
        <span class="g3d-chip-cnt">${cnt}</span>
      </button>`;
  }).join("");
  container.querySelectorAll(".g3d-chip").forEach(btn => {
    btn.addEventListener("click", () => {
      const t = btn.dataset.type;
      if (g3dState.enabledTypes.has(t)) g3dState.enabledTypes.delete(t);
      else g3dState.enabledTypes.add(t);
      g3dRenderTypeChips();
      g3dRebuildVisibleGraph(false);
    });
  });
}

function g3dUpdateHudStats() {
  document.getElementById("g3dNodeCount").textContent = String(g3dState.nodes.length);
  document.getElementById("g3dEdgeCount").textContent = String(g3dState.edges.length);
  const badge = document.getElementById("graphTabBadge");
  if (badge && g3dState.stats) {
    badge.textContent = String(g3dState.stats.total_nodes || 0);
  }
  const emptyEl = document.getElementById("g3dEmpty");
  if (emptyEl) emptyEl.classList.toggle("show", !g3dState.loading && g3dState.nodes.length === 0);
}

function g3dRenderInspector() {
  const ovBox = document.getElementById("g3dOverviewBox");
  const dtBox = document.getElementById("g3dDetailBox");
  const node = g3dState.selectedId ? g3dState.nodeById.get(g3dState.selectedId) : null;

  if (!node) {
    ovBox.style.display = "block";
    dtBox.style.display = "none";

    const st = g3dState.stats || { total_nodes: 0, total_edges: 0, by_type: {}, by_scope: {} };
    document.getElementById("g3dScopeTag").textContent = g3dState.scope ? g3dState.scope.toUpperCase() : "ALL";
    document.getElementById("g3dOvNodes").textContent = fmtNum(g3dState.nodes.length);
    document.getElementById("g3dOvEdges").textContent = fmtNum(g3dState.edges.length);
    document.getElementById("g3dOvGlobal").textContent = fmtNum((st.by_scope && st.by_scope.global) || 0);
    document.getElementById("g3dOvLocal").textContent = fmtNum((st.by_scope && st.by_scope.local) || 0);

    const barsEl = document.getElementById("g3dTypeBars");
    const maxCnt = Math.max(1, ...Object.values(st.by_type || { a: 1 }));
    const types = Object.keys(G3D_TYPE_META).sort((a, b) => G3D_TYPE_META[a].order - G3D_TYPE_META[b].order);
    barsEl.innerHTML = types.filter(t => (st.by_type && st.by_type[t]) > 0).map(t => {
      const m = G3D_TYPE_META[t];
      const cnt = st.by_type[t] || 0;
      const pct = Math.max(4, Math.round((cnt / maxCnt) * 100));
      return `
        <div class="g3d-bar-row">
          <div class="g3d-bar-top">
            <span style="display:inline-flex;align-items:center;gap:6px;">
              <span class="g3d-chip-dot" style="background:${m.color};"></span>${m.label}
            </span>
            <span>${cnt}</span>
          </div>
          <div class="g3d-bar-track"><div class="g3d-bar-fill" style="width:${pct}%;background:${m.color};"></div></div>
        </div>`;
    }).join("");

    const hubs = g3dState.nodes.slice().sort((a, b) => (b.degree || 0) - (a.degree || 0)).slice(0, 12);
    const hubEl = document.getElementById("g3dHubList");
    if (!hubs.length) {
      hubEl.innerHTML = `<div style="font-size:12px;color:var(--text-muted);">暂无可展示节点</div>`;
    } else {
      hubEl.innerHTML = hubs.map(h => {
        const col = g3dNodeColor(h);
        const m = G3D_TYPE_META[h.type] || { label: h.type };
        return `
          <div class="g3d-neighbor-item" data-nid="${escapeHtml(h.id)}">
            <div class="g3d-neighbor-left">
              <span class="g3d-chip-dot" style="background:${col.hex};"></span>
              <span class="g3d-neighbor-name" title="${escapeHtml(h.label)}">${escapeHtml(h.label)}</span>
            </div>
            <span class="g3d-rel-tag">${escapeHtml(m.label)} · ${h.degree || 0}</span>
          </div>`;
      }).join("");
      hubEl.querySelectorAll(".g3d-neighbor-item").forEach(el => {
        el.addEventListener("click", () => g3dSelectAndFocus(el.dataset.nid, true));
      });
    }
    return;
  }

  ovBox.style.display = "none";
  dtBox.style.display = "block";

  const meta = G3D_TYPE_META[node.type] || { label: node.type, color: "#9ca3af" };
  const col = g3dNodeColor(node);
  const ts = node.occurred_at ? node.occurred_at.replace("T", " ").slice(0, 16) : (node.day || "");
  const badges = [
    `<span class="g3d-pill" style="color:${col.hex};border-color:rgba(${col.rgb},0.48);background:rgba(${col.rgb},0.14);"><span class="g3d-chip-dot" style="background:${col.hex};"></span>${escapeHtml(meta.label)}</span>`,
    `<span class="g3d-pill">${node.scope === "local" ? "LOCAL 局部" : "GLOBAL 全局"}</span>`
  ];
  if (node.source_origin) {
    badges.push(`<span class="g3d-pill">${escapeHtml(G3D_ORIGIN_LABELS[node.source_origin] || node.source_origin)}</span>`);
  }
  if (ts) badges.push(`<span class="g3d-pill">${escapeHtml(ts)}</span>`);
  document.getElementById("g3dDetailBadges").innerHTML = badges.join("");
  document.getElementById("g3dDetailTitle").textContent = node.label || node.id;
  document.getElementById("g3dDetailSummary").textContent = node.summary || "无摘要说明";

  const extras = [];
  if (Array.isArray(node.pitfalls) && node.pitfalls.length) {
    extras.push(`<div class="g3d-callout pitfall"><div class="g3d-callout-title">踩坑 / 异常记录</div><ul>${node.pitfalls.map(p => `<li>${escapeHtml(p)}</li>`).join("")}</ul></div>`);
  }
  if (Array.isArray(node.process_steps) && node.process_steps.length) {
    extras.push(`<div class="g3d-callout steps"><div class="g3d-callout-title">关键过程与参数</div><ul>${node.process_steps.map(p => `<li>${escapeHtml(p)}</li>`).join("")}</ul></div>`);
  }
  if (Array.isArray(node.decisions) && node.decisions.length) {
    extras.push(`<div class="g3d-callout steps"><div class="g3d-callout-title">关键结论</div><ul>${node.decisions.map(p => `<li>${escapeHtml(p)}</li>`).join("")}</ul></div>`);
  }
  if (Array.isArray(node.related_paths) && node.related_paths.length) {
    extras.push(`<div style="margin-top:8px;font-size:11px;color:var(--text-muted);word-break:break-all;">关联路径：${node.related_paths.map(escapeHtml).join(" · ")}</div>`);
  }
  document.getElementById("g3dDetailExtras").innerHTML = extras.join("");

  const rawWrap = document.getElementById("g3dRawDetailWrap");
  rawWrap.style.display = "none";
  rawWrap.innerHTML = "";

  const actionsEl = document.getElementById("g3dDetailActions");
  const actionBtns = [`<button id="g3dFlyBtn" class="btn accent" type="button">飞至居中</button>`];
  if (node.type === "event") {
    actionBtns.push(`<button id="g3dHydrateBtn" class="btn" type="button">回查原文切片</button>`);
  }
  actionsEl.innerHTML = actionBtns.join("");
  document.getElementById("g3dFlyBtn").addEventListener("click", () => g3dFlyToNode(node));
  const hydBtn = document.getElementById("g3dHydrateBtn");
  if (hydBtn) {
    hydBtn.addEventListener("click", async () => {
      hydBtn.textContent = "读取中…";
      try {
        const res = await fetch(`${API_BASE}/detail?event_id=${encodeURIComponent(node.id)}&context_lines=3`);
        const data = await res.json();
        rawWrap.style.display = "block";
        const excerpts = Array.isArray(data.excerpts) ? data.excerpts : [];
        if (excerpts.length) {
          rawWrap.innerHTML = excerpts.map(ex => `<div class="g3d-raw-box"><div style="color:var(--accent);margin-bottom:4px;">${escapeHtml(ex.source_path || "")}${ex.start_line ? `:L${ex.start_line}` : ""}</div>${escapeHtml(ex.content || ex.excerpt || "")}</div>`).join("");
        } else {
          rawWrap.innerHTML = `<div class="g3d-raw-box">${escapeHtml(JSON.stringify(data, null, 2))}</div>`;
        }
      } catch (err) {
        rawWrap.style.display = "block";
        rawWrap.innerHTML = `<div class="g3d-raw-box">读取失败：${escapeHtml(err.message)}</div>`;
      } finally {
        hydBtn.textContent = "回查原文切片";
      }
    });
  }

  const adj = g3dState.adjMap.get(node.id) || [];
  document.getElementById("g3dNeighborCount").textContent = String(adj.length);
  const nbEl = document.getElementById("g3dNeighborList");
  if (!adj.length) {
    nbEl.innerHTML = `<div style="font-size:12px;color:var(--text-muted);">该节点在当前筛选视图中暂无连接边</div>`;
  } else {
    nbEl.innerHTML = adj.slice(0, 40).map(item => {
      const nb = item.node;
      const e = item.edge;
      const nbCol = g3dNodeColor(nb);
      const relTxt = e.predicate || G3D_EDGE_LABELS[e.type] || e.type;
      return `
        <div class="g3d-neighbor-item" data-nid="${escapeHtml(nb.id)}">
          <div class="g3d-neighbor-left">
            <span class="g3d-chip-dot" style="background:${nbCol.hex};"></span>
            <span class="g3d-neighbor-name" title="${escapeHtml(nb.label)}">${escapeHtml(nb.label)}</span>
          </div>
          <span class="g3d-rel-tag ${e.is_invalidated ? "invalid" : ""}">${e.is_invalidated ? "已失效 · " : ""}${escapeHtml(relTxt)}</span>
        </div>`;
    }).join("");
    nbEl.querySelectorAll(".g3d-neighbor-item").forEach(el => {
      el.addEventListener("click", () => g3dSelectAndFocus(el.dataset.nid, true));
    });
  }
}

async function loadGraph3dData(reseed) {
  g3dState.loading = true;
  const foot = document.getElementById("g3dFooterStatus");
  if (foot) foot.textContent = "正在加载图谱数据…";
  try {
    const qs = new URLSearchParams();
    if (g3dState.scope) qs.set("scope", g3dState.scope);
    if (g3dState.includeInvalidated) qs.set("include_invalidated", "1");
    qs.set("max_nodes", "320");
    const res = await fetch(`${API_BASE}/graph-data?${qs.toString()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    g3dState.rawNodes = Array.isArray(data.nodes) ? data.nodes : [];
    g3dState.rawEdges = Array.isArray(data.edges) ? data.edges : [];
    g3dState.stats = data.stats || null;
    g3dState.loadedOnce = true;
    g3dRenderTypeChips();
    g3dRebuildVisibleGraph(reseed);
    if (reseed) g3dResetCamera();
    if (foot) foot.textContent = `3D 引擎就绪 · 共 ${g3dState.stats?.total_nodes ?? g3dState.nodes.length} 节点`;
  } catch (err) {
    if (foot) foot.textContent = `加载失败：${err.message}`;
  } finally {
    g3dState.loading = false;
    g3dUpdateHudStats();
  }
}

function initGraph3dBindings() {
  const canvas = document.getElementById("graph3dCanvas");
  const stage = document.getElementById("g3dStage");
  if (!canvas || !stage) return;

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => g3dResizeCanvas());
    ro.observe(stage);
  }
  window.addEventListener("resize", g3dResizeCanvas);

  canvas.addEventListener("contextmenu", (ev) => ev.preventDefault());

  canvas.addEventListener("mousedown", (ev) => {
    const rect = canvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    g3dState.pointer.down = true;
    g3dState.pointer.moved = false;
    g3dState.pointer.mode = (ev.button === 2 || ev.shiftKey) ? "pan" : "orbit";
    g3dState.pointer.startX = x;
    g3dState.pointer.startY = y;
    g3dState.pointer.lastX = x;
    g3dState.pointer.lastY = y;
    canvas.classList.add("dragging");
  });

  window.addEventListener("mousemove", (ev) => {
    if (!g3dState.active) return;
    const rect = canvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    g3dState.pointer.x = x;
    g3dState.pointer.y = y;

    if (g3dState.pointer.down) {
      const dx = x - g3dState.pointer.lastX;
      const dy = y - g3dState.pointer.lastY;
      g3dState.pointer.lastX = x;
      g3dState.pointer.lastY = y;
      if (Math.hypot(x - g3dState.pointer.startX, y - g3dState.pointer.startY) > 4) {
        g3dState.pointer.moved = true;
      }
      if (g3dState.pointer.mode === "pan") {
        const panScale = g3dState.cam.dist / g3dState.cam.fov;
        const cy = Math.cos(g3dState.cam.yaw), sy = Math.sin(g3dState.cam.yaw);
        g3dState.cam.targetTx -= dx * cy * panScale;
        g3dState.cam.targetTz += dx * sy * panScale;
        g3dState.cam.targetTy -= dy * panScale;
      } else {
        g3dState.cam.targetYaw += dx * 0.0075;
        g3dState.cam.targetPitch = Math.max(-1.42, Math.min(1.42, g3dState.cam.targetPitch + dy * 0.0075));
      }
      g3dUpdateTooltip(null);
      return;
    }

    if (x >= 0 && y >= 0 && x <= g3dState.canvasW && y <= g3dState.canvasH) {
      const hit = g3dPickNodeAt(x, y);
      g3dState.hoveredId = hit ? hit.node.id : null;
      canvas.classList.toggle("hovering", Boolean(hit));
      g3dUpdateTooltip(hit, x, y);
    } else {
      g3dState.hoveredId = null;
      canvas.classList.remove("hovering");
      g3dUpdateTooltip(null);
    }
  });

  window.addEventListener("mouseup", (ev) => {
    if (!g3dState.pointer.down) return;
    g3dState.pointer.down = false;
    canvas.classList.remove("dragging");
    if (!g3dState.pointer.moved && ev.button === 0) {
      const rect = canvas.getBoundingClientRect();
      const x = ev.clientX - rect.left;
      const y = ev.clientY - rect.top;
      const hit = g3dPickNodeAt(x, y);
      if (hit) {
        g3dSelectAndFocus(hit.node.id, false);
      } else if (x >= 0 && y >= 0 && x <= g3dState.canvasW && y <= g3dState.canvasH) {
        g3dState.selectedId = null;
        g3dRenderInspector();
      }
    }
  });

  canvas.addEventListener("dblclick", (ev) => {
    const rect = canvas.getBoundingClientRect();
    const hit = g3dPickNodeAt(ev.clientX - rect.left, ev.clientY - rect.top);
    if (hit) {
      g3dSelectAndFocus(hit.node.id, true);
    } else {
      g3dResetCamera();
    }
  });

  canvas.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const factor = ev.deltaY > 0 ? 1.12 : 0.89;
    g3dState.cam.targetDist = Math.max(140, Math.min(1500, g3dState.cam.targetDist * factor));
  }, { passive: false });

  // Search box
  const searchInput = document.getElementById("g3dSearch");
  const clearBtn = document.getElementById("g3dSearchClear");
  searchInput.addEventListener("input", () => {
    g3dState.searchQuery = searchInput.value;
    clearBtn.classList.toggle("show", g3dState.searchQuery.length > 0);
    g3dApplySearchFilter(false);
  });
  searchInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") g3dApplySearchFilter(true);
  });
  clearBtn.addEventListener("click", () => {
    searchInput.value = "";
    g3dState.searchQuery = "";
    clearBtn.classList.remove("show");
    g3dApplySearchFilter(false);
  });

  // Scope switcher
  document.querySelectorAll("#g3dScopeGroup .g3d-scope-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      g3dState.scope = btn.dataset.scope || "";
      document.querySelectorAll("#g3dScopeGroup .g3d-scope-btn").forEach(b => b.classList.toggle("active", b === btn));
      loadGraph3dData(true);
    });
  });

  // Toolbar toggles & actions
  const rotBtn = document.getElementById("g3dRotateBtn");
  rotBtn.addEventListener("click", () => {
    g3dState.autoRotate = !g3dState.autoRotate;
    rotBtn.classList.toggle("active", g3dState.autoRotate);
  });

  const lblBtn = document.getElementById("g3dLabelBtn");
  lblBtn.addEventListener("click", () => {
    g3dState.showLabels = !g3dState.showLabels;
    lblBtn.classList.toggle("active", g3dState.showLabels);
  });

  const invBtn = document.getElementById("g3dInvalidBtn");
  invBtn.addEventListener("click", () => {
    g3dState.includeInvalidated = !g3dState.includeInvalidated;
    invBtn.classList.toggle("active", g3dState.includeInvalidated);
    loadGraph3dData(false);
  });

  document.getElementById("g3dResetCamBtn").addEventListener("click", g3dResetCamera);
  document.getElementById("g3dRelayoutBtn").addEventListener("click", () => g3dRebuildVisibleGraph(true));
  document.getElementById("g3dRefreshBtn").addEventListener("click", () => loadGraph3dData(false));
  document.getElementById("g3dClearSelBtn").addEventListener("click", () => {
    g3dState.selectedId = null;
    g3dRenderInspector();
  });
  document.getElementById("g3dEmptySyncBtn").addEventListener("click", async () => {
    await triggerPost("/sync", { force: false, step_delay_ms: 0 });
    loadGraph3dData(true);
  });
}

function setActiveView(viewName) {
  const target = viewName === "graph3d" ? "graph3d" : "flow";
  const flowPane = document.getElementById("flowMainPane");
  const g3dPane = document.getElementById("graph3dPane");
  const tabFlow = document.getElementById("tabFlow");
  const tabGraph3d = document.getElementById("tabGraph3d");

  const is3d = target === "graph3d";
  flowPane.classList.toggle("view-hidden", is3d);
  g3dPane.classList.toggle("view-hidden", !is3d);
  tabFlow.classList.toggle("active", !is3d);
  tabGraph3d.classList.toggle("active", is3d);

  g3dState.active = is3d;
  if (is3d) {
    requestAnimationFrame(() => {
      g3dResizeCanvas();
      if (!g3dState.loadedOnce) {
        loadGraph3dData(true);
      }
      g3dStartLoop();
    });
  } else {
    g3dStopLoop();
  }
}

initGraph3dBindings();
document.getElementById("tabFlow").addEventListener("click", () => setActiveView("flow"));
document.getElementById("tabGraph3d").addEventListener("click", () => setActiveView("graph3d"));
"""
